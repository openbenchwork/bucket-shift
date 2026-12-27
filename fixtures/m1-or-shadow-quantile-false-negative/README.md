# m1-or-shadow-quantile-false-negative

**or-fallback p95 alert silently ignores the slow native replica during partial rollout**

- Mechanism: `M1_or_precedence_shadowing` (false_negative)
- Scenario: `partial_rollout`, eval_time `2m`
- Expected (ground truth): alert **firing**
- Buggy migrated rule: does not fire (or yields no data)
- Input minimization: 3 input series retained after 15 promtool checks (1-minimal under the witness conditions below)

Witness probes that must keep behaving while series are removed:
- `classic branch alone`: expected quiet
- `native branch alone`: expected firing

## Run

```sh
promtool test rules test.yml
```

`test.yml` asserts the correct expected state, so it **fails** on the pinned
promtool version and shows the actual alert state. See `reports/findings.md` for
the full matrix and methodology.

## Notes

With one classic replica (fast, 0.25s) and one native-only replica (slow, 4.0s), the combined p95 is 4.0s and the alert should fire. The `or` fallback keeps the classic result for {job="api"} because both branches emit the same label set, so the recorded quantile is ~0.24s and the alert never fires.

Minimal population: 1 fast request/interval on the classic replica, 1 slow request/interval on the native replica.

Provenance: synthetic migration pattern from Prometheus #17419 (`A or B`); no public rule text copied
