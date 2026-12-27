"""Turn a Population into promtool unit-test input series for migration scenarios."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from .native import classic_cumulative, encode_native, fmt_num, format_native
from .populations import Population, Replica

SCENARIOS = (
    "all_classic",
    "all_native",
    "partial_rollout",
    "partial_dual_export",
    "dual_export",
    "stale_switch",
)


@dataclass(frozen=True)
class SeriesSpec:
    series: str
    values: tuple[str, ...]

    def values_str(self) -> str:
        return " ".join(self.values)


def _labels_str(labels: dict[str, str]) -> str:
    parts = [f'{k}="{v}"' for k, v in sorted(labels.items())]
    return "{" + ",".join(parts) + "}"


def _concat(batches: Sequence[Sequence[float]]) -> list[float]:
    return [x for batch in batches for x in batch]


def _classic_series(pop: Population, replica: Replica, *, start: int = 0, stale_at: int | None = None) -> list[SeriesSpec]:
    """Cumulative classic histogram counter series for one replica."""
    n = len(replica.intervals)
    bounds = pop.classic_boundaries
    per_bound: dict[float, list[str]] = {b: [] for b in bounds}
    count_vals: list[str] = []
    sum_vals: list[str] = []
    end = stale_at if stale_at is not None else n
    for j in range(start, end):
        cum = _concat(replica.intervals[start : j + 1])
        cum_counts, count, total = classic_cumulative(cum, bounds)
        for b, c in zip(bounds, cum_counts, strict=True):
            per_bound[b].append(fmt_num(c))
        count_vals.append(fmt_num(count))
        sum_vals.append(fmt_num(total))
    if stale_at is not None:
        for b in bounds:
            per_bound[b].append("stale")
        count_vals.append("stale")
        sum_vals.append("stale")
    base_labels = dict(replica.labels)
    series: list[SeriesSpec] = []
    for b in bounds:
        labels = dict(base_labels)
        labels["le"] = fmt_num(b)
        series.append(SeriesSpec(f"{pop.metric}_bucket{_labels_str(labels)}", tuple(per_bound[b])))
    inf_labels = dict(base_labels)
    inf_labels["le"] = "+Inf"
    series.append(SeriesSpec(f"{pop.metric}_bucket{_labels_str(inf_labels)}", tuple(count_vals)))
    series.append(SeriesSpec(f"{pop.metric}_count{_labels_str(base_labels)}", tuple(count_vals)))
    series.append(SeriesSpec(f"{pop.metric}_sum{_labels_str(base_labels)}", tuple(sum_vals)))
    return series


def _native_series(pop: Population, replica: Replica, *, start: int = 0) -> list[SeriesSpec]:
    n = len(replica.intervals)
    vals: list[str] = ["_"] * start
    for j in range(start, n):
        cum = _concat(replica.intervals[start : j + 1])
        hist = encode_native(
            cum,
            schema=pop.native_schema,
            custom_values=pop.native_custom_values,
        )
        vals.append(format_native(hist))
    return [SeriesSpec(f"{pop.metric}{_labels_str(replica.labels)}", tuple(vals))]


def _modes(scenario: str, replica: Replica) -> str:
    if scenario == "all_classic":
        return "classic"
    if scenario == "all_native":
        return "native"
    if scenario == "partial_rollout":
        return "classic" if replica.cohort == "classic" else "native"
    if scenario == "partial_dual_export":
        return "classic" if replica.cohort == "classic" else "both"
    if scenario == "dual_export":
        return "both"
    raise ValueError(f"scenario {scenario!r} is not a mode-based scenario")


def build_input_series(population: Population, scenario: str) -> list[SeriesSpec]:
    """Build the input_series list for one scenario."""
    if scenario not in SCENARIOS:
        raise ValueError(f"unknown scenario: {scenario!r}")
    series: list[SeriesSpec] = []
    if scenario == "stale_switch":
        for replica in population.replicas:
            if replica.switch_at is None:
                raise ValueError("stale_switch requires replicas generated with switch_interval")
            switch_at = replica.switch_at
            series.extend(_classic_series(population, replica, start=0, stale_at=switch_at))
            series.extend(_native_series(population, replica, start=switch_at))
        return series
    for replica in population.replicas:
        mode = _modes(scenario, replica)
        if mode in ("classic", "both"):
            series.extend(_classic_series(population, replica))
        if mode in ("native", "both"):
            series.extend(_native_series(population, replica))
    return series
