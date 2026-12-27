# m1-or-shadow-quantile-false-positive

**or-fallback p95 alert fires on a slow classic minority while combined fleet p95 is fast**

- Mechanism: `M1_or_precedence_shadowing` (false_positive)
- Scenario: `partial_rollout`, eval_time `2m`
- Expected (ground truth): alert **not firing**
- Buggy migrated rule: fires
- Input minimization: 3 input series retained after 15 promtool checks (1-minimal under the witness conditions below)

Witness probes that must keep behaving while series are removed:
- `classic branch alone`: expected firing
- `native branch alone`: expected quiet

## Run

```sh
promtool test rules test.yml
```

`test.yml` asserts the correct expected state, so it **fails** on the pinned
promtool version and shows the actual alert state. See `reports/findings.md` for
the full matrix and methodology.

## Notes

The classic replica serves 14 fast and 1 slow request per interval (6.7% slow, so its own p95 is above 1s). The native replica serves 5 fast requests per interval. Combined, only 1 of 20 requests is slow (5%), so the true p95 is fast (0.25s) and the alert should stay quiet. The `or` fallback reports the classic-only p95 (~2.5s) and fires falsely.



Provenance: synthetic migration pattern from Prometheus #17419 (`A or B`); no public rule text copied
