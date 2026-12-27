from __future__ import annotations

import hashlib
import json
from pathlib import Path

from bucket_shift.corpus import (
    corpus_summary,
    histogram_rules,
    load_corpus,
    normalize_expr,
    sanitize_helm_expr,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
CORPUS = REPO_ROOT / "corpus"


def test_pinned_corpus_files_match_sources_json_hashes():
    meta = json.loads((CORPUS / "sources.json").read_text(encoding="utf-8"))
    assert len(meta["sources"]) == 3
    for src in meta["sources"]:
        path = REPO_ROOT / src["local"]
        assert path.is_file(), src["local"]
        assert hashlib.sha256(path.read_bytes()).hexdigest() == src["sha256"]
        lic = REPO_ROOT / src["license_local"]
        assert lic.is_file()
        assert "Apache License" in lic.read_text(encoding="utf-8")
        assert src["license"] == "Apache-2.0"
        assert src["commit"] and len(src["commit"]) == 40


def test_corpus_scan_counts_snapshot():
    rules = load_corpus()
    summary = corpus_summary(rules)
    assert summary["total_rules_scanned"] == 166
    assert summary["histogram_dependent_rules"] == 40
    assert summary["unique_histogram_expressions"] == 39
    assert summary["auto_rewritable_unique_expressions"] == 20
    assert summary["manual_migration_unique_expressions"] == 19
    assert summary["shape_counts"] == {
        "bucket_ratio_or_selector": 15,
        "bucket_recording": 2,
        "or_fallback_candidate": 8,
        "quantile": 22,
    }
    assert set(summary["sources"]) == {"kube-prometheus-controlplane", "helm-kubelet", "helm-etcd"}


def test_histogram_rule_ids_unique_and_attributed():
    rules = histogram_rules(load_corpus())
    assert len(rules) == 39
    ids = [r.id for r in rules]
    assert len(set(ids)) == len(ids)
    for r in rules:
        assert r.repository and len(r.commit) == 40 and r.source_path.endswith((".yaml", ".yml"))
        assert r.rule_type in ("alert", "record")
        assert r.expr.strip()
        assert r.info.histogram_dependent


def test_helm_sanitization_and_dedup_against_crd():
    rules = load_corpus()
    helm_kubelet = [r for r in rules if r.source == "helm-kubelet" and r.name == "KubeletPodStartUpLatencyHigh"]
    crd_same = [r for r in rules if r.source == "kube-prometheus-controlplane" and r.name == "KubeletPodStartUpLatencyHigh"]
    assert len(helm_kubelet) == 1 and len(crd_same) == 1
    assert helm_kubelet[0].sanitized
    assert helm_kubelet[0].expr == crd_same[0].expr or helm_kubelet[0].normalized_expr() == crd_same[0].normalized_expr()
    assert helm_kubelet[0].dedupe_of == crd_same[0].id
    assert "{{" not in helm_kubelet[0].expr
    assert 'job="kubelet"' in helm_kubelet[0].expr
    assert sanitize_helm_expr('x{job="{{ $kubeletJob }}"}') == 'x{job="kubelet"}'
    assert normalize_expr("a( b , c )") == "a(b,c)"


def test_corpus_contains_expected_real_rule_names():
    rules = histogram_rules(load_corpus())
    names = {r.name for r in rules}
    assert "KubeletPodStartUpLatencyHigh" in names
    assert "KubeClientCertificateExpiration" in names
    assert "etcdHighFsyncDurations" in names
    assert "cluster_quantile:apiserver_request_sli_duration_seconds:histogram_quantile" in names
    assert "apiserver_request:availability30d" in names
    auto_names = {r.name for r in rules if r.info.auto_rewritable}
    assert "etcdGRPCRequestsSlow" in auto_names
    assert "apiserver_request:availability30d" not in auto_names
