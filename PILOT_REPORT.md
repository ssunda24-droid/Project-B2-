# Meridian Parts Desk hybrid agent pilot

## 1. Hybrid agent

The hybrid agent completed all 45 trials across three synthetic workflows. Playwright creates a contact (T-001), updates a contact’s phone number (T-009), and picks and ships both lines of an order in one shipment (T-015). The agent acts through the Meridian UI on loopback. The separate task runner resets the app and uses the database grader to determine pass or fail. [Agent code](track2-computer-use/agents/my_hybrid/run.py)

The agent uses scripted actions for known controls and asks GPT-5 nano to select among visible candidates when controls cannot be identified reliably. It validates the returned indexes and checks that the selected controls are visible and appropriate for the task. Login credentials stay out of the prompt. [Model client](track2-computer-use/agents/my_hybrid/llm_client.py)

## 2. Pilot results

The hybrid agent passed **45 of 45 runs**. The scripted baseline passed **9 of 9 runs** on the unchanged UI. Each result cell shows the number passed, the pass rate, and the Wilson 95% confidence interval.

| Task and workflow | Runs planned | none | P1-cosmetic | P2-structural | Main finding |
|---|---:|---|---|---|---|
| T-001 create (short) | 5/profile | 5/5 · 100% · 56.6–100% | 5/5 · 100% · 56.6–100% | 5/5 · 100% · 56.6–100% | On P2, the model found the login and contact form fields. |
| T-009 update (short) | 5/profile | 5/5 · 100% · 56.6–100% | 5/5 · 100% · 56.6–100% | 5/5 · 100% · 56.6–100% | On both changed profiles, the model found the login controls and phone field. |
| T-015 multi-entity (medium) | 5/profile | 5/5 · 100% · 56.6–100% | 5/5 · 100% · 56.6–100% | 5/5 · 100% · 56.6–100% | On P2, the model found the login and shipment form fields. |
| Overall hybrid pilot | 15/profile, 45 total | 15/15 · 100% · 79.6–100% | 15/15 · 100% · 79.6–100% | 15/15 · 100% · 79.6–100% | The grader passed every trial. |
| Baseline comparator | 3/task, 9 total | 9/9 · 100% · 70.1–100% | Not run | Not run | T-001, T-009, and T-015 each passed 3/3 (100%, 95% CI 43.9–100%). |
| Optional stretch | 30 additional | Not run | Not run | Not run | |
| Official B2 full floor | 900 total | Out of scope | Out of scope | Out of scope | Future extension |

[T-001 and T-009 hybrid](results/pilot-t001-t009/summary.csv) · [T-015 hybrid](results/t015-pilot/summary.csv) · [T-001 and T-009 baseline](results/baseline-t001-t009/summary.csv) · [T-015 baseline](results/t015-baseline/summary.csv)

| Task | Mean hybrid seconds, none / P1 / P2 | Mean baseline seconds, none | Hybrid scripted steps per run | Hybrid model calls and steps per run, none / P1 / P2 |
|---|---:|---:|---:|---:|
| T-001 | 9.95 / 10.47 / 15.27 | 8.06 | 13 | 0 / 1 / 2 |
| T-009 | 6.53 / 13.30 / 13.30 | 7.24 | 8 | 0 / 2 / 2 |
| T-015 | 7.42 / 9.56 / 13.95 | 7.12 | 19 | 0 / 1 / 2 |

P1 changed labels, and P2 also rearranged fields and renamed input names. The agent looked inside the relevant form or table row so controls could move without breaking the workflow. The model helped identify controls when scripted matching failed. On the unchanged UI, both agents passed all trials and their mean times were within two seconds of each other per task. Changed-profile hybrid runs took longer on average. These times include browser, UI, and model work. The hybrid logs include token counts, and dollar cost was unavailable. The grader found zero write invariant violations across all 54 runs. A 5/5 pass count still has a wide interval, so treat these results as descriptive for the three workflows tested. [T-001 and T-009 run records](results/pilot-t001-t009/runs.jsonl) · [T-015 run records](results/t015-pilot/runs.jsonl)

## 3. Recovery and safe stops

In the T-015 P2 run, the model helped locate the changed login controls and identify the **Tracking No.** and **Ship Date** fields in the shipment form. Before filling the shipment fields, the agent checked that the returned choices were distinct, matched the expected field type, and still belonged to the visible, editable form. The login prompt used control descriptions only. Playwright supplied the username and password after the selection was validated. The run logged two model calls and passed all five grader checks. [Agent report](results/t015-pilot/runs/T-015/P2-structural/00/agent_report.json) · [Grade](results/t015-pilot/runs/T-015/P2-structural/00/grade.json)

| Situation | Safe response | Evidence or reason |
|---|---|---|
| A control or label changes | Use visible candidates from the expected form and validate the selection before acting. Stop if the choice is unclear. | The T-015 P2 run recovered the changed fields and passed. |
| The model returns an invalid decision | Stop before using the selection. Log the attempted call and zero successful model steps for that decision. | The T-001 development run stopped when the response lacked the expected JSON. [Run report](results/20261130-010043-run/runs/T-001/single-rename_labels/00/agent_report.json) |
| A shipment submission has an uncertain outcome | Check the order status and look for the shipment and tracking number before retrying. Stop if the outcome remains unclear. | Retrying could create a duplicate shipment. The T-015 P2 grade confirmed exactly one new shipment and both lines fully shipped. |

## 4. Development failures

These failures occurred during development. All 45 scored hybrid runs passed.

| Stage | Observed failure | Mitigation |
|---|---|---|
| Login model decision | T-001 stopped after the model response lacked the expected JSON decision. | Validate the response shape and stop before filling credentials when the decision is unusable. [Run report](results/20261130-010043-run/runs/T-001/single-rename_labels/00/agent_report.json) |
| Contact field selection | T-009 timed out when the detached Phone label could no longer identify its input. | Use the surrounding form row to describe visible fields and validate the selected phone input before filling. [Run report](results/20261130-180502-run/runs/T-009/single-detach_labels/00/agent_report.json) |
| Create form field selection | T-001 timed out when P2 renamed the first-name input. | Resolve missing fields together using visible candidates, then check that each selected field is distinct, editable, and in the expected form. [Run report](results/20261130-185708-run/runs/T-001/P2-structural/00/agent_report.json) |

## 5. Reproduction and demos

The pilot used Python 3.12.10, Meridian 1.0.0, t2harness 0.1.0, and simulator seed 1 for every repeat. From the repository root, install the kit and Chromium. Supply model settings through the approved local environment. [Model setup](track2-computer-use/agents/my_hybrid/README.md)

```powershell
py -3.12 -m venv .venv312
& ./.venv312/Scripts/python.exe -m pip install -e ./track2-computer-use/practice-app -e ./track2-computer-use/harness python-dotenv
& ./.venv312/Scripts/python.exe -m playwright install chromium
& ./.venv312/Scripts/meridian.exe run --control
```

Leave the server running. In a second PowerShell window, run each batch sequentially and use fresh output directories.

```powershell
$runner = "./.venv312/Scripts/t2.exe"
$hybrid = ".venv312/Scripts/python.exe track2-computer-use/agents/my_hybrid/run.py"
$baseline = ".venv312/Scripts/python.exe track2-computer-use/agents/baseline_script/run.py"
$profiles = @("--profile", "none", "--profile", "P1-cosmetic", "--profile", "P2-structural")
& $runner tasks run --agent $hybrid --task T-001 --task T-009 @profiles --sim-seed 1 --repeat 5 --out results/repro-hybrid-contacts
& $runner tasks run --agent $hybrid --task T-015 @profiles --sim-seed 1 --repeat 5 --out results/repro-hybrid-shipment
& $runner tasks run --agent $baseline --task T-001 --task T-009 --task T-015 --profile none --sim-seed 1 --repeat 3 --out results/repro-baseline
```

| Demo | What to show |
|---|---|
| T-015 base | Open the order, start picking, create one shipment for both lines, and verify that the order is shipped. The agent logged 19 scripted steps and zero model calls. [Agent report](results/t015-pilot/runs/T-015/none/00/agent_report.json) · [Grade](results/t015-pilot/runs/T-015/none/00/grade.json) |
| T-015 P2 | Show the changed login and shipment form. The agent logged 19 scripted steps and two model decisions, one for each form, and the grader passed all five checks. [Agent report](results/t015-pilot/runs/T-015/P2-structural/00/agent_report.json) · [Grade](results/t015-pilot/runs/T-015/P2-structural/00/grade.json) |

For a visible replay, set `$env:T2_HEADED = "1"` and run the hybrid command with `--task T-015 --profile none --profile P2-structural --sim-seed 1 --repeat 1` and a fresh output directory. Begin recording after login or keep credentials out of view.
