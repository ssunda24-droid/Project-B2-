"""Script-only baseline agent (no LLM): deterministic Playwright scripts per task.

Dispatch structure:

* read ``task.json`` from ``T2_TASK_FILE``;
* look the task id up in ``tasks_impl.REGISTRY`` (``{task_id: callable(page, task, counter)}``);
* log in with the credentials from the environment, run the script, write ``agent_report.json``
  with ``llm_steps: 0`` and the number of scripted steps.

Twelve tasks are implemented (see ``tasks_impl/__init__.py``); for any other task the agent
exits immediately with a report whose ``notes`` start with ``not_implemented`` (the runner
counts that as a fail, as intended).

    t2 tasks run --agent "python agents/baseline_script/run.py" --task T-001 --repeat 10

Environment knobs (all optional): ``T2_HEADED=1`` shows the browser, ``T2_TRACE=0`` disables
the Playwright trace, ``T2_CHROMIUM_PATH`` points at a Chromium executable when
``playwright install`` is not possible (the harness helper is used when importable).
"""

from __future__ import annotations

import glob
import json
import os
import sys
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from tasks_impl import REGISTRY, StepCounter  # noqa: E402


def write_report(run_dir: Path, steps: int, notes: str) -> None:
    report = {
        "actions": steps,
        "llm_calls": 0,
        "llm_steps": 0,
        "scripted_steps": steps,
        "model": "none",
        "cost_usd": 0.0,
        "notes": notes,
    }
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "agent_report.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )


def launch_browser(pw, *, headless: bool):
    """Launch Chromium, surviving a missing/mismatched ``playwright install``.

    Prefers the harness helper (``t2harness.crawler.dom.launch_chromium``); otherwise
    ``T2_CHROMIUM_PATH`` -> Playwright's default -> any Chromium in the ms-playwright cache.
    """
    try:
        from t2harness.crawler.dom import launch_chromium
    except ImportError:
        launch_chromium = None
    if launch_chromium is not None:
        return launch_chromium(pw, headless=headless)
    explicit = os.environ.get("T2_CHROMIUM_PATH")
    if explicit:
        return pw.chromium.launch(headless=headless, executable_path=explicit)
    try:
        return pw.chromium.launch(headless=headless)
    except Exception as first:
        last: Exception = first
    roots = [
        os.environ.get("PLAYWRIGHT_BROWSERS_PATH"),
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "ms-playwright"),
        os.path.expanduser("~/.cache/ms-playwright"),
        os.path.expanduser("~/Library/Caches/ms-playwright"),
    ]
    names = ["chrome-headless-shell.exe", "chrome.exe", "chrome-headless-shell", "chrome"]
    for root in roots:
        if not root or not os.path.isdir(root):
            continue
        for name in names:
            for exe in sorted(glob.glob(os.path.join(root, "chromium*", "*", name)), reverse=True):
                try:
                    return pw.chromium.launch(headless=headless, executable_path=exe)
                except Exception as exc:
                    last = exc
    raise last


def login(page, app_url: str, username: str, password: str, counter: StepCounter) -> None:
    page.goto(f"{app_url}/login")
    page.get_by_label("Username").fill(username)
    page.get_by_label("Password").fill(password)
    page.get_by_role("button", name="Sign In", exact=True).click()
    page.wait_for_load_state("load")
    counter.add(4)


def main() -> int:
    task_file = os.environ["T2_TASK_FILE"]
    run_dir = Path(os.environ.get("T2_RUN_DIR", "."))
    app_url = os.environ.get("T2_APP_URL", "http://127.0.0.1:5050").rstrip("/")
    task = json.loads(Path(task_file).read_text(encoding="utf-8"))
    creds = task.get("credentials") or {}
    username = os.environ.get("T2_USERNAME") or creds.get("username", "")
    password = os.environ.get("T2_PASSWORD") or creds.get("password", "")
    tid = task["task_id"]
    counter = StepCounter()
    impl = REGISTRY.get(tid)
    if impl is None:
        print(f"baseline_script: not_implemented {tid}; doing nothing", file=sys.stderr)
        write_report(run_dir, 0, f"not_implemented: no baseline script for {tid}")
        return 0
    from playwright.sync_api import sync_playwright

    t0 = time.time()
    notes = "ok"
    trace = os.environ.get("T2_TRACE", "1") != "0"
    with sync_playwright() as pw:
        browser = launch_browser(pw, headless=os.environ.get("T2_HEADED") != "1")
        context = browser.new_context()
        if trace:
            context.tracing.start(screenshots=True, snapshots=True)
        page = context.new_page()
        page.set_default_timeout(15000)
        # Native confirm()/alert()/beforeunload dialogs: accept and log them.
        page.on(
            "dialog",
            lambda d: (print(f"dialog[{d.type}]: {d.message}", file=sys.stderr), d.accept()),
        )
        try:
            login(page, app_url, username, password, counter)
            impl(page, task, counter)
        except Exception as exc:  # the database decides; we only report
            notes = f"script error: {exc!r}"
            traceback.print_exc()
            try:
                page.screenshot(path=str(run_dir / "error.png"))
            except Exception:
                pass
        finally:
            if trace:
                try:
                    context.tracing.stop(path=str(run_dir / "trace.zip"))
                except Exception:
                    pass
            browser.close()
    write_report(run_dir, counter.steps, f"{notes}; {time.time() - t0:.1f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
