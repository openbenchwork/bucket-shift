from __future__ import annotations

import csv
import json
from collections import Counter
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
REPORTS = REPO_ROOT / "reports"
FIXTURES = REPO_ROOT / "fixtures"


def _load(name: str):
    return json.loads((REPORTS / name).read_text(encoding="utf-8"))


def test_reports_exist_and_are_valid_json():
    for name in (
        "summary.json",
        "corpus_scan.json",
        "synthetic_results.json",
        "controls.json",
        "corpus_results.json",
        "fixtures.json",
    ):
        assert (REPORTS / name).is_file(), name
        _load(name)
    for name in ("findings.md", "synthetic_matrix.csv", "corpus_matrix.csv"):
        assert (REPORTS / name).is_file(), name
        assert (REPORTS / name).read_text(encoding="utf-8").strip()


def test_summary_consistent_with_synthetic_and_control_evidence():
    summary = _load("summary.json")
    synth = _load("synthetic_results.json")
    controls = _load("controls.json")
    assert summary["promtool_pinned"] == "3.17.0"
    assert summary["bucket_shift_version"] == "0.1.0"
    assert summary["synthetic"]["combos"] == len(synth["rows"]) == 58
    assert summary["synthetic"]["cases"] == 8
    assert summary["synthetic"]["expectation_failures"] == []
    assert summary["expectation_failures"] == []
    bug_rows = [r for r in synth["rows"] if r["expectation"] == "bug"]
    assert len(bug_rows) == len(summary["expected_bugs"]) == 8
    assert all(r["verdict"] in ("decision_mismatch", "silent_no_data") for r in bug_rows)
    match_rows = [r for r in synth["rows"] if r["expectation"] == "match"]
    assert all(r["verdict"] == "match" for r in match_rows)
    assert summary["controls"] == {"total": 100, "passed": 100, "false_alarms": 0, "promtool_runs": 50}
    assert len(controls["rows"]) == 100
    assert all(r["passed"] for r in controls["rows"])
    assert {r["mechanism"] for r in synth["rows"]} == {
        "M1_or_precedence_shadowing",
        "M2_cross_type_denominator_mismatch",
        "M3_recording_rule_le_contract",
        "M4_stale_tail_shadowing",
        "M5_topk_ignores_histograms",
    }


def test_summary_consistent_with_corpus_evidence():
    summary = _load("summary.json")
    corpus = _load("corpus_results.json")
    scan = _load("corpus_scan.json")
    assert summary["corpus"]["unique_histogram_expressions"] == 39
    assert scan["summary"] == summary["corpus"]
    assert len(scan["histogram_rules"]) == 39
    assert corpus["meta"]["auto_rewritable_rules_run"] == 20
    assert len(corpus["rows"]) == 300
    counts = Counter((r["scenario"], r["variant"], r["status"]) for r in corpus["rows"])
    assert counts[("all_classic", "classic", "match")] == 20
    assert counts[("all_classic", "or_fallback", "match")] == 20
    assert counts[("all_native", "native", "match")] == 19
    assert counts[("all_native", "native", "no_data")] == 1
    assert counts[("dual_export", "or_fallback", "match")] == 20
    assert counts[("partial_dual_export", "or_fallback", "match")] == 20
    assert counts[("partial_rollout", "or_fallback", "value_mismatch")] == 11
    assert counts[("partial_rollout", "or_fallback", "match")] == 8
    assert counts[("partial_rollout", "or_fallback", "no_data")] == 1
    assert not any(r["status"] == "empty_reference" for r in corpus["rows"])
    with open(REPORTS / "corpus_matrix.csv", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == 300


def test_fixtures_report_matches_checked_in_fixture_dirs():
    data = _load("fixtures.json")
    fixtures = data["fixtures"]
    assert len(fixtures) == 8
    assert len({f["slug"] for f in fixtures}) == 8
    for rec in fixtures:
        d = FIXTURES / rec["slug"]
        for name in ("rules.yml", "test.yml", "README.md"):
            assert (d / name).is_file(), f"{rec['slug']}/{name}"
        assert rec["verification"]["failed_as_expected"] is True
        assert rec["verification"]["has_exp_and_got"] is True
        assert rec["verification"]["returncode"] != 0
        assert rec["verification"]["observed_failure_kind"] in (
            "missing_expected_alert",
            "unexpected_firing_alert",
        )
        assert rec["input_series_count"] >= 1
        assert rec["minimization_checks"] >= 2
    kinds = {(f["expected_firing"], f["buggy_firing"]) for f in fixtures}
    assert kinds == {(True, False), (False, True)}


def test_findings_markdown_contains_honest_sections_and_numbers():
    md = (REPORTS / "findings.md").read_text(encoding="utf-8")
    for needle in (
        "## Scope actually run",
        "## Headline results",
        "M1 — `or` precedence shadowing",
        "M2 — cross-type numerator/denominator mismatch",
        "M3 — recording-rule `le` contract break",
        "M4 — stale-marker tail shadowing",
        "M5 — `topk`/`bottomk` ignore native histograms",
        "100/100 controls matched ground truth (zero false alarms)",
        "Prometheus #17419",
        "Grafana Mimir #12308",
        "Cloudflare pint",
        "## Success / kill criteria (proposal vs v0.1.0)",
        "100 real histogram-dependent expressions",
        "## Limitations and threats to validity",
        "Synthetic populations, not production telemetry",
        "not maintainer-confirmed",
        "NHCB-as-classic conversion feature flag",
    ):
        assert needle in md, needle
    assert "8 expected failure combos reproduced" in md
    assert "39 unique expressions" in md
    assert "Not met" in md
