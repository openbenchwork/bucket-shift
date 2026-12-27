"""Deterministic request populations with known latency distributions.

A population is a set of replicas. Each replica contributes one request batch per
scrape interval. Latency observations are drawn with a seeded RNG from an
explicit fast/slow value grid. The grid is aligned with power-of-two bucket
boundaries, so a classic histogram with power-of-two ``le`` bounds and a native
histogram with schema 0 (or schema -53 using the same bounds) receive exactly
the same bucket counts for the same observations.
"""

from __future__ import annotations

import math
import random
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

# Values are exact power-of-two boundaries so classic and native bucket layouts
# (schema 0) coincide and interpolation is bit-for-bit comparable.
DEFAULT_FAST_VALUES: tuple[float, ...] = (0.125, 0.25, 0.5)
DEFAULT_SLOW_VALUES: tuple[float, ...] = (2.0, 4.0, 8.0)
DEFAULT_BOUNDARIES: tuple[float, ...] = (0.125, 0.25, 0.5, 1.0, 2.0, 4.0, 8.0)


@dataclass(frozen=True)
class ReplicaSpec:
    """Declarative recipe for one replica's request batches."""

    name: str
    cohort: str  # "classic" or "native" (used by rollout scenarios)
    labels: dict[str, str]
    fast_count: int = 20
    slow_count: int = 0
    fast_values: tuple[float, ...] = DEFAULT_FAST_VALUES
    slow_values: tuple[float, ...] = DEFAULT_SLOW_VALUES
    # Optional migration switch: from this interval index on, use post_* counts.
    switch_interval: int | None = None
    post_fast_count: int | None = None
    post_slow_count: int | None = None


@dataclass(frozen=True)
class Replica:
    name: str
    cohort: str
    labels: dict[str, str]
    intervals: tuple[tuple[float, ...], ...]
    switch_at: int | None = None

    def observations(self) -> list[float]:
        return [x for batch in self.intervals for x in batch]


@dataclass(frozen=True)
class Population:
    metric: str
    replicas: tuple[Replica, ...]
    classic_boundaries: tuple[float, ...] = DEFAULT_BOUNDARIES
    native_schema: int = 0
    native_custom_values: tuple[float, ...] | None = None

    def combined_interval(self, index: int = -1) -> list[float]:
        """All observations from all replicas for one scrape interval."""
        obs: list[float] = []
        for replica in self.replicas:
            obs.extend(replica.intervals[index])
        return obs

    def replicas_in_cohort(self, cohort: str) -> list[Replica]:
        return [r for r in self.replicas if r.cohort == cohort]


def _batch(
    rng: random.Random,
    fast_count: int,
    slow_count: int,
    fast_values: Sequence[float],
    slow_values: Sequence[float],
) -> tuple[float, ...]:
    obs = [rng.choice(fast_values) for _ in range(fast_count)]
    obs += [rng.choice(slow_values) for _ in range(slow_count)]
    rng.shuffle(obs)
    return tuple(obs)


def generate_population(
    metric: str,
    specs: Sequence[ReplicaSpec],
    *,
    intervals: int = 12,
    seed: int = 0,
    classic_boundaries: Sequence[float] = DEFAULT_BOUNDARIES,
    native_schema: int = 0,
    native_custom_values: Sequence[float] | None = None,
) -> Population:
    """Generate deterministic per-interval observations for every replica."""
    if intervals < 1:
        raise ValueError("intervals must be >= 1")
    replicas: list[Replica] = []
    for spec in specs:
        batches: list[tuple[float, ...]] = []
        for j in range(intervals):
            rng = random.Random(f"bucket-shift:{seed}:{spec.name}:{j}")
            fast_count, slow_count = spec.fast_count, spec.slow_count
            if spec.switch_interval is not None and j >= spec.switch_interval:
                if spec.post_fast_count is not None:
                    fast_count = spec.post_fast_count
                if spec.post_slow_count is not None:
                    slow_count = spec.post_slow_count
            batches.append(_batch(rng, fast_count, slow_count, spec.fast_values, spec.slow_values))
        replicas.append(
            Replica(
                name=spec.name,
                cohort=spec.cohort,
                labels=dict(spec.labels),
                intervals=tuple(batches),
                switch_at=spec.switch_interval,
            )
        )
    return Population(
        metric=metric,
        replicas=tuple(replicas),
        classic_boundaries=tuple(float(b) for b in classic_boundaries),
        native_schema=native_schema,
        native_custom_values=tuple(float(v) for v in native_custom_values) if native_custom_values else None,
    )


def exact_quantile(observations: Iterable[float], q: float) -> float:
    """Nearest-rank quantile of the raw observations (deterministic oracle)."""
    obs = sorted(float(x) for x in observations)
    if not obs:
        raise ValueError("empty population")
    if not 0.0 <= q <= 1.0:
        raise ValueError("quantile must be in [0, 1]")
    if q == 0:
        return obs[0]
    idx = max(0, min(len(obs) - 1, math.ceil(q * len(obs)) - 1))
    return obs[idx]


def fraction_leq(observations: Iterable[float], upper: float) -> float:
    obs = list(observations)
    if not obs:
        raise ValueError("empty population")
    return sum(1 for x in obs if x <= upper) / len(obs)
