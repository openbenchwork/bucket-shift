from __future__ import annotations

import json
from pathlib import Path

import pytest

from bucket_shift.report import verify_fixtures

pytestmark = pytest.mark.live

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_verify_fixtures_matches_checked_in_report(built_fixtures, promtool):
    results = verify_fixtures(REPO_ROOT / "fixtures", built_fixtures, promtool=promtool)
    assert len(results) == 8
    stored = json.loads((REPO_ROOT / "reports" / "fixtures.json").read_text())["fixtures"]
    stored_map = {r["slug"]: r["verification"] for r in stored}
    for r in results:
        assert r["failed_as_expected"] is True
        assert r["has_exp_and_got"] is True
        assert r["returncode"] != 0
        assert r["observed_failure_kind"] in ("missing_expected_alert", "unexpected_firing_alert")
        assert stored_map[r["slug"]] == r


def test_summary_snapshot_fields_against_pinned_tool(promtool):
    from bucket_shift.promtool import promtool_version

    summary = json.loads((REPO_ROOT / "reports" / "summary.json").read_text())
    assert summary["promtool_version_line"] == promtool_version(promtool)
    assert summary["snapshot_date"] == "2026-12-27"
    assert summary["fixtures"]["all_fail_as_expected"] is True
    assert summary["fixtures"]["all_show_exp_and_got"] is True
    assert summary["fixtures"]["count"] == 8
    assert summary["controls"]["false_alarms"] == 0
