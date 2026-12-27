# m3-recording-le-contract-zero-fallback

**partially updated downstream rule with zero fallback turns missing le-labelled fast bucket into 100% slow**

- Mechanism: `M3_recording_rule_le_contract` (false_positive)
- Scenario: `all_native`, eval_time `2m`
- Expected (ground truth): alert **not firing**
- Buggy migrated rule: fires
- Input minimization: 1 input series retained after 2 promtool checks (1-minimal under the witness conditions below)

Witness probes that must keep behaving while series are removed:
- `raw native slow share`: expected quiet

## Run

```sh
promtool test rules test.yml
```

`test.yml` asserts the correct expected state, so it **fails** on the pinned
promtool version and shows the actual alert state. See `reports/findings.md` for
the full matrix and methodology.

## Notes

The upstream recording rule is native. A partially updated downstream alert gets the total via `histogram_count` but keeps the fast bucket as `sum(...{le="1"}) or 0*histogram_count(...)`. All requests are fast (0.25s), so the true slow share is 0.0, yet the missing `le` selector falls back to zero fast requests and the alert fires with slow share 1.0.



Provenance: recording-rule contract pattern adapted from kube-prometheus control-plane apiserver SLI rules (Apache-2.0, pinned commit 54a4658...); the `or` zero fallback illustrates a partial downstream rewrite
