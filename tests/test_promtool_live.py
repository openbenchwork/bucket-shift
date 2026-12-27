from __future__ import annotations

import subprocess

import pytest

from bucket_shift.populations import ReplicaSpec, generate_population
from bucket_shift.promtool import evaluate_probes, promtool_version
from bucket_shift.scenarios import SeriesSpec, build_input_series

pytestmark = pytest.mark.live

DEF_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0)
METRIC = "http_request_duration_seconds"
CLASSIC_Q = f'histogram_quantile(0.95, sum by (le, job) (rate({METRIC}_bucket{{job="api"}}[5m])))'
NATIVE_Q = f'histogram_quantile(0.95, sum by (job) (rate({METRIC}{{job="api"}}[5m])))'


def _nhcb_population():
    specs = [
        ReplicaSpec(
            f"r{i}",
            "native",
            {"job": "api", "instance": f"r{i}"},
            fast_count=17 + i,
            slow_count=3 + i,
            fast_values=(0.05, 0.1, 0.25),
            slow_values=(5.0, 10.0, 20.0),
        )
        for i in range(4)
    ]
    return generate_population(
        METRIC,
        specs,
        seed=11,
        intervals=6,
        classic_boundaries=DEF_BUCKETS,
        native_schema=-53,
        native_custom_values=DEF_BUCKETS,
    )


def test_promtool_version_is_pinned(promtool):
    assert promtool_version(promtool).startswith("promtool, version 3.17.0 ")


def test_or_precedence_and_empty_results_via_promtool(promtool):
    series = [SeriesSpec('up{job="api"}', ("1", "1", "1"))]
    res = evaluate_probes(
        series,
        {"or_value": "vector(3) or vector(4)", "empty": "nonexistent_metric_xyz", "present": "up"},
        eval_time="2m",
        promtool=promtool,
    )
    assert [s.value for s in res.probes["or_value"]] == [3.0]
    assert res.probes["empty"] == []
    assert res.probes["present"][0].labels == {"job": "api"}


def test_nhcb_native_quantile_equals_classic_quantile(promtool):
    pop = _nhcb_population()
    classic = evaluate_probes(build_input_series(pop, "all_classic"), {"q": CLASSIC_Q}, eval_time="5m", promtool=promtool)
    native = evaluate_probes(build_input_series(pop, "all_native"), {"q": NATIVE_Q}, eval_time="5m", promtool=promtool)
    cv = classic.probes["q"][0].value
    nv = native.probes["q"][0].value
    assert cv > 1.0
    assert nv == pytest.approx(cv, rel=1e-9)


def test_exponential_schema0_interpolation_differs_from_classic(promtool):
    pop = _nhcb_population()
    exp_pop = generate_population(
        METRIC,
        [
            ReplicaSpec(
                r.name,
                r.cohort,
                r.labels,
                fast_count=17 + i,
                slow_count=3 + i,
                fast_values=(0.05, 0.1, 0.25),
                slow_values=(5.0, 10.0, 20.0),
            )
            for i, r in enumerate(pop.replicas)
        ],
        seed=11,
        intervals=6,
        classic_boundaries=DEF_BUCKETS,
        native_schema=0,
    )
    classic = evaluate_probes(build_input_series(pop, "all_classic"), {"q": CLASSIC_Q}, eval_time="5m", promtool=promtool)
    native = evaluate_probes(build_input_series(exp_pop, "all_native"), {"q": NATIVE_Q}, eval_time="5m", promtool=promtool)
    cv = classic.probes["q"][0].value
    nv = native.probes["q"][0].value
    # Geometric vs linear interpolation inside exponential buckets: a real, expected difference.
    assert abs(nv - cv) / cv > 0.05


def test_stale_range_selector_keeps_old_samples(promtool):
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
    pop = generate_population(METRIC, specs, seed=1, intervals=8)
    series = build_input_series(pop, "stale_switch")
    probes = {"classic": CLASSIC_Q, "native": NATIVE_Q}
    r3 = evaluate_probes(series, probes, eval_time="3m", promtool=promtool)
    r10 = evaluate_probes(series, probes, eval_time="10m", promtool=promtool)
    assert r3.probes["classic"] and r3.probes["classic"][0].value < 1.0
    assert r3.probes["native"] and r3.probes["native"][0].value > 1.0
    assert r10.probes["classic"] == []
    assert r10.probes["native"] and r10.probes["native"][0].value > 1.0


def test_topk_ignores_native_histograms(promtool):
    pop = generate_population(
        METRIC,
        [
            ReplicaSpec(
                "r",
                "native",
                {"job": "api"},
                fast_count=0,
                slow_count=1,
                fast_values=(0.25,),
                slow_values=(4.0,),
            )
        ],
        seed=1,
        intervals=3,
    )
    series = build_input_series(pop, "all_native")
    res = evaluate_probes(
        series,
        {
            "topk_empty": f"absent(topk by (job) (1, rate({METRIC}{{job='api'}}[5m])))",
            "plain_present": f"absent(rate({METRIC}{{job='api'}}[5m]))",
        },
        eval_time="2m",
        promtool=promtool,
    )
    assert [s.value for s in res.probes["topk_empty"]] == [1.0]
    assert res.probes["plain_present"] == []


def test_promtool_feature_flag_warning_for_nhcb_as_classic(promtool, tmp_path):
    rule = {
        "groups": [
            {
                "name": "x",
                "rules": [
                    {
                        "alert": "A",
                        "expr": f'histogram_quantile(0.95, sum by (le, job) (rate({METRIC}_bucket{{job="api"}}[5m]))) > 1',
                    }
                ],
            }
        ]
    }
    test = {
        "rule_files": ["rules.yml"],
        "evaluation_interval": "1m",
        "tests": [
            {
                "interval": "1m",
                "input_series": [
                    {
                        "series": f'{METRIC}{{job="api"}}',
                        "values": "{{schema:-53 custom_values:[0.5 1] buckets:[5 5 0] sum:7.5 count:10}}x3",
                    }
                ],
                "alert_rule_test": [{"eval_time": "2m", "alertname": "A", "exp_alerts": []}],
            }
        ],
    }
    import yaml

    (tmp_path / "rules.yml").write_text(yaml.safe_dump(rule, sort_keys=False))
    (tmp_path / "test.yml").write_text(yaml.safe_dump(test, sort_keys=False))
    proc = subprocess.run(
        [str(promtool), "test", "rules", "--enable-feature=promql-native-histograms-as-classic", "test.yml"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    out = proc.stdout + proc.stderr
    assert "WARNING: Unknown feature passed to --enable-feature: promql-native-histograms-as-classic" in out
    # Without conversion the classic _bucket query sees no data and the alert does not fire (test passes).
    assert proc.returncode == 0
