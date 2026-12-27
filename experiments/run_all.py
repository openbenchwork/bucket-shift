#!/usr/bin/env python3
"""Regenerate checked-in fixtures and reports deterministically.

Usage: uv run python experiments/run_all.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from bucket_shift.report import generate_all  # noqa: E402


def main() -> int:
    summary = generate_all(
        reports_dir=ROOT / "reports",
        fixtures_dir=ROOT / "fixtures",
    )
    print(
        "regenerated reports/ and fixtures/: "
        f"{summary['corpus']['unique_histogram_expressions']} unique histogram rules, "
        f"{summary['synthetic']['combos']} synthetic combos, "
        f"{summary['controls']['passed']}/{summary['controls']['total']} controls passed, "
        f"{summary['fixtures']['count']} fixtures fail as expected."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
