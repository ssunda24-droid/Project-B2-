# Meridian Parts Desk Hybrid Agent Pilot

A two-week pilot for building and evaluating a hybrid Playwright and LLM agent
on Meridian Parts Desk, a synthetic legacy-style web application.

The research question is: **Can a hybrid agent complete representative Meridian
workflows, and how do selected UI changes affect its success?**

This is a scoped pilot, not the full 900-run B2 evaluation.

## What the agent does

The agent uses Playwright for known UI actions and asks an LLM to identify
visible controls when a UI change prevents reliable scripted matching. For
example, it can recover when a login label changes from `Username` to `User ID`.

The model receives visible control descriptions. It does not receive the
username or password. The agent validates returned control indexes before
Playwright acts. The task runner uses the database grader to determine pass or
fail.

The pilot supports:

- **T-001:** Create a contact.
- **T-009:** Update a contact’s phone number.
- **T-015:** Pick both order lines and create one shipment.

Other tasks are outside this pilot’s scope.

## Pilot results

The hybrid agent passed **45 of 45 runs** across the three tasks and three UI
profiles. The script-only baseline passed **9 of 9 runs** on the unchanged UI.

| Task | none | P1-cosmetic | P2-structural |
|---|---:|---:|---:|
| T-001 — Create contact | 5/5 | 5/5 | 5/5 |
| T-009 — Update contact | 5/5 | 5/5 | 5/5 |
| T-015 — Pick and ship order | 5/5 | 5/5 | 5/5 |
| **Total** | **15/15** | **15/15** | **15/15** |

The pilot report includes pass rates, Wilson 95% intervals, run times, model
calls, scripted steps, safety evidence, and development failures:

- [Pilot report](PILOT_REPORT.md)
- [T-001 and T-009 hybrid run summary](results/pilot-t001-t009/summary.csv)
- [T-015 hybrid run summary](results/t015-pilot/summary.csv)
- [Baseline run summary](results/baseline-t001-t009/summary.csv)
- [T-015 baseline summary](results/t015-baseline/summary.csv)

Five repeats per task/profile provide a small pilot sample. Treat the intervals
as descriptive; do not generalize these results to all 30 public tasks.

## Setup

The recorded pilot used Python 3.12.10, Meridian 1.0.0, t2harness 0.1.0, and
simulator seed 1. From the repository root in PowerShell:

```powershell
py -3.12 -m venv .venv312
& ./.venv312/Scripts/python.exe -m pip install -r requirements-dev.txt
& ./.venv312/Scripts/python.exe -m playwright install chromium

Start Meridian in one PowerShell window and leave it running:
& ./.venv312/Scripts/meridian.exe init
& ./.venv312/Scripts/meridian.exe run --control
In a second PowerShell window, activate the environment and run t2 smoke:
& ./.venv312/Scripts/Activate.ps1
t2 smoke

Model configuration and results provenance
The completed pilot report records GPT-5 nano through an OpenAI-compatible
Honeywell gateway. The model settings were provided through the approved VDI
environment. No API key is included in this repository or report.

Reproduce the pilot
Run each batch sequentially and use fresh output folders:
$runner = "./.venv312/Scripts/t2.exe"
$hybrid = ".venv312/Scripts/python.exe track2-computer-use/agents/my_hybrid/run.py"
$baseline = ".venv312/Scripts/python.exe track2-computer-use/agents/baseline_script/run.py"
$profiles = @("--profile", "none", "--profile", "P1-cosmetic", "--profile", "P2-structural")

& $runner tasks run --agent $hybrid --task T-001 --task T-009 @profiles --sim-seed 1 --repeat 5 --out results/repro-hybrid-contacts
& $runner tasks run --agent $hybrid --task T-015 @profiles --sim-seed 1 --repeat 5 --out results/repro-hybrid-shipment
& $runner tasks run --agent $baseline --task T-001 --task T-009 --task T-015 --profile none --sim-seed 1 --repeat 3 --out results/repro-baseline
For each run, the agent report shows scripted and LLM steps. The grade file
shows the authoritative task result. Batch metadata and run records capture the
commands, profiles, seeds, and versions. Do not submit generated task.json
files; they contain synthetic login credentials.
Safety
- Use synthetic data and the Meridian UI at T2_APP_URL.
- The agent must not access the database, control plane, or answer key.
- Keep credentials out of LLM prompts, source files, logs, and screenshots.
- Validate model-selected controls before acting.
- Stop safely if the LLM returns an invalid decision or the task outcome is
  uncertain. Verify before retrying submissions that could create duplicates.
