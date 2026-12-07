# t2harness — Track 2 evaluation harness

Package `t2harness`, console script `t2`. Two graders and the tooling around them:

| Piece | Module | Purpose |
|---|---|---|
| Map grader (B1) | `t2harness/mapgrader/` | score a student's application map against the answer key (`20-map-schema.md` §6) |
| Task runner + grader (B2) | `t2harness/taskrunner/` | run an agent over the auto-graded tasks and grade the database (`30-task-spec.md` §3–5) |
| Crawlers | `t2harness/crawler/` | naive BFS crawler (floor agent), record mode, answer-key verification with hints |
| Control client | `t2harness/control_client.py` | the practice app's control plane (SPEC §8) |
| Simulator profiles | `t2harness/sim_profiles.py` | named and `single-<mutation>` profiles sent to `/control/sim/apply` |
| DB diff | `t2harness/dbdiff.py` | row-level SQLite diff used by invariants and `t2 map audit` |

Install: `pip install -e track2-computer-use/harness` (Python ≥ 3.12; deps: playwright, pyyaml,
jsonschema, typer, rich, httpx; the practice app is optional and imported lazily for the
authoritative URL resolver). Browsers: `python -m playwright install chromium`.

## Commands

```
t2 map grade|verify|audit|record
t2 tasks run|grade|report|lint
t2 sim apply|clear|state|list
t2 smoke
```

Full usage, output formats and the practice-app integration contract:
[`docs/40-grader-usage.md`](../docs/40-grader-usage.md). The agent contract:
[`agents/README.md`](../agents/README.md). Writing tasks: [`tasks/README.md`](../tasks/README.md).
Learning the map format: [`answer-key/sample/toyapp/README.md`](../answer-key/sample/toyapp/README.md).

## Layout

```
harness/
  pyproject.toml            package metadata, `t2` entry point
  schemas/                  the five JSON contracts (task, submission, answer-key, sim-profile, results)
  t2harness/
    cli.py                  typer app
    control_client.py       stdlib HTTP client for port 5051
    sim_profiles.py         profile catalogue + severities
    dbdiff.py               row-level diff with the SPEC exemptions
    fixture_db.py           locate the base snapshot (practice app) or build the synthetic one
    mapgrader/  load.py resolve.py match.py metrics.py report.py
    taskrunner/ tasks.py grader.py invariants.py agent_proc.py runner.py report.py lint.py
    crawler/    dom.py naive_crawler.py record_mode.py verify_answer_key.py
  tests/
    fixtures/make_base_db.py   synthetic base.sqlite from schema.sql + SPEC §4 fixture rows
    fixtures/stub_control.py   stand-in control plane (stdlib http.server) for runner tests
    fixtures/stub_agent.py     test-only agent that edits the SQLite file to fake a UI outcome
    fixtures/synthetic_key.py  30-state answer key for grader self-tests
    test_*.py
  verify.py                 --quick: pytest (browser tests skip without chromium); --full: + task lint + live-app test (starts the real app; needs meridian + Chromium)
```

## Verify

```
python track2-computer-use/harness/verify.py --quick
python track2-computer-use/harness/verify.py --full
python -m ruff check track2-computer-use/harness
```

The test suite covers: key-vs-itself = 1.0 (toy app and a 30-state synthetic key), perturbed
keys (drop 10 % of nodes → recall 0.9; merge all statuses of a page → under-split; add 5 fake
pages → precision 30/35; duplicates → over-split), ARI/purity on hand-made clusterings, DB
audit on a one-row change with every exemption, all `expect` forms, parameter binding,
end-to-end runs against the stub control plane (pass, collateral change → invariant failure,
no-op → fail, timeout → process tree killed including a grandchild, exit code ignored,
profile matrix → sim apply calls and seeds), every public task linted against the fixture DB,
the no-op agent scoring 0 on all 30 tasks, inputs golden hash and collision checks, and the
naive crawler + key verification against the toy app in a real browser.

## Design notes

- **Byte-identical means row-identical.** Invariants compare every non-exempt row of every
  non-touched table by primary key; SQLite file bytes differ after any write (page reuse), so
  comparing files would be meaningless.
- **Process trees.** The agent is started without a shell (no `cmd.exe` in between), in its
  own process group; timeouts use `taskkill /T /F` on Windows and `killpg` elsewhere. The
  test spawns a grandchild and asserts it is gone.
- **Two granularities, one assignment.** Node assignment is always made at state level and
  collapsed for page metrics, so a fully state-split map is never "over-split" at page level.
- **Stdlib where it counts.** The control client, DB diff, ARI/purity, Wilson interval and the
  stub control plane are stdlib only; Playwright is imported only inside the crawler commands.
