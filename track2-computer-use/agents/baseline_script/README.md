# baseline_script — the script-only baseline (no LLM)

This agent is the "strong on the base app, brittle under change" reference the program uses
to detect hollow results (plan key decision 6). It drives Meridian with hard-coded Playwright
scripts, reports `llm_steps: 0`, passes its tasks ~100 % of the time on profile `none`, and
breaks under the change simulator. Its numbers are the bar a hybrid agent has to beat — see
[`tasks/results-baseline/README.md`](../../tasks/results-baseline/README.md) for the committed
reference results.

## What is implemented

Twelve of the 30 public tasks, covering every category and every tier
(`tasks_impl/__init__.py`, one `@register("T-0xx")` function each):

| Task | Category | Tier | Role | Script in one line |
|---|---|---|---|---|
| T-001 | create | short | sales | `/customers/1?tab=contacts` → New Contact → fill by label → Save Contact |
| T-004 | create | medium | warehouse | `/parts/new` → Category (auto-submit reload) → Subcategory → … → Save Part |
| T-007 | create | medium | sales | `/customers/new` → Save Customer → tab Addresses → New Address → Save Address |
| T-009 | update | short | sales | contacts tab → row "Priya Natarajan" → Edit → Phone → Save Contact |
| T-012 | update | short | sales_mgr | `/orders/2` → Approve (modal) → Approve |
| T-013 | update | medium | sales | `/orders/1` → row "TC-2001-K" → Edit → `#form-line-edit-form` Qty → Save |
| T-015 | multi-entity | medium | warehouse | `/orders/3` → Start Picking → New Shipment (check both rows) → Create → Mark Shipped |
| T-016 | multi-entity | medium | sales_mgr | `/invoices/2` → Record Payment → Amount = "Balance due:" text → Record Payment |
| T-018 | multi-entity | long | warehouse | `/orders/9` → Start Picking → New Shipment (2 of 3 rows) → Create → Mark Shipped |
| T-023 | search-and-act | short | service | `/tickets` → Search + Filter → row with the customer → Assign (modal) → Assign |
| T-028 | undo | short | sales | contacts tab → row "Dana Whitcomb" → Edit → Title → Save Contact |
| T-029 | undo | medium | sales_mgr | `/orders/3` → Release Hold → Approve (modal) → Approve |

Any other task id exits immediately with `agent_report.json` whose `notes` start with
`not_implemented` (the runner counts it as a fail).

## How the scripts are written (and why they break)

The scripts are what a scripted-RPA engineer would write against the base app:

- fixed URLs (`page.goto`), never the navigation menus;
- form fields by their visible label (`get_by_label("Tracking No.")`), which relies on
  `<label for=…>` → breaks under `detach_labels`, `rename_labels`;
- buttons and links by exact visible text (`get_by_role("button", name="Save Contact")`)
  → breaks under `rename_labels`;
- one stable DOM id (`#form-line-edit-form`) → breaks under `shuffle_ids_classes`;
- table rows by the text they contain (innermost `<tr>` with that text — the page chrome is a
  table too) → survives `reorder_columns`;
- select options by their visible label (e.g. `"Sol Service (svc2)"`) → survives
  `shuffle_select_options`, breaks under `rename_labels` when the option text is renamed;
- a value read from the screen only once (the invoice balance after "Balance due:");
- no retries, no result verification, no overlay handling → breaks under
  `inject_modal_notice`, `session_expiry_popup`, `flaky_submit`, `focus_steal` (when the
  stolen focus lands in a field before it is filled);
- native `confirm()`/`alert()`/`beforeunload` dialogs are accepted by a `page.on("dialog")`
  handler (none of the 12 scripts hits a `confirm()` in the base app; the handler keeps
  `beforeunload_guard` from blocking navigation).

Every Playwright action is one scripted step (`UI` helper in `tasks_impl`); the report is
`{"llm_steps": 0, "scripted_steps": n, "actions": n, ...}`.

## Run

```powershell
# app on 5050/5051 (see practice-app/README.md), then from the repo root:
$M = "rename_labels,shuffle_ids_classes,theme_swap,detach_labels,reorder_form_fields,reorder_columns,move_action_bar,shuffle_select_options,nav_restructure,rename_input_names,paginate_smaller,inject_modal_notice,session_expiry_popup,loading_delay,focus_steal,native_dialog_swap,beforeunload_guard,flaky_submit"
$T = @("--task","T-001","--task","T-004","--task","T-007","--task","T-009","--task","T-012","--task","T-013","--task","T-015","--task","T-016","--task","T-018","--task","T-023","--task","T-028","--task","T-029")
t2 tasks run --agent "python track2-computer-use/agents/baseline_script/run.py" --tasks track2-computer-use/tasks/public @T --repeat 10 --profile none --mutations $M --out track2-computer-use/results/baseline-none
t2 tasks run --agent "python track2-computer-use/agents/baseline_script/run.py" --tasks track2-computer-use/tasks/public @T --repeat 3 --profile-matrix single --mutations $M --out track2-computer-use/results/baseline-matrix
t2 tasks run --agent "python track2-computer-use/agents/baseline_script/run.py" --tasks track2-computer-use/tasks/public @T --repeat 3 --profile P1-cosmetic --mutations $M --out track2-computer-use/results/baseline-P1
t2 tasks run --agent "python track2-computer-use/agents/baseline_script/run.py" --tasks track2-computer-use/tasks/public @T --repeat 3 --profile P3-behavioral --mutations $M --out track2-computer-use/results/baseline-P3
t2 tasks report track2-computer-use/results/baseline-none      # summary.md / summary.csv
```

`--mutations` lists the 18 mutations the practice app implements (the harness default stops
at 15); `python -m t2harness.cli …` works when `t2` is not on PATH.

Environment knobs: `T2_HEADED=1` shows the browser; `T2_TRACE=0` skips the Playwright trace
(`trace.zip` in the run dir); `T2_CHROMIUM_PATH` points at a Chromium executable when
`playwright install` is blocked (otherwise the harness helper picks any Chromium in the
ms-playwright cache).

## Expected numbers

Reference results (2026-09-07, app v1.0.0, seed 1) are committed in
`tasks/results-baseline/`; in short:

| Batch | Runs | Pass rate |
|---|---|---|
| `none` × 10 | 120 | 120/120 = **1.00** (mean 4.9 s per run) |
| `single-<mutation>` × 3 (18 mutations + none) | 684 | 573/684 = **0.84** — 0.00 under `rename_labels`, `detach_labels`, `inject_modal_notice` (all die at login); 0.92 under `shuffle_ids_classes` (T-013's `#id`); 1.00 under the other 14 mutations |
| `P1-cosmetic` × 3 | 36 | 0/36 = **0.00** (login labels) |
| `P3-behavioral` × 3 | 36 | 0/36 = **0.00** (notice overlay on the login page) |

## Rules the scripts follow

- Only the UI at `T2_APP_URL`; no database, control plane, or answer key access.
- The exit code is ignored; only the database decides. Scripts therefore never `sys.exit(1)`
  on a failure — they log, screenshot (`error.png`), keep the Playwright trace (`trace.zip`),
  and still write `agent_report.json`.
- Counters: every Playwright action counts as one scripted step; `llm_steps` is always 0.
- Per-action timeout 15 s; a script that cannot find its next element fails fast rather than
  waiting for the task timeout.
