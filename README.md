# UNC Charlotte and Honeywell AI Research Kit

This repository contains the materials for four UNC Charlotte student teams taking part in the
Fall 2026 research program.

The work is about making software agents work together and use older web applications. All data
and companies in this repository are fictional. Nothing here uses production systems or real
customer information. Read [SECURITY.md](SECURITY.md) and the
[data policy](program/data-policy.md) before starting.

## The four projects

### A1: Using A2A behind Apigee

This project tests how two agents communicate through an enterprise gateway.

The main question is: **Which communication method still works when the gateway stops waiting
after 55 seconds?**

The repository includes timing data, gateway settings, an Apigee stand-in, and a smoke test.
Students build a caller agent and a slower worker agent, test different A2A communication methods,
and explain what would need to change before using A2A with Apigee.

### A2: Handling failures between agents

This project looks at what happens when one part of an agent chain fails.

The main question is: **How should agents report failures and recover while keeping the customer
informed?**

The repository includes a failure catalog, instructions for creating realistic failures, customer
experience guidance, a scoring rubric, and synthetic tasks. Students define the rules for retries,
recovery, compensation, and honest customer updates.

### B1: Mapping an unfamiliar application

This project tests whether an agent can explore a web application and create a useful map of it.

The main question is: **Can an agent discover the pages, controls, states, and transitions in an
application when there is no API or documentation?**

The repository includes a fictional legacy application, a complete answer key, a map grader, a
sample application, and several open-source business applications for additional testing.

### B2: Automating older web applications

This project tests how well an agent can complete long tasks in an application that has no API.

The main question is: **How reliable is a hybrid agent, and what causes it to fail when the user
interface changes?**

The repository includes 30 graded tasks, a task runner, a script-only comparison agent, and a
change simulator that can rename labels, move fields, display pop-ups, and introduce other changes.

## Where to begin

- Students: read [program/onboarding.md](program/onboarding.md).
- A1 and A2 teams: read [track1-a2a/README.md](track1-a2a/README.md).
- B1 and B2 teams: read [track2-computer-use/README.md](track2-computer-use/README.md).
- Mentors and program leads: read [program/milestones.md](program/milestones.md) and
  [program/resource-checklist.md](program/resource-checklist.md).
- Capstone planning: read [capstone/README.md](capstone/README.md).

## What the folders contain

- `program/`: onboarding, milestones, mentoring, resource requirements, containers, and data rules.
- `track1-a2a/`: timing tests, the gateway stand-in, failure examples, customer-experience
  guidance, and synthetic A2A data.
- `track2-computer-use/`: the practice application, graders, tasks, example agents, answer keys,
  open-source applications, and project documentation.
- `capstone/`: how the four projects can be combined into one final demonstration.
- `scripts/`: tools for checking the repository, preparing a handoff, and testing a fresh machine.

## Check that everything works

Use Python 3.12 or newer:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
python scripts/verify_all.py --quick
```

The verification script finds each component's `verify.py` file and runs it. Use
`python scripts/verify_all.py --full` for the longer checks, including the full gateway test and
repeated task runs.

## Important project rules

- Use only the synthetic data provided here. Never use real customer, employee, or production data.
- Keep agents pointed at local test systems only.
- Record the seed, profile, command, and kit version for every reported result.
- Do not change the kit to solve a team project. Put research code in the team's own repository.
- Containers are optional except when running the open-source applications in Track 2. See
  [program/containers.md](program/containers.md).
- Generated data uses a fixed seed. New output must match the committed output exactly.
- Components have their own `README.md` files and include a `verify.py` file when they can be
  checked automatically.

## License

This repository uses the Apache-2.0 license. See [LICENSE](LICENSE). The text is still subject to
Honeywell Legal review before any external publication.
