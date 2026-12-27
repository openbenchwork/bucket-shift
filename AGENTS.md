# AGENTS.md — bucket-shift

Project instructions for agents working in this repository. Workspace-level
rules (`~/workspaces/AGENTS.md`, `~/.config/opencode/AGENTS.md`) still apply.

## Role

Public Apache-2.0 tool (`openbenchwork/bucket-shift`) that generates executable
regression tests for Prometheus alert/recording-rule migrations from classic
histograms to native histograms. Python 3.13 CLI (`uv`), pinned real
`promtool` v3.17.0 as execution oracle. CPU-only, no services, ports, timers,
secrets, GPU, paid APIs, or production telemetry.

## Commands

```sh
uv sync --locked
uv run bucket-shift install-promtool   # pinned Prometheus v3.17.0 -> .runtime/tools (ignored, sha256 verified)
uv run ruff check .
uv run pytest -m "not live"            # offline unit/evidence tests
uv run pytest                          # all tests (requires promtool)
uv run python experiments/run_all.py   # regenerate reports/ and fixtures/ deterministically
uv run bucket-shift verify-fixtures
uv build
python scripts/fetch_corpus.py         # verify/re-fetch pinned corpus by sha256
```

## Layout and invariants

- `src/bucket_shift/`: implementation. `native.py`, `populations.py`, `scenarios.py`,
  `promql.py`, `promtool.py`, `corpus.py`, `corpus_run.py`, `suite.py`, `fixtures.py`,
  `report.py`, `cli.py`.
- `corpus/sources.json` + `corpus/upstream/`: pinned public rule files with
  commits, URLs, sha256 and Apache-2.0 LICENSE files. Do not edit upstream files;
  update pins via `scripts/fetch_corpus.py`.
- `reports/` and `fixtures/` are **generated**. Never hand-edit numbers or fixture
  YAML. Change code and run `uv run python experiments/run_all.py`.
- `reports/findings.md` narrative comes from `report.py`; numbers in it come from
  computed results. Keep hardcoded prose consistent if counts change.
- `.runtime/` holds the downloaded promtool binary/tarball and is gitignored.
  `PROMTOOL_VERSION` and `PROMETHEUS_SHA256` are pinned in `promtool.py` and
  documented in README/CHANGELOG. Do not bump without re-running everything and
  updating findings honestly.
- Fixture tests assert **correct** alert behavior and are expected to exit non-zero
  against the buggy rules; `tests/test_fixtures_live.py` checks that. Do not "fix"
  a fixture so promtool exits 0.
- Minimization must preserve witness probes (`fixtures.py`); a buggy alert that is
  merely empty is not a reproduction unless a witness still shows the expected
  state/data.

## Gotchas

- `promtool test rules` v3.17.0 warns `Unknown feature` for
  `promql-native-histograms-as-classic` and does not enable conversion. Do not
  claim that flag is tested.
- PromQL `or` precedence, `histogram_quantile` dropping `le`, stale markers inside
  range selectors, and `topk` ignoring histogram samples are central to findings;
  read `reports/findings.md` before changing scenarios or oracle rules.
- Corpus native encoding uses schema -53 (NHCB) with matching classic bounds to
  isolate semantics; synthetic suite uses schema 0 exponential and decision-level
  oracle checks.
- `summary.json` must stay deterministic across environments: only Python
  major.minor (not patch) is recorded. CI regenerates reports/fixtures and runs
  `git diff --exit-code`.

## Boundaries

- No automatic upstream issue/PR filing, no network scraping beyond pinned corpus
  raw URLs in `scripts/fetch_corpus.py`, no paid services, no secrets.
- Bounded scope: one `promtool` version, three pinned corpus files, synthetic
  populations (not production data). Report unmet proposal targets honestly
  (currently 39 unique real histogram rules vs the 100 target).
