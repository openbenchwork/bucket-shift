# m2-hybrid-ratio-all-fast-false-positive

**hybrid classic-bucket / native-count ratio fires on all-fast traffic during partial rollout**

- Mechanism: `M2_cross_type_denominator_mismatch` (false_positive)
- Scenario: `partial_rollout`, eval_time `2m`
- Expected (ground truth): alert **not firing**
- Buggy migrated rule: fires
- Input minimization: 3 input series retained after 15 promtool checks (1-minimal under the witness conditions below)

Witness probes that must keep behaving while series are removed:
- `native fraction alone`: expected quiet
- `classic ratio alone`: expected quiet

## Run

```sh
promtool test rules test.yml
```

`test.yml` asserts the correct expected state, so it **fails** on the pinned
promtool version and shows the actual alert state. See `reports/findings.md` for
the full matrix and methodology.

## Notes

Every request is fast (0.25s), so the true fast fraction is 1.0 and the alert should not fire. The numerator reads the classic bucket (1 request/interval on the classic replica); the denominator uses `histogram_count(rate(metric[5m]))`, which only sees the native replica (2 requests/interval). The ratio is 0.5 and the alert fires falsely.



Provenance: synthetic SLI pattern using the classic-count -> histogram_count mapping from Prometheus #17419 discussion
