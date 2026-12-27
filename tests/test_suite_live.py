from __future__ import annotations

import pytest

pytestmark = pytest.mark.live


def test_synthetic_suite_meta_and_expectations(synthetic_run):
    rows, meta = synthetic_run
    assert meta["cases"] == 8
    assert meta["combos"] == 58
    assert meta["promtool_runs"] == 26
    assert meta["expectation_failures"] == []
    assert len(meta["mechanisms"]) == 5
    assert len(rows) == 58
    assert all(r.expectation_met is not False for r in rows)


def test_expected_bug_combos_and_kinds(synthetic_run):
    rows, _ = synthetic_run
    bugs = {(r.case, r.scenario, r.variant, r.rule_set): r for r in rows if r.expectation == "bug"}
    assert len(bugs) == 8

    def key(c, s, v, rs=""):
        return (c, s, v, rs)

    assert bugs[key("m1_or_shadow_false_negative", "partial_rollout", "or_fallback")].bug_kind == "false_negative"
    assert bugs[key("m1_or_shadow_false_positive", "partial_rollout", "or_fallback")].bug_kind == "false_positive"
    assert bugs[key("m1_or_shadow_ratio_false_negative", "partial_rollout", "or_fallback")].bug_kind == "false_negative"
    assert bugs[key("m2_hybrid_ratio_all_fast_false_positive", "partial_rollout", "hybrid_ratio")].bug_kind == "false_positive"
    m3a = bugs[key("m3_recording_contract_silent_slow", "all_native", "slow_share_unchanged", "native_upstream")]
    assert m3a.verdict == "silent_no_data" and m3a.bug_kind == "false_negative"
    m3b = bugs[key("m3_recording_contract_zero_fallback_fast", "all_native", "slow_share_partial", "native_upstream")]
    assert m3b.verdict == "decision_mismatch" and m3b.bug_kind == "false_positive"
    assert bugs[key("m4_stale_tail_shadow", "stale_switch", "or_fallback")].bug_kind == "false_negative"
    m5 = bugs[key("m5_topk_histogram_drop", "all_native", "native_topk")]
    assert m5.verdict == "silent_no_data" and m5.bug_kind == "false_negative"
    assert all(r.verdict in ("decision_mismatch", "silent_no_data") for r in bugs.values())


def test_expected_match_combos_all_match(synthetic_run):
    rows, _ = synthetic_run
    matches = [r for r in rows if r.expectation == "match"]
    assert len(matches) == 43
    assert all(r.verdict == "match" and r.observed_decision == r.truth_decision for r in matches)
    # Homogeneous scenarios and dual export must be safe for both fallback and native rules.
    safe = [r for r in matches if r.scenario in ("all_classic", "all_native", "dual_export", "partial_dual_export")]
    assert len(safe) >= 30
    assert all(r.observed_decision != "no_data" for r in safe)


def test_observed_values_match_documented_mechanics(synthetic_run):
    rows, _ = synthetic_run
    by_key = {(r.case, r.scenario, r.variant, r.eval_time): r for r in rows}
    m1a = by_key[("m1_or_shadow_false_negative", "partial_rollout", "or_fallback", "10m")]
    assert m1a.observed_values[0] < 1.0 and m1a.truth_decision == "fire"
    m1b = by_key[("m1_or_shadow_false_positive", "partial_rollout", "or_fallback", "10m")]
    assert m1b.observed_values[0] > 1.0 and m1b.truth_decision == "no_fire"
    m1c = by_key[("m1_or_shadow_ratio_false_negative", "partial_rollout", "or_fallback", "10m")]
    assert m1c.observed_values[0] == pytest.approx(1.0)
    m2 = by_key[("m2_hybrid_ratio_all_fast_false_positive", "partial_rollout", "hybrid_ratio", "10m")]
    assert m2.observed_values[0] == pytest.approx(1.0 / 3.0, rel=1e-3)
    m4_early = by_key[("m4_stale_tail_shadow", "stale_switch", "or_fallback", "6m")]
    m4_late = by_key[("m4_stale_tail_shadow", "stale_switch", "or_fallback", "9m")]
    assert m4_early.observed_values[0] < 1.0 and m4_early.observed_decision == "no_fire"
    assert m4_late.observed_values[0] > 1.0 and m4_late.observed_decision == "fire"
    m5_bug = by_key[("m5_topk_histogram_drop", "all_native", "native_topk", "10m")]
    m5_fixed = by_key[("m5_topk_histogram_drop", "all_native", "native_without_topk", "10m")]
    assert m5_bug.samples == []
    assert len(m5_fixed.samples) == 4 and all(v > 1.0 for v in m5_fixed.observed_values)


def test_m3_upstream_comparison(synthetic_run):
    rows, _ = synthetic_run
    by_key = {(r.case, r.scenario, r.variant, r.rule_set): r for r in rows}
    classic_slow = by_key[("m3_recording_contract_silent_slow", "all_classic", "slow_share_unchanged", "classic_upstream")]
    native_slow = by_key[("m3_recording_contract_silent_slow", "all_native", "slow_share_unchanged", "native_upstream")]
    assert classic_slow.observed_values[0] == pytest.approx(1.0)
    assert native_slow.samples == []
    classic_fast = by_key[
        (
            "m3_recording_contract_zero_fallback_fast",
            "all_classic",
            "slow_share_unchanged",
            "classic_upstream",
        )
    ]
    native_partial = by_key[("m3_recording_contract_zero_fallback_fast", "all_native", "slow_share_partial", "native_upstream")]
    assert classic_fast.observed_values[0] == pytest.approx(0.0)
    assert native_partial.observed_values[0] == pytest.approx(1.0)


def test_control_suite_100_pass(control_run):
    rows, runs = control_run
    assert len(rows) == 100
    assert runs == 50
    assert sum(1 for r in rows if r.passed) == 100
    assert not [r for r in rows if not r.passed]
    assert {r.seed for r in rows} == set(range(10))
    assert {r.rule for r in rows} == {"quantile", "ratio"}
    assert {r.scenario for r in rows} == {
        "all_classic",
        "all_native",
        "dual_export",
        "partial_dual_export",
        "partial_rollout",
    }
    assert all(r.observed_decision != "no_data" for r in rows)
