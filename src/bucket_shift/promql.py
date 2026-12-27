"""Lightweight PromQL analysis and native-histogram rewriting for rule expressions.

This is deliberately a scanner over the histogram-relevant surface syntax rather
than a complete PromQL parser. It is sufficient to classify histogram-dependent
rules, locate ``histogram_*`` calls with balanced parentheses, and mechanically
rewrite pure ``histogram_quantile`` expressions from classic ``_bucket`` series
to native histograms. Anything more complex is reported as requiring manual
migration rather than guessed at.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

HISTOGRAM_FUNCTIONS = (
    "histogram_quantile",
    "histogram_fraction",
    "histogram_count",
    "histogram_sum",
    "histogram_avg",
)
_FUNC_RE = re.compile(r"\b(" + "|".join(HISTOGRAM_FUNCTIONS) + r")\s*\(")
_STRING_RE = re.compile(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|`[^`]*`')
_METRIC_CLASSIC_RE = re.compile(r"(?<![\w:])([a-zA-Z_:][a-zA-Z0-9_:]*)_(bucket|count|sum)(?![\w])")
_LE_MATCHER_RE = re.compile(r"\ble\s*(?:=~|!~|!=|=)")
_OR_RE = re.compile(r"(?<![\w:])or(?![\w:])")
_FORBIDDEN_WORDS = {
    "and",
    "or",
    "unless",
    "by",
    "without",
    "on",
    "ignoring",
    "group_left",
    "group_right",
    "bool",
    "offset",
    "atan2",
    "inf",
    "nan",
}


@dataclass(frozen=True)
class HistogramCall:
    func: str
    args: tuple[str, ...]
    start: int
    end: int
    text: str


@dataclass
class ExpressionInfo:
    expr: str
    histogram_dependent: bool = False
    functions: list[str] = field(default_factory=list)
    bucket_metrics: list[str] = field(default_factory=list)
    count_metrics: list[str] = field(default_factory=list)
    sum_metrics: list[str] = field(default_factory=list)
    has_or: bool = False
    has_le_matcher: bool = False
    has_division: bool = False
    shapes: list[str] = field(default_factory=list)
    auto_rewritable: bool = False
    native_rewrite: str | None = None
    reasons: list[str] = field(default_factory=list)


def mask_strings(expr: str) -> str:
    """Replace string literal contents with spaces, preserving length and layout."""

    def _blank(m: re.Match[str]) -> str:
        s = m.group(0)
        return s[0] + " " * (len(s) - 2) + s[-1]

    return _STRING_RE.sub(_blank, expr)


def _split_outside_strings(expr: str) -> list[tuple[bool, str]]:
    """Split into (is_string, segment) chunks."""
    chunks: list[tuple[bool, str]] = []
    pos = 0
    for m in _STRING_RE.finditer(expr):
        if m.start() > pos:
            chunks.append((False, expr[pos : m.start()]))
        chunks.append((True, m.group(0)))
        pos = m.end()
    if pos < len(expr):
        chunks.append((False, expr[pos:]))
    return chunks


def sub_outside_strings(expr: str, pattern: re.Pattern[str], repl) -> str:
    out: list[str] = []
    for is_string, chunk in _split_outside_strings(expr):
        out.append(chunk if is_string else pattern.sub(repl, chunk))
    return "".join(out)


def split_top_level(text: str, separator: str = ",") -> list[str]:
    """Split on separator at parenthesis/bracket/brace depth 0, respecting strings."""
    parts: list[str] = []
    depth = 0
    buf: list[str] = []
    i = 0
    while i < len(text):
        ch = text[i]
        if ch in "\"'`":
            m = _STRING_RE.match(text, i)
            if not m:
                raise ValueError(f"unterminated string in {text!r}")
            buf.append(m.group(0))
            i = m.end()
            continue
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        if ch == separator and depth == 0:
            parts.append("".join(buf).strip())
            buf = []
        else:
            buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail or parts:
        parts.append(tail)
    return parts


def find_calls(expr: str) -> list[HistogramCall]:
    """Find histogram_* function calls with balanced parentheses."""
    masked = mask_strings(expr)
    calls: list[HistogramCall] = []
    for m in _FUNC_RE.finditer(masked):
        func = m.group(1)
        open_idx = m.end() - 1
        depth = 0
        close_idx = -1
        for i in range(open_idx, len(masked)):
            ch = masked[i]
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    close_idx = i
                    break
        if close_idx == -1:
            raise ValueError(f"unbalanced parentheses in call to {func}")
        inner = expr[open_idx + 1 : close_idx]
        args = tuple(split_top_level(inner)) if inner.strip() else ()
        calls.append(HistogramCall(func=func, args=args, start=m.start(), end=close_idx + 1, text=expr[m.start() : close_idx + 1]))
    return calls


def classic_metric_refs(expr: str) -> list[tuple[str, str]]:
    """Return (base_metric, suffix) for classic histogram series references."""
    masked = mask_strings(expr)
    refs: list[tuple[str, str]] = []
    for m in _METRIC_CLASSIC_RE.finditer(masked):
        base, suffix = m.group(1), m.group(2)
        if base.startswith("histogram_") and base in ("histogram",):
            continue
        # Skip function calls and label names / keywords.
        after = masked[m.end() :].lstrip()
        if after.startswith("("):
            continue
        if base in _FORBIDDEN_WORDS:
            continue
        # Skip if this token is the value of a label matcher, e.g. le="x_bucket".
        prefix = masked[: m.start()].rstrip()
        if prefix.endswith("=") or prefix.endswith("=~") or prefix.endswith("!=") or prefix.endswith("!~"):
            continue
        refs.append((base, suffix))
    return refs


def _rewrite_quantile_arg(arg: str) -> str | None:
    """Rewrite the vector argument of histogram_quantile for native histograms."""
    masked = mask_strings(arg)
    if re.search(r"\bhistogram_\w+\s*\(", masked):
        return None
    if _LE_MATCHER_RE.search(masked):
        return None
    if re.search(r"(?<![\w:])([a-zA-Z_:][a-zA-Z0-9_:]*)_(count|sum)(?![\w])", masked):
        # e.g. _count outside _bucket; not needed inside histogram_quantile args.
        inner_refs = [s for _, s in classic_metric_refs(arg)]
        if any(s in ("count", "sum") for s in inner_refs):
            return None

    def _drop_suffix(m: re.Match[str]) -> str:
        return m.group(1)

    new_arg = sub_outside_strings(arg, re.compile(r"(?<![\w:])([a-zA-Z_:][a-zA-Z0-9_:]*)_bucket(?![\w])"), _drop_suffix)

    def _strip_le_group(labels: str) -> str | None:
        parts = [p.strip() for p in labels.split(",") if p.strip()]
        kept = [p for p in parts if p != "le"]
        if len(kept) == len(parts):
            return None
        return ", ".join(kept)

    def _repl_group(m: re.Match[str]) -> str:
        keyword, labels = m.group(1), m.group(2)
        kept = _strip_le_group(labels)
        if kept is None:
            return m.group(0)
        if not kept:
            return ""
        return f"{keyword} ({kept})"

    new_arg = sub_outside_strings(new_arg, re.compile(r"\b(by|without)\s*\(([^()]*)\)"), _repl_group)
    # Leftover classic bucket references mean the argument contains something we
    # do not know how to migrate safely.
    if any(suffix == "bucket" for _, suffix in classic_metric_refs(new_arg)):
        return None
    if _LE_MATCHER_RE.search(mask_strings(new_arg)):
        return None
    # Tidy whitespace doubled by removed grouping clauses.
    new_arg = re.sub(r"[ \t]{2,}", " ", new_arg)
    new_arg = re.sub(r"\(\s+", "(", new_arg)
    new_arg = re.sub(r"\s+\)", ")", new_arg)
    return new_arg


def rewrite_native(expr: str) -> str | None:
    """Return a native-histogram rewrite for pure histogram_quantile expressions."""
    try:
        calls = find_calls(expr)
    except ValueError:
        return None
    quant_calls = [c for c in calls if c.func == "histogram_quantile"]
    if not quant_calls:
        return None
    # Only rewrite expressions whose histogram input is purely classic `_bucket`
    # series. Native-only expressions and existing `or` fallbacks are left alone.
    if not any(suffix == "bucket" for _, suffix in classic_metric_refs(expr)):
        return None
    if _OR_RE.search(mask_strings(expr)):
        return None
    # Handle nested histogram calls only when there is no nesting among quantile calls.
    for i, a in enumerate(quant_calls):
        for j, b in enumerate(quant_calls):
            if i != j and a.start <= b.start < a.end:
                return None
    replacements: list[tuple[int, int, str]] = []
    for call in quant_calls:
        if len(call.args) != 2:
            return None
        phi, arg = call.args
        new_arg = _rewrite_quantile_arg(arg)
        if new_arg is None:
            return None
        replacements.append((call.start, call.end, f"histogram_quantile({phi}, {new_arg})"))
    out = expr
    for start, end, repl in sorted(replacements, reverse=True):
        out = out[:start] + repl + out[end:]
    # Any classic histogram reference outside the rewritten quantile calls makes
    # this expression only partially migratable.
    if classic_metric_refs(out):
        return None
    if any(fn != "histogram_quantile" for fn in (c.func for c in find_calls(out))):
        return None
    return out


def analyze(expr: str) -> ExpressionInfo:
    expr = expr.strip()
    info = ExpressionInfo(expr=expr)
    masked = mask_strings(expr)
    try:
        calls = find_calls(expr)
    except ValueError as exc:
        info.reasons.append(f"parse error: {exc}")
        return info
    info.functions = sorted({c.func for c in calls})
    refs = classic_metric_refs(expr)
    info.bucket_metrics = sorted({base for base, suffix in refs if suffix == "bucket"})
    info.count_metrics = sorted({base for base, suffix in refs if suffix == "count"})
    info.sum_metrics = sorted({base for base, suffix in refs if suffix == "sum"})
    info.has_or = bool(_OR_RE.search(masked))
    info.has_le_matcher = bool(_LE_MATCHER_RE.search(masked))
    info.has_division = "/" in masked
    info.histogram_dependent = bool(info.bucket_metrics or info.count_metrics or info.sum_metrics or calls)

    shapes: list[str] = []
    funcs = set(info.functions)
    if "histogram_quantile" in funcs:
        shapes.append("quantile")
    if "histogram_fraction" in funcs:
        shapes.append("fraction")
    if funcs & {"histogram_count", "histogram_sum", "histogram_avg"} and not (funcs & {"histogram_quantile", "histogram_fraction"}):
        shapes.append("native_stat")
    if info.bucket_metrics and not (funcs & {"histogram_quantile", "histogram_fraction"}):
        if info.has_le_matcher or info.has_division:
            shapes.append("bucket_ratio_or_selector")
        else:
            shapes.append("bucket_recording")
    if info.has_or and info.histogram_dependent:
        shapes.append("or_fallback_candidate")
    info.shapes = shapes

    native = rewrite_native(expr)
    if native is not None:
        info.auto_rewritable = True
        info.native_rewrite = native
    else:
        if not info.histogram_dependent:
            info.reasons.append("not histogram-dependent")
        elif "histogram_quantile" not in funcs:
            info.reasons.append("uses classic histogram outside histogram_quantile (le-selector/bucket-recording pattern)")
        else:
            info.reasons.append("histogram_quantile argument is not a simple suffix-drop rewrite")
    return info
