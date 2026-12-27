from __future__ import annotations

import json
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURES = REPO_ROOT / "fixtures"


def test_fixture_yaml_files_are_standalone_and_parse():
    dirs = sorted(p for p in FIXTURES.iterdir() if p.is_dir())
    assert len(dirs) == 8
    for d in dirs:
        rules = yaml.safe_load((d / "rules.yml").read_text(encoding="utf-8"))
        test = yaml.safe_load((d / "test.yml").read_text(encoding="utf-8"))
        assert test["rule_files"] == ["rules.yml"]
        groups = rules["groups"]
        assert len(groups) == 1 and groups[0]["rules"]
        alerts = [r for r in groups[0]["rules"] if "alert" in r]
        assert len(alerts) == 1
        alertname = alerts[0]["alert"]
        case = test["tests"][0]
        assert case["interval"] == "1m"
        assert case["input_series"]
        art = case["alert_rule_test"][0]
        assert art["alertname"] == alertname
        assert isinstance(art["exp_alerts"], list)
        # No absolute paths or workspace-specific paths embedded.
        for text in ((d / "rules.yml").read_text(), (d / "test.yml").read_text()):
            assert "/home/" not in text
        assert "# " in (d / "README.md").read_text(encoding="utf-8")


def test_fixture_inputs_use_native_notation_and_classic_series_where_expected():
    fx = {p.name: p for p in FIXTURES.iterdir() if p.is_dir()}
    m1 = yaml.safe_load((fx["m1-or-shadow-quantile-false-negative"] / "test.yml").read_text())
    series = m1["tests"][0]["input_series"]
    assert any("_bucket" in s["series"] for s in series)
    assert any("{{schema:" in s["values"] for s in series)
    m4 = yaml.safe_load((fx["m4-stale-tail-shadow"] / "test.yml").read_text())
    series4 = m4["tests"][0]["input_series"]
    assert any("stale" in s["values"].split() for s in series4)
    assert any(s["values"].startswith("_ _") for s in series4)
    m3 = yaml.safe_load((fx["m3-recording-le-contract-silent"] / "rules.yml").read_text())
    rules3 = m3["groups"][0]["rules"]
    assert any(r.get("record") == "job_le:sli_request_duration_seconds_bucket:increase5m" for r in rules3)
    assert any(r.get("alert") == "SLISlowBurnHigh" for r in rules3)


def test_fixtures_metadata_matches_files():
    meta = json.loads((REPO_ROOT / "reports" / "fixtures.json").read_text(encoding="utf-8"))["fixtures"]
    by_slug = {m["slug"]: m for m in meta}
    for d in sorted(p for p in FIXTURES.iterdir() if p.is_dir()):
        rec = by_slug[d.name]
        test = yaml.safe_load((d / "test.yml").read_text())
        assert len(test["tests"][0]["input_series"]) == rec["input_series_count"]
        exp = test["tests"][0]["alert_rule_test"][0]["exp_alerts"]
        assert bool(exp) == rec["expected_firing"]
        readme = (d / "README.md").read_text()
        assert f"{rec['minimization_checks']} promtool checks" in readme


def test_synthetic_rule_yaml_files_parse_and_cover_patterns():
    files = sorted((REPO_ROOT / "rules" / "synthetic").glob("*.yml"))
    assert len(files) == 5
    exprs = []
    for f in files:
        doc = yaml.safe_load(f.read_text(encoding="utf-8"))
        assert "groups" in doc and doc["groups"]
        for group in doc["groups"]:
            for rule in group["rules"]:
                exprs.append(rule["expr"])
    joined = "\n".join(exprs)
    assert "http_request_duration_seconds_bucket" in joined
    assert "histogram_fraction" in joined
    import re

    assert re.search(r"\bor\b", joined)
    assert "job_le:sli_request_duration_seconds_bucket:increase5m" in joined
    assert "kube-prometheus" in (
        files[0].read_text(encoding="utf-8") + (REPO_ROOT / "rules" / "synthetic" / "availability-classic.yml").read_text(encoding="utf-8")
    ) or any("kube-prometheus" in f.read_text(encoding="utf-8") for f in files)
