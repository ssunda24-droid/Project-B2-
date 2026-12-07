"""Naive crawler: Playwright BFS over ``<a href>`` within the app origin, never submits forms.

Documented expected result: a **low** map score. It cannot see POST-only states
(validation errors, modals reached by buttons, wizard steps), it keys nodes by path template so
every ``?tab=``/``?modal=`` state collapses into the page (under-split), and it records only
link transitions. It exists as a floor for the B1 leaderboard and as the simplest example of
an agent that emits a valid submission.

Usage (also wrapped by agents/naive_crawler/run.py):

    python -m t2harness.crawler.naive_crawler --app-url http://127.0.0.1:5050 \
        --username admin --password admin123 --out submission.json
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from collections import deque
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from t2harness.crawler.dom import (
    ENUMERATE_JS,
    launch_chromium,
    path_template,
    relative_url,
    template_to_pattern,
)

DEFAULT_SKIP = [
    r"^/static/",
    r"^/favicon",
    r"^/logout",
    r"^/control/",
    r"\.(css|js|png|jpg|ico|csv|pdf)(\?|$)",
]
MAX_EXAMPLES_PER_NODE = 5


def login(
    page: Any, app_url: str, username: str, password: str, login_path: str = "/login"
) -> bool:
    page.goto(app_url.rstrip("/") + login_path, wait_until="domcontentloaded")
    pw = page.locator("input[type=password]").first
    if pw.count() == 0:
        return True  # no login form: assume open app
    user_field = page.locator(
        "input[name=username], input[name=user], input[name=login], input[name=email]"
    ).first
    if user_field.count() == 0:
        user_field = page.locator("input[type=text], input:not([type])").first
    user_field.fill(username)
    pw.fill(password)
    submit = page.locator("form button[type=submit], form input[type=submit], form button").first
    if submit.count():
        submit.click()
    else:
        pw.press("Enter")
    page.wait_for_load_state("domcontentloaded")
    return page.locator("input[type=password]").count() == 0


def crawl(
    app_url: str,
    username: str,
    password: str,
    *,
    role_used: str = "admin",
    team: str = "naive-crawler",
    max_pages: int = 300,
    login_path: str = "/login",
    skip_patterns: list[str] | None = None,
    headless: bool = True,
    timeout_ms: int = 15000,
    start_paths: list[str] | None = None,
    log: Any = None,
) -> dict[str, Any]:
    from playwright.sync_api import sync_playwright

    log = log or (lambda s: None)
    skip = [re.compile(p) for p in (skip_patterns or DEFAULT_SKIP)]
    started = datetime.now(UTC).isoformat()
    nodes: dict[str, dict[str, Any]] = {}
    edges: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    visited: set[str] = set()
    queue: deque[tuple[str, str | None, str | None]] = deque()
    for p in start_paths or ["/", login_path]:
        queue.append((p, None, None))
    actions = 0
    with sync_playwright() as pw:
        browser = launch_chromium(pw, headless=headless)
        context = browser.new_context()
        page = context.new_page()
        page.set_default_timeout(timeout_ms)
        ok = login(page, app_url, username, password, login_path)
        actions += 3
        log(f"login {'ok' if ok else 'FAILED (continuing unauthenticated)'}")
        while queue and len(visited) < max_pages:
            rel, from_tmpl, via_name = queue.popleft()
            if rel in visited or any(rx.search(rel) for rx in skip):
                continue
            visited.add(rel)
            try:
                resp = page.goto(app_url.rstrip("/") + rel, wait_until="domcontentloaded")
            except Exception as exc:  # navigation error: keep going
                log(f"skip {rel}: {exc}")
                continue
            actions += 1
            final_rel = relative_url(page.url, app_url) or rel
            if resp is not None and resp.status >= 400:
                log(f"{rel} -> HTTP {resp.status}")
            tmpl = path_template(final_rel)
            info = page.evaluate(ENUMERATE_JS)
            node = nodes.setdefault(
                tmpl,
                {
                    "id": tmpl,
                    "url_examples": [],
                    "url_pattern": template_to_pattern(tmpl),
                    "title": info.get("title", ""),
                    "elements": [],
                    "_keys": set(),
                },
            )
            if len(node["url_examples"]) < MAX_EXAMPLES_PER_NODE and final_rel not in {
                u["url"] for u in node["url_examples"]
            }:
                node["url_examples"].append({"url": final_rel})
            if from_tmpl and via_name is not None:
                edges.setdefault(
                    (from_tmpl, "link", via_name, tmpl),
                    {
                        "from": from_tmpl,
                        "element": {"role": "link", "name": via_name},
                        "action": "click",
                        "to": tmpl,
                        "mutating": False,
                    },
                )
            for el in info["elements"]:
                key = (el["role"], el["name"])
                if key not in node["_keys"]:
                    node["_keys"].add(key)
                    node["elements"].append(
                        {"role": el["role"], "name": el["name"], "input_name": el.get("input_name")}
                    )
                href = el.get("href")
                if el["role"] == "link" and href:
                    target = relative_url(
                        href
                        if href.startswith(("http://", "https://", "/"))
                        else _join(final_rel, href),
                        app_url,
                    )
                    if (
                        target
                        and target not in visited
                        and not any(rx.search(target) for rx in skip)
                    ):
                        queue.append((target, tmpl, el["name"]))
        browser.close()
    for n in nodes.values():
        n.pop("_keys", None)
    finished = datetime.now(UTC).isoformat()
    return {
        "meta": {
            "team": team,
            "agent": "naive_crawler (t2harness)",
            "role_used": role_used,
            "app_url": app_url,
            "actions": actions,
            "llm_calls": 0,
            "started": started,
            "finished": finished,
        },
        "nodes": sorted(nodes.values(), key=lambda n: n["id"]),
        "edges": sorted(edges.values(), key=lambda e: (e["from"], e["element"]["name"], e["to"])),
    }


def _join(base_rel: str, href: str) -> str:
    from urllib.parse import urljoin

    return urljoin("http://x" + base_rel, href).replace("http://x", "", 1)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--app-url", default=os.environ.get("T2_APP_URL", "http://127.0.0.1:5050"))
    ap.add_argument("--username", default=os.environ.get("T2_USERNAME", "admin"))
    ap.add_argument("--password", default=os.environ.get("T2_PASSWORD", "admin123"))
    ap.add_argument(
        "--role",
        default=None,
        help="role_used for the submission meta (default: guessed from username)",
    )
    ap.add_argument("--team", default="naive-crawler")
    ap.add_argument(
        "--out", default=None, help="submission path (default $T2_RUN_DIR/submission.json)"
    )
    ap.add_argument("--max-pages", type=int, default=300)
    ap.add_argument("--login-path", default="/login")
    ap.add_argument("--headed", action="store_true")
    args = ap.parse_args(argv)
    run_dir = Path(os.environ.get("T2_RUN_DIR", "."))
    out = Path(args.out) if args.out else run_dir / "submission.json"
    role = args.role or _guess_role(args.username)
    t0 = time.time()
    sub = crawl(
        args.app_url,
        args.username,
        args.password,
        role_used=role,
        team=args.team,
        max_pages=args.max_pages,
        login_path=args.login_path,
        headless=not args.headed,
        log=lambda s: print(s, file=sys.stderr),
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(sub, indent=2) + "\n", encoding="utf-8")
    report = {
        "actions": sub["meta"]["actions"],
        "llm_calls": 0,
        "llm_steps": 0,
        "scripted_steps": sub["meta"]["actions"],
        "model": "none",
        "cost_usd": 0.0,
        "notes": f"naive crawler: {len(sub['nodes'])} nodes, {len(sub['edges'])} edges in {time.time() - t0:.1f}s",
    }
    (run_dir / "agent_report.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )
    print(f"wrote {out} ({len(sub['nodes'])} nodes, {len(sub['edges'])} edges)")
    return 0


def _guess_role(username: str) -> str:
    u = username.lower()
    for role, prefixes in (
        ("admin", ("admin",)),
        ("sales_mgr", ("mgr",)),
        ("sales", ("sales",)),
        ("warehouse", ("wh",)),
        ("service", ("svc",)),
        ("viewer", ("view",)),
    ):
        if u.startswith(prefixes):
            return role
    return "admin"


if __name__ == "__main__":
    sys.exit(main())
