# Methodology

This document describes how `bucket-shift` v0.1.0 produces its evidence, what
the oracle does and does not prove, and how to reproduce or extend it.

## 1. Pinned execution environment

- **Oracle:** real `promtool` from the official Prometheus **v3.17.0** Linux amd64
  release tarball (`prometheus-3.17.0.linux-amd64.tar.gz`, sha256
  `9a73a05033c76ccec9dba2285eabdd897d347186908fa79417356f915fdb9427`), downloaded by
  `bucket-shift install-promtool` into `.runtime/tools/` (gitignored) and
  verified before use. `BUCKET_SHIFT_PROMTOOL` can point to another binary, but
  reports record the pinned version line.
- **Rule execution:** every evaluation writes temporary `rules.yml` (probe
  recording rules and optional recording-rule fixtures) and `test.yml` with
  `input_series` and `promql_expr_test` entries having deliberately empty
  `exp_samples`. promtool therefore prints the actual `got:` vector in its
  failure output; `promtool.parse_failures` extracts it. This gives a uniform
  float-output harness without needing a Prometheus server.
  - Empty result → no failure block (or `got: nil/{}`) → parsed as `[]`.
  - Multi-sample vectors, `NaN`, `+Inf`, `-Inf`, escaped label values are parsed.
  - Unparseable errors raise `PromtoolError` instead of being silently treated
    as empty.
- **Alert semantics in fixtures:** standalone fixtures contain real alerting rules
  and `alert_rule_test` with the *correct* expected alert state; running
  `promtool test rules test.yml` fails on the buggy rule and prints `exp:` vs
  `got:`.

## 2. Deterministic request populations

`populations.py` models a fleet as replicas; each replica contributes one batch
of latency observations per 1-minute scrape interval for 12 intervals (6–12
intervals in fixtures/corpus; 3–4 in minimized fixtures).

- A `ReplicaSpec` declares cohort (`classic` or `native`), labels, exact
  `fast_count` and `slow_count` per interval, and value pools. Optional
  `switch_interval` + `post_fast_count`/`post_slow_count` model a migration
  happening mid-test (used by `stale_switch`).
- Observations are sampled with `random.Random("bucket-shift:<seed>:<replica>:<interval>")`
  (deterministic across runs), shuffled, and emitted.
- Default synthetic grid: fast `0.25s`, slow `4.0s`, classic boundaries
  `(0.125, 0.25, 0.5, 1, 2, 4, 8)`, native schema 0 (exponential). All values sit
  on bucket boundaries, so classic and native bucket layouts coincide.
- Control suite uses pools `(0.125, 0.25, 0.5)` and `(2, 4, 8)` with homogeneous
  cohorts per seed to vary values while keeping decisions clear of thresholds.

### Encodings

- **Classic:** cumulative counter series `metric_bucket{...,le="<bound>"}`
  for every finite boundary **plus `le="+Inf"`**, `metric_count`, and `metric_sum`.
  The `+Inf` bucket series is required for `histogram_quantile`; omitting it was
  an early harness bug caught by promtool (`NaN` quantiles).
- **Native exponential:** bucket index `i` covers `(2^((i-1)/2^schema), 2^(i/2^schema)]`
  (verified empirically against v3.17.0: schema 0 bucket 0 is `(0.5, 1]`).
  Zero bucket, sum, count, offset, and zero-padded bucket spans are encoded;
  formatting uses `{{schema:... sum:... count:... buckets:[...] offset:...}}`.
- **Native NHCB (schema -53):** `custom_values` are finite ascending upper
  bounds; `buckets` has `len(custom_values) + 1` entries including the implicit
  `+Inf` bucket, matching Prometheus' unit-test notation
  (`custom_values:[0.1 0.2] buckets:[100 90 60]`). With NHCB bounds equal to the
  classic `le` set, `histogram_quantile` matches classic results to floating
  point error (~1e-14 in tests), isolating query semantics from interpolation.
- **Exponential vs classic:** schema 0/2 use geometric interpolation inside
  buckets while classic/NHCB use linear interpolation. In the NHCB-equivalence
  population (4 replicas, mixed fast/slow pools), p95 is 16.370 classic/NHCB vs
  19.953 schema 0 (~22% difference). The oracle therefore judges exponential
  runs by alert decision / threshold separation and reports values alongside;
  NHCB corpus controls require exact label-and-value match (relative tolerance
  1e-6).

## 3. Scenarios

| Scenario | Emission |
|---|---|
| `all_classic` | every replica emits classic series only |
| `all_native` | every replica emits native histograms only |
| `partial_rollout` | `classic` cohort → classic only; `native` cohort → native only |
| `partial_dual_export` | `classic` cohort → classic only; `native` cohort → both |
| `dual_export` | every replica emits both from the same observations |
| `stale_switch` | population has a `switch_interval`: classic cumulative samples until the switch, then one `stale` marker; native series are `_` until the switch, then cumulative from post-switch observations |

Counters are cumulative across intervals; `rate(x[5m])` runs at `eval_time`
(e.g. 10m for 12 intervals). In `stale_switch`, post-switch cumulative native
counters restart at zero (as a newly exposed native metric would).

## 4. Oracle

Ground truth is computed from the raw combined steady-state observations, not
from either encoding:

- `exact_quantile(obs, q)` = nearest-rank quantile (`ceil(q*n)`-th order statistic).
- `fraction_leq(obs, upper)` = share of observations ≤ upper.
- M3: `slow_share = 1 - fraction_leq(obs, 1s)`.
- M4: truth uses post-migration steady-state observations.

A case defines an alert rule (e.g. `p95 > 1s`, `fast_fraction < 0.99`,
`slow_share > 0.1`). For each combo (scenario, variant, eval_time) the observed
decision is `fire` if any finite returned value satisfies the alert predicate,
else `no_fire`, or `no_data` when promtool returns an empty vector. Verdicts:

- `match` — observed decision equals ground-truth decision (sample present).
- `decision_mismatch` — opposite decision.
- `silent_no_data` — empty vector while truth says fire.
- `no_data` — empty vector while truth says no-fire.

Combos are declared explicitly as `match`, `bug`, or `info`; the suite records
whether every declaration held (`expectation_failures == []`). Expected bugs are
also labelled `false_negative` or `false_positive` by truth vs observed.

### 100 safe controls

Ten seeds (alternating all-fast/all-slow homogeneous populations, pooled values)
× ten safe rule/scenario pairs: quantile and ratio rules, `classic`, `native_only`,
and `or_fallback` under `all_classic`, `all_native`, `dual_export`,
`partial_dual_export`, and `partial_rollout` (homogeneous cohorts make partial
rollout decisions equal to full-population truth). Every control must be a
present sample with `observed_decision == truth_decision`; any failure is a
false alarm. Result: 100/100.

## 5. Synthetic migration cases (8 cases, 58 combos)

| Case | Mechanism | Key population | Expected bug combo |
|---|---|---|---|
| `m1_or_shadow_false_negative` | M1 | 5 classic fast (20 fast/interval), 5 native (17 fast + 3 slow); combined p95 slow | `partial_rollout` `or_fallback`: classic 0.2437 shadows native → no fire |
| `m1_or_shadow_false_positive` | M1 | 18 classic fast + 1 classic slow (20 slow) + 5 native fast; combined 4.17% slow → p95 fast; classic cohort 5.26% slow → p95 slow | `partial_rollout` `or_fallback`: fires at 2.1s |
| `m1_or_shadow_ratio_false_negative` | M1 | 5 classic fast + 5 native slow; true fast fraction 0.5 | `partial_rollout` `or_fallback` `<0.99`: classic ratio 1.0 |
| `m2_hybrid_ratio_all_fast_false_positive` | M2 | 5 classic fast (20/interval) + 5 native fast (60/interval); true fraction 1.0 | `partial_rollout` `hybrid_ratio`: 100/300 = 0.333 fires |
| `m3_recording_contract_silent_slow` | M3 | 4 native slow replicas; native-upstream recording rule emits same name | `all_native` `slow_share_unchanged`: no data |
| `m3_recording_contract_zero_fallback_fast` | M3 | 4 native fast replicas | `all_native` `slow_share_partial`: 1.0 fires |
| `m4_stale_tail_shadow` | M4 | 4 replicas fast before t=4m, native slow after; classic staled at 4m | `stale_switch` `or_fallback` at 6m: classic 0.2437 still shadows; 9m matches |
| `m5_topk_histogram_drop` | M5 | 4 native slow replicas; `topk by (cluster, instance, operation_type) (1, rate(h[5m]))` | `all_native` `native_topk`: no data; `native_without_topk` matches |

Each case also covers homogeneous endpoints and controls (`match` combos), e.g.
`or_fallback` under `all_classic`, `all_native`, `dual_export`, and
`partial_dual_export`; topk and hybrid rules under dual export.

## 6. Public corpus pipeline

1. **Pinning:** `scripts/fetch_corpus.py` records repo, commit, path, raw URL,
   Apache-2.0 LICENSE URL, local path, and sha256 in `corpus/sources.json`, and
   commits the exact files + LICENSE under `corpus/upstream/`.
2. **Extraction:** PrometheusRule CRDs are parsed via YAML (`spec.groups`). Helm
   templates are stripped of pure template lines, then `expr:` scalars are
   scanned with nearest preceding `alert:`/`record:` and group `- name:`.
   `sanitize_helm_expr` removes `{{ range ... }}...{{ end }}` optional-label
   loops (default empty) and replaces `{{ $kubeletJob }}` etc. with `kubelet`.
3. **Classification (`promql.analyze`):** string-aware scanner detects
   `histogram_*` calls, classic `_bucket`/`_count`/`_sum` references (outside
   strings and label values), `or`, `le` matchers, division; assigns shapes
   (`quantile`, `fraction`, `native_stat`, `bucket_recording`,
   `bucket_ratio_or_selector`, `or_fallback_candidate`).
4. **Auto rewrite (`rewrite_native`):** only when every histogram use is inside
   `histogram_quantile`, there are no `or` operators or native-only calls, the
   argument has no `le` matcher and no `_count`/`_sum` refs; drops `_bucket`
   suffixes and removes `le` from `by`/`without` label lists inside quantile
   arguments; rejects any leftover classic reference outside. 20 unique
   expressions qualify; 19 do not (manual-migration patterns).
5. **Corpus population derivation (`build_corpus_case`):**
   - one histogram base metric; positive selector equality labels are adopted
     (regex values are sampled to a matching literal, e.g. `.*etcd.*` → `etcd`,
     `LIST|GET` → `LIST`);
   - labels needed by `by`/`without`/`on` are added (cluster, resource,
     operation_type, per-replica instance/pod/node);
   - 2 classic replicas (20 fast requests/interval, `0.05s`) and 2 native
     replicas (15 slow requests/interval, `100s`) — the 15 vs 20 choice avoids
     an exact 50/50 tie at `q=0.5`, where classic forward iteration and native
     reverse iteration pick different sides;
   - bucket layout: client_golang DefBuckets extended with 30/60/120/300s so the
     kubelet 60s startup alert threshold is representable; NHCB schema -53 with
     identical bounds;
   - companion metrics (`kubelet_node_name`) are constant-1 series with matching
     `job`/`metrics_path`/`cluster`/`instance`/`node` labels.
6. **Execution:** probes `probe_classic`, `probe_native`, `probe_or` (literal
   `(classic_expr) or (native_expr)`, keeping comparisons inside each branch as
   in the source rules) across `all_classic`, `all_native`, `partial_rollout`,
   `dual_export`, `partial_dual_export` (stale not run for corpus). Reference =
   `all_classic` + `probe_classic`. Status compares label sets and values
   (relative tolerance 1e-6, absolute 1e-9; NaN equals NaN).
7. **Limits of this pipeline:** per-instance rules keep `instance` labels so
   classic and native cohorts have disjoint label sets under partial rollout;
   aggregated rules collapse cohorts to the same label set. Both are reported,
   which is why only 11 of 20 auto-rewritten rules mismatch under partial
   rollout rather than all 20.

## 7. Fixtures and minimization

Each fixture starts from a small hand-designed population at the mechanism's
minimal scale and is then minimized at the **input-series** level:

- A fixture defines a buggy alert rule (its `expr` includes the threshold, so
  promtool returns a sample only when firing), an expected correct state, and
  witness probes (e.g., classic branch alone, native branch alone, raw native
  slow share, or same query without `topk`).
- `_reproduce_bug` requires (a) the buggy rule's firing state equals the
  documented buggy state and (b) every witness returns non-empty finite values
  with its expected firing state. Witnesses prevent vacuous "minimization" to
  empty inputs (which would otherwise make a silent alert trivially reproduce).
- Greedy loop: try removing each input series (buckets, `_count`, `_sum`,
  per-metric series) from the end; keep the removal if the bug and all witnesses
  survive; repeat until no single removal preserves reproduction.
- Result: 1-minimal input series sets (1–3 series per fixture) with 2–15 promtool
  checks per fixture. Removing a series can still leave the regression test
  failing if a witness breaks (e.g. classic branch becomes NaN), which is why
  minimality is defined under the witness conditions stated in each README.

## 8. Determinism and evidence

`report.generate_all` (called by `bucket-shift all` / `experiments/run_all.py`)
runs scan, synthetic suite, controls, corpus execution, fixture build, and
fixture verification, then writes `reports/*` and `fixtures/*`. No timestamps or
host paths are recorded; Python version is major.minor only. CI regenerates
both directories and runs `git diff --exit-code` to detect drift. The 8
`fixture` verification runs are executed with the pinned promtool and must exit
non-zero with `exp:`/`got:` output.

## 9. Threats to validity

- Synthetic, threshold-aligned populations (not production traffic);
  decision-level truth may hide value biases that never cross an alert threshold.
- One promtool version; `topk` histogram behavior (M5) may change.
- Scanner-based PromQL analysis can miss unusual syntax; corpus auto-rewrite is
  conservative and refuses existing `or` expressions or `le` filters.
- NHCB corpus encoding removes interpolation differences, which is the right
  control for semantics but not a test of exponential native histogram
  interpolation; schema 0 is exercised in the synthetic suite instead.
- `promql-native-histograms-as-classic` not exercised (unsupported by
  `promtool test rules` v3.17.0).
- Bounded prior-art search and bounded corpus (39 unique real rules vs proposal
  target 100).
