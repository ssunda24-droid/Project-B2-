# My B2 agent

Playwright handles the known UI paths. The agent can ask the configured model to identify
controls when changes such as renamed labels or input names prevent scripted matching.

The model receives visible control descriptions only. The agent never sends the username or
password in the model prompt. It validates returned control indexes before Playwright acts.

## Run through the supplied task runner

The student pilot covers T-001, T-009, and T-015. T-015 picks both order lines,
creates one shipment, and verifies the shipment and order status in the UI.

From the repository root, with Meridian running on port 5050 and the control plane on 5051:

```powershell
t2 tasks run --agent "python track2-computer-use/agents/my_hybrid/run.py" --task T-001 --repeat 1
```

Run the T-015 pilot row across all three profiles:

```powershell
t2 tasks run --agent "python track2-computer-use/agents/my_hybrid/run.py" --task T-015 --profile none --profile P1-cosmetic --profile P2-structural --repeat 5
```

Inspect that run's `agent_report.json`, `grade.json`, and captured logs under the result
directory. The database grader is the authority on pass/fail.

The T-015 evidence was generated with Meridian 1.0.0 and t2harness 0.1.0. The runner
records the command in `batch.json`, the profile and simulator seed in `runs.jsonl`,
and the grader results and Wilson intervals in `summary.csv`. Use the per-run reports
and grades for the base and changed-UI demos. Exclude generated `task.json` manifests
from submission evidence because they contain the runner's synthetic login credentials.

## Model configuration

Configure the model in the approved VDI environment before running a profile that changes
login labels. The client can load the repository-root `.env`. Existing environment variables
take precedence over entries in that file.

| Preferred setting | Legacy fallback | What to configure |
| --- | --- | --- |
| `OPENAI_API_KEY` | `T2_LLM_API_KEY` | Supply the credential through the VDI's approved secret mechanism. |
| `OPENAI_BASE_URL` | `T2_LLM_BASE_URL` | Supply the API base URL for your gateway. |
| `LLM_MODEL` | `T2_LLM_MODEL` | Select the model. The default is `gpt-5-nano`. |

- Set `T2_LLM_CHAT_COMPLETIONS_URL` if your gateway requires a custom Chat Completions route.
  This setting takes precedence over the base URL.
- The default authentication header is `api-key` with an empty prefix. Use
  `T2_LLM_API_KEY_HEADER` and `T2_LLM_API_KEY_PREFIX` to override those defaults if required
  by your gateway.
- Configure `T2_LLM_INPUT_USD_PER_1M` and `T2_LLM_OUTPUT_USD_PER_1M` with rates from the
  approved billing source to include `cost_usd` in the report.

The client uses an OpenAI-compatible Chat Completions endpoint and JSON response mode. On the
base UI, normal accessible labels are used and there is no model call. A renamed login label
triggers one model decision, followed by local Playwright actions.

## Safety and interface

- The agent uses only the Meridian UI URL supplied by `T2_APP_URL`.
- It must not access the database, answer key, or control plane.
- Keep model credentials in the approved Honeywell VDI secret/environment mechanism. Never put
  keys in this repository, Codex chat, source files, or run artifacts.
- Only use the kit's synthetic data.
