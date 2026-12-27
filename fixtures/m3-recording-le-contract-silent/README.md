# m3-recording-le-contract-silent

**recording rule migrated to native under the same name leaves downstream le-selector alert with no data**

- Mechanism: `M3_recording_rule_le_contract` (false_negative)
- Scenario: `all_native`, eval_time `2m`
- Expected (ground truth): alert **firing**
- Buggy migrated rule: does not fire (or yields no data)
- Input minimization: 1 input series retained after 2 promtool checks (1-minimal under the witness conditions below)

Witness probes that must keep behaving while series are removed:
- `raw native slow share`: expected firing

## Run

```sh
promtool test rules test.yml
```

`test.yml` asserts the correct expected state, so it **fails** on the pinned
promtool version and shows the actual alert state. See `reports/findings.md` for
the full matrix and methodology.

## Notes

The bucket recording rule `job_le:sli_request_duration_seconds_bucket:increase5m` is migrated to emit a native histogram under the same rule name. The downstream alert still selects `{le="1"}` and `{le="+Inf"}` from it. With a slow fleet (true slow share 1.0) the downstream selector matches nothing and the alert silently disappears.



Provenance: recording-rule contract pattern adapted from kube-prometheus control-plane `cluster_verb_scope_le:apiserver_request_sli_duration_seconds_bucket:increase1h` and `apiserver_request:availability30d` (Apache-2.0, pinned commit 54a4658...); simplified 5m windows
