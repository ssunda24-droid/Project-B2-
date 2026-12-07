"""``t2 map record``: drive the app by hand in a headed browser and get a draft submission.

Every navigation is captured (URL, title, enumerated elements) and grouped by path template;
closing the browser writes a submission-schema JSON that can be edited into a hand-built key
draft (the OSS-app "one module" stretch) or graded as-is.
"""

from __future__ import annotations

import json
import sys
import time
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


def record(
    app_url: str, out: Path, *, role_used: str = "admin", team: str = "record-mode", log: Any = None
) -> dict[str, Any]:
    from playwright.sync_api import sync_playwright

    log = log or (lambda s: print(s, file=sys.stderr))
    nodes: dict[str, dict[str, Any]] = {}
    edges: dict[tuple[str, str, str], dict[str, Any]] = {}
    last_tmpl: str | None = None
    started = datetime.now(UTC).isoformat()
    actions = 0

    def capture(page: Any) -> None:
        nonlocal last_tmpl, actions
        rel = relative_url(page.url, app_url)
        if rel is None:
            return
        try:
            info = page.evaluate(ENUMERATE_JS)
        except Exception:
            return
        actions += 1
        tmpl = path_template(rel)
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
        if rel not in {u["url"] for u in node["url_examples"]} and len(node["url_examples"]) < 10:
            node["url_examples"].append({"url": rel})
        for el in info["elements"]:
            k = (el["role"], el["name"])
            if k not in node["_keys"]:
                node["_keys"].add(k)
                node["elements"].append(
                    {"role": el["role"], "name": el["name"], "input_name": el.get("input_name")}
                )
        if last_tmpl and last_tmpl != tmpl:
            edges.setdefault(
                (last_tmpl, "navigate", tmpl),
                {
                    "from": last_tmpl,
                    "element": {"role": "link", "name": "(navigation)"},
                    "action": "navigate",
                    "to": tmpl,
                },
            )
        last_tmpl = tmpl
        log(f"captured {rel} -> {tmpl} ({len(info['elements'])} elements)")

    with sync_playwright() as pw:
        browser = launch_chromium(pw, headless=False)
        context = browser.new_context()
        page = context.new_page()
        page.on("load", lambda: capture(page))
        page.goto(app_url)
        log("Record mode: browse the app; close the browser window to finish.")
        try:
            while not page.is_closed():
                time.sleep(0.5)
        except KeyboardInterrupt:
            pass
        try:
            browser.close()
        except Exception:
            pass
    for n in nodes.values():
        n.pop("_keys", None)
    sub = {
        "meta": {
            "team": team,
            "agent": "record_mode (t2harness)",
            "role_used": role_used,
            "app_url": app_url,
            "actions": actions,
            "llm_calls": 0,
            "started": started,
            "finished": datetime.now(UTC).isoformat(),
        },
        "nodes": sorted(nodes.values(), key=lambda n: n["id"]),
        "edges": sorted(edges.values(), key=lambda e: (e["from"], e["to"])),
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(sub, indent=2) + "\n", encoding="utf-8")
    return sub
