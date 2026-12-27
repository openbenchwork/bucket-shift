"""Execute auto-migratable public corpus rules through promtool under rollout scenarios."""

from __future__ import annotations

import hashlib
import math
import re
from collections.abc import Sequence
from dataclasses import dataclass

from .corpus import CorpusRule
from .populations import Population, ReplicaSpec, generate_population
from .promql import mask_strings
from .promtool import Sample, evaluate_probes
from .scenarios import SeriesSpec, build_input_series

# client_golang DefBuckets (the common classic histogram layout).
DEF_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0)
# The kubelet startup-latency alert in kube-prometheus thresholds at 60s, so the
# scenario bucket layout extends client_golang defaults with 30/60/120/300s.
CORPUS_BUCKETS = DEF_BUCKETS + (30.0, 60.0, 120.0, 300.0)
CORPUS_FAST = (0.05,)
CORPUS_SLOW = (100.0,)
CORPUS_INTERVALS = 12
CORPUS_EVAL_TIME = "10m"
CORPUS_SCENARIOS = ("all_classic", "all_native", "partial_rollout", "dual_export", "partial_dual_export")
CORPUS_VARIANTS = ("classic", "native", "or_fallback")
_MATCHER_RE = re.compile(r'([a-zA-Z_][a-zA-Z0-9_]*)\s*(=~|!~|!=|=)\s*"((?:\\.|[^"\\])*)"')
_LABEL_LIST_RE = re.compile(r"\b(?:by|without|on|ignoring)\s*\(([^()]*)\)")


def _unescape_go(s: str) -> str:
    return s.replace('\\"', '"').replace("\\\\", "\\")


def sample_regex(pattern: str) -> str:
    """Produce a concrete string matching a PromQL label regex (best effort)."""
    # Try simple alternatives after stripping anchors / .* wrappers.
    candidates: list[str] = []
    p = pattern.strip()
    stripped = p
    if stripped.startswith("^"):
        stripped = stripped[1:]
    if stripped.endswith("$"):
        stripped = stripped[:-1]
    core = stripped.replace(".*", "")
    for alt in core.split("|"):
        cand = alt.replace("(", "").replace(")", "").replace("?", "").replace("+", "")
        cand = cand.replace("\\.", ".").replace("\\", "")
        candidates.extend([cand, cand.split(".")[0]])
    candidates.extend([core, "x", "sample"])
    for cand in candidates:
        if cand == "":
            continue
        try:
            if re.fullmatch(pattern, cand):
                return cand
        except re.error:
            continue
    return "sample"


def _selector_matchers(expr: str, metric: str) -> list[dict[str, str]]:
    """Return positive label assignments implied by selectors for ``metric``."""
    masked = mask_strings(expr)
    out: list[dict[str, str]] = []
    # Find occurrences of the metric name outside strings.
    for m in re.finditer(r"(?<![\w:])" + re.escape(metric) + r"(?![\w:])\s*", masked):
        rest = expr[m.end() :]
        if rest.startswith("{"):
            end = rest.find("}")
            if end == -1:
                continue
            inner = rest[1:end]
            labels: dict[str, str] = {}
            for lm in _MATCHER_RE.finditer(inner):
                label, op, raw_val = lm.group(1), lm.group(2), _unescape_go(lm.group(3))
                if op == "=":
                    labels[label] = raw_val
                elif op == "=~":
                    labels.setdefault(label, sample_regex(raw_val))
            out.append(labels)
        else:
            out.append({})
    return out


def _grouping_labels(expr: str) -> tuple[set[str], set[str]]:
    """Return (positive grouping/join labels, labels listed in without())."""
    by_labels: set[str] = set()
    without_labels: set[str] = set()
    masked = mask_strings(expr)
    for m in _LABEL_LIST_RE.finditer(masked):
        keyword = m.group(0).split("(")[0].strip()
        labels = {x.strip() for x in m.group(1).split(",") if x.strip()}
        if keyword == "without":
            without_labels |= labels
        else:
            by_labels |= labels
    return by_labels, without_labels


def _selector_metrics(expr: str, hist_metrics: Sequence[str]) -> list[str]:
    """Find companion (non-histogram) metric names referenced in an auto-rewritten expr."""
    masked = mask_strings(expr)
    tokens = {m.group(1) for m in re.finditer(r"(?<![\w:])([a-zA-Z_:][a-zA-Z0-9_:]*)\b", masked)}
    skip = {
        "histogram_quantile",
        "histogram_fraction",
        "histogram_count",
        "histogram_sum",
        "histogram_avg",
        "rate",
        "increase",
        "irate",
        "sum",
        "min",
        "max",
        "avg",
        "count",
        "topk",
        "bottomk",
        "by",
        "without",
        "on",
        "ignoring",
        "group_left",
        "group_right",
        "and",
        "or",
        "unless",
        "le",
        "offset",
        "bool",
        "job",
        "instance",
        "cluster",
        "resource",
        "node",
        "pod",
        "operation_type",
        "verb",
        "scope",
        "metrics_path",
        "namespace",
        "service",
        "endpoint",
        "grpc_method",
        "grpc_type",
        "subresource",
        "quantile",
        "cpu",
        "mode",
        "phase",
    }
    out = []
    for tok in sorted(tokens):
        if tok in skip or tok in hist_metrics:
            continue
        if tok.endswith(("_bucket", "_count", "_sum", "_total")):
            # Companion counters are not used by auto-rewritable quantile rules.
            continue
        out.append(tok)
    return out


@dataclass
class CorpusCase:
    rule: CorpusRule
    population: Population
    histogram_metric: str
    companion_series: tuple[SeriesSpec, ...]
    labels_summary: dict


@dataclass
class CorpusRow:
    rule_id: str
    rule_name: str
    source: str
    metric: str
    scenario: str
    variant: str
    status: str  # match | value_mismatch | label_mismatch | missing_samples | no_data | empty_reference
    reference_samples: list[dict]
    observed_samples: list[dict]
    max_rel_diff: float | None
    detail: str = ""


def _series_label_str(metric: str, labels: dict[str, str]) -> str:
    inner = ",".join(f'{k}="{v}"' for k, v in sorted(labels.items()))
    return f"{metric}{{{inner}}}" if inner else metric


def _build_companion_series(companion: str, rule: CorpusRule, n_replicas: int) -> list[SeriesSpec]:
    fixed: dict[str, str] = {}
    for matchers in _selector_matchers(rule.expr, companion) or _selector_matchers(rule.info.native_rewrite or "", companion):
        fixed.update(matchers)
    by_labels, _ = _grouping_labels(rule.expr)
    wants_node = "node" in by_labels or "node" in rule.expr
    series: list[SeriesSpec] = []
    for i in range(n_replicas):
        labels = dict(fixed)
        labels.setdefault("cluster", "c1") if "cluster" in by_labels else None
        labels["instance"] = f"r{i}"
        if wants_node:
            labels["node"] = f"node-{i}"
        body = "-".join(f"{v}" for v in fixed.values()) or companion  # unused; keep deterministic
        del body
        series.append(SeriesSpec(_series_label_str(companion, labels), tuple(["1"] * CORPUS_INTERVALS)))
    return series


def build_corpus_case(rule: CorpusRule) -> CorpusCase:
    """Build a synthetic mixed-cohort population and companion series for an auto rule."""
    if not rule.info.auto_rewritable or rule.info.native_rewrite is None:
        raise ValueError("rule is not auto-rewritable")
    hist_metrics = list(rule.info.bucket_metrics)
    if len(hist_metrics) != 1:
        raise ValueError(f"expected exactly one histogram metric, got {hist_metrics}")
    hist_metric = hist_metrics[0]
    classic_metric = f"{hist_metric}_bucket"
    selector_sets = _selector_matchers(rule.expr, classic_metric)
    fixed: dict[str, str] = {}
    for sel in selector_sets:
        for key, value in sel.items():
            fixed.setdefault(key, value)
    by_labels, without_labels = _grouping_labels(rule.expr)
    by_labels.discard("le")
    defaults = {
        "cluster": "c1",
        "resource": "pods",
        "scope": "resource",
        "verb": "LIST",
        "operation_type": "create",
        "grpc_type": "unary",
        "namespace": "default",
        "service": "svc",
        "endpoint": "ep",
    }
    extra_labels: dict[str, str] = {}
    for label in by_labels | (without_labels - {"le"}):
        if label in fixed:
            continue
        if label in ("instance", "pod", "node"):
            continue
        extra_labels[label] = defaults.get(label, "g1")

    n_classic, n_native = 2, 2
    n_total = n_classic + n_native
    specs: list[ReplicaSpec] = []
    for i in range(n_total):
        cohort = "classic" if i < n_classic else "native"
        labels = dict(fixed)
        labels.update(extra_labels)
        labels["instance"] = f"r{i}"
        if "pod" in without_labels or "pod" in by_labels:
            labels["pod"] = f"pod-{i}"
        if "node" in by_labels or "node" in without_labels or "group_left(node)" in rule.expr.replace(" ", ""):
            labels["node"] = f"node-{i}"
        # topk/subquery rules may rely on node label from companion metric; harmless to include.
        labels.setdefault("job", "job")
        if i < n_classic:
            fast_count, slow_count = 20, 0
        else:
            # 15 slow requests vs 20 fast keeps the slow share at 43%, avoiding an
            # exact 50/50 tie at q=0.5 between classic interpolation and native reverse iteration.
            fast_count, slow_count = 0, 15
        specs.append(
            ReplicaSpec(
                name=f"r{i}",
                cohort=cohort,
                labels=labels,
                fast_count=fast_count,
                slow_count=slow_count,
                fast_values=CORPUS_FAST,
                slow_values=CORPUS_SLOW,
            )
        )
    seed = int(hashlib.sha256(rule.id.encode()).hexdigest()[:8], 16)
    pop = generate_population(
        hist_metric,
        specs,
        seed=seed,
        intervals=CORPUS_INTERVALS,
        classic_boundaries=CORPUS_BUCKETS,
        native_schema=-53,
        native_custom_values=CORPUS_BUCKETS,
    )
    companions = _selector_metrics(rule.info.native_rewrite, [hist_metric])
    companion_series: list[SeriesSpec] = []
    for comp in companions:
        companion_series.extend(_build_companion_series(comp, rule, n_total))
    return CorpusCase(
        rule=rule,
        population=pop,
        histogram_metric=hist_metric,
        companion_series=tuple(companion_series),
        labels_summary={"fixed": fixed, "extra": extra_labels, "companions": companions},
    )


def _canonical_samples(samples: list[Sample]) -> dict[tuple[tuple[str, str], ...], float]:
    out: dict[tuple[tuple[str, str], ...], float] = {}
    for s in samples:
        key = tuple(sorted((k, v) for k, v in s.labels.items() if k != "__name__"))
        out[key] = s.value
    return out


def _values_close(a: float, b: float) -> tuple[bool, float]:
    if math.isnan(a) and math.isnan(b):
        return True, 0.0
    if math.isinf(a) or math.isinf(b):
        return a == b, 0.0 if a == b else float("inf")
    diff = abs(a - b)
    denom = max(abs(a), abs(b), 1e-12)
    rel = diff / denom
    return (diff <= 1e-9 or rel <= 1e-6), rel


def _json_samples(samples: list[Sample]) -> list[dict]:
    out = []
    for s in samples:
        val: float | str
        if math.isnan(s.value):
            val = "NaN"
        elif math.isinf(s.value):
            val = "+Inf" if s.value > 0 else "-Inf"
        else:
            val = s.value
        out.append({"labels": dict(sorted(s.labels.items())), "value": val})
    return out


def _compare(reference: list[Sample], observed: list[Sample]) -> tuple[str, float | None, str]:
    ref = _canonical_samples(reference)
    obs = _canonical_samples(observed)
    if not ref:
        return "empty_reference", None, "reference produced no samples"
    if not obs:
        return "no_data", None, "no samples observed"
    if set(ref) != set(obs):
        missing = len(set(ref) - set(obs))
        extra = len(set(obs) - set(ref))
        return "label_mismatch", None, f"missing={missing} extra={extra}"
    max_rel = 0.0
    for key, rv in ref.items():
        ok, rel = _values_close(rv, obs[key])
        if not math.isfinite(rel):
            return "value_mismatch", None, "non-finite difference"
        max_rel = max(max_rel, rel)
        if not ok:
            return "value_mismatch", max_rel, f"reference={rv!r} observed={obs[key]!r}"
    return "match", max_rel, ""


def run_corpus_rules(rules: Sequence[CorpusRule], *, promtool=None) -> tuple[list[CorpusRow], list[CorpusCase], dict]:
    auto_rules = [r for r in rules if r.info.auto_rewritable and r.info.native_rewrite is not None]
    rows: list[CorpusRow] = []
    cases: list[CorpusCase] = []
    runs = 0
    for rule in auto_rules:
        case = build_corpus_case(rule)
        cases.append(case)
        probes = {
            "probe_classic": rule.expr,
            "probe_native": rule.info.native_rewrite,
            "probe_or": f"({rule.expr}) or ({rule.info.native_rewrite})",
        }
        probe_names = {"classic": "probe_classic", "native": "probe_native", "or_fallback": "probe_or"}
        results: dict[tuple[str, str], list[Sample]] = {}
        for scenario in CORPUS_SCENARIOS:
            series = build_input_series(case.population, scenario) + list(case.companion_series)
            res = evaluate_probes(
                series,
                probes,
                eval_time=CORPUS_EVAL_TIME,
                interval="1m",
                promtool=promtool,
            )
            runs += 1
            for variant in CORPUS_VARIANTS:
                results[(scenario, variant)] = res.probes.get(probe_names[variant], [])
        reference = results[("all_classic", "classic")]
        for scenario in CORPUS_SCENARIOS:
            for variant in CORPUS_VARIANTS:
                observed = results[(scenario, variant)]
                status, max_rel, detail = _compare(reference, observed)
                rows.append(
                    CorpusRow(
                        rule_id=rule.id,
                        rule_name=rule.name,
                        source=rule.source,
                        metric=case.histogram_metric,
                        scenario=scenario,
                        variant=variant,
                        status=status,
                        reference_samples=_json_samples(reference),
                        observed_samples=_json_samples(observed),
                        max_rel_diff=max_rel,
                        detail=detail,
                    )
                )
    meta = {
        "auto_rewritable_rules_run": len(auto_rules),
        "scenarios": list(CORPUS_SCENARIOS),
        "variants": list(CORPUS_VARIANTS),
        "promtool_runs": runs,
        "rows": len(rows),
    }
    return rows, cases, meta
