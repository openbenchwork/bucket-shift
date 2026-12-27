"""Pinned public rule corpus extraction and classification."""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .promql import ExpressionInfo, analyze, sub_outside_strings

DEFAULT_CORPUS_DIR = Path(__file__).resolve().parents[2] / "corpus"

_RANGE_BLOCK_RE = re.compile(r"\{\{\s*range\b.*?\}\}.*?\{\{\s*end\s*\}\}", re.DOTALL)
_TEMPLATE_ACTION_RE = re.compile(r"\{\{.*?\}\}", re.DOTALL)


@dataclass
class CorpusRule:
    id: str
    source: str
    repository: str
    commit: str
    source_path: str
    group: str
    name: str
    rule_type: str
    expr: str
    raw_expr: str
    sanitized: bool
    info: ExpressionInfo
    dedupe_of: str | None = None
    for_duration: str | None = None
    labels: dict[str, str] = field(default_factory=dict)

    def normalized_expr(self) -> str:
        return normalize_expr(self.expr)

    def to_dict(self) -> dict:
        info = self.info
        return {
            "id": self.id,
            "source": self.source,
            "repository": self.repository,
            "commit": self.commit,
            "source_path": self.source_path,
            "group": self.group,
            "name": self.name,
            "rule_type": self.rule_type,
            "expr": self.expr,
            "expr_sha256_short": __import__("hashlib").sha256(self.normalized_expr().encode()).hexdigest()[:12],
            "sanitized": self.sanitized,
            "dedupe_of": self.dedupe_of,
            "for": self.for_duration,
            "labels": self.labels,
            "histogram_dependent": info.histogram_dependent,
            "functions": info.functions,
            "bucket_metrics": info.bucket_metrics,
            "count_metrics": info.count_metrics,
            "sum_metrics": info.sum_metrics,
            "has_or": info.has_or,
            "has_le_matcher": info.has_le_matcher,
            "has_division": info.has_division,
            "shapes": info.shapes,
            "auto_rewritable": info.auto_rewritable,
            "native_rewrite": info.native_rewrite,
            "reasons": info.reasons,
        }


def normalize_expr(expr: str) -> str:
    s = re.sub(r"\s+", " ", expr).strip()
    s = sub_outside_strings(s, re.compile(r"\s+([(),])"), r"\1")
    s = sub_outside_strings(s, re.compile(r"([(,])\s+"), r"\1")
    return s


def sanitize_helm_expr(expr: str) -> str:
    """Remove Helm template constructs from an extracted expression.

    Optional extra aggregation labels emitted by ``{{ range ... }}`` default to
    empty, and the kubelet job-name template defaults to ``kubelet``.
    """
    s = _RANGE_BLOCK_RE.sub("", expr)

    def _repl(m: re.Match[str]) -> str:
        body = m.group(0)
        if "kubeletJob" in body:
            return "kubelet"
        if "kubeStateMetricsJob" in body:
            return "kube-state-metrics"
        return ""

    s = _TEMPLATE_ACTION_RE.sub(_repl, s)
    return re.sub(r"\s+", " ", s).strip()


def _strip_pure_helm_lines(text: str) -> str:
    lines = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("{{") and stripped.endswith("}}"):
            lines.append("")
        else:
            lines.append(line)
    return "\n".join(lines)


def _extract_helm_exprs(text: str) -> list[tuple[str, str, str, str, str | None]]:
    """Return (group, name, rule_type, expr, for) extracted from a Helm template."""
    lines = _strip_pure_helm_lines(text).splitlines()
    out: list[tuple[str, str, str, str, str | None]] = []
    group = "unknown"
    name = "unknown"
    rule_type = "alert"
    i = 0
    while i < len(lines):
        line = lines[i]
        gm = re.match(r"^\s*-\s+name:\s*([A-Za-z0-9_.:-]+)\s*$", line)
        if gm and "expr" not in line:
            group = gm.group(1)
        nm = re.match(r"^\s*-\s+(alert|record):\s*(\S+)\s*$", line)
        if nm:
            rule_type, name = nm.group(1), nm.group(2)
        else:
            nm2 = re.match(r"^\s+(alert|record):\s*(\S+)\s*$", line)
            if nm2:
                rule_type, name = nm2.group(1), nm2.group(2)
        m = re.match(r"^(\s*)(?:-\s+)?expr:\s*(.*)$", line)
        if m:
            indent = len(m.group(1))
            rest = m.group(2).strip()
            if rest in ("|", "|-", ">", ">-"):
                i += 1
                buf: list[str] = []
                while i < len(lines):
                    cur = lines[i]
                    if cur.strip() and (len(cur) - len(cur.lstrip())) <= indent:
                        break
                    buf.append(cur.strip())
                    i += 1
                expr = "\n".join(buf).strip()
            elif rest.startswith(('"', "'")) and not (len(rest) > 1 and rest.endswith(rest[0])):
                quote = rest[0]
                buf = [rest[1:]]
                i += 1
                while i < len(lines):
                    cur = lines[i].strip()
                    if cur.endswith(quote):
                        buf.append(cur[:-1])
                        break
                    buf.append(cur)
                    i += 1
                expr = " ".join(buf).strip()
            else:
                expr = rest
            # Look ahead for a top-level `for:` field belonging to this rule.
            for_duration = None
            j = i + 1
            while j < len(lines) and j < i + 8:
                fm = re.match(r"^\s+for:\s*(.+?)\s*$", lines[j])
                if fm:
                    for_duration = fm.group(1)
                    break
                if re.match(r"^\s*-\s+(alert|record):", lines[j]):
                    break
                j += 1
            out.append((group, name, rule_type, expr, for_duration))
        i += 1
    return out


def _extract_crd_rules(doc: dict) -> list[tuple[str, str, str, str, str | None, dict[str, str]]]:
    out = []
    for group in doc.get("spec", {}).get("groups", []):
        for rule in group.get("rules", []):
            rule_type = "alert" if "alert" in rule else "record"
            name = rule.get("alert") or rule.get("record") or "unnamed"
            out.append(
                (
                    group.get("name", "unknown"),
                    name,
                    rule_type,
                    str(rule.get("expr", "")).strip(),
                    rule.get("for"),
                    dict(rule.get("labels") or {}),
                )
            )
    return out


def load_corpus(corpus_dir: Path | None = None) -> list[CorpusRule]:
    """Load all pinned corpus files and return every rule with histogram analysis."""
    base = corpus_dir or DEFAULT_CORPUS_DIR
    meta = json.loads((base / "sources.json").read_text(encoding="utf-8"))
    rules: list[CorpusRule] = []
    seen_expr: dict[str, str] = {}
    for src in meta["sources"]:
        path = base.parent / src["local"]
        text = path.read_text(encoding="utf-8")
        raw_entries: list[tuple[str, str, str, str, str | None, dict[str, str]]]
        if src["format"] == "prometheus_rule_crd":
            raw_entries = _extract_crd_rules(yaml.safe_load(text))
        elif src["format"] == "helm_template":
            raw_entries = [(g, n, t, e, f, {}) for (g, n, t, e, f) in _extract_helm_exprs(text)]
        else:
            raise ValueError(f"unknown corpus format: {src['format']}")
        per_group_counter: Counter[str] = Counter()
        for group, name, rule_type, raw_expr, for_duration, labels in raw_entries:
            per_group_counter[group] += 1
            expr = sanitize_helm_expr(raw_expr) if src["format"] == "helm_template" else raw_expr
            info = analyze(expr)
            rule_id = f"{src['key']}:{group}:{name}:{per_group_counter[group]}"
            norm = normalize_expr(expr)
            dedupe_of = None
            if info.histogram_dependent:
                if norm in seen_expr:
                    dedupe_of = seen_expr[norm]
                else:
                    seen_expr[norm] = rule_id
            rules.append(
                CorpusRule(
                    id=rule_id,
                    source=src["key"],
                    repository=src["repo"],
                    commit=src["commit"],
                    source_path=src["path"],
                    group=group,
                    name=name,
                    rule_type=rule_type,
                    expr=expr,
                    raw_expr=raw_expr,
                    sanitized=expr != raw_expr,
                    info=info,
                    dedupe_of=dedupe_of,
                    for_duration=str(for_duration) if for_duration is not None else None,
                    labels=labels,
                )
            )
    return rules


def histogram_rules(rules: list[CorpusRule], *, unique_only: bool = True) -> list[CorpusRule]:
    out = [r for r in rules if r.info.histogram_dependent and (not unique_only or r.dedupe_of is None)]
    return out


def corpus_summary(rules: list[CorpusRule]) -> dict:
    hist_all = [r for r in rules if r.info.histogram_dependent]
    hist_unique = histogram_rules(rules, unique_only=True)
    autos = [r for r in hist_unique if r.info.auto_rewritable]
    shape_counts: Counter[str] = Counter()
    for r in hist_unique:
        for shape in r.info.shapes or ["unclassified"]:
            shape_counts[shape] += 1
    return {
        "total_rules_scanned": len(rules),
        "histogram_dependent_rules": len(hist_all),
        "unique_histogram_expressions": len(hist_unique),
        "auto_rewritable_unique_expressions": len(autos),
        "manual_migration_unique_expressions": len(hist_unique) - len(autos),
        "shape_counts": dict(sorted(shape_counts.items())),
        "sources": sorted({r.source for r in hist_all}),
        "histogram_function_counts": dict(sorted(Counter(fn for r in hist_unique for fn in r.info.functions).items())),
    }
