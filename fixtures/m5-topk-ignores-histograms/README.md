# m5-topk-ignores-histograms

**naive suffix-drop rewrite of a topk-wrapped histogram expression returns no data, silently disabling the alert**

- Mechanism: `M5_topk_ignores_histograms` (false_negative)
- Scenario: `all_native`, eval_time `2m`
- Expected (ground truth): alert **firing**
- Buggy migrated rule: does not fire (or yields no data)
- Input minimization: 1 input series retained after 2 promtool checks (1-minimal under the witness conditions below)

Witness probes that must keep behaving while series are removed:
- `same query without topk`: expected firing

## Run

```sh
promtool test rules test.yml
```

`test.yml` asserts the correct expected state, so it **fails** on the pinned
promtool version and shows the actual alert state. See `reports/findings.md` for
the full matrix and methodology.

## Notes

A kubelet-style alert wraps `rate(metric[5m])` in `topk by (...) (1, ...)` before `histogram_quantile`. After mechanically dropping the `_bucket` suffix the input to `topk` is a native histogram. In Prometheus 3.17.0 `topk`/`bottomk` silently ignore histogram samples, so the alert expression yields no samples even though the post-migration p99 is 4.0s and the alert should fire.



Provenance: modeled on kube-prometheus `KubeletPodStartUpLatencyHigh` (Apache-2.0, pinned commit 54a4658...), which wraps kubelet_pod_worker_duration_seconds_bucket in topk by (cluster, instance, le, operation_type)
