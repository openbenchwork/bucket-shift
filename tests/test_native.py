from __future__ import annotations

import math

import pytest

from bucket_shift.native import (
    NativeHistogram,
    classic_cumulative,
    encode_native,
    exponential_bucket_index,
    fmt_num,
    format_native,
)


def test_exponential_bucket_index_schema0_and_schema2():
    # schema 0: bucket i covers (2^(i-1), 2^i].
    assert exponential_bucket_index(0.25, 0) == -2
    assert exponential_bucket_index(0.5, 0) == -1
    assert exponential_bucket_index(1.0, 0) == 0
    assert exponential_bucket_index(4.0, 0) == 2
    # schema 2 has four buckets per doubling.
    assert exponential_bucket_index(1.0, 2) == 0
    assert exponential_bucket_index(1.1, 2) == 1
    assert exponential_bucket_index(2.0, 2) == 4


def test_encode_native_schema0_buckets_and_offset():
    # 0.25 -> index -2, 4.0 -> index 2; offset -2 spans indices -2..2.
    hist = encode_native([0.25, 0.25, 4.0], schema=0)
    assert hist.count == 3
    assert hist.sum == 4.5
    assert hist.offset == -2
    assert hist.buckets == (2.0, 0.0, 0.0, 0.0, 1.0)


def test_encode_native_zero_bucket_and_validation():
    hist = encode_native([0.0, 0.001, 0.01], schema=0, zero_bucket_width=0.005)
    assert hist.z_bucket == 2
    assert hist.z_bucket_w == 0.005
    assert hist.offset == -6  # 0.01 lies in (0.0078125, 0.015625] = (2^-7, 2^-6]
    assert hist.buckets == (1.0,)
    with pytest.raises(ValueError):
        encode_native([-1.0])
    with pytest.raises(ValueError):
        encode_native([1.0], schema=42)
    with pytest.raises(ValueError):
        encode_native([1.0], schema=-53)
    with pytest.raises(ValueError):
        encode_native([1.0], schema=-53, custom_values=[1.0, 0.5])
    with pytest.raises(ValueError):
        encode_native([math.nan])


def test_encode_native_nhcb_has_implicit_inf_bucket_and_custom_values():
    hist = encode_native([0.1, 0.2, 0.3, 5.0], schema=-53, custom_values=[0.1, 0.2, 0.25])
    # buckets: (-inf, 0.1], (0.1, 0.2], (0.2, 0.25], (0.25, +inf)
    assert len(hist.buckets) == 4
    assert hist.buckets == (1.0, 1.0, 0.0, 2.0)
    assert hist.custom_values == (0.1, 0.2, 0.25)
    assert hist.sum == 5.6
    assert "custom_values:[0.1 0.2 0.25]" in format_native(hist)
    assert "buckets:[1 1 0 2]" in format_native(hist)


def test_format_native_is_deterministic_and_parseable_shape():
    hist = encode_native([0.25, 4.0], schema=0)
    text = format_native(hist)
    assert text.startswith("{{schema:0 ")
    assert "count:2" in text
    assert "sum:4.25" in text
    assert "buckets:[1 0 0 0 1]" in text
    assert "offset:-2" in text
    assert format_native(hist) == text
    assert fmt_num(3.0) == "3"
    assert fmt_num(float("inf")) == "+Inf"
    assert fmt_num(float("nan")) == "NaN"
    assert fmt_num(-float("inf")) == "-Inf"


def test_classic_cumulative_matches_native_boundaries():
    obs = [0.25, 0.25, 4.0, 0.5, 2.0]
    cum, count, total = classic_cumulative(obs, [0.25, 0.5, 1.0, 2.0, 4.0, 8.0])
    assert cum == [2.0, 3.0, 3.0, 4.0, 5.0, 5.0]
    assert count == 5
    assert total == 7.0
    hist = encode_native(obs, schema=0)
    # Native total bucket count equals classic +Inf bucket count.
    assert sum(hist.buckets) + hist.z_bucket == count
    with pytest.raises(ValueError):
        classic_cumulative(obs, [0.5, 0.25])
    with pytest.raises(ValueError):
        classic_cumulative(obs, [0.0, 1.0])


def test_native_dataclass_defaults():
    h = NativeHistogram(schema=0, count=0, sum=0)
    assert format_native(h) == "{{schema:0 sum:0 count:0}}"
