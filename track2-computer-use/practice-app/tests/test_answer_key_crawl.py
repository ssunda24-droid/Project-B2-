"""Playwright crawl: the answer key must match the live app exactly (slow; run via verify.py --full).

Starts ``meridian run --hints --control`` on free ports, then as every role visits every
fixture URL in the key and asserts ``<body data-page>`` equals the node id and the set of
non-global ``data-mid`` attributes equals the key's element set for that role (global chrome
must be a subset of ``_global``).  Then it drives every edge: non-mutating edges are clicked
and the destination node asserted; mutating edges are clicked, the destination asserted to be
one of the declared outcomes, and the database reset through the control plane.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import pytest

from meridian.answerkey.builder import build_answer_key
from meridian.auth import PASSWORD_FOR_ROLE, USERNAME_FOR_ROLE
from meridian.mapmeta import split_node_id

pytestmark = pytest.mark.slow
pw = pytest.importorskip("playwright.sync_api")


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _http(method: str, url: str, body: dict | None = None):
    data = json.dumps(body).encode() if body is not None else (b"" if method == "POST" else None)
    req = urllib.request.Request(
        url, data=data, method=method, headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode() or "{}")


@pytest.fixture(scope="module")
def server():
    tmp = Path(tempfile.mkdtemp(prefix="meridian-crawl-"))
    port, cport = _free_port(), _free_port()
    env = dict(os.environ, MERIDIAN_DATA_DIR=str(tmp), PYTHONUTF8="1")
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "meridian.cli",
            "run",
            "--port",
            str(port),
            "--control",
            "--control-port",
            str(cport),
            "--hints",
        ],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    control = f"http://127.0.0.1:{cport}"
    for _ in range(60):
        try:
            if _http("GET", control + "/control/health")["ok"]:
                break
        except Exception:
            time.sleep(0.5)
    else:
        proc.kill()
        raise RuntimeError("app did not start")
    yield {"url": f"http://127.0.0.1:{port}", "control": control}
    proc.kill()
    proc.wait(timeout=10)
    shutil.rmtree(tmp, ignore_errors=True)


@pytest.fixture(scope="module")
def key():
    return build_answer_key()


class Crawler:
    def __init__(self, browser, base: str, control: str, key: dict):
        self.base, self.control, self.key = base, control, key
        self.nodes = {n["id"]: n for n in key["nodes"]}
        self.gmids = {e["mid"]: set(e["roles"]) for e in self.nodes["_global"]["elements"]}
        self.contexts: dict[str, object] = {}
        self.pages: dict[str, object] = {}
        self.logged_in: dict[str, bool] = {}
        self.browser = browser
        self.seen_global: dict[str, set] = {}

    # ---- sessions ----------------------------------------------------------------------
    def page(self, role: str):
        if role not in self.pages:
            ctx = self.browser.new_context()
            page = ctx.new_page()
            page.set_default_timeout(15000)
            page.set_default_navigation_timeout(15000)
            page.on("dialog", lambda d: d.accept())
            self.contexts[role], self.pages[role] = ctx, page
            self.logged_in[role] = False
        return self.pages[role]

    def ensure_login(self, role: str):
        page = self.page(role)
        if role == "anonymous":
            return page
        if not self.logged_in.get(role):
            page.goto(self.base + "/login")
            if self.node_of(page) == "dashboard":  # cookie still valid
                self.logged_in[role] = True
                return page
            page.locator('[data-mid="auth.login.username"]').fill(USERNAME_FOR_ROLE[role])
            page.locator('[data-mid="auth.login.password"]').fill(PASSWORD_FOR_ROLE[role])
            page.locator('[data-mid="auth.login.submit"]').click()
            page.wait_for_load_state()
            assert self.node_of(page) == "dashboard", (
                f"login failed for {role}: {self.node_of(page)}"
            )
            self.logged_in[role] = True
        return page

    def logout_all(self):
        for r in self.logged_in:
            self.logged_in[r] = False

    def reset(self):
        _http("POST", self.control + "/control/reset")
        self.logout_all()

    # ---- helpers -----------------------------------------------------------------------
    @staticmethod
    def node_of(page) -> str | None:
        return page.get_attribute("body", "data-page")

    @staticmethod
    def mids(page) -> set[str]:
        return set(
            page.eval_on_selector_all(
                "[data-mid]", "els => els.map(e => e.getAttribute('data-mid'))"
            )
        )

    def discard_draft(self, page):
        page.goto(self.base + "/dashboard")
        btn = page.locator('[data-mid="_global.wizard.discard"]')
        if btn.count():
            btn.first.click()
            page.wait_for_load_state()

    def fill_form(self, page, form: dict):
        for k, v in form.items():
            if k.startswith("_"):
                continue
            loc = page.locator(f'[name="{k}"]').first
            tag = loc.evaluate("el => el.tagName.toLowerCase() + ':' + (el.type || '')")
            if tag.startswith("select"):
                auto = loc.get_attribute("data-autosubmit")
                loc.select_option(str(v))
                if auto:
                    page.wait_for_load_state()
                    time.sleep(0.2)
            elif tag == "input:checkbox":
                loc.set_checked(bool(v))
            else:
                loc.fill(str(v))

    def post_step(self, page, step: dict, expect_400: bool = False):
        url, form, via = step["url"], step.get("form", {}), step.get("via")
        if expect_400:
            page.goto(self.base + "/dashboard")
            with page.expect_navigation():
                page.evaluate(
                    "(u) => { const f = document.createElement('form'); f.method = 'post'; f.action = u; document.body.appendChild(f); f.submit(); }",
                    url,
                )
            page.wait_for_load_state()
            return
        page.goto(self.base + url)
        self.fill_form(page, form)
        if via:
            el = page.locator(f'[data-mid="{via}"]').first
            if el.evaluate("el => el.tagName.toLowerCase()") != "select":
                el.click()
                page.wait_for_load_state()

    def perform_fixture(self, role: str, node: dict):
        fx = node["fixtures"][0]
        page = self.ensure_login(role)
        if node["page"] == "auth.logout":  # POST-only: drive it through the account menu
            page.goto(self.base + "/dashboard")
            page.locator('[data-mid="_global.user.logout"]').first.evaluate("el => el.click()")
            page.wait_for_load_state()
            assert self.node_of(page) == "auth.login", (
                f"logout as {role} landed on {self.node_of(page)!r}"
            )
            self.logged_in[role] = False
            return page
        if node["page"].startswith("orders.wizard"):
            self.discard_draft(page)
        for step in fx.get("prelude", []):
            self.post_step(page, step)
        if fx["method"] == "GET":
            headers = fx.get("headers") or {}
            if headers:
                page.set_extra_http_headers(headers)
            page.goto(self.base + fx["url"])
            if headers:
                page.set_extra_http_headers({})
        else:
            self.post_step(page, fx, expect_400=(node["id"] == "errors[code=400]"))
        return page

    # ---- checks ------------------------------------------------------------------------
    def check_state(self, node: dict, role: str) -> None:
        page = self.perform_fixture(role, node)
        if node["page"] == "auth.logout":
            return
        assert self.node_of(page) == node["id"], (
            f"{role} {node['fixtures'][0]['url']}: data-page={self.node_of(page)!r}"
        )
        present = self.mids(page)
        present_global = {m for m in present if m.startswith("_global.")}
        present_local = present - present_global
        expected = {e["mid"] for e in node["elements"] if role in e["roles"]}
        assert present_local == expected, (
            f"{node['id']} as {role}: missing={sorted(expected - present_local)} extra={sorted(present_local - expected)}"
        )
        for m in present_global:
            assert m in self.gmids and role in self.gmids[m], (
                f"{node['id']} as {role}: unexpected global mid {m}"
            )
        self.seen_global.setdefault(role, set()).update(present_global)

    def follow_edge(self, edge: dict) -> str:
        src = self.nodes[edge["from"]]
        role = "admin" if "admin" in edge["roles"] else edge["roles"][0]
        if src["id"] == "_global":
            page = self.ensure_login(role)
            if edge["via"].startswith("_global.wizard"):
                page.goto(self.base + "/orders/new/step1")
            page.goto(self.base + "/dashboard")
        else:
            page = self.perform_fixture(role, src)
        targets = [t["node"] for t in edge["to"]]
        target_nodes = [self.nodes.get(t) for t in targets]
        loc = page.locator(f'[data-mid="{edge["via"]}"]').first
        assert loc.count(), f"{edge['from']} via {edge['via']}: element not found"
        # typed confirmations (order cancel) and download / new-tab targets
        loc.evaluate(
            "el => { const f = el.closest('form'); if (!f) return; f.querySelectorAll('[data-typed-confirm]').forEach(i => { i.value = i.getAttribute('data-typed-confirm'); i.dispatchEvent(new Event('keyup')); }); }"
        )
        kinds = {n["kind"] for n in target_nodes if n}
        if "download" in kinds:
            with page.expect_download():
                loc.click()
            return "download"
        if loc.get_attribute("target") == "_blank":
            with page.context.expect_page() as new_page_info:
                loc.evaluate("el => el.click()")
            new_page = new_page_info.value
            new_page.wait_for_load_state()
            dest = new_page.get_attribute("body", "data-page")
            new_page.close()
        else:
            behind_modal = bool(src.get("state_key", {}).get("modal")) and not loc.evaluate(
                "el => !!el.closest('[data-modal]')"
            )
            if (
                edge["action"] == "select"
                and loc.evaluate("el => el.tagName.toLowerCase()") == "select"
            ):
                opts = loc.locator("option").count()
                loc.select_option(index=min(1, opts - 1))
            elif edge["action"] == "select":  # auto-submit checkbox
                loc.click()
            elif loc.is_visible() and not behind_modal:
                loc.click()
            else:
                loc.evaluate("el => el.click()")
            page.wait_for_load_state()
            time.sleep(0.15)
            dest = self.node_of(page)
        ok = False
        for t in targets:
            tp, tstate = split_node_id(t)
            # a bare page id (no state part) accepts any state of that page
            if dest == t or (not tstate and dest and split_node_id(dest)[0] == tp):
                ok = True
        if not ok and edge["mutating"]:
            # a mutating click may also land on the (unchanged) source state after validation
            ok = dest == src["id"] or (dest and split_node_id(dest)[0] == src["page"])
        assert ok, (
            f"{edge['from']} via {edge['via']} ({role}): landed on {dest!r}, expected one of {targets}"
        )
        if dest == "auth.login":
            self.logged_in[role] = False
        if edge["mutating"]:
            self.reset()
        return dest


def _launch(p):
    """Launch Chromium; fall back to any Chromium under ms-playwright (offline machines)."""
    explicit = os.environ.get("MERIDIAN_CHROMIUM")
    if explicit:
        return p.chromium.launch(executable_path=explicit)
    try:
        return p.chromium.launch()
    except Exception as first:  # noqa: BLE001 - any launch failure triggers the fallback
        root = Path(
            os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
            or Path.home() / "AppData" / "Local" / "ms-playwright"
        )
        candidates = sorted(root.glob("chromium-*/chrome-win*/chrome.exe")) + sorted(
            root.glob(
                "chromium_headless_shell-*/chrome-headless-shell-win*/chrome-headless-shell.exe"
            )
        )
        for exe in reversed(candidates):
            try:
                return p.chromium.launch(executable_path=str(exe))
            except Exception:  # noqa: BLE001
                continue
        raise first


def test_answer_key_matches_live_app(server, key):
    with pw.sync_playwright() as p:
        browser = _launch(p)
        try:
            crawler = Crawler(browser, server["url"], server["control"], key)
            crawler.reset()
            states = 0
            for node in key["nodes"]:
                if node["page"] == "_global" or node["kind"] == "download":
                    continue
                fx_role = node["fixtures"][0]["role"]
                roles = (
                    [fx_role]
                    if (fx_role == "anonymous" or node["page"] == "errors")
                    else node["roles"]
                )
                for role in roles:
                    crawler.check_state(node, role)
                    states += 1
                    if node["page"] == "auth.logout":
                        crawler.logged_in[role] = False
            # every global element must have been seen for at least one role that owns it
            seen = set().union(*crawler.seen_global.values()) if crawler.seen_global else set()
            assert seen == set(crawler.gmids), (
                f"global mids never rendered: {sorted(set(crawler.gmids) - seen)} / unexpected: {sorted(seen - set(crawler.gmids))}"
            )
            crawler.reset()
            edges = 0
            failures: list[str] = []
            for edge in key["edges"]:
                try:
                    crawler.follow_edge(edge)
                    edges += 1
                except Exception as exc:  # noqa: BLE001 - collect every edge failure, report at the end
                    failures.append(
                        f"{edge['from']} via {edge['via']}: {str(exc).splitlines()[0][:200]}"
                    )
                    crawler.reset()
            print(
                f"\ncrawl verified {states} (state, role) renders and {edges} edges; {len(failures)} edge failures"
            )
            assert not failures, "edge failures:\n  " + "\n  ".join(failures)
            assert states > 300 and edges == len(key["edges"])
        finally:
            browser.close()
