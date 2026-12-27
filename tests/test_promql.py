from __future__ import annotations

from bucket_shift.promql import (
    analyze,
    classic_metric_refs,
    find_calls,
    mask_strings,
    rewrite_native,
    split_top_level,
)


def test_mask_strings_and_split_top_level():
    expr = 'sum by (job) (rate(x_bucket{a="},"}[5m]))'
    masked = mask_strings(expr)
    assert "}" in expr and "}" not in masked.split("a=")[1].split("}")[0]
    assert len(masked) == len(expr)
    assert split_top_level('0.95, sum by (le) (rate(x_bucket{a="b,c"}[5m]))') == [
        "0.95",
        'sum by (le) (rate(x_bucket{a="b,c"}[5m]))',
    ]


def test_find_calls_balanced_and_nested_args():
    expr = "histogram_quantile(0.99, sum by (le) (rate(x_bucket[5m]))) > 0.5"
    calls = find_calls(expr)
    assert len(calls) == 1
    assert calls[0].func == "histogram_quantile"
    assert calls[0].args[0] == "0.99"
    assert calls[0].args[1].startswith("sum by (le)")


def test_rewrite_pure_quantile_drops_bucket_and_le_grouping():
    expr = 'histogram_quantile(0.99, sum by (cluster, le, resource) (rate(api_bucket{job="apiserver"}[5m]))) > 0'
    info = analyze(expr)
    assert info.histogram_dependent and info.auto_rewritable
    assert info.shapes == ["quantile"]
    assert info.native_rewrite == ('histogram_quantile(0.99, sum by (cluster, resource) (rate(api{job="apiserver"}[5m]))) > 0')


def test_rewrite_without_and_topk_preserves_structure():
    expr = 'histogram_quantile(0.99, sum(rate(sched_bucket{job="kube-scheduler"}[5m])) without(instance, le, pod))'
    native = rewrite_native(expr)
    assert native == ('histogram_quantile(0.99, sum(rate(sched{job="kube-scheduler"}[5m])) without (instance, pod))')
    topk = (
        "histogram_quantile(0.99, sum by (cluster, le, instance) ("
        "topk by (cluster, le, instance, operation_type) (1, rate(kubelet_pod_worker_duration_seconds_bucket[5m])))) > 60"
    )
    rewritten = rewrite_native(topk)
    assert rewritten is not None
    assert "_bucket" not in rewritten
    assert "topk by (cluster, instance, operation_type)" in rewritten
    assert "sum by (cluster, instance)" in rewritten


def test_rewrite_rejects_manual_patterns():
    recording = "sum by (cluster, verb, scope, le) (increase(apiserver_request_sli_duration_seconds_bucket[1h]))"
    info = analyze(recording)
    assert info.histogram_dependent
    assert not info.auto_rewritable
    assert info.shapes == ["bucket_recording"]
    ratio = 'sum by (cluster) (rate(x_bucket{le="1"}[5m])) / sum by (cluster) (rate(x_count[5m]))'
    info2 = analyze(ratio)
    assert not info2.auto_rewritable
    assert "bucket_ratio_or_selector" in info2.shapes
    le_inside = 'histogram_quantile(0.9, rate(x_bucket{le="1"}[5m]))'
    assert not analyze(le_inside).auto_rewritable
    assert rewrite_native(le_inside) is None


def test_rewrite_rejects_remaining_classic_join():
    expr = 'histogram_quantile(0.01, sum by (le) (rate(cert_bucket{job="apiserver"}[5m]))) < 86400 and on(job) cert_count{job="apiserver"} > 0'
    info = analyze(expr)
    assert not info.auto_rewritable
    assert "histogram_quantile" in info.functions
    # _count is detected as classic count metric.
    assert info.count_metrics == ["cert"]


def test_strings_do_not_create_false_histogram_matches():
    expr = 'metric{note="x_bucket or histogram_quantile(0.9)"} == 1'
    info = analyze(expr)
    assert not info.histogram_dependent
    assert info.functions == []
    assert classic_metric_refs(expr) == []


def test_or_detection_and_native_stat_shapes():
    native = "histogram_fraction(0, 0.5, sum by (job) (rate(x[5m])))"
    info = analyze(native)
    assert info.shapes == ["fraction"]
    assert not info.auto_rewritable
    or_expr = "histogram_quantile(0.95, sum by (le, job) (rate(x_bucket[5m]))) or histogram_quantile(0.95, sum by (job) (rate(x[5m])))"
    info2 = analyze(or_expr)
    assert info2.has_or
    assert "or_fallback_candidate" in info2.shapes
    assert not info2.auto_rewritable
    stat = "histogram_count(sum by (job) (rate(x[5m])))"
    assert analyze(stat).shapes == ["native_stat"]
    assert "or" not in analyze('x{a="or"}').shapes
