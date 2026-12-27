from __future__ import annotations

import math
import os

import pytest

from bucket_shift.promtool import (
    PROMETHEUS_SHA256,
    PROMETHEUS_URL,
    PROMTOOL_VERSION,
    PromtoolError,
    cached_promtool_path,
    find_promtool,
    parse_failures,
    parse_got_samples,
)


def test_pinned_constants():
    assert PROMTOOL_VERSION == "3.17.0"
    assert "v3.17.0" in PROMETHEUS_URL
    assert len(PROMETHEUS_SHA256) == 64
    assert cached_promtool_path().name == "promtool"
    assert "prometheus-3.17.0" in str(cached_promtool_path())


def test_parse_got_samples_multiple_values_and_labels():
    text = '{__name__="probe", instance="a", job="api"} 5E-01, {__name__="probe", job="api", le="+Inf"} 1.5e+02, {} NaN, {} +Inf, {} -Inf'
    samples = parse_got_samples(text)
    assert len(samples) == 5
    assert samples[0].labels == {"__name__": "probe", "instance": "a", "job": "api"}
    assert samples[0].value == pytest.approx(0.5)
    assert samples[1].value == pytest.approx(150.0)
    assert math.isnan(samples[2].value)
    assert samples[3].value == float("inf")
    assert samples[4].value == float("-inf")
    assert parse_got_samples("nil") == []
    assert parse_got_samples("") == []


def test_parse_got_samples_escaped_labels_and_errors():
    samples = parse_got_samples(r'{} 1, {a="x\"y", b="c\\d"} 2')
    assert samples[1].labels == {"a": 'x"y', "b": "c\\d"}
    with pytest.raises(PromtoolError):
        parse_got_samples("garbage not a sample")


def test_parse_failures_multiple_blocks_and_missing_got():
    output = """Processing test file: test.yml
  FAILED:
    expr: "probe_a", time: 10m,
        exp: nil
        got: {__name__="probe_a", job="api"} 1E+00

    expr: "probe_b", time: 10m,
        exp: nil
        got: {job="api"} NaN

    expr: "probe_c", time: 10m,
        exp: nil
        got: {}

SUCCESS: 3 tests
"""
    parsed = parse_failures(output)
    assert set(parsed) == {"probe_a", "probe_b", "probe_c"}
    assert parsed["probe_a"][0].value == 1.0
    assert math.isnan(parsed["probe_b"][0].value)
    assert parsed["probe_c"] == []


def test_find_promtool_env_override(tmp_path, monkeypatch):
    fake = tmp_path / "fake-promtool"
    fake.write_text("#!/bin/sh\necho fake\n")
    fake.chmod(0o755)
    monkeypatch.setenv("BUCKET_SHIFT_PROMTOOL", str(fake))
    assert find_promtool() == fake
    monkeypatch.setenv("BUCKET_SHIFT_PROMTOOL", str(tmp_path / "missing"))
    with pytest.raises(PromtoolError):
        find_promtool()


def test_find_promtool_missing_mentions_install_command(monkeypatch, tmp_path):
    monkeypatch.delenv("BUCKET_SHIFT_PROMTOOL", raising=False)
    monkeypatch.setattr("bucket_shift.promtool.cached_promtool_path", lambda root=None: tmp_path / "nope")
    monkeypatch.setattr("shutil.which", lambda name: None)
    with pytest.raises(PromtoolError, match="install-promtool"):
        find_promtool()
    assert os.environ.get("PATH") is not None
