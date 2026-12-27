from __future__ import annotations

import pytest

from bucket_shift.populations import (
    DEFAULT_BOUNDARIES,
    ReplicaSpec,
    exact_quantile,
    fraction_leq,
    generate_population,
)
from bucket_shift.scenarios import SCENARIOS, SeriesSpec, build_input_series


def _specs():
    return [
        ReplicaSpec("c0", "classic", {"job": "api", "instance": "c0"}, fast_count=4, slow_count=0),
        ReplicaSpec("c1", "classic", {"job": "api", "instance": "c1"}, fast_count=4, slow_count=0),
        ReplicaSpec("n0", "native", {"job": "api", "instance": "n0"}, fast_count=0, slow_count=4),
    ]


def test_population_deterministic_for_seed():
    a = generate_population("m", _specs(), seed=42, intervals=3)
    b = generate_population("m", _specs(), seed=42, intervals=3)
    c = generate_population("m", _specs(), seed=43, intervals=3)
    assert a == b
    assert [r.intervals for r in a.replicas] != [r.intervals for r in c.replicas]


def test_population_counts_and_switch_interval():
    specs = [
        ReplicaSpec(
            "r",
            "native",
            {"job": "api"},
            fast_count=2,
            slow_count=1,
            switch_interval=2,
            post_fast_count=0,
            post_slow_count=3,
            fast_values=(0.25,),
            slow_values=(4.0,),
        )
    ]
    pop = generate_population("m", specs, seed=1, intervals=4)
    r = pop.replicas[0]
    assert r.switch_at == 2
    assert [len(b) for b in r.intervals] == [3, 3, 3, 3]
    for batch in r.intervals[:2]:
        assert sorted(batch) == [0.25, 0.25, 4.0]
    for batch in r.intervals[2:]:
        assert batch == (4.0, 4.0, 4.0)


def test_exact_quantile_and_fraction():
    obs = [0.25] * 19 + [4.0]
    assert exact_quantile(obs, 0.95) == 0.25
    assert exact_quantile(obs, 0.96) == 4.0
    assert exact_quantile(obs, 0.0) == 0.25
    assert exact_quantile(obs, 1.0) == 4.0
    assert fraction_leq(obs, 0.5) == 0.95
    with pytest.raises(ValueError):
        exact_quantile([], 0.5)
    with pytest.raises(ValueError):
        exact_quantile(obs, 1.5)


def test_all_classic_series_shape_includes_inf_and_count_sum():
    pop = generate_population("http_request_duration_seconds", _specs(), seed=1, intervals=2)
    series = build_input_series(pop, "all_classic")
    names = [s.series for s in series]
    # 3 replicas * (7 boundaries + +Inf + _count + _sum) = 30 series
    assert len(series) == 3 * (len(DEFAULT_BOUNDARIES) + 3)
    assert any('le="+Inf"' in n for n in names)
    assert any("_count{" in n for n in names)
    assert any("_sum{" in n for n in names)
    assert len({s.series for s in series}) == len(series)
    for s in series:
        assert len(s.values) == 2


def test_partial_rollout_and_dual_export_modes():
    pop = generate_population("m", _specs(), seed=1, intervals=2)
    partial = build_input_series(pop, "partial_rollout")
    assert not any(s.series.startswith("m{") for s in partial if 'instance="c' in s.series)
    assert sum(1 for s in partial if s.series.startswith("m{")) == 1
    assert sum(1 for s in partial if s.series.startswith("m_bucket{")) == 2 * (len(DEFAULT_BOUNDARIES) + 1)
    partial_dual = build_input_series(pop, "partial_dual_export")
    # classic cohort classic-only + native cohort both
    assert sum(1 for s in partial_dual if s.series.startswith("m{")) == 1
    assert sum(1 for s in partial_dual if s.series.startswith("m_bucket{")) == 3 * (len(DEFAULT_BOUNDARIES) + 1)
    dual = build_input_series(pop, "dual_export")
    assert sum(1 for s in dual if s.series.startswith("m_bucket{")) == 3 * (len(DEFAULT_BOUNDARIES) + 1)
    assert sum(1 for s in dual if s.series.startswith("m{")) == 3


def test_stale_switch_marks_stale_and_starts_native_later():
    specs = [
        ReplicaSpec(
            "r",
            "native",
            {"job": "api", "instance": "r"},
            fast_count=1,
            slow_count=0,
            fast_values=(0.25,),
            slow_values=(4.0,),
            switch_interval=2,
            post_fast_count=0,
            post_slow_count=1,
        )
    ]
    pop = generate_population("m", specs, seed=1, intervals=4)
    series = build_input_series(pop, "stale_switch")
    classic_bucket = [s for s in series if s.series.startswith("m_bucket{") and 'le="+Inf"' in s.series][0]
    assert classic_bucket.values == ("1", "2", "stale")
    native = [s for s in series if s.series.startswith("m{")][0]
    assert native.values[:2] == ("_", "_")
    assert native.values[2].startswith("{{schema:0 ")
    assert len(native.values) == 4
    with pytest.raises(ValueError):
        build_input_series(pop, "not-a-scenario")


def test_scenarios_constant_and_unknown_switch():
    assert set(SCENARIOS) == {
        "all_classic",
        "all_native",
        "partial_rollout",
        "partial_dual_export",
        "dual_export",
        "stale_switch",
    }
    pop = generate_population("m", _specs(), seed=1, intervals=2)
    with pytest.raises(ValueError):
        build_input_series(pop, "stale_switch")
    s = SeriesSpec("x", ("1", "2"))
    assert s.values_str() == "1 2"
