# bucket-shift

**Executable regression tests for Prometheus alert and recording-rule migrations from classic histograms to native histograms.**

`bucket-shift` parses PromQL histogram expressions, generates deterministic request populations with known latency distributions, encodes them as equivalent classic and native histogram series, and executes original and migrated rules through a pinned `promtool` across realistic migration scenarios (`all_classic`, `all_native`, `partial_rollout`, `dual_export`, `partial_dual_export`, `stale_switch`). It compares each result against exact ground truth, reports population-coverage failures, and emits minimized standalone YAML regression tests.

Apache-2.0. Public repo: <https://github.com/openbenchwork/bucket-shift>.

## Snapshot (v0.1.0, 2026-12-27)

Pinned toolchain: `promtool` **v3.17.0** (official Linux amd64 tarball, sha256 `9a73a05033c76ccec9dba2285eabdd897d347186908fa79417356f915fdb9427`), Python 3.13, `PyYAML` 6.0.5. Everything below is regenerated deterministically by `uv run bucket-shift all` into `reports/` and `fixtures/`; the narrative is in [`reports/findings.md`](reports/findings.md).

| Evidence | Count / result |
|---|---|
| Public rules scanned (3 pinned Apache-2.0 files) | 166 rules; **40** histogram-dependent instances; **39** unique expressions |
| Auto-rewritable unique real rules executed live | **20** (× 5 scenarios × 3 variants = **300** evaluations, 100 promtool runs) |
| Synthetic migration suite | **8** cases, **58** combos (8 expected-bug, 43 expected-match, 7 informational), 26 promtool runs |
| Safe controls | **100/100** passed, **0 false alarms** (50 promtool runs) |
| Failure mechanisms reproduced | **5** (M1–M5) |
| Standalone minimized fixtures | **8** (every correct-behavior `promtool test rules` run fails on the buggy rule) |
| Real-rule consequences | **11/20** auto-rewritten rules wrong under partial rollout; **1** rule silently no-data from `topk` even all-native |

### Five reproduced mechanisms

1. **M1 — `or` precedence shadowing.** `(classic) or (native)` returns the classic result whenever it exists for the same label set (`histogram_quantile` drops `le`). During partial rollout the native cohort is silently ignored: false negative (p95 stays ~0.24s instead of 4.0s; fast-fraction SLI stays 1.0 instead of 0.5) and false positive (classic-only p95 fires at 2.1s while the combined fleet p95 is fast). All-classic, all-native, dual-export and partial-dual-export controls pass.
2. **M2 — cross-type numerator/denominator mismatch.** A hybrid bucket-ratio rule with a classic `_bucket` numerator and `histogram_count(...)` denominator covers different replica subsets during partial rollout. On all-fast traffic with a 1:2 traffic split it reports 0.333 instead of 1.0 and fires a false alert; no `or` is involved.
3. **M3 — recording-rule `le` contract break.** Migrating a bucket recording rule such as `job_le:..._bucket:increase5m` to native histograms under the same name leaves downstream `{le="1"}` / `{le="+Inf"}` selectors matching nothing. The downstream alert then either produces no data (silent) or, with an `or ... 0 * histogram_count(...)` fallback, turns missing fast buckets into a 100% slow share and fires on all-fast traffic. Pattern adapted from kube-prometheus `cluster_verb_scope_le:apiserver_request_sli_duration_seconds_bucket:increase1h` / `apiserver_request:availability30d`.
4. **M4 — stale-marker tail shadowing.** After replicas migrate and old classic series are marked `stale`, range selectors keep using pre-migration samples inside the range window (`rate(metric_bucket[5m])` ignores the stale marker). A raw `or` fallback stays pinned to pre-migration fast values (~0.24s) for minutes while native slow values (4.0s) are available; the fallback only recovers once the old samples age out.
5. **M5 — `topk` ignores native histograms.** In v3.17.0, `topk`/`bottomk` over native histogram samples silently returns no samples. A mechanical suffix-drop rewrite of the real kube-prometheus `KubeletPodStartUpLatencyHigh` alert (`topk by (cluster, instance, le, operation_type) (1, rate(kubelet_pod_worker_duration_seconds_bucket[5m]))`) therefore yields no data even in an all-native fleet; removing the `topk` wrapper in the single-series-per-group fixture makes it fire.

### Public corpus result

Pinned inputs (see `corpus/sources.json`; full files and Apache-2.0 LICENSE under `corpus/upstream/`):

- `prometheus-operator/kube-prometheus@54a4658` → `manifests/kubernetesControlPlane-prometheusRule.yaml`
- `prometheus-community/helm-charts@568c447` → `charts/kube-prometheus-stack/templates/prometheus/rules-1.14/kubernetes-system-kubelet.yaml` (Helm template sanitized; dedupes to the control-plane expression)
- `prometheus-community/helm-charts@568c447` → `.../rules-1.14/etcd.yaml`

20 unique pure `histogram_quantile` rules were mechanically rewritten and executed against synthetic mixed-cohort populations (NHCB native encoding with matching bucket bounds so query semantics, not interpolation, are isolated):

- **11 aggregated rule instances** (3 kube-scheduler metrics × 3 quantiles + 2 apiserver histogram recordings) return classic-only values under partial rollout for `or_fallback` (e.g. 0.04975s instead of 118.6s for p99; 0.0375 vs 0.046875 for p50) — a real shadowing consequence on public rule expressions.
- **8 per-instance rules** (5 etcd alerts + 3 kubelet PLEG recordings) matched the reference under partial rollout because their outputs keep `instance` labels: classic and native cohorts do not collide on the same output labelset, and the etcd threshold filters out the fast classic branch.
- **1 rule** (`KubeletPodStartUpLatencyHigh`) yields no data in all-native and dual-export runs because of `topk` (M5).
- The other **19 unique expressions** (bucket recording rules, `le`-filtered bucket ratios, `or vector(0)` burn-rate/availability formulas, and `KubeletClientCertificateExpiration` joining a classic `_count`) are classified but require manual migration and were not auto-executed.

## Quick start

```sh
uv sync --locked
uv run bucket-shift install-promtool   # downloads pinned Prometheus v3.17.0 tarball into ignored .runtime/tools/ and verifies sha256
uv run pytest                          # 74 tests: 45 offline/unit + 29 live promtool tests
uv run bucket-shift all                # deterministically regenerate reports/ and fixtures/
```

Offline/unit only: `uv run pytest -m "not live"`.
Verify a fixture manually:

```sh
cd fixtures/m1-or-shadow-quantile-false-negative
promtool test rules test.yml           # exits 1: exp: [firing alert] vs got: []
```

(The fixture asserts the *correct* behavior, so it fails on the buggy rule and prints expected vs got. See each fixture's `README.md`.)

## CLI

```
bucket-shift install-promtool [--force]     download/verify pinned promtool
bucket-shift version                        package + promtool versions
bucket-shift analyze '<PromQL>' [--json]    classify expression, attempt native rewrite
bucket-shift scan [--json]                  scan pinned corpus, shape statistics
bucket-shift synthetic [--json]             run 8-case synthetic suite through promtool
bucket-shift controls [--json]              run 100 safe control evaluations
bucket-shift corpus [--json]                run 20 auto-rewritten public rules × 5 scenarios
bucket-shift fixtures [--out DIR]           build minimized standalone fixtures
bucket-shift verify-fixtures [--dir DIR]    confirm every fixture fails with exp/got evidence
bucket-shift all [--reports-dir DIR] [--fixtures-dir DIR] [--promtool PATH]
```

Python API highlights (`src/bucket_shift/`):

- `promql.analyze(expr)` → `ExpressionInfo` (shapes, classic metric refs, `auto_rewritable`, `native_rewrite`).
- `populations.generate_population(metric, specs, seed=..., intervals=..., classic_boundaries=..., native_schema=..., native_custom_values=...)`.
- `scenarios.build_input_series(population, scenario)` → promtool `input_series` specs for the six scenarios.
- `promtool.evaluate_probes(series, probes, eval_time=..., recording_rules=...)` → parsed float vectors per probe (uses temporary rule/test YAML and parses promtool failure output).
- `suite.run_synthetic_suite()`, `suite.run_control_suite()`, `corpus_run.run_corpus_rules(rules)`, `fixtures.build_fixtures()`, `report.generate_all(reports_dir=..., fixtures_dir=...)`.

## Repository layout

```
src/bucket_shift/   native encoders, populations, scenarios, PromQL scanner/rewriter, promtool wrapper/parser,
                    synthetic suite, corpus loader/runner, fixture minimizer, reports, CLI
corpus/             sources.json + pinned upstream rule YAMLs and Apache-2.0 LICENSE files (attribution preserved)
rules/synthetic/    readable classic/native/or/hybrid/availability rule examples (checked with promtool check rules)
fixtures/           8 standalone generated regression fixtures (rules.yml, test.yml, README.md)
reports/            generated evidence: findings.md, summary.json, corpus_scan.json, synthetic_results.json,
                    corpus_results.json, controls.json, fixtures.json, synthetic_matrix.csv, corpus_matrix.csv
experiments/run_all.py   deterministic regeneration of reports/ and fixtures/
scripts/fetch_corpus.py  re-fetch/verify pinned corpus by sha256
docs/methodology.md      oracle, scenarios, controls, minimization, threats to validity
```

## Success / kill criteria (honest assessment)

| Proposal criterion | v0.1.0 result | Status |
|---|---|---|
| Process ≥100 real histogram-dependent expressions | 39 unique (40 instances) from 3 pinned files; 20 executed | **Not met** (bounded corpus) |
| ≥1,000 reproducible rollout tests | 458 scenario evaluations (176 promtool runs) + 8 fixtures | **Not met** in count; all deterministic |
| ≥3 distinct failure mechanisms with executable fixtures | 5 mechanisms (M1–M5), 8 independently executable fixtures | Met |
| ≥2 consequential failures in plausible migrations of real public rules | 11/20 auto-rewritten real rules wrong under partial rollout; 1 silently no-data from `topk` | Met on real rule expressions with synthetic populations (not production telemetry) |
| Zero false alarms across 100 deliberately safe controls | 100/100 passed | Met |
| Kill: current tooling already generates equivalent mixed-fleet tests | No equivalent generator found in bounded prior-art search (`pint` lints; `promtool` executes; Mimir #12308 is dashboard migration; Prometheus #17419 closed in favor of NHCB-as-classic) | Not killed |
| Kill: findings reduce entirely to obvious missing `_bucket` series | Findings include `or` label shadowing, cross-type ratio mismatch, recording-rule contract break, stale-tail range semantics, `topk` histogram drop | Not killed |
| Kill: reliable expected behavior cannot be established without production telemetry | Exact seeded raw observations + decision oracle + NHCB equivalence controls establish expected behavior | Not killed |

## Prior art and honest limitations

- **Prometheus #17419** (closed 2026-10-12) proposed converting classic histogram queries to native equivalents, explicitly including `(classic) or (native)`. It was closed in favour of NHCB classic-histogram emulation (#18048, `promql-native-histograms-as-classic`). Our M1/M2 results show the `or` migration pattern's population-coverage hazard; the semantics are known PromQL `or` behavior, not a new PromQL bug.
- **NHCB-as-classic conversion** (`--enable-feature=promql-native-histograms-as-classic`, v3.17.0) is not exposed by `promtool test rules`: the binary prints `WARNING: Unknown feature passed to --enable-feature: promql-native-histograms-as-classic` and proceeds without conversion (documented in docs/feature_flags.md as NHCB-only with collision/transition limitations). The feature is therefore outside the live scope of v0.1.0.
- **Grafana Mimir #12308** (open) asks for `mimirtool` dashboard verification/migration toggles; **Cloudflare pint** does static/server-assisted linting; **promtool test rules** executes unit tests with native histogram notation. `bucket-shift` composes promtool execution with mixed-rollout population generation, oracle checks, and minimization. Search was bounded to the proposal sources plus targeted GitHub lookups (#17419, #18048, #13934, Mimir #12308); no exhaustive novelty claim is made.
- **Pinned version only:** Prometheus v3.17.0 is the only executed version. M5 (`topk` ignoring histograms) is observable on this version; whether upstream classifies it as a bug or undocumented limitation is not maintainer-confirmed.
- **Synthetic populations, not production telemetry.** Cohort distributions are seeded and threshold-aligned; oracle decisions compare against exact nearest-rank quantiles / fractions of raw observations. Absolute values depend on population shape; the semantic mechanisms do not.
- **Oracle encodes decision-level truth; `or` placement matters.** Raw-value `or` fallback differs from `(A > T) or (B > T)` (the latter filters the left branch when quiet, which hides the false-negative direction; the false-positive direction can remain). Both are reported and the corpus uses the literal expression with comparisons inside branches.
- **NHCB encoding in corpus runs** (schema -53 with the same bucket bounds as classic) isolates query semantics from interpolation. Exponential schema 0 in the synthetic suite shows the expected geometric-vs-linear interpolation gap (e.g. 19.95 vs 16.37), so exponential runs are judged at threshold/decision level, not bitwise.
- **PromQL coverage is scanner-based, not a full parser.** 19 unique manual-migration corpus expressions are classified but not executed; 30-day recording-rule chains (`apiserver_request:availability30d`) were not simulated (M3 uses 5m fixtures adapted from that pattern with attribution).
- **Corpus target not reached:** the proposal's 100-expression corpus goal was not met with the three bounded pinned files (39 unique rules). The tool and rewriter are corpus-agnostic; expanding it is straightforward.

See [`reports/findings.md`](reports/findings.md) for full tables, [`docs/methodology.md`](docs/methodology.md) for method, and [`CHANGELOG.md`](CHANGELOG.md) for release notes.
