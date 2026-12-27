from __future__ import annotations

import json
import subprocess
import sys


def _run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "bucket_shift", *args],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def test_cli_help_and_version_offline():
    proc = _run_cli("--help")
    assert proc.returncode == 0
    for cmd in ("install-promtool", "analyze", "scan", "synthetic", "controls", "corpus", "fixtures", "all"):
        assert cmd in proc.stdout
    proc2 = _run_cli("version")
    assert proc2.returncode == 0
    assert "bucket-shift 0.1.0" in proc2.stdout
    assert "pinned promtool 3.17.0" in proc2.stdout


def test_cli_analyze_json_rewrites_quantile_and_flags_manual_rule():
    proc = _run_cli(
        "analyze",
        "--json",
        "histogram_quantile(0.9, sum by (le, job) (rate(http_request_duration_seconds_bucket[5m])))",
    )
    assert proc.returncode == 0
    data = json.loads(proc.stdout)
    assert data["histogram_dependent"] is True
    assert data["auto_rewritable"] is True
    assert data["shapes"] == ["quantile"]
    assert data["native_rewrite"] == "histogram_quantile(0.9, sum by (job) (rate(http_request_duration_seconds[5m])))"
    proc2 = _run_cli(
        "analyze",
        "--json",
        "sum by (le) (increase(http_request_duration_seconds_bucket[1h]))",
    )
    data2 = json.loads(proc2.stdout)
    assert data2["auto_rewritable"] is False
    assert "bucket_recording" in data2["shapes"]
    assert data2["reasons"]


def test_cli_scan_summary_without_promtool():
    proc = _run_cli("scan", "--json")
    assert proc.returncode == 0
    data = json.loads(proc.stdout)
    assert data["summary"]["unique_histogram_expressions"] == 39
    assert len(data["rules"]) == 39
    assert any(r["auto_rewritable"] for r in data["rules"])
