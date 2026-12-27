# Synthetic illustrative rules

These YAML files are readable companions to the synthetic suite in
`src/bucket_shift/suite.py` and the standalone regression fixtures in
`fixtures/`. The generator and fixtures are the executable source of truth;
these files document the migration patterns (classic, native-only, `or`
fallback, hybrid ratio, and the recording-rule `le` contract).

- `latency-classic.yml` — original classic `histogram_quantile` and bucket-ratio rules.
- `latency-native.yml` — naive native rewrites (`histogram_quantile`, `histogram_fraction`).
- `latency-or.yml` — raw-value `or` fallback migration.
- `availability-classic.yml` / `availability-native-recording.yml` — adapted kube-prometheus recording-rule `le` contract pattern (attribution in headers).

Running `promtool check rules rules/synthetic/*.yml` validates the PromQL and rule syntax.
