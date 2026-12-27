"""Pinned promtool acquisition and unit-test evaluation/parsing."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import urllib.request
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import yaml

PROMTOOL_VERSION = "3.17.0"
PROMETHEUS_TARBALL = f"prometheus-{PROMTOOL_VERSION}.linux-amd64.tar.gz"
PROMETHEUS_URL = f"https://github.com/prometheus/prometheus/releases/download/v{PROMTOOL_VERSION}/{PROMETHEUS_TARBALL}"
# sha256 of prometheus-3.17.0.linux-amd64.tar.gz (downloaded 2026-12-27)
PROMETHEUS_SHA256 = "9a73a05033c76ccec9dba2285eabdd897d347186908fa79417356f915fdb9427"
PROMTOOL_DIR_NAME = f"prometheus-{PROMTOOL_VERSION}.linux-amd64"


class PromtoolError(RuntimeError):
    """Raised when promtool cannot be found or a test file cannot be evaluated."""


@dataclass(frozen=True)
class Sample:
    labels: dict[str, str]
    value: float


@dataclass
class EvalResult:
    probes: dict[str, list[Sample]]
    raw_output: str
    returncode: int = 0


def repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def runtime_tools_dir(root: Path | None = None) -> Path:
    base = root if root is not None else repo_root()
    return base / ".runtime" / "tools"


def cached_promtool_path(root: Path | None = None) -> Path:
    return runtime_tools_dir(root) / PROMTOOL_DIR_NAME / "promtool"


def find_promtool(root: Path | None = None) -> Path:
    env_path = os.environ.get("BUCKET_SHIFT_PROMTOOL")
    if env_path:
        p = Path(env_path)
        if p.is_file() and os.access(p, os.X_OK):
            return p
        raise PromtoolError(f"BUCKET_SHIFT_PROMTOOL does not point to an executable file: {env_path}")
    cached = cached_promtool_path(root)
    if cached.is_file() and os.access(cached, os.X_OK):
        return cached
    which = shutil.which("promtool")
    if which:
        return Path(which)
    raise PromtoolError(f"promtool not found. Run `uv run bucket-shift install-promtool` (pinned Prometheus v{PROMTOOL_VERSION}) or set BUCKET_SHIFT_PROMTOOL.")


def ensure_promtool(root: Path | None = None, *, force: bool = False) -> Path:
    """Download, verify, and unpack the pinned promtool binary under .runtime/tools."""
    cached = cached_promtool_path(root)
    if cached.is_file() and os.access(cached, os.X_OK) and not force:
        return cached
    tools = runtime_tools_dir(root)
    tools.mkdir(parents=True, exist_ok=True)
    tarball = tools / PROMETHEUS_TARBALL
    if not tarball.is_file() or force:
        tmp = tarball.with_suffix(".part")
        urllib.request.urlretrieve(PROMETHEUS_URL, tmp)
        tmp.replace(tarball)
    digest = hashlib.sha256(tarball.read_bytes()).hexdigest()
    if digest != PROMETHEUS_SHA256:
        raise PromtoolError(f"sha256 mismatch for {PROMETHEUS_TARBALL}: got {digest}, expected {PROMETHEUS_SHA256}")
    member = f"{PROMTOOL_DIR_NAME}/promtool"
    with tarfile.open(tarball, "r:gz") as tf:
        try:
            info = tf.getmember(member)
        except KeyError as exc:
            raise PromtoolError(f"{member} missing from {PROMETHEUS_TARBALL}") from exc
        target = cached
        target.parent.mkdir(parents=True, exist_ok=True)
        src = tf.extractfile(info)
        if src is None:
            raise PromtoolError(f"cannot extract {member}")
        with open(target, "wb") as fh:
            shutil.copyfileobj(src, fh)
    target.chmod(0o755)
    return target


def promtool_version(promtool: Path | None = None) -> str:
    exe = promtool or find_promtool()
    proc = subprocess.run([str(exe), "--version"], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise PromtoolError(f"promtool --version failed: {proc.stdout}\n{proc.stderr}")
    first = proc.stdout.strip().splitlines()[0]
    return first


_EXPR_RE = re.compile(r'^    expr: "((?:[^"\\]|\\.)*)", time: ([^,]+),$', re.MULTILINE)
_GOT_RE = re.compile(r"^        got: (.*)$", re.MULTILINE)
_SAMPLE_RE = re.compile(r"\{([^{}]*)\}\s+(NaN|[+-]?Inf|[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)")
_LABEL_RE = re.compile(r'([a-zA-Z_][a-zA-Z0-9_]*)="((?:[^"\\]|\\.)*)"')


def _unescape_label(value: str) -> str:
    return value.replace('\\"', '"').replace("\\n", "\n").replace("\\\\", "\\")


def parse_got_samples(text: str) -> list[Sample]:
    """Parse the ''got:'' part of a promtool expression-test failure."""
    text = text.strip()
    if not text or text in ("nil", "{}", "[]"):
        return []
    samples: list[Sample] = []
    for m in _SAMPLE_RE.finditer(text):
        labels: dict[str, str] = {}
        for lm in _LABEL_RE.finditer(m.group(1)):
            labels[lm.group(1)] = _unescape_label(lm.group(2))
        value_token = m.group(2)
        if value_token == "NaN":
            value = float("nan")
        elif value_token == "+Inf":
            value = float("inf")
        elif value_token == "-Inf":
            value = float("-inf")
        else:
            value = float(value_token)
        samples.append(Sample(labels=labels, value=value))
    leftover = _SAMPLE_RE.sub("", text).strip(" ,")
    if leftover:
        raise PromtoolError(f"could not parse got samples, leftover={leftover!r} in {text!r}")
    return samples


def parse_failures(output: str) -> dict[str, list[Sample]]:
    """Parse all FAILED blocks keyed by the expression string."""
    results: dict[str, list[Sample]] = {}
    matches = list(_EXPR_RE.finditer(output))
    for i, m in enumerate(matches):
        expr = m.group(1).replace('\\"', '"')
        end = matches[i + 1].start() if i + 1 < len(matches) else len(output)
        block = output[m.end() : end]
        got_match = _GOT_RE.search(block)
        if not got_match:
            continue
        results[expr] = parse_got_samples(got_match.group(1).splitlines()[0])
    return results


def _yaml_dump(data: object) -> str:
    return yaml.safe_dump(data, sort_keys=False, width=1000, default_flow_style=False)


def evaluate_probes(
    input_series: Sequence[object],
    probes: Mapping[str, str],
    *,
    eval_time: str = "10m",
    interval: str = "1m",
    test_options: Mapping[str, object] | None = None,
    recording_rules: Mapping[str, str] | None = None,
    promtool: Path | None = None,
    keep_dir: Path | None = None,
    timeout: float = 60.0,
) -> EvalResult:
    """Evaluate PromQL probe expressions over input series using promtool.

    Each probe is installed as a recording rule named after the probe and queried
    at ``eval_time`` with deliberately empty expectations, so promtool reports
    the actual result vector in its failure output.
    """
    exe = promtool or find_promtool()
    tmpdir_obj = None
    if keep_dir is not None:
        workdir = keep_dir
        workdir.mkdir(parents=True, exist_ok=True)
    else:
        tmpdir_obj = tempfile.TemporaryDirectory(prefix="bucket-shift-")
        workdir = Path(tmpdir_obj.name)
    try:
        groups = []
        if recording_rules:
            groups.append(
                {
                    "name": "bucket-shift-recording",
                    "rules": [{"record": name, "expr": expr} for name, expr in recording_rules.items()],
                }
            )
        groups.append(
            {
                "name": "bucket-shift-probes",
                "rules": [{"record": name, "expr": expr} for name, expr in probes.items()],
            }
        )
        rules = {"groups": groups}
        series_list = []
        for s in input_series:
            series_list.append({"series": s.series, "values": s.values_str()})
        test_case: dict[str, object] = {
            "interval": interval,
            "input_series": series_list,
            "promql_expr_test": [{"expr": name, "eval_time": eval_time, "exp_samples": []} for name in probes],
        }
        if test_options:
            test_case.update(test_options)
        test_doc = {
            "rule_files": ["rules.yml"],
            "evaluation_interval": interval,
            "tests": [test_case],
        }
        (workdir / "rules.yml").write_text(_yaml_dump(rules), encoding="utf-8")
        (workdir / "test.yml").write_text(_yaml_dump(test_doc), encoding="utf-8")
        proc = subprocess.run(
            [str(exe), "test", "rules", "test.yml"],
            cwd=workdir,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        raw = proc.stdout + ("\n" + proc.stderr if proc.stderr.strip() else "")
        parsed = parse_failures(raw)
        by_probe: dict[str, list[Sample]] = {}
        for expr, samples in parsed.items():
            if expr in probes:
                cleaned = []
                for s in samples:
                    labels = {k: v for k, v in s.labels.items() if k != "__name__"}
                    cleaned.append(Sample(labels=labels, value=s.value))
                by_probe[expr] = cleaned
        # Any probe not in by_probe either returned no samples or failed to evaluate.
        if proc.returncode != 0 and not parsed:
            raise PromtoolError(f"promtool failed without expression failures:\n{raw}")
        missing = [name for name in probes if name not in by_probe]
        if missing and proc.returncode == 0:
            for name in missing:
                by_probe[name] = []
        # Detect evaluation errors reported for an expression (e.g. type errors).
        for name in missing:
            if name in raw and "error" in raw.lower():
                raise PromtoolError(f"probe {name!r} failed to evaluate:\n{raw}")
            by_probe[name] = []
        return EvalResult(probes=by_probe, raw_output=raw, returncode=proc.returncode)
    finally:
        if tmpdir_obj is not None:
            tmpdir_obj.cleanup()
