# Meridian Parts Desk (practice app)

A fictional industrial parts order desk and field-service ticket system that deliberately looks and
behaves like a 2008-era internal enterprise web app. **It has no API**: every screen is
server-rendered HTML, every action is a form post with one-time tokens, and JSON requests are
rejected. It is the mapping target for project B1 and the task target for project B2, and it
ships with a change simulator and a generated answer key.

Contract documents: [`docs/SPEC-practice-app.md`](../docs/SPEC-practice-app.md) (routes, node
ids, fixtures, business rules, roles, control plane) and [`meridian/schema.sql`](meridian/schema.sql).
Domain tour: [`docs/10-practice-app.md`](../docs/10-practice-app.md).

## Install and run

```powershell
python -m pip install -e track2-computer-use/practice-app   # from the repo root
meridian init                    # creates meridian/data/live.sqlite from the committed base snapshot
meridian run                     # http://127.0.0.1:5050
meridian run --control           # also starts the control plane on http://127.0.0.1:5051
meridian run --hints             # emit data-page / data-mid hints (verification only; never for students)
meridian run --sim-profile P1-cosmetic --control
```

Container (Podman or Docker):

```powershell
podman build -t meridian -f track2-computer-use/practice-app/Containerfile track2-computer-use/practice-app
podman run -p 5050:5050 -p 127.0.0.1:5051:5051 meridian --control
```

## Credentials (seeded)

| username | password | role |
|---|---|---|
| `admin` | `admin123` | admin |
| `sales1`, `sales2` | `sales123` | sales |
| `mgr1` | `mgr123` | sales_mgr |
| `wh1` | `wh123` | warehouse |
| `svc1`, `svc2` | `svc123` | service |
| `viewer` | `view123` | viewer |

Role matrix: SPEC section 2. Sessions expire after 30 idle minutes (admin-editable).

## Ports and environment

| Item | Value |
|---|---|
| App | `http://127.0.0.1:5050` (`--port`, `--host`) |
| Control plane | `http://127.0.0.1:5051` only with `--control` (`--control-port`); loopback only; JSON |
| `MERIDIAN_DATA_DIR` | data directory (default `meridian/data`): `live.sqlite`, `snapshots/<name>.sqlite` |
| `MERIDIAN_MAP_HINTS=1` | emit hints (same as `--hints`) |
| `MERIDIAN_SIM_PROFILE` | profile name or YAML/JSON path applied at startup (same as `--sim-profile`) |
| `MERIDIAN_SECRET_KEY` | session signing key (fixed dev default) |

## CLI

```text
meridian init [--force]                    create data/ and copy base.sqlite -> live.sqlite
meridian run [--port 5050] [--control] [--control-port 5051] [--sim-profile P] [--hints] [--host H]
meridian seed [--out DIR]                  regenerate base.sqlite + seed_manifest.json (seed 4242, deterministic)
meridian snapshot save|restore|list NAME   snapshots via the sqlite backup API (restore bumps session_epoch)
meridian reset                             = snapshot restore base
meridian sim apply P | --single ID         apply a profile to a running app through the control plane
meridian sim clear | sim state | sim catalog
meridian answer-key build [--out PATH]     render-and-collect every node x state x role -> meridian.map.json (+ .md)
meridian answer-key render [--key PATH]    regenerate the .md from an existing .json
```

All commands accept `--data-dir`.

## Control plane (port 5051)

| Endpoint | Purpose |
|---|---|
| `GET /control/health` | `{"ok", "version", "db_path", "sim_profile", "hints"}` |
| `POST /control/reset` | restore snapshot `base` |
| `POST /control/snapshot/<name>` / `POST /control/restore/<name>` / `GET /control/snapshots` | snapshots |
| `POST /control/sql` `{"statements": [...]}` | one transaction under the restore lock (task `setup_sql`) |
| `GET /control/db-path` | live DB path |
| `POST /control/sim/apply` (profile JSON) / `POST /control/sim/clear` / `GET /control/sim/state` | change simulator |

Restore takes a global writer lock (requests hold it shared), clears wizard drafts and form
tokens, and bumps `app_settings.session_epoch` so every browser session is logged out. See
[`docs/70-snapshot-reset.md`](../docs/70-snapshot-reset.md).

## Change simulator

Profiles live in `meridian/sim/profiles/` (`none`, `P1-cosmetic`, `P2-structural`, `P3-behavioral`,
`P4-flow`, `P5-chaos`); `single-<mutation>` profiles are generated on the fly. Same profile + seed
renders identically on any machine (`state_hash`). Catalog:
[`docs/50-change-simulator-catalog.md`](../docs/50-change-simulator-catalog.md).

## Verify

```powershell
python track2-computer-use/practice-app/verify.py --quick   # seed determinism, pytest (minus slow), key build + schema
python track2-computer-use/practice-app/verify.py --full    # + Playwright crawl of the answer key against the live app
python -m ruff check track2-computer-use/practice-app
```

The crawl needs Chromium: `python -m playwright install chromium`.

## Layout

```text
meridian/
  __init__.py      create_app(); request hooks (JSON->415, restore read-lock, simulator hooks)
  cli.py           typer CLI (console script `meridian`)
  config.py db.py runtime.py security.py auth.py rules.py mapmeta.py control.py
  specs/           FormSpec / ListSpec / validation helpers
  ui/              macros.html (every element renders through el()), collector.py
  blueprints/      auth dashboard customers parts orders shipments invoices tickets reports admin search help errors
  templates/ static/ (legacy.css, theme-alt.css, legacy.js, sim.js)
  sim/             mutator.py catalog.py profiles/ synonyms.yaml
  seed/            generate.py vocab.py (fixtures from SPEC section 4, then Faker fill)
  answerkey/       builder.py render.py
  data/snapshots/  base.sqlite + seed_manifest.json (committed); live.sqlite is git-ignored
tests/             pytest (test_answer_key_crawl.py is marked slow)
```
