# m4-stale-tail-shadow

**stale classic series keep an or-fallback alert pinned to pre-migration fast samples for minutes**

- Mechanism: `M4_stale_tail_shadowing` (false_negative)
- Scenario: `stale_switch`, eval_time `3m`
- Expected (ground truth): alert **firing**
- Buggy migrated rule: does not fire (or yields no data)
- Input minimization: 3 input series retained after 15 promtool checks (1-minimal under the witness conditions below)

Witness probes that must keep behaving while series are removed:
- `classic stale tail alone`: expected quiet
- `native post-migration alone`: expected firing

## Run

```sh
promtool test rules test.yml
```

`test.yml` asserts the correct expected state, so it **fails** on the pinned
promtool version and shows the actual alert state. See `reports/findings.md` for
the full matrix and methodology.

## Notes

The replica serves fast requests (0.25s) at t=0,1m and migrates at t=2m: its classic series is marked stale at t=2m and a native histogram starts emitting slow requests (4.0s) from t=2m. At t=3m the true (native) p95 is slow and the alert should fire. Because range selectors ignore stale markers, `rate(metric_bucket[5m])` still sees the t=0,1m classic samples, the classic branch still produces a fast p95, and `or` shadows the native branch.

Once the pre-migration samples leave the 5m window the fallback recovers (see M4 case rows at 9m).

Provenance: synthetic stale-marker scenario; PromQL range-selector and stale-marker semantics verified against promtool v3.17.0
