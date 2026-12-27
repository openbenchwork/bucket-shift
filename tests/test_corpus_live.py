from __future__ import annotations

from collections import Counter

import pytest

pytestmark = pytest.mark.live


def test_corpus_execution_matrix_counts(corpus_run):
    rows, cases, meta = corpus_run
    assert meta["auto_rewritable_rules_run"] == 20
    assert meta["promtool_runs"] == 100
    assert len(rows) == 300
    assert len(cases) == 20
    counts = Counter((r.scenario, r.variant, r.status) for r in rows)
    assert counts[("all_classic", "classic", "match")] == 20
    assert counts[("all_classic", "or_fallback", "match")] == 20
    assert counts[("all_classic", "native", "no_data")] == 20
    assert counts[("all_native", "native", "match")] == 19
    assert counts[("all_native", "native", "no_data")] == 1
    assert counts[("all_native", "or_fallback", "match")] == 19
    assert counts[("dual_export", "classic", "match")] == 20
    assert counts[("dual_export", "native", "match")] == 19
    assert counts[("dual_export", "or_fallback", "match")] == 20
    assert counts[("partial_dual_export", "classic", "match")] == 20
    assert counts[("partial_dual_export", "or_fallback", "match")] == 20
    assert counts[("partial_rollout", "or_fallback", "value_mismatch")] == 11
    assert counts[("partial_rollout", "or_fallback", "match")] == 8
    assert counts[("partial_rollout", "or_fallback", "no_data")] == 1
    assert not [r for r in rows if r.status == "empty_reference"]


def test_corpus_aggregated_rules_shadowed_and_per_instance_rules_safe(corpus_run):
    rows, _, _ = corpus_run
    partial_or = [r for r in rows if r.scenario == "partial_rollout" and r.variant == "or_fallback"]
    mismatched = [r for r in partial_or if r.status == "value_mismatch"]
    matched = [r for r in partial_or if r.status == "match"]
    assert len(mismatched) == 11 and len(matched) == 8
    # 9 scheduler recording rules + 2 apiserver histogram recording rules
    assert sum(1 for r in mismatched if "scheduler" in r.rule_name) == 9
    assert sum(1 for r in mismatched if "apiserver_request_sli_duration_seconds" in r.rule_name) == 2
    assert all(r.source == "kube-prometheus-controlplane" for r in mismatched)
    # per-instance etcd alerts (5) and kubelet PLEG (3)
    assert sum(1 for r in matched if r.source == "helm-etcd") == 5
    assert sum(1 for r in matched if "pleg" in r.rule_name) == 3
    slow_refs = 0
    for r in mismatched:
        ref = r.reference_samples[0]["value"]
        obs = r.observed_samples[0]["value"]
        assert isinstance(ref, (int, float)) and isinstance(obs, (int, float))
        if ref > 50.0:
            slow_refs += 1
        assert obs < 1.0 and ref > 0.0
    # 8 p95/p90 aggregated rules move from ~90-119s to ~0.04-0.05s; the 3 p50
    # scheduler recordings move between two fast interpolation fractions (0.047 -> 0.038).
    assert slow_refs == 8
    for r in matched:
        assert len(r.observed_samples) == len(r.reference_samples)


def test_corpus_topk_rule_no_data_in_all_native_and_dual_export(corpus_run):
    rows, _, _ = corpus_run
    topk_rows = [r for r in rows if r.rule_name == "KubeletPodStartUpLatencyHigh"]
    assert len(topk_rows) == 15  # 1 rule instance x 5 scenarios x 3 variants
    for r in topk_rows:
        if r.scenario in ("all_native", "dual_export") and r.variant == "native":
            assert r.status == "no_data", (r.scenario, r.variant, r.status)
        if r.scenario == "all_native" and r.variant == "or_fallback":
            assert r.status == "no_data", (r.scenario, r.variant, r.status)
        if r.scenario == "all_classic" and r.variant == "classic":
            assert r.status == "match" and len(r.reference_samples) == 2
    # dual_export: classic branch still works, so `or_fallback` matches via the classic side.
    for variant in ("classic", "or_fallback"):
        row = [r for r in topk_rows if r.scenario == "dual_export" and r.variant == variant][0]
        assert row.status == "match"


def test_corpus_native_only_partial_rollout_omits_replicas(corpus_run):
    rows, _, _ = corpus_run
    partial_native = [r for r in rows if r.scenario == "partial_rollout" and r.variant == "native"]
    counts = Counter(r.status for r in partial_native)
    assert counts["value_mismatch"] == 11
    assert counts["label_mismatch"] == 3
    assert counts["match"] == 5
    assert counts["no_data"] == 1
    # per-instance rules: native-only sees only the native cohort (2 of 4 instances)
    pleg = [r for r in partial_native if "pleg" in r.rule_name]
    assert len(pleg) == 3
    assert all(r.status == "label_mismatch" and len(r.reference_samples) == 4 and len(r.observed_samples) == 2 for r in pleg)
    etcd = [r for r in partial_native if r.source == "helm-etcd"]
    assert len(etcd) == 5 and all(r.status == "match" for r in etcd)


def test_checked_in_corpus_results_match_live_run(corpus_run):
    import json
    from pathlib import Path

    rows, _, meta = corpus_run
    checked = json.loads((Path(__file__).resolve().parents[1] / "reports" / "corpus_results.json").read_text())
    assert checked["meta"] == meta
    key = lambda r: (r.rule_id, r.scenario, r.variant)  # noqa: E731
    live_map = {key(r): r.status for r in rows}
    stored_map = {(r["rule_id"], r["scenario"], r["variant"]): r["status"] for r in checked["rows"]}
    assert live_map == stored_map
