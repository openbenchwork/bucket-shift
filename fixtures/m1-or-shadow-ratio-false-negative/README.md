# m1-or-shadow-ratio-false-negative

**or-fallback fast-fraction SLI keeps the classic-only ratio of 1.0 and misses the slow native replica**

- Mechanism: `M1_or_precedence_shadowing` (false_negative)
- Scenario: `partial_rollout`, eval_time `2m`
- Expected (ground truth): alert **firing**
- Buggy migrated rule: does not fire (or yields no data)
- Input minimization: 3 input series retained after 15 promtool checks (1-minimal under the witness conditions below)

Witness probes that must keep behaving while series are removed:
- `classic ratio alone`: expected quiet
- `native fraction alone`: expected firing

## Run

```sh
promtool test rules test.yml
```

`test.yml` asserts the correct expected state, so it **fails** on the pinned
promtool version and shows the actual alert state. See `reports/findings.md` for
the full matrix and methodology.

## Notes

Classic bucket ratio (`le="0.5"` fast bucket / `_count`) returns 1.0 from the fast classic replica; the native `histogram_fraction(0, 0.5, ...)` branch returns 0.0 from the slow native replica. The true combined fast fraction is 0.5, so the alert should fire; the `or` fallback keeps 1.0 and does not fire.



Provenance: synthetic SLI pattern; `histogram_fraction` rewrite follows Prometheus #17419 comment mapping
