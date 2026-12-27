from __future__ import annotations

import json
from pathlib import Path

import pytest

from bucket_shift.promtool import PromtoolError, find_promtool

REPO_ROOT = Path(__file__).resolve().parents[1]
REPORTS = REPO_ROOT / "reports"
FIXTURES = REPO_ROOT / "fixtures"
CORPUS = REPO_ROOT / "corpus"


@pytest.fixture(scope="session")
def promtool():
    try:
        return find_promtool()
    except PromtoolError as exc:  # pragma: no cover - only when live tests run without promtool
        pytest.skip(str(exc))


@pytest.fixture(scope="session")
def summary():
    return json.loads((REPORTS / "summary.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="session")
def synthetic_run(promtool):
    from bucket_shift.suite import run_synthetic_suite

    return run_synthetic_suite(promtool=promtool)


@pytest.fixture(scope="session")
def control_run(promtool):
    from bucket_shift.suite import run_control_suite

    return run_control_suite(promtool=promtool)


@pytest.fixture(scope="session")
def corpus_run(promtool):
    from bucket_shift.corpus import histogram_rules, load_corpus
    from bucket_shift.corpus_run import run_corpus_rules

    return run_corpus_rules(histogram_rules(load_corpus()), promtool=promtool)


@pytest.fixture(scope="session")
def built_fixtures(promtool):
    from bucket_shift.fixtures import build_fixtures

    return build_fixtures(promtool=promtool)
