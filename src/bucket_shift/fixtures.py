"""Standalone minimized promtool regression fixtures for each failure mechanism.

Every fixture is a self-contained directory with ``rules.yml``, ``test.yml``, and
``README.md``. ``test.yml`` encodes the *correct* expected alert state, so running
``promtool test rules test.yml`` fails against the buggy rule and prints the
actual output. Input series are greedily minimized (unneeded series removed)
while the failure remains reproducible and the witness probes stay intact.
"""

from __future__ import annotations

import math
import shutil
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .populations import ReplicaSpec, generate_population
from .promtool import evaluate_probes
from .scenarios import SeriesSpec, build_input_series
from .suite import METRIC, SLI_METRIC

FAST = (0.25,)
SLOW = (4.0,)
BOUNDARIES = (0.125, 0.25, 0.5, 1.0, 2.0, 4.0, 8.0)


def _gt1(v: float) -> bool:
    return v > 1.0


def _lt099(v: float) -> bool:
    return v < 0.99


def _gt01(v: float) -> bool:
    return v > 0.1


@dataclass
class Fixture:
    slug: str
    title: str
    mechanism: str
    summary: str
    alertname: str
    severity: str
    rules: list[dict]
    input_series: list[SeriesSpec]
    eval_time: str
    scenario: str
    expected_firing: bool
    buggy_firing: bool
    bug_kind: str
    provenance: str
    expected_labels: dict[str, str] = field(default_factory=dict)
    expected_summary: str = ""
    recording_rules: dict[str, str] = field(default_factory=dict)
    witnesses: list[tuple[str, str, bool]] = field(default_factory=list)
    fires: Callable[[float], bool] = _gt1
    notes: str = ""
    checks: int = 0


def _alert(name: str, expr: str, summary: str, severity: str = "warning") -> dict:
    return {
        "alert": name,
        "expr": expr,
        "labels": {"severity": severity},
        "annotations": {"summary": summary},
    }


def _evaluate_state(fixture: Fixture, series: list[SeriesSpec], promtool=None) -> tuple[bool, list[tuple[bool, bool]]]:
    """Return (buggy_firing, [(witness_present, witness_firing), ...])."""
    probes = {"__bug__": fixture.rules[-1]["expr"]}
    for i, (_, expr, _) in enumerate(fixture.witnesses):
        probes[f"__w{i}__"] = expr
    res = evaluate_probes(
        series,
        probes,
        eval_time=fixture.eval_time,
        interval="1m",
        recording_rules=fixture.recording_rules or None,
        promtool=promtool,
    )
    buggy = bool(res.probes.get("__bug__"))
    witness_states: list[tuple[bool, bool]] = []
    for i, (_, _, expected) in enumerate(fixture.witnesses):
        samples = res.probes.get(f"__w{i}__", [])
        if not samples:
            witness_states.append((False, False))
            continue
        finite_values = [s.value for s in samples if math.isfinite(s.value)]
        if len(finite_values) != len(samples):
            witness_states.append((False, False))
            continue
        firing = any(fixture.fires(v) for v in finite_values)
        witness_states.append((True, firing == expected))
    return buggy, witness_states


def _reproduce_bug(fixture: Fixture, series: list[SeriesSpec], promtool=None) -> bool:
    try:
        buggy, witness_states = _evaluate_state(fixture, series, promtool)
    except Exception:
        return False
    if buggy != fixture.buggy_firing:
        return False
    if any(not (present and ok) for present, ok in witness_states):
        return False
    return True


def minimize_series(fixture: Fixture, *, promtool=None) -> tuple[list[SeriesSpec], int]:
    """Greedy 1-minimal series set: drop any input series whose removal loses the bug."""
    current = list(fixture.input_series)
    if not _reproduce_bug(fixture, current, promtool):
        raise RuntimeError(f"fixture {fixture.slug}: bug does not reproduce before minimization")
    checks = 1
    changed = True
    while changed:
        changed = False
        for idx in range(len(current) - 1, -1, -1):
            candidate = current[:idx] + current[idx + 1 :]
            checks += 1
            if _reproduce_bug(fixture, candidate, promtool):
                current = candidate
                changed = True
    return current, checks


def _test_yaml(fixture: Fixture) -> dict:
    exp_alerts = []
    if fixture.expected_firing:
        labels = dict(fixture.expected_labels)
        labels["severity"] = fixture.severity
        exp_alerts.append(
            {
                "exp_labels": labels,
                "exp_annotations": {"summary": fixture.expected_summary},
            }
        )
    return {
        "rule_files": ["rules.yml"],
        "evaluation_interval": "1m",
        "tests": [
            {
                "interval": "1m",
                "input_series": [{"series": s.series, "values": s.values_str()} for s in fixture.input_series],
                "alert_rule_test": [
                    {
                        "eval_time": fixture.eval_time,
                        "alertname": fixture.alertname,
                        "exp_alerts": exp_alerts,
                    }
                ],
            }
        ],
    }


def _rules_yaml(fixture: Fixture) -> dict:
    return {"groups": [{"name": f"bucket-shift-{fixture.slug}", "rules": fixture.rules}]}


def _readme(fixture: Fixture) -> str:
    state = "firing" if fixture.expected_firing else "not firing"
    buggy = "fires" if fixture.buggy_firing else "does not fire (or yields no data)"
    witness_lines = "\n".join(f"- `{name}`: expected {'firing' if exp else 'quiet'}" for name, _, exp in fixture.witnesses)
    return f"""# {fixture.slug}

**{fixture.title}**

- Mechanism: `{fixture.mechanism}` ({fixture.bug_kind})
- Scenario: `{fixture.scenario}`, eval_time `{fixture.eval_time}`
- Expected (ground truth): alert **{state}**
- Buggy migrated rule: {buggy}
- Input minimization: {len(fixture.input_series)} input series retained after {fixture.checks} promtool checks (1-minimal under the witness conditions below)

Witness probes that must keep behaving while series are removed:
{witness_lines}

## Run

```sh
promtool test rules test.yml
```

`test.yml` asserts the correct expected state, so it **fails** on the pinned
promtool version and shows the actual alert state. See `reports/findings.md` for
the full matrix and methodology.

## Notes

{fixture.summary}

{fixture.notes}

Provenance: {fixture.provenance}
"""


def build_fixtures(*, promtool=None) -> list[Fixture]:
    fixtures: list[Fixture] = []

    # ---- M1a: or-shadow false negative on quantile alert ----
    classic_q = f'histogram_quantile(0.95, sum by (le, job) (rate({METRIC}_bucket{{job="api"}}[5m])))'
    native_q = f'histogram_quantile(0.95, sum by (job) (rate({METRIC}{{job="api"}}[5m])))'
    pop = generate_population(
        METRIC,
        [
            ReplicaSpec("c", "classic", {"job": "api"}, fast_count=1, slow_count=0, fast_values=FAST, slow_values=SLOW),
            ReplicaSpec("n", "native", {"job": "api"}, fast_count=0, slow_count=1, fast_values=FAST, slow_values=SLOW),
        ],
        seed=1,
        intervals=3,
    )
    fixtures.append(
        Fixture(
            slug="m1-or-shadow-quantile-false-negative",
            title="or-fallback p95 alert silently ignores the slow native replica during partial rollout",
            mechanism="M1_or_precedence_shadowing",
            summary=(
                "With one classic replica (fast, 0.25s) and one native-only replica (slow, 4.0s), the combined "
                'p95 is 4.0s and the alert should fire. The `or` fallback keeps the classic result for {job="api"} '
                "because both branches emit the same label set, so the recorded quantile is ~0.24s and the alert "
                "never fires."
            ),
            alertname="APIHighLatencyP95",
            severity="warning",
            rules=[_alert("APIHighLatencyP95", f"(({classic_q}) or ({native_q})) > 1", "p95 latency above 1s")],
            input_series=build_input_series(pop, "partial_rollout"),
            eval_time="2m",
            scenario="partial_rollout",
            expected_firing=True,
            buggy_firing=False,
            bug_kind="false_negative",
            expected_labels={"job": "api"},
            expected_summary="p95 latency above 1s",
            witnesses=[
                ("classic branch alone", classic_q, False),
                ("native branch alone", native_q, True),
            ],
            fires=_gt1,
            provenance="synthetic migration pattern from Prometheus #17419 (`A or B`); no public rule text copied",
            notes="Minimal population: 1 fast request/interval on the classic replica, 1 slow request/interval on the native replica.",
        )
    )

    # ---- M1b: or-shadow false positive ----
    pop = generate_population(
        METRIC,
        [
            ReplicaSpec(
                "c",
                "classic",
                {"job": "api"},
                fast_count=14,
                slow_count=1,
                fast_values=FAST,
                slow_values=SLOW,
            ),
            ReplicaSpec("n", "native", {"job": "api"}, fast_count=5, slow_count=0, fast_values=FAST, slow_values=SLOW),
        ],
        seed=1,
        intervals=3,
    )
    fixtures.append(
        Fixture(
            slug="m1-or-shadow-quantile-false-positive",
            title="or-fallback p95 alert fires on a slow classic minority while combined fleet p95 is fast",
            mechanism="M1_or_precedence_shadowing",
            summary=(
                "The classic replica serves 14 fast and 1 slow request per interval (6.7% slow, so its own p95 is "
                "above 1s). The native replica serves 5 fast requests per interval. Combined, only 1 of 20 requests "
                "is slow (5%), so the true p95 is fast (0.25s) and the alert should stay quiet. The `or` fallback "
                "reports the classic-only p95 (~2.5s) and fires falsely."
            ),
            alertname="APIHighLatencyP95",
            severity="warning",
            rules=[_alert("APIHighLatencyP95", f"(({classic_q}) or ({native_q})) > 1", "p95 latency above 1s")],
            input_series=build_input_series(pop, "partial_rollout"),
            eval_time="2m",
            scenario="partial_rollout",
            expected_firing=False,
            buggy_firing=True,
            bug_kind="false_positive",
            expected_labels={"job": "api"},
            expected_summary="p95 latency above 1s",
            witnesses=[
                ("classic branch alone", classic_q, True),
                ("native branch alone", native_q, False),
            ],
            fires=_gt1,
            provenance="synthetic migration pattern from Prometheus #17419 (`A or B`); no public rule text copied",
        )
    )

    # ---- M1c: or-shadow on bucket-ratio SLI ----
    classic_r = f'(sum by (job) (rate({METRIC}_bucket{{job="api", le="0.5"}}[5m]))) / (sum by (job) (rate({METRIC}_count{{job="api"}}[5m])))'
    native_r = f'histogram_fraction(0, 0.5, sum by (job) (rate({METRIC}{{job="api"}}[5m])))'
    pop = generate_population(
        METRIC,
        [
            ReplicaSpec("c", "classic", {"job": "api"}, fast_count=1, slow_count=0, fast_values=FAST, slow_values=SLOW),
            ReplicaSpec("n", "native", {"job": "api"}, fast_count=0, slow_count=1, fast_values=FAST, slow_values=SLOW),
        ],
        seed=1,
        intervals=3,
    )
    fixtures.append(
        Fixture(
            slug="m1-or-shadow-ratio-false-negative",
            title="or-fallback fast-fraction SLI keeps the classic-only ratio of 1.0 and misses the slow native replica",
            mechanism="M1_or_precedence_shadowing",
            summary=(
                'Classic bucket ratio (`le="0.5"` fast bucket / `_count`) returns 1.0 from the fast classic replica; '
                "the native `histogram_fraction(0, 0.5, ...)` branch returns 0.0 from the slow native replica. "
                "The true combined fast fraction is 0.5, so the alert should fire; the `or` fallback keeps 1.0 and "
                "does not fire."
            ),
            alertname="APIFastFractionLow",
            severity="warning",
            rules=[
                _alert(
                    "APIFastFractionLow",
                    f"(({classic_r}) or ({native_r})) < 0.99",
                    "fast request fraction below 0.99",
                )
            ],
            input_series=build_input_series(pop, "partial_rollout"),
            eval_time="2m",
            scenario="partial_rollout",
            expected_firing=True,
            buggy_firing=False,
            bug_kind="false_negative",
            expected_labels={"job": "api"},
            expected_summary="fast request fraction below 0.99",
            witnesses=[
                ("classic ratio alone", classic_r, False),
                ("native fraction alone", native_r, True),
            ],
            fires=_lt099,
            provenance="synthetic SLI pattern; `histogram_fraction` rewrite follows Prometheus #17419 comment mapping",
        )
    )

    # ---- M2: hybrid classic bucket / native count ratio ----
    hybrid = f'(sum by (job) (rate({METRIC}_bucket{{job="api", le="0.5"}}[5m]))) / histogram_count(sum by (job) (rate({METRIC}{{job="api"}}[5m])))'
    pop = generate_population(
        METRIC,
        [
            ReplicaSpec("c", "classic", {"job": "api"}, fast_count=1, slow_count=0, fast_values=FAST, slow_values=SLOW),
            ReplicaSpec("n", "native", {"job": "api"}, fast_count=2, slow_count=0, fast_values=FAST, slow_values=SLOW),
        ],
        seed=1,
        intervals=3,
    )
    fixtures.append(
        Fixture(
            slug="m2-hybrid-ratio-all-fast-false-positive",
            title="hybrid classic-bucket / native-count ratio fires on all-fast traffic during partial rollout",
            mechanism="M2_cross_type_denominator_mismatch",
            summary=(
                "Every request is fast (0.25s), so the true fast fraction is 1.0 and the alert should not fire. "
                "The numerator reads the classic bucket (1 request/interval on the classic replica); the "
                "denominator uses `histogram_count(rate(metric[5m]))`, which only sees the native replica "
                "(2 requests/interval). The ratio is 0.5 and the alert fires falsely."
            ),
            alertname="APIFastFractionLow",
            severity="warning",
            rules=[_alert("APIFastFractionLow", f"{hybrid} < 0.99", "fast request fraction below 0.99")],
            input_series=build_input_series(pop, "partial_rollout"),
            eval_time="2m",
            scenario="partial_rollout",
            expected_firing=False,
            buggy_firing=True,
            bug_kind="false_positive",
            expected_labels={"job": "api"},
            expected_summary="fast request fraction below 0.99",
            witnesses=[
                ("native fraction alone", native_r, False),
                ("classic ratio alone", classic_r, False),
            ],
            fires=_lt099,
            provenance="synthetic SLI pattern using the classic-count -> histogram_count mapping from Prometheus #17419 discussion",
        )
    )

    # ---- M3a: recording rule contract break, silent ----
    rec_name = "job_le:sli_request_duration_seconds_bucket:increase5m"
    fast_term = f'sum by (job) ({rec_name}{{le="1"}})'
    total_term = f'sum by (job) ({rec_name}{{le="+Inf"}})'
    native_count = f"histogram_count(sum by (job) ({rec_name}))"
    native_rec_expr = f'sum by (job) (increase({SLI_METRIC}{{job="sli"}}[5m]))'
    raw_slow_share = f'1 - histogram_fraction(0, 1, sum by (job) (increase({SLI_METRIC}{{job="sli"}}[5m])))'
    native_rec_rule = {"record": rec_name, "expr": native_rec_expr}
    unchanged_expr = f"(1 - ({fast_term} / {total_term})) > 0.1"
    pop = generate_population(
        SLI_METRIC,
        [ReplicaSpec("r", "native", {"job": "sli"}, fast_count=0, slow_count=1, fast_values=FAST, slow_values=SLOW)],
        seed=1,
        intervals=3,
    )
    fixtures.append(
        Fixture(
            slug="m3-recording-le-contract-silent",
            title="recording rule migrated to native under the same name leaves downstream le-selector alert with no data",
            mechanism="M3_recording_rule_le_contract",
            summary=(
                "The bucket recording rule `job_le:sli_request_duration_seconds_bucket:increase5m` is migrated to "
                'emit a native histogram under the same rule name. The downstream alert still selects `{le="1"}` '
                'and `{le="+Inf"}` from it. With a slow fleet (true slow share 1.0) the downstream selector matches '
                "nothing and the alert silently disappears."
            ),
            alertname="SLISlowBurnHigh",
            severity="critical",
            rules=[
                native_rec_rule,
                _alert("SLISlowBurnHigh", unchanged_expr, "slow request share above 0.1", severity="critical"),
            ],
            input_series=build_input_series(pop, "all_native"),
            eval_time="2m",
            scenario="all_native",
            expected_firing=True,
            buggy_firing=False,
            bug_kind="false_negative",
            expected_labels={"job": "sli"},
            expected_summary="slow request share above 0.1",
            recording_rules={rec_name: native_rec_expr},
            witnesses=[("raw native slow share", raw_slow_share, True)],
            fires=_gt01,
            provenance=(
                "recording-rule contract pattern adapted from kube-prometheus control-plane "
                "`cluster_verb_scope_le:apiserver_request_sli_duration_seconds_bucket:increase1h` and "
                "`apiserver_request:availability30d` (Apache-2.0, pinned commit 54a4658...); simplified 5m windows"
            ),
        )
    )

    # ---- M3b: recording rule contract break, zero fallback ----
    partial_expr = f"(1 - (({fast_term} or (0 * {native_count})) / {native_count})) > 0.1"
    pop = generate_population(
        SLI_METRIC,
        [ReplicaSpec("r", "native", {"job": "sli"}, fast_count=1, slow_count=0, fast_values=FAST, slow_values=SLOW)],
        seed=1,
        intervals=3,
    )
    fixtures.append(
        Fixture(
            slug="m3-recording-le-contract-zero-fallback",
            title="partially updated downstream rule with zero fallback turns missing le-labelled fast bucket into 100% slow",
            mechanism="M3_recording_rule_le_contract",
            summary=(
                "The upstream recording rule is native. A partially updated downstream alert gets the total via "
                '`histogram_count` but keeps the fast bucket as `sum(...{le="1"}) or 0*histogram_count(...)`. '
                "All requests are fast (0.25s), so the true slow share is 0.0, yet the missing `le` selector falls "
                "back to zero fast requests and the alert fires with slow share 1.0."
            ),
            alertname="SLISlowBurnHigh",
            severity="critical",
            rules=[
                native_rec_rule,
                _alert("SLISlowBurnHigh", partial_expr, "slow request share above 0.1", severity="critical"),
            ],
            input_series=build_input_series(pop, "all_native"),
            eval_time="2m",
            scenario="all_native",
            expected_firing=False,
            buggy_firing=True,
            bug_kind="false_positive",
            expected_labels={"job": "sli"},
            expected_summary="slow request share above 0.1",
            recording_rules={rec_name: native_rec_expr},
            witnesses=[("raw native slow share", raw_slow_share, False)],
            fires=_gt01,
            provenance=(
                "recording-rule contract pattern adapted from kube-prometheus control-plane apiserver SLI rules "
                "(Apache-2.0, pinned commit 54a4658...); the `or` zero fallback illustrates a partial downstream rewrite"
            ),
        )
    )

    # ---- M4: stale tail shadowing ----
    pop = generate_population(
        METRIC,
        [
            ReplicaSpec(
                "r",
                "native",
                {"job": "api"},
                fast_count=1,
                slow_count=0,
                fast_values=FAST,
                slow_values=SLOW,
                switch_interval=2,
                post_fast_count=0,
                post_slow_count=1,
            )
        ],
        seed=1,
        intervals=4,
    )
    fixtures.append(
        Fixture(
            slug="m4-stale-tail-shadow",
            title="stale classic series keep an or-fallback alert pinned to pre-migration fast samples for minutes",
            mechanism="M4_stale_tail_shadowing",
            summary=(
                "The replica serves fast requests (0.25s) at t=0,1m and migrates at t=2m: its classic series is "
                "marked stale at t=2m and a native histogram starts emitting slow requests (4.0s) from t=2m. At "
                "t=3m the true (native) p95 is slow and the alert should fire. Because range selectors ignore stale "
                "markers, `rate(metric_bucket[5m])` still sees the t=0,1m classic samples, the classic branch still "
                "produces a fast p95, and `or` shadows the native branch."
            ),
            alertname="APIHighLatencyP95",
            severity="warning",
            rules=[_alert("APIHighLatencyP95", f"(({classic_q}) or ({native_q})) > 1", "p95 latency above 1s")],
            input_series=build_input_series(pop, "stale_switch"),
            eval_time="3m",
            scenario="stale_switch",
            expected_firing=True,
            buggy_firing=False,
            bug_kind="false_negative",
            expected_labels={"job": "api"},
            expected_summary="p95 latency above 1s",
            witnesses=[
                ("classic stale tail alone", classic_q, False),
                ("native post-migration alone", native_q, True),
            ],
            fires=_gt1,
            provenance="synthetic stale-marker scenario; PromQL range-selector and stale-marker semantics verified against promtool v3.17.0",
            notes="Once the pre-migration samples leave the 5m window the fallback recovers (see M4 case rows at 9m).",
        )
    )

    # ---- M5: topk ignores native histograms ----
    topk_expr = f'histogram_quantile(0.99, sum by (job) (topk by (job, operation_type) (1, rate({METRIC}{{job="api"}}[5m])))) > 1'
    flat_expr = f'histogram_quantile(0.99, sum by (job) (rate({METRIC}{{job="api"}}[5m])))'
    pop = generate_population(
        METRIC,
        [ReplicaSpec("r", "native", {"job": "api"}, fast_count=0, slow_count=1, fast_values=FAST, slow_values=SLOW)],
        seed=1,
        intervals=3,
    )
    fixtures.append(
        Fixture(
            slug="m5-topk-ignores-histograms",
            title="naive suffix-drop rewrite of a topk-wrapped histogram expression returns no data, silently disabling the alert",
            mechanism="M5_topk_ignores_histograms",
            summary=(
                "A kubelet-style alert wraps `rate(metric[5m])` in `topk by (...) (1, ...)` before "
                "`histogram_quantile`. After mechanically dropping the `_bucket` suffix the input to `topk` is a "
                "native histogram. In Prometheus 3.17.0 `topk`/`bottomk` silently ignore histogram samples, so the "
                "alert expression yields no samples even though the post-migration p99 is 4.0s and the alert should fire."
            ),
            alertname="APIStartupLatencyHigh",
            severity="warning",
            rules=[_alert("APIStartupLatencyHigh", topk_expr, "p99 latency above 1s")],
            input_series=build_input_series(pop, "all_native"),
            eval_time="2m",
            scenario="all_native",
            expected_firing=True,
            buggy_firing=False,
            bug_kind="false_negative",
            expected_labels={"job": "api"},
            expected_summary="p99 latency above 1s",
            witnesses=[("same query without topk", flat_expr, True)],
            fires=_gt1,
            provenance=(
                "modeled on kube-prometheus `KubeletPodStartUpLatencyHigh` (Apache-2.0, pinned commit 54a4658...), "
                "which wraps kubelet_pod_worker_duration_seconds_bucket in topk by (cluster, instance, le, operation_type)"
            ),
        )
    )

    for fixture in fixtures:
        fixture.input_series, fixture.checks = minimize_series(fixture, promtool=promtool)
    return fixtures


def write_fixtures(fixtures: list[Fixture], out_dir: Path) -> list[dict]:
    """Write fixtures to ``out_dir/<slug>/`` and return metadata records."""
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    records = []
    for fixture in fixtures:
        d = out_dir / fixture.slug
        d.mkdir(parents=True)
        (d / "rules.yml").write_text(yaml.safe_dump(_rules_yaml(fixture), sort_keys=False, width=120), encoding="utf-8")
        (d / "test.yml").write_text(yaml.safe_dump(_test_yaml(fixture), sort_keys=False, width=120), encoding="utf-8")
        (d / "README.md").write_text(_readme(fixture), encoding="utf-8")
        records.append(
            {
                "slug": fixture.slug,
                "title": fixture.title,
                "mechanism": fixture.mechanism,
                "bug_kind": fixture.bug_kind,
                "scenario": fixture.scenario,
                "eval_time": fixture.eval_time,
                "alertname": fixture.alertname,
                "expected_firing": fixture.expected_firing,
                "buggy_firing": fixture.buggy_firing,
                "input_series_count": len(fixture.input_series),
                "minimization_checks": fixture.checks,
                "provenance": fixture.provenance,
                "files": [f"fixtures/{fixture.slug}/{p}" for p in ("rules.yml", "test.yml", "README.md")],
            }
        )
    return records


def find_fixture_dirs(fixtures_root: Path) -> list[Path]:
    if not fixtures_root.is_dir():
        return []
    return sorted(p for p in fixtures_root.iterdir() if p.is_dir() and (p / "rules.yml").is_file() and (p / "test.yml").is_file())
