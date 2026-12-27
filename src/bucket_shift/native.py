"""Native and classic histogram encoders for Prometheus histogram observations.

The encoding follows the Prometheus native histogram data model:

* Exponential schema ``s`` has bucket index ``i`` covering
  ``(2^((i-1)/2^s), 2^(i/2^s)]``.
* Schema ``-53`` is the custom-bucket schema ("NHCB"). ``custom_values`` are the
  finite upper bounds, in ascending order. The ``buckets`` list has one entry
  per finite bound plus a final implicit ``+Inf`` bucket, so
  ``len(buckets) == len(custom_values) + 1`` (matching Prometheus' unit-test
  notation, e.g. ``custom_values:[0.1 0.2] buckets:[100 90 60]``).

Only non-negative observations (latencies) are supported.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class NativeHistogram:
    schema: int
    count: float
    sum: float
    z_bucket: float = 0.0
    z_bucket_w: float = 0.0
    buckets: tuple[float, ...] = ()
    offset: int = 0
    custom_values: tuple[float, ...] = ()
    counter_reset_hint: str = "unknown"


def fmt_num(value: float) -> str:
    """Format a number for promtool unit-test '' notation deterministically."""
    if isinstance(value, bool):  # pragma: no cover - defensive
        raise TypeError("bool is not a number here")
    if math.isnan(value):
        return "NaN"
    if math.isinf(value):
        return "+Inf" if value > 0 else "-Inf"
    if float(value).is_integer() and abs(value) < 1e15:
        return str(int(value))
    return f"{value:.12g}"


def _check_schema(schema: int) -> None:
    if schema != -53 and not (-4 <= schema <= 8):
        raise ValueError(f"unsupported native histogram schema: {schema}")


def exponential_bucket_index(value: float, schema: int) -> int:
    """Return the positive bucket index whose upper bound is the smallest >= value."""
    if value <= 0:
        raise ValueError("exponential bucket index only defined for positive values")
    growth = 2.0**schema
    idx = math.ceil(math.log2(value) * growth)
    # Guard against floating point rounding at exact power-of-two boundaries.
    while value > 2.0 ** (idx / growth):
        idx += 1
    while idx > 0 and value <= 2.0 ** ((idx - 1) / growth):
        idx -= 1
    return idx


def encode_native(
    observations: Iterable[float],
    *,
    schema: int = 0,
    custom_values: Sequence[float] | None = None,
    zero_bucket_width: float = 0.0,
) -> NativeHistogram:
    """Encode observations into a native histogram (exponential or NHCB schema)."""
    _check_schema(schema)
    obs = [float(x) for x in observations]
    for x in obs:
        if math.isnan(x) or math.isinf(x):
            raise ValueError("observations must be finite")
        if x < 0:
            raise ValueError("only non-negative observations are supported")

    count = float(len(obs))
    total = float(sum(obs))

    if schema == -53:
        if not custom_values:
            raise ValueError("schema -53 requires non-empty custom_values")
        bounds = [float(b) for b in custom_values]
        if any(b <= 0 or math.isinf(b) or math.isnan(b) for b in bounds):
            raise ValueError("custom_values must be finite positive numbers")
        if any(b2 <= b1 for b1, b2 in zip(bounds, bounds[1:], strict=False)):
            raise ValueError("custom_values must be strictly ascending")
        buckets = [0.0] * (len(bounds) + 1)
        for x in obs:
            for i, bound in enumerate(bounds):
                if x <= bound:
                    buckets[i] += 1
                    break
            else:
                # Observations above the last finite bound live in the +Inf bucket.
                buckets[-1] += 1
        return NativeHistogram(
            schema=-53,
            count=count,
            sum=total,
            buckets=tuple(buckets),
            custom_values=tuple(bounds),
        )

    if zero_bucket_width < 0:
        raise ValueError("zero_bucket_width must be non-negative")
    z_bucket = 0.0
    positive: list[float] = []
    for x in obs:
        if x == 0 or (zero_bucket_width > 0 and x <= zero_bucket_width):
            z_bucket += 1
        else:
            positive.append(x)

    if not positive:
        return NativeHistogram(
            schema=schema,
            count=count,
            sum=total,
            z_bucket=z_bucket,
            z_bucket_w=zero_bucket_width,
        )

    indices = [exponential_bucket_index(x, schema) for x in positive]
    offset = min(indices)
    max_idx = max(indices)
    buckets = [0.0] * (max_idx - offset + 1)
    for idx in indices:
        buckets[idx - offset] += 1
    return NativeHistogram(
        schema=schema,
        count=count,
        sum=total,
        z_bucket=z_bucket,
        z_bucket_w=zero_bucket_width,
        buckets=tuple(buckets),
        offset=offset,
    )


def format_native(hist: NativeHistogram) -> str:
    """Render a native histogram in promtool's unit-test input notation."""
    parts = [f"schema:{hist.schema}", f"sum:{fmt_num(hist.sum)}", f"count:{fmt_num(hist.count)}"]
    if hist.schema == -53:
        parts.append("custom_values:[" + " ".join(fmt_num(v) for v in hist.custom_values) + "]")
        parts.append("buckets:[" + " ".join(fmt_num(v) for v in hist.buckets) + "]")
        return "{{" + " ".join(parts) + "}}"
    if hist.z_bucket or hist.z_bucket_w:
        parts.append(f"z_bucket:{fmt_num(hist.z_bucket)}")
        parts.append(f"z_bucket_w:{fmt_num(hist.z_bucket_w)}")
    if hist.buckets:
        parts.append("buckets:[" + " ".join(fmt_num(v) for v in hist.buckets) + "]")
        parts.append(f"offset:{hist.offset}")
    if hist.counter_reset_hint != "unknown":
        parts.append(f"counter_reset_hint:{hist.counter_reset_hint}")
    return "{{" + " ".join(parts) + "}}"


def classic_cumulative(observations: Iterable[float], boundaries: Sequence[float]) -> tuple[list[float], float, float]:
    """Return (cumulative counts per finite le boundary, count, sum)."""
    obs = [float(x) for x in observations]
    bounds = [float(b) for b in boundaries]
    for b in bounds:
        if math.isnan(b) or b <= 0:
            raise ValueError(f"invalid classic bucket boundary: {b}")
    if any(b2 <= b1 for b1, b2 in zip(bounds, bounds[1:], strict=False)):
        raise ValueError("classic boundaries must be strictly ascending")
    cumulative = [float(sum(1 for x in obs if x <= b)) for b in bounds]
    return cumulative, float(len(obs)), float(sum(obs))
