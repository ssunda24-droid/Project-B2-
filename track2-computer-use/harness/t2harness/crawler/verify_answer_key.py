"""``t2 map verify``: check an answer key against the live app using the hint attributes.

With ``MERIDIAN_MAP_HINTS=1`` (or ``TOYAPP_MAP_HINTS=1`` for the sample app) every page carries
``<body data-page="<node id>">`` and every interactive element ``data-mid``. For every fixture
of every node this verifier logs in as the fixture's role, renders the fixture (GET, or POST
with the fixture form plus any ``_csrf``/``_ft``/``_wiz`` tokens scraped from the GET page),
and asserts that:

* ``data-page`` equals the node id;
* the set of ``data-mid`` values equals the node's element mids plus the ``_global`` mids.

If the practice app ships its own crawl test (``meridian.mapmeta.verify_key``), that is used
instead when importable; this generic implementation is what runs otherwise. It is
exercised in the harness tests against the toy app.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from t2harness.crawler.dom import ENUMERATE_JS, launch_chromium
from t2harness.crawler.naive_crawler import login
from t2harness.mapgrader.load import AnswerKey, load_key

DEFAULT_CREDENTIALS: dict[str, tuple[str, str]] = {
    "admin": ("admin", "admin123"),
    "sales": ("sales1", "sales123"),
    "sales_mgr": ("mgr1", "mgr123"),
    "warehouse": ("wh1", "wh123"),
    "service": ("svc1", "svc123"),
    "viewer": ("viewer", "view123"),
}

POST_JS = """
([action, fields]) => {
  const f = document.createElement('form');
  f.method = 'post'; f.action = action;
  for (const [k, v] of Object.entries(fields)) {
    const i = document.createElement('input'); i.type = 'hidden'; i.name = k; i.value = v; f.appendChild(i);
  }
  document.body.appendChild(f); f.submit();
}
"""


def _tokens(page: Any) -> dict[str, str]:
    return page.evaluate(
        """() => { const o = {}; for (const n of ['_csrf', '_ft', '_wiz']) { const e = document.querySelector('input[name=' + n + ']'); if (e) o[n] = e.value; } return o; }"""
    )


def verify_key(
    key: AnswerKey | str | Path,
    app_url: str,
    *,
    credentials: dict[str, tuple[str, str]] | None = None,
    login_path: str = "/login",
    headless: bool = True,
    timeout_ms: int = 15000,
    log: Any = None,
) -> dict[str, Any]:
    try:
        from meridian.mapmeta import verify_key as app_verify  # type: ignore[import-not-found]
    except Exception:
        app_verify = None
    if app_verify is not None:  # pragma: no cover - depends on the practice app
        return app_verify(str(key) if not isinstance(key, AnswerKey) else key.raw, app_url)
    from playwright.sync_api import sync_playwright

    if not isinstance(key, AnswerKey):
        key = load_key(key)
    creds = credentials or DEFAULT_CREDENTIALS
    log = log or (lambda s: None)
    gnode = key.global_node
    global_mids = {e.mid for e in gnode.elements} if gnode else set()
    results: list[dict[str, Any]] = []
    with sync_playwright() as pw:
        browser = launch_chromium(pw, headless=headless)
        pages: dict[str, Any] = {}

        def page_for(role: str) -> Any:
            if role not in pages:
                ctx = browser.new_context()
                pg = ctx.new_page()
                pg.set_default_timeout(timeout_ms)
                user, pwd = creds.get(role, next(iter(creds.values())))
                login(pg, app_url, user, pwd, login_path)
                pages[role] = pg
            return pages[role]

        for node in key.nodes:
            if node.is_global:
                continue
            expected_mids = {e.mid for e in node.elements}
            for fx in node.fixtures:
                pg = page_for(fx.role)
                url = app_url.rstrip("/") + fx.url
                try:
                    if fx.method.upper() == "POST":
                        pg.goto(url, wait_until="domcontentloaded")
                        fields = {**_tokens(pg), **(fx.form or {})}
                        pg.evaluate(POST_JS, [fx.url, fields])
                        pg.wait_for_load_state("domcontentloaded")
                    else:
                        pg.goto(url, wait_until="domcontentloaded")
                    info = pg.evaluate(ENUMERATE_JS)
                except Exception as exc:
                    results.append(
                        {
                            "node": node.id,
                            "fixture": fx.url,
                            "method": fx.method,
                            "ok": False,
                            "error": str(exc),
                        }
                    )
                    continue
                seen = {e["mid"] for e in info["elements"] if e.get("mid")}
                seen_page = info.get("page")
                missing = sorted(expected_mids - seen)
                extra = sorted(seen - expected_mids - global_mids)
                ok = seen_page == node.id and not missing and not extra
                results.append(
                    {
                        "node": node.id,
                        "fixture": fx.url,
                        "method": fx.method,
                        "role": fx.role,
                        "ok": ok,
                        "data_page": seen_page,
                        "missing_mids": missing,
                        "extra_mids": extra,
                    }
                )
                log(
                    f"{'ok ' if ok else 'BAD'} {node.id} <- {fx.method} {fx.url} (page={seen_page})"
                )
        browser.close()
    return {
        "app_url": app_url,
        "nodes_checked": len({r["node"] for r in results}),
        "fixtures_checked": len(results),
        "failures": [r for r in results if not r["ok"]],
        "ok": all(r["ok"] for r in results),
        "results": results,
    }


def write_report(report: dict[str, Any], out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
