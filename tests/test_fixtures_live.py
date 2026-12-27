from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.live

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURES = REPO_ROOT / "fixtures"


def _fixture_dirs():
    return sorted(p for p in FIXTURES.iterdir() if p.is_dir() and (p / "test.yml").is_file())


@pytest.mark.parametrize("fixture_dir", _fixture_dirs(), ids=lambda p: p.name)
def test_fixture_fails_with_expected_missing_or_unexpected_alert(fixture_dir, promtool, built_fixtures):
    by_slug = {f.slug: f for f in built_fixtures}
    fixture = by_slug[fixture_dir.name]
    proc = subprocess.run(
        [str(promtool), "test", "rules", "test.yml"],
        cwd=fixture_dir,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    output = proc.stdout + proc.stderr
    assert proc.returncode != 0
    assert "exp:" in output and "got:" in output
    if fixture.expected_firing and not fixture.buggy_firing:
        assert "got:[]" in output.replace(" ", "")
        assert "exp:[" in output.replace(" ", "")
    else:
        assert "exp:[]" in output.replace(" ", "")
        assert "got:[" in output.replace(" ", "")
    # The fixture's rule names and alertnames match its metadata.
    rules = yaml.safe_load((fixture_dir / "rules.yml").read_text())
    assert any(r.get("alert") == fixture.alertname for g in rules["groups"] for r in g["rules"])


def test_checked_in_fixtures_match_deterministic_generator(built_fixtures):
    import tempfile

    from bucket_shift.fixtures import write_fixtures

    checked = {p.name: p for p in _fixture_dirs()}
    assert set(checked) == {f.slug for f in built_fixtures}
    with tempfile.TemporaryDirectory(prefix="bucket-shift-fixtures-") as tmp:
        out = Path(tmp) / "fixtures"
        write_fixtures(built_fixtures, out)
        for slug, d in checked.items():
            for name in ("rules.yml", "test.yml", "README.md"):
                assert (d / name).read_text(encoding="utf-8") == (out / slug / name).read_text(encoding="utf-8"), (
                    slug,
                    name,
                )
