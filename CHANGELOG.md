# Changelog

## v0.1.0 — 2026-12-27

Initial public release.

### Added

- Python 3.13 CLI `bucket-shift` and library for analysing PromQL histogram expressions, generating deterministic request populations, and executing migration scenarios through pinned `promtool` **v3.17.0** (Prometheus tarball sha256 `9a73a05033c76ccec9dba2285eabdd897d347186908fa79417356f915fdb9427`).
- Native histogram encoders: exponential schemas (schema 0 verified against promtool) and NHCB schema -53 custom buckets (`len(buckets) == len(custom_values) + 1`), plus classic cumulative bucket/count/sum emission.
- Six scenarios: `all_classic`, `all_native`, `partial_rollout`, `partial_dual_export`, `dual_export`, `stale_switch` (stale markers on classic series + native series starting at migration).
- `promtool` wrapper that installs/verifies the pinned tarball under `.runtime/tools/`, runs temporary rule/test YAML, and parses expected-vs-got failure output (including `NaN`, `±Inf`, multi-sample vectors).
- Histogram expression scanner/rewriter (`promql.py`): recognises `histogram_quantile`, `histogram_fraction`, `histogram_count/sum/avg`, classic `_bucket`/`_count`/`_sum` references, `or`, `le` matchers, `by`/`without` grouping; mechanically rewrites pure `histogram_quantile` classic expressions to native.
- Synthetic migration suite: 8 cases / 58 combos covering 5 mechanisms — `or` precedence shadowing (false negative, false positive, ratio SLI), cross-type numerator/denominator mismatch, recording-rule `le` contract break (silent and zero-fallback false alarm), stale-marker tail shadowing, and `topk` ignoring native histograms. Oracle compares against exact nearest-rank quantiles and fractions of seeded raw observations.
- 100 safe control evaluations (10 seeds × 10 rules/scenarios): 100/100 passed, zero false alarms.
- Pinned public corpus (`corpus/sources.json`, `corpus/upstream/`): kube-prometheus control-plane rules plus helm-charts kubelet and etcd rules (Apache-2.0, commit and sha256 pinned; Helm templates sanitized and deduped). Scan: 166 rules, 40 histogram-dependent instances, 39 unique expressions, 20 auto-rewritable, 19 manual. 20 auto-rewritable rules executed across 5 scenarios × 3 variants = 300 evaluations. 11 aggregated instances wrong under partial-rollout `or_fallback`; 8 per-instance rules safe; 1 (`KubeletPodStartUpLatencyHigh`) no-data from `topk`.
- 8 standalone minimized regression fixtures under `fixtures/` (greedy 1-minimal series removal under witness probes), each asserting correct alert behavior so `promtool test rules` fails on the buggy rule with expected-vs-got output.
- Generated reports: `reports/findings.md`, `reports/summary.json`, `reports/corpus_scan.json`, `reports/synthetic_results.json`, `reports/corpus_results.json`, `reports/controls.json`, `reports/fixtures.json`, `reports/synthetic_matrix.csv`, `reports/corpus_matrix.csv`, regenerated deterministically by `experiments/run_all.py`.
- Tests: 74 total (45 offline, 29 live promtool), ruff clean, `uv build` wheel/sdist, GitHub Actions offline + live jobs.
- Docs: README, `docs/methodology.md`, `AGENTS.md`, `rules/synthetic/` illustrative rule files, per-fixture READMEs.

### Known limitations / not met

- Proposal target of ≥100 real histogram-dependent expressions not met: 39 unique rules from 3 pinned files (20 executed).
- Proposal target of ≥1,000 rollout tests not met in count: 458 scenario evaluations (176 promtool runs) plus 8 fixtures.
- Only Prometheus v3.17.0 executed; no live server, no production telemetry, no Mimir/dashboards, no 30-day recording-rule chains.
- `promql-native-histograms-as-classic` conversion feature is ignored with a warning by `promtool test rules` v3.17.0; not tested live.
- `topk` ignoring histograms (M5) is observed v3.17.0 behavior; upstream bug-vs-limitation status is not maintainer-confirmed.
