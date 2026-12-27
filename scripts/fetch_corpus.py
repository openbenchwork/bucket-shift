#!/usr/bin/env python3
"""Fetch the pinned public rule files used as the corpus (for refreshes/CI checks).

The files are committed under corpus/upstream/, so normal runs are offline. This
script only exists to make provenance reproducible and verifiable.
"""

from __future__ import annotations

import hashlib
import json
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "corpus"
UPSTREAM = CORPUS / "upstream"

SOURCES = [
    {
        "key": "kube-prometheus-controlplane",
        "repo": "prometheus-operator/kube-prometheus",
        "commit": "54a465834112664de359c82a1c5d117a580dc97e",
        "path": "manifests/kubernetesControlPlane-prometheusRule.yaml",
        "local": "corpus/upstream/kube-prometheus/kubernetesControlPlane-prometheusRule.yaml",
        "license": "Apache-2.0",
        "license_local": "corpus/upstream/kube-prometheus/LICENSE",
        "format": "prometheus_rule_crd",
        "sha256": "91de56b81c6af58bb90cfaa0dad197aa439279547087fcc4e35a834f3a15d93f",
        "license_sha256": "cb5e8e7e5f4a3988e1063c142c60dc2df75605f4c46515e776e3aca6df976e14",
        "fetched": "2026-12-27",
    },
    {
        "key": "helm-kubelet",
        "repo": "prometheus-community/helm-charts",
        "commit": "568c447c2b567689334aee6e18fcc9015f75fa86",
        "path": "charts/kube-prometheus-stack/templates/prometheus/rules-1.14/kubernetes-system-kubelet.yaml",
        "local": "corpus/upstream/helm-charts/kubernetes-system-kubelet.yaml",
        "license": "Apache-2.0",
        "license_local": "corpus/upstream/helm-charts/LICENSE",
        "format": "helm_template",
        "sha256": "e0512846981bc34841371068bb977b58ac6ef7dd06107c993a38b62b7e1076af",
        "license_sha256": "c71d239df91726fc519c6eb72d318ec65820627232b2f796219e87dcf35d0ab4",
        "fetched": "2026-12-27",
    },
    {
        "key": "helm-etcd",
        "repo": "prometheus-community/helm-charts",
        "commit": "568c447c2b567689334aee6e18fcc9015f75fa86",
        "path": "charts/kube-prometheus-stack/templates/prometheus/rules-1.14/etcd.yaml",
        "local": "corpus/upstream/helm-charts/etcd.yaml",
        "license": "Apache-2.0",
        "license_local": "corpus/upstream/helm-charts/LICENSE",
        "format": "helm_template",
        "sha256": "9f92ddd8bf9b5afeec8fa8af99ee4ad4a49ba0f5d4335c08c664b029ce4932a1",
        "license_sha256": "c71d239df91726fc519c6eb72d318ec65820627232b2f796219e87dcf35d0ab4",
        "fetched": "2026-12-27",
    },
]


def raw_url(source: dict) -> str:
    return f"https://raw.githubusercontent.com/{source['repo']}/{source['commit']}/{source['path']}"


def license_url(source: dict) -> str:
    return f"https://raw.githubusercontent.com/{source['repo']}/{source['commit']}/LICENSE"


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def fetch(url: str, dest: Path, expected_sha: str) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_file() and sha256_file(dest) == expected_sha:
        return
    tmp = dest.with_suffix(dest.suffix + ".part")
    urllib.request.urlretrieve(url, tmp)
    actual = sha256_file(tmp)
    if actual != expected_sha:
        tmp.unlink(missing_ok=True)
        raise SystemExit(f"sha256 mismatch for {url}: got {actual}, expected {expected_sha}")
    tmp.replace(dest)


def main() -> None:
    for source in SOURCES:
        fetch(raw_url(source), ROOT / source["local"], source["sha256"])
        fetch(license_url(source), ROOT / source["license_local"], source["license_sha256"])
    (CORPUS / "sources.json").write_text(json.dumps({"retrieved": "2026-12-27", "sources": SOURCES}, indent=2) + "\n", encoding="utf-8")
    print(f"corpus ok: {len(SOURCES)} sources pinned under corpus/upstream/")


if __name__ == "__main__":
    main()
