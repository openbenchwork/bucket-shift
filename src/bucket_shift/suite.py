"""Synthetic migration-rule suite, oracle, and 100 controlled evaluations."""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass

from .populations import Population, ReplicaSpec, exact_quantile, fraction_leq, generate_population
from .promtool import EvalResult, Sample, evaluate_probes
from .scenarios import build_input_series

METRIC = "http_request_duration_seconds"
SLI_METRIC = "sli_request_duration_seconds"
FAST = (0.25,)
SLOW = (4.0,)
ALL_BOUNDARIES = (0.125, 0.25, 0.5, 1.0, 2.0, 4.0, 8.0)
RECORDING_RULE_NAME = "job_le:sli_request_duration_seconds_bucket:increase5m"


def quantile_probes(phi: float = 0.95) -> dict[str, str]:
    classic = f'histogram_quantile({phi}, sum by (le, job) (rate({METRIC}_bucket{{job="api"}}[5m])))'
    native = f'histogram_quantile({phi}, sum by (job) (rate({METRIC}{{job="api"}}[5m])))'
    return {
        "classic": classic,
        "native_only": native,
        "or_fallback": f"({classic}) or ({native})",
    }


def ratio_probes(le: str = "0.5") -> dict[str, str]:
    classic = f'(sum by (job) (rate({METRIC}_bucket{{job="api", le="{le}"}}[5m]))) / (sum by (job) (rate({METRIC}_count{{job="api"}}[5m])))'
    native = f'histogram_fraction(0, {le}, sum by (job) (rate({METRIC}{{job="api"}}[5m])))'
    hybrid = f'(sum by (job) (rate({METRIC}_bucket{{job="api", le="{le}"}}[5m]))) / histogram_count(sum by (job) (rate({METRIC}{{job="api"}}[5m])))'
    return {
        "classic": classic,
        "native_only": native,
        "or_fallback": f"({classic}) or ({native})",
        "hybrid_ratio": hybrid,
    }


def recording_rule_sets() -> dict[str, dict[str, str] | None]:
    classic = {RECORDING_RULE_NAME: f'sum by (job, le) (increase({SLI_METRIC}_bucket{{job="sli"}}[5m]))'}
    native = {RECORDING_RULE_NAME: f'sum by (job) (increase({SLI_METRIC}{{job="sli"}}[5m]))'}
    return {"classic_upstream": classic, "native_upstream": native}


def m3_probes() -> dict[str, str]:
    fast_term = f'sum by (job) ({RECORDING_RULE_NAME}{{le="1"}})'
    total_terms = f'sum by (job) ({RECORDING_RULE_NAME}{{le="+Inf"}})'
    native_count = f"histogram_count(sum by (job) ({RECORDING_RULE_NAME}))"
    return {
        "slow_share_unchanged": f"1 - ({fast_term} / {total_terms})",
        "slow_share_partial": f"1 - (({fast_term} or (0 * {native_count})) / {native_count})",
    }


@dataclass(frozen=True)
class Combo:
    scenario: str
    variant: str  # probe name, optionally suffixed with @<rule_set name>
    eval_time: str
    expectation: str  # "match" | "bug" | "info"
    note: str = ""


@dataclass
class SyntheticCase:
    name: str
    mechanism: str
    title: str
    population: Population
    probes: dict[str, str]
    rule_sets: dict[str, dict[str, str] | None]
    alert: str
    alert_fires: Callable[[float], bool]
    truth_value: float
    truth_description: str
    combos: tuple[Combo, ...]
    eval_interval: str = "1m"


@dataclass
class EvalRow:
    case: str
    mechanism: str
    title: str
    scenario: str
    rule_set: str
    variant: str
    eval_time: str
    alert: str
    truth_value: float | str
    truth_decision: str
    samples: list[dict]
    observed_values: list[float | str]
    observed_decision: str
    verdict: str
    bug_kind: str
    expectation: str
    expectation_met: bool | None
    note: str = ""


def _value_json(v: float) -> float | str:
    if math.isfinite(v):
        return v
    return "NaN" if math.isnan(v) else ("+Inf" if v > 0 else "-Inf")


def _sample_json(samples: list[Sample]) -> list[dict]:
    return [{"labels": dict(sorted(s.labels.items())), "value": _value_json(s.value)} for s in samples]


def _split_variant(variant: str) -> tuple[str, str]:
    if "@" in variant:
        name, rule_set = variant.split("@", 1)
        return name, rule_set
    return variant, "default"


def evaluate_case(case: SyntheticCase, *, promtool=None) -> tuple[list[EvalRow], int]:
    """Evaluate all combos of one synthetic case; returns rows and promtool run count."""
    truth_decision = "fire" if case.alert_fires(case.truth_value) else "no_fire"
    cache: dict[tuple[str, str, str], EvalResult] = {}
    runs = 0
    rows: list[EvalRow] = []
    for combo in case.combos:
        probe_name, rule_set_name = _split_variant(combo.variant)
        rule_set = case.rule_sets.get(rule_set_name)
        key = (combo.scenario, rule_set_name, combo.eval_time)
        if key not in cache:
            series = build_input_series(case.population, combo.scenario)
            needed = {
                _split_variant(c.variant)[0]
                for c in case.combos
                if c.scenario == combo.scenario and _split_variant(c.variant)[1] == rule_set_name and c.eval_time == combo.eval_time
            }
            probes = {name: expr for name, expr in case.probes.items() if name in needed}
            cache[key] = evaluate_probes(
                series,
                probes,
                eval_time=combo.eval_time,
                interval=case.eval_interval,
                recording_rules=rule_set,
                promtool=promtool,
            )
            runs += 1
        res = cache[key]
        samples = res.probes.get(probe_name, [])
        values = [s.value for s in samples]
        if not samples:
            observed_decision = "no_data"
        else:
            observed_decision = "fire" if any(case.alert_fires(v) for v in values if not math.isnan(v)) else "no_fire"
        if observed_decision == "no_data":
            verdict = "silent_no_data" if truth_decision == "fire" else "no_data"
        elif observed_decision == truth_decision:
            verdict = "match"
        else:
            verdict = "decision_mismatch"
        bug_kind = ""
        if verdict in ("decision_mismatch", "silent_no_data"):
            bug_kind = "false_negative" if truth_decision == "fire" else "false_positive"
        met: bool | None
        if combo.expectation == "match":
            met = verdict == "match"
        elif combo.expectation == "bug":
            met = verdict in ("decision_mismatch", "silent_no_data")
        else:
            met = None
        rows.append(
            EvalRow(
                case=case.name,
                mechanism=case.mechanism,
                title=case.title,
                scenario=combo.scenario,
                rule_set="" if rule_set_name == "default" else rule_set_name,
                variant=probe_name,
                eval_time=combo.eval_time,
                alert=case.alert,
                truth_value=_value_json(case.truth_value),
                truth_decision=truth_decision,
                samples=_sample_json(samples),
                observed_values=[_value_json(v) for v in values],
                observed_decision=observed_decision,
                verdict=verdict,
                bug_kind=bug_kind,
                expectation=combo.expectation,
                expectation_met=met,
                note=combo.note,
            )
        )
    return rows, runs


def _replicas(prefix: str, cohort: str, n: int, *, fast_count: int, slow_count: int, job: str = "api", **extra) -> list[ReplicaSpec]:
    return [
        ReplicaSpec(
            f"{prefix}{i}",
            cohort,
            {"job": job, "instance": f"{prefix}{i}"},
            fast_count=fast_count,
            slow_count=slow_count,
            fast_values=FAST,
            slow_values=SLOW,
            **extra,
        )
        for i in range(n)
    ]


def build_synthetic_cases() -> list[SyntheticCase]:
    cases: list[SyntheticCase] = []

    # M1a: or-fallback precedence masks slow native cohort (false negative).
    specs = _replicas("c", "classic", 5, fast_count=20, slow_count=0)
    specs += _replicas("n", "native", 5, fast_count=17, slow_count=3)
    pop = generate_population(METRIC, specs, seed=101)
    cases.append(
        SyntheticCase(
            name="m1_or_shadow_false_negative",
            mechanism="M1_or_precedence_shadowing",
            title="p95 alert: or-fallback keeps fast classic result and hides slow native cohort",
            population=pop,
            probes=quantile_probes(0.95),
            rule_sets={"default": None},
            alert="histogram_quantile(0.95, ...) > 1 (seconds)",
            alert_fires=lambda v: v > 1.0,
            truth_value=exact_quantile(pop.combined_interval(), 0.95),
            truth_description="exact nearest-rank p95 of combined steady-state fleet observations",
            combos=(
                Combo("all_classic", "classic", "10m", "match"),
                Combo("all_classic", "or_fallback", "10m", "match"),
                Combo("all_native", "native_only", "10m", "match"),
                Combo("all_native", "or_fallback", "10m", "match"),
                Combo("dual_export", "classic", "10m", "match"),
                Combo("dual_export", "native_only", "10m", "match"),
                Combo("dual_export", "or_fallback", "10m", "match"),
                Combo("partial_dual_export", "classic", "10m", "match"),
                Combo("partial_dual_export", "or_fallback", "10m", "match"),
                Combo(
                    "partial_rollout",
                    "or_fallback",
                    "10m",
                    "bug",
                    note="classic result exists and shadows native result for the same job label",
                ),
                Combo(
                    "partial_rollout",
                    "classic",
                    "10m",
                    "info",
                    note="unmigrated classic rule is also blind to native-only replicas",
                ),
                Combo(
                    "partial_rollout",
                    "native_only",
                    "10m",
                    "match",
                    note="native cohort happens to be slow, so decision matches in this population",
                ),
            ),
        )
    )

    # M1b: or-fallback masks fast native majority and reports slow classic minority (false positive).
    specs = _replicas("c", "classic", 18, fast_count=20, slow_count=0)
    specs += _replicas("s", "classic", 1, fast_count=0, slow_count=20)
    specs += _replicas("n", "native", 5, fast_count=20, slow_count=0)
    pop = generate_population(METRIC, specs, seed=102)
    cases.append(
        SyntheticCase(
            name="m1_or_shadow_false_positive",
            mechanism="M1_or_precedence_shadowing",
            title="p95 alert: or-fallback reports slow classic minority although combined fleet p95 is fast",
            population=pop,
            probes=quantile_probes(0.95),
            rule_sets={"default": None},
            alert="histogram_quantile(0.95, ...) > 1 (seconds)",
            alert_fires=lambda v: v > 1.0,
            truth_value=exact_quantile(pop.combined_interval(), 0.95),
            truth_description="exact nearest-rank p95 of combined steady-state fleet observations",
            combos=(
                Combo("all_classic", "classic", "10m", "match"),
                Combo("all_classic", "or_fallback", "10m", "match"),
                Combo("all_native", "native_only", "10m", "match"),
                Combo("all_native", "or_fallback", "10m", "match"),
                Combo("dual_export", "classic", "10m", "match"),
                Combo("dual_export", "or_fallback", "10m", "match"),
                Combo(
                    "partial_rollout",
                    "or_fallback",
                    "10m",
                    "bug",
                    note="classic cohort alone has >5% slow requests; native cohort is ignored",
                ),
                Combo(
                    "partial_rollout",
                    "classic",
                    "10m",
                    "info",
                    note="unmigrated classic rule is also blind to native-only replicas",
                ),
                Combo("partial_rollout", "native_only", "10m", "match"),
            ),
        )
    )

    # M1c: or-fallback precedence on a bucket-ratio SLI (false negative).
    specs = _replicas("c", "classic", 5, fast_count=20, slow_count=0)
    specs += _replicas("n", "native", 5, fast_count=0, slow_count=20)
    pop = generate_population(METRIC, specs, seed=103)
    cases.append(
        SyntheticCase(
            name="m1_or_shadow_ratio_false_negative",
            mechanism="M1_or_precedence_shadowing",
            title="fast-fraction SLI: or-fallback keeps classic-only ratio and hides slow native cohort",
            population=pop,
            probes=ratio_probes("0.5"),
            rule_sets={"default": None},
            alert="fraction(latency <= 0.5s) < 0.99",
            alert_fires=lambda v: v < 0.99,
            truth_value=fraction_leq(pop.combined_interval(), 0.5),
            truth_description="fraction of combined steady-state observations <= 0.5s",
            combos=(
                Combo("all_classic", "classic", "10m", "match"),
                Combo("all_classic", "or_fallback", "10m", "match"),
                Combo("all_native", "native_only", "10m", "match"),
                Combo("all_native", "or_fallback", "10m", "match"),
                Combo("dual_export", "classic", "10m", "match"),
                Combo("dual_export", "native_only", "10m", "match"),
                Combo("dual_export", "or_fallback", "10m", "match"),
                Combo("partial_dual_export", "or_fallback", "10m", "match"),
                Combo(
                    "partial_rollout",
                    "or_fallback",
                    "10m",
                    "bug",
                    note="classic ratio 1.0 shadows native ratio 0.0",
                ),
                Combo("partial_rollout", "classic", "10m", "info"),
                Combo("partial_rollout", "native_only", "10m", "match"),
            ),
        )
    )

    # M2: cross-type hybrid numerator/denominator (false positive with all-fast traffic).
    specs = _replicas("c", "classic", 5, fast_count=20, slow_count=0)
    specs += _replicas("n", "native", 5, fast_count=60, slow_count=0)
    pop = generate_population(METRIC, specs, seed=104)
    cases.append(
        SyntheticCase(
            name="m2_hybrid_ratio_all_fast_false_positive",
            mechanism="M2_cross_type_denominator_mismatch",
            title=("fast-fraction SLI: classic bucket numerator divided by native histogram_count covers different replicas and fires on all-fast traffic"),
            population=pop,
            probes=ratio_probes("0.5"),
            rule_sets={"default": None},
            alert="fraction(latency <= 0.5s) < 0.99",
            alert_fires=lambda v: v < 0.99,
            truth_value=fraction_leq(pop.combined_interval(), 0.5),
            truth_description="fraction of combined steady-state observations <= 0.5s",
            combos=(
                Combo("all_classic", "classic", "10m", "match"),
                Combo("all_classic", "or_fallback", "10m", "match"),
                Combo("all_native", "native_only", "10m", "match"),
                Combo("all_native", "or_fallback", "10m", "match"),
                Combo("dual_export", "classic", "10m", "match"),
                Combo("dual_export", "native_only", "10m", "match"),
                Combo("dual_export", "or_fallback", "10m", "match"),
                Combo("dual_export", "hybrid_ratio", "10m", "match"),
                Combo(
                    "partial_rollout",
                    "hybrid_ratio",
                    "10m",
                    "bug",
                    note="numerator sees classic replicas (100 req/min), denominator sees native replicas (300 req/min) -> 0.333",
                ),
                Combo(
                    "partial_rollout",
                    "classic",
                    "10m",
                    "match",
                    note="all traffic is fast, so classic-only ratio is still 1.0",
                ),
                Combo("partial_rollout", "native_only", "10m", "match"),
            ),
        )
    )

    # M3a: upstream bucket recording rule migrated to native; downstream le-selector yields no data.
    specs = _replicas("r", "native", 4, fast_count=0, slow_count=20, job="sli")
    pop = generate_population(SLI_METRIC, specs, seed=105)
    cases.append(
        SyntheticCase(
            name="m3_recording_contract_silent_slow",
            mechanism="M3_recording_rule_le_contract",
            title=("recording rule migrated to native under the same name: downstream le-selector sees no data and the slow-request alert goes silent"),
            population=pop,
            probes=m3_probes(),
            rule_sets=recording_rule_sets(),
            alert="slow_share (1 - fast_bucket/total_bucket) > 0.1",
            alert_fires=lambda v: v > 0.1,
            truth_value=1.0 - fraction_leq(pop.combined_interval(), 1.0),
            truth_description="1 - fraction of combined steady-state observations <= 1s",
            combos=(
                Combo(
                    "all_classic",
                    "slow_share_unchanged@classic_upstream",
                    "10m",
                    "match",
                    note="classic upstream recording rule + classic downstream",
                ),
                Combo(
                    "all_native",
                    "slow_share_unchanged@native_upstream",
                    "10m",
                    "bug",
                    note="native upstream recording rule emits no le-labelled series",
                ),
                Combo(
                    "all_native",
                    "slow_share_partial@native_upstream",
                    "10m",
                    "info",
                    note="partial downstream rewrite happens to report 1.0 here",
                ),
            ),
        )
    )

    # M3b: partially updated downstream uses le selector with zero fallback -> spurious slow alert.
    specs = _replicas("r", "native", 4, fast_count=20, slow_count=0, job="sli")
    pop = generate_population(SLI_METRIC, specs, seed=106)
    cases.append(
        SyntheticCase(
            name="m3_recording_contract_zero_fallback_fast",
            mechanism="M3_recording_rule_le_contract",
            title=("recording rule migrated to native: missing le-labelled fast bucket falls back to 0, making all-fast traffic look 100% slow"),
            population=pop,
            probes=m3_probes(),
            rule_sets=recording_rule_sets(),
            alert="slow_share (1 - fast_bucket/total_bucket) > 0.1",
            alert_fires=lambda v: v > 0.1,
            truth_value=1.0 - fraction_leq(pop.combined_interval(), 1.0),
            truth_description="1 - fraction of combined steady-state observations <= 1s",
            combos=(
                Combo(
                    "all_classic",
                    "slow_share_unchanged@classic_upstream",
                    "10m",
                    "match",
                    note="classic upstream recording rule + classic downstream",
                ),
                Combo(
                    "all_native",
                    "slow_share_unchanged@native_upstream",
                    "10m",
                    "info",
                    note="native upstream yields no data",
                ),
                Combo(
                    "all_native",
                    "slow_share_partial@native_upstream",
                    "10m",
                    "bug",
                    note="zero fallback turns missing fast bucket into 100% slow share",
                ),
            ),
        )
    )

    # M4: stale classic series keep producing rate() from pre-migration samples.
    specs = [
        ReplicaSpec(
            f"r{i}",
            "native",
            {"job": "api", "instance": f"r{i}"},
            fast_count=20,
            slow_count=0,
            fast_values=FAST,
            slow_values=SLOW,
            switch_interval=4,
            post_fast_count=0,
            post_slow_count=20,
        )
        for i in range(4)
    ]
    pop = generate_population(METRIC, specs, seed=107, intervals=12)
    cases.append(
        SyntheticCase(
            name="m4_stale_tail_shadow",
            mechanism="M4_stale_tail_shadowing",
            title=(
                "all replicas migrate at t=4m (old classic series go stale): or-fallback keeps reporting "
                "pre-migration fast samples until the range window drains"
            ),
            population=pop,
            probes=quantile_probes(0.95),
            rule_sets={"default": None},
            alert="histogram_quantile(0.95, ...) > 1 (seconds)",
            alert_fires=lambda v: v > 1.0,
            truth_value=exact_quantile(pop.combined_interval(-1), 0.95),
            truth_description="exact nearest-rank p95 of post-migration steady-state observations (all slow)",
            combos=(
                Combo(
                    "stale_switch",
                    "or_fallback",
                    "6m",
                    "bug",
                    note="classic series is stale at t=4m, but rate()[5m] at t=6m still uses t=2m,3m samples",
                ),
                Combo("stale_switch", "native_only", "6m", "match"),
                Combo(
                    "stale_switch",
                    "classic",
                    "6m",
                    "info",
                    note="stale series still yields a rate value from old samples",
                ),
                Combo(
                    "stale_switch",
                    "or_fallback",
                    "9m",
                    "match",
                    note="after old classic samples leave the 5m window the fallback reaches native data",
                ),
                Combo("stale_switch", "classic", "9m", "info"),
                Combo("stale_switch", "native_only", "9m", "match"),
            ),
        )
    )
    # M5: mechanical suffix-drop rewrite of a topk-wrapped histogram expression yields no data
    # (modeled on kube-prometheus KubeletPodStartUpLatencyHigh).
    topk_specs = [
        ReplicaSpec(
            f"r{i}",
            "native",
            {"job": "api", "cluster": "c1", "instance": f"r{i}", "operation_type": "create"},
            fast_count=0,
            slow_count=20,
            fast_values=FAST,
            slow_values=SLOW,
        )
        for i in range(4)
    ]
    pop = generate_population(METRIC, topk_specs, seed=108)
    topk_classic = (
        f"histogram_quantile(0.99, sum by (cluster, instance, le) ("
        f"topk by (cluster, instance, le, operation_type) (1, "
        f'rate({METRIC}_bucket{{job="api"}}[5m])))) > 1'
    )
    topk_native = f'histogram_quantile(0.99, sum by (cluster, instance) (topk by (cluster, instance, operation_type) (1, rate({METRIC}{{job="api"}}[5m])))) > 1'
    topk_native_flat = f'histogram_quantile(0.99, sum by (cluster, instance) (rate({METRIC}{{job="api"}}[5m]))) > 1'
    cases.append(
        SyntheticCase(
            name="m5_topk_histogram_drop",
            mechanism="M5_topk_ignores_histograms",
            title=(
                "naive suffix-drop rewrite of kubelet-style topk(bucket rate) keeps topk around the "
                "native histogram; topk silently ignores histogram samples and the alert yields no data"
            ),
            population=pop,
            probes={
                "classic_topk": topk_classic,
                "native_topk": topk_native,
                "native_without_topk": topk_native_flat,
            },
            rule_sets={"default": None},
            alert="histogram_quantile(0.99, topk(..., rate(...))) > 1 (seconds), per instance",
            alert_fires=lambda v: v > 1.0,
            truth_value=exact_quantile(pop.combined_interval(), 0.99),
            truth_description="exact nearest-rank p99 of combined steady-state observations (all slow)",
            combos=(
                Combo("all_classic", "classic_topk", "10m", "match"),
                Combo(
                    "all_native",
                    "native_topk",
                    "10m",
                    "bug",
                    note="topk/bottomk ignore native histogram samples in Prometheus 3.17.0",
                ),
                Combo(
                    "all_native",
                    "native_without_topk",
                    "10m",
                    "match",
                    note="dropping the redundant topk wrapper yields the expected firing samples",
                ),
            ),
        )
    )
    return cases


def run_synthetic_suite(*, promtool=None) -> tuple[list[EvalRow], dict]:
    cases = build_synthetic_cases()
    all_rows: list[EvalRow] = []
    total_runs = 0
    for case in cases:
        rows, runs = evaluate_case(case, promtool=promtool)
        all_rows.extend(rows)
        total_runs += runs
    meta = {
        "cases": len(cases),
        "combos": len(all_rows),
        "promtool_runs": total_runs,
        "expectation_failures": [f"{r.case}:{r.scenario}:{r.variant}@{r.eval_time}" for r in all_rows if r.expectation_met is False],
        "mechanisms": sorted({r.mechanism for r in all_rows}),
    }
    return all_rows, meta


# ---------------------------------------------------------------------------
# 100 deliberately safe control evaluations
# ---------------------------------------------------------------------------


@dataclass
class ControlRow:
    control_id: str
    seed: int
    rule: str
    scenario: str
    variant: str
    population_kind: str
    truth_value: float | str
    truth_decision: str
    observed_decision: str
    observed_values: list[float | str]
    passed: bool


def _control_population(seed: int, kind: str) -> Population:
    fast_pool = (0.125, 0.25, 0.5)
    slow_pool = (2.0, 4.0, 8.0)
    if kind == "fast":
        fast_count, slow_count = 12 + (seed % 4), 0
    else:
        fast_count, slow_count = 0, 12 + (seed % 4)
    specs = [
        ReplicaSpec(
            f"c{i}",
            "classic",
            {"job": "api", "instance": f"c{i}"},
            fast_count=fast_count,
            slow_count=slow_count,
            fast_values=fast_pool,
            slow_values=slow_pool,
        )
        for i in range(2)
    ] + [
        ReplicaSpec(
            f"n{i}",
            "native",
            {"job": "api", "instance": f"n{i}"},
            fast_count=fast_count,
            slow_count=slow_count,
            fast_values=fast_pool,
            slow_values=slow_pool,
        )
        for i in range(2)
    ]
    return generate_population(METRIC, specs, seed=2000 + seed)


CONTROL_SPECS = (
    ("quantile", "all_classic", "q_classic", "classic"),
    ("quantile", "all_classic", "q_or", "or_fallback"),
    ("quantile", "all_native", "q_native", "native_only"),
    ("quantile", "all_native", "q_or", "or_fallback"),
    ("quantile", "dual_export", "q_or", "or_fallback"),
    ("quantile", "partial_dual_export", "q_or", "or_fallback"),
    ("quantile", "partial_rollout", "q_or", "or_fallback"),
    ("ratio", "all_classic", "r_classic", "classic"),
    ("ratio", "all_native", "r_native", "native_only"),
    ("ratio", "dual_export", "r_or", "or_fallback"),
)


def _fires_quantile(v: float) -> bool:
    return v > 1.0


def _fires_ratio(v: float) -> bool:
    return v < 0.99


def run_control_suite(*, promtool=None) -> tuple[list[ControlRow], int]:
    """Run 10 seeds x 10 safe (rule, scenario) evaluations = 100 controls."""
    q_probes = quantile_probes(0.95)
    r_probes = ratio_probes("0.5")
    probes = {
        "q_classic": q_probes["classic"],
        "q_native": q_probes["native_only"],
        "q_or": q_probes["or_fallback"],
        "r_classic": r_probes["classic"],
        "r_native": r_probes["native_only"],
        "r_or": r_probes["or_fallback"],
    }
    rows: list[ControlRow] = []
    runs = 0
    for seed in range(10):
        kind = "fast" if seed % 2 == 0 else "slow"
        pop = _control_population(seed, kind)
        truth_q = exact_quantile(pop.combined_interval(), 0.95)
        truth_r = fraction_leq(pop.combined_interval(), 0.5)
        by_scenario: dict[str, list[tuple[str, str, str]]] = {}
        for rule, scenario, probe_key, variant in CONTROL_SPECS:
            by_scenario.setdefault(scenario, []).append((rule, probe_key, variant))
        for scenario, entries in by_scenario.items():
            res = evaluate_probes(
                build_input_series(pop, scenario),
                probes,
                eval_time="10m",
                promtool=promtool,
            )
            runs += 1
            for rule, probe_key, variant in entries:
                samples = res.probes.get(probe_key, [])
                values = [s.value for s in samples]
                if rule == "quantile":
                    truth_value, truth_fire, fires = truth_q, truth_q > 1.0, _fires_quantile
                else:
                    truth_value, truth_fire, fires = truth_r, truth_r < 0.99, _fires_ratio
                if not samples:
                    observed_decision = "no_data"
                else:
                    observed_decision = "fire" if any(fires(v) for v in values if not math.isnan(v)) else "no_fire"
                truth_decision = "fire" if truth_fire else "no_fire"
                rows.append(
                    ControlRow(
                        control_id=f"seed{seed}:{rule}:{scenario}:{variant}",
                        seed=seed,
                        rule=rule,
                        scenario=scenario,
                        variant=variant,
                        population_kind=kind,
                        truth_value=_value_json(truth_value),
                        truth_decision=truth_decision,
                        observed_decision=observed_decision,
                        observed_values=[_value_json(v) for v in values],
                        passed=observed_decision == truth_decision,
                    )
                )
    return rows, runs
