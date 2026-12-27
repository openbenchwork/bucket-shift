"""Command-line interface for bucket-shift."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

from . import __version__
from .corpus import corpus_summary, histogram_rules, load_corpus
from .corpus_run import run_corpus_rules
from .fixtures import build_fixtures, write_fixtures
from .promql import analyze
from .promtool import (
    PROMTOOL_VERSION,
    ensure_promtool,
    find_promtool,
    promtool_version,
)
from .report import generate_all, verify_fixtures
from .suite import run_control_suite, run_synthetic_suite


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _cmd_install(args: argparse.Namespace) -> int:
    path = ensure_promtool(force=args.force)
    print(f"promtool ready: {path} ({promtool_version(path)})")
    return 0


def _cmd_version(args: argparse.Namespace) -> int:
    print(f"bucket-shift {__version__} (pinned promtool {PROMTOOL_VERSION})")
    try:
        print(f"promtool: {promtool_version(find_promtool())}")
    except Exception as exc:  # pragma: no cover - informational
        print(f"promtool: unavailable ({exc})")
    return 0


def _cmd_analyze(args: argparse.Namespace) -> int:
    info = analyze(args.expr)
    if args.json:
        print(json.dumps(asdict(info), indent=2))
    else:
        print(f"histogram_dependent: {info.histogram_dependent}")
        print(f"shapes: {', '.join(info.shapes) or '-'}")
        print(f"functions: {', '.join(info.functions) or '-'}")
        print(f"bucket_metrics: {', '.join(info.bucket_metrics) or '-'}")
        print(f"auto_rewritable: {info.auto_rewritable}")
        if info.native_rewrite:
            print(f"native_rewrite: {info.native_rewrite}")
        if info.reasons:
            print(f"reasons: {'; '.join(info.reasons)}")
    return 0


def _cmd_scan(args: argparse.Namespace) -> int:
    rules = load_corpus(Path(args.corpus_dir) if args.corpus_dir else None)
    summary = corpus_summary(rules)
    if args.json:
        print(json.dumps({"summary": summary, "rules": [r.to_dict() for r in histogram_rules(rules)]}, indent=2))
    else:
        print(json.dumps(summary, indent=2))
    return 0


def _cmd_synthetic(args: argparse.Namespace) -> int:
    rows, meta = run_synthetic_suite()
    if args.json:
        print(json.dumps({"meta": meta, "rows": [asdict(r) for r in rows]}, indent=2))
    else:
        print(json.dumps(meta, indent=2))
        for r in rows:
            if r.expectation == "bug":
                print(f"BUG {r.case} [{r.scenario}/{r.variant}] truth={r.truth_decision} observed={r.observed_decision} ({r.verdict})")
        for r in rows:
            if r.expectation_met is False:
                print(f"EXPECTATION FAILED: {r.case} {r.scenario} {r.variant} {r.eval_time}", file=sys.stderr)
        return 1 if meta["expectation_failures"] else 0
    return 0


def _cmd_controls(args: argparse.Namespace) -> int:
    rows, runs = run_control_suite()
    passed = sum(1 for r in rows if r.passed)
    out = {"total": len(rows), "passed": passed, "false_alarms": len(rows) - passed, "promtool_runs": runs}
    if args.json:
        print(json.dumps({"summary": out, "rows": [asdict(r) for r in rows]}, indent=2))
    else:
        print(json.dumps(out, indent=2))
    return 0 if passed == len(rows) else 1


def _cmd_corpus(args: argparse.Namespace) -> int:
    rules = histogram_rules(load_corpus(Path(args.corpus_dir) if args.corpus_dir else None))
    rows, cases, meta = run_corpus_rules(rules)
    if args.json:
        print(json.dumps({"meta": meta, "rows": [asdict(r) for r in rows]}, indent=2))
    else:
        print(json.dumps(meta, indent=2))
        from collections import Counter

        counts = Counter((r.scenario, r.variant, r.status) for r in rows)
        for key in sorted(counts):
            print(f"{key[0]:18s} {key[1]:12s} {key[2]:15s} {counts[key]}")
    return 0


def _cmd_fixtures(args: argparse.Namespace) -> int:
    fixtures = build_fixtures()
    records = write_fixtures(fixtures, Path(args.out))
    print(json.dumps({"count": len(records), "fixtures": records}, indent=2))
    return 0


def _cmd_verify_fixtures(args: argparse.Namespace) -> int:
    root = Path(args.dir)
    results = verify_fixtures(root, build_fixtures())
    for r in results:
        print(f"{r['slug']}: rc={r['returncode']} failed_as_expected={r['failed_as_expected']} kind={r['observed_failure_kind']}")
    ok = all(r["failed_as_expected"] and r["has_exp_and_got"] for r in results) and bool(results)
    return 0 if ok else 1


def _cmd_all(args: argparse.Namespace) -> int:
    summary = generate_all(
        reports_dir=Path(args.reports_dir),
        fixtures_dir=Path(args.fixtures_dir),
        promtool=Path(args.promtool) if args.promtool else None,
    )
    print(json.dumps(summary, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="bucket-shift", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("install-promtool", help=f"download and verify pinned promtool v{PROMTOOL_VERSION}")
    p.add_argument("--force", action="store_true")
    p.set_defaults(func=_cmd_install)

    p = sub.add_parser("version", help="print package and promtool versions")
    p.set_defaults(func=_cmd_version)

    p = sub.add_parser("analyze", help="classify a PromQL expression and attempt a native rewrite")
    p.add_argument("expr")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=_cmd_analyze)

    p = sub.add_parser("scan", help="scan the pinned corpus and print histogram-rule statistics")
    p.add_argument("--corpus-dir")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=_cmd_scan)

    p = sub.add_parser("synthetic", help="run the synthetic migration suite with promtool")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=_cmd_synthetic)

    p = sub.add_parser("controls", help="run the 100 safe control evaluations")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=_cmd_controls)

    p = sub.add_parser("corpus", help="execute auto-rewritable public corpus rules across scenarios")
    p.add_argument("--corpus-dir")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=_cmd_corpus)

    p = sub.add_parser("fixtures", help="generate minimized standalone fixtures")
    p.add_argument("--out", default=str(_repo_root() / "fixtures"))
    p.set_defaults(func=_cmd_fixtures)

    p = sub.add_parser("verify-fixtures", help="run each fixture and check it fails as expected")
    p.add_argument("--dir", default=str(_repo_root() / "fixtures"))
    p.set_defaults(func=_cmd_verify_fixtures)

    p = sub.add_parser("all", help="regenerate reports and fixtures deterministically")
    p.add_argument("--reports-dir", default=str(_repo_root() / "reports"))
    p.add_argument("--fixtures-dir", default=str(_repo_root() / "fixtures"))
    p.add_argument("--promtool")
    p.set_defaults(func=_cmd_all)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
