"""Build the answer key (true application map) by rendering the app against the base snapshot.

For each node x state x role: log in with the Flask test client, resolve the fixture SQL
against ``base.sqlite``, GET (or POST with scraped ``_csrf``/``_ft``/``_wiz`` tokens, after any
prelude requests) with ``MAP_COLLECT`` on, and collect what the UI macros emitted.  Elements
are merged across roles (``roles`` = who sees them); ``_global`` chrome is collected once per
role; edges come from ``leads_to``/``invalid_to``.  Fails loudly on unmapped routes, a state
whose rendered ``data-page`` differs from its declared id, or a dangling edge target.
"""

from __future__ import annotations

import hashlib
import re
import shutil
import sqlite3
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlencode

from flask import g

from .. import create_app
from ..auth import PASSWORD_FOR_ROLE, USERNAME_FOR_ROLE
from ..config import ROLES, VERSION
from ..db import packaged_base
from ..mapmeta import (
    STATE_KEY_ORDER,
    NodeMeta,
    RouteInfo,
    State,
    build_registry,
    node_id,
    rule_to_regex,
    split_node_id,
)
from ..ui import collector

PAGE_ORDER = [
    "auth.login",
    "auth.logout",
    "dashboard",
    "search.results",
    "customers.list",
    "customers.form",
    "customers.detail",
    "contacts.form",
    "addresses.form",
    "parts.list",
    "parts.detail",
    "parts.form",
    "orders.list",
    "orders.detail",
    "orders.wizard.step1",
    "orders.wizard.step2",
    "orders.wizard.step3",
    "orders.created",
    "orders.print",
    "shipments.list",
    "shipments.new",
    "shipments.detail",
    "invoices.list",
    "invoices.new",
    "invoices.detail",
    "tickets.list",
    "tickets.form",
    "tickets.detail",
    "reports.index",
    "reports.sales_by_region",
    "reports.frame.sales_by_region",
    "reports.stock_below_reorder",
    "reports.stock_below_reorder.export",
    "reports.invoice_aging",
    "admin.users.list",
    "admin.users.form",
    "admin.settings",
    "admin.audit",
    "help",
    "errors",
]

IGNORE_URL_PATTERNS = ["^/static/", "^/favicon", "^/control/", "^/ui/"]
TOKEN_RE = {
    "_csrf": re.compile(r'name="_csrf" value="([0-9a-f]+)"'),
    "_ft": re.compile(r'name="_ft" value="([0-9a-f]+)"'),
    "_wiz": re.compile(r'name="_wiz" value="([0-9a-f]+)"'),
}


class KeyBuildError(RuntimeError):
    pass


def _preferred_role(roles: list[str]) -> str:
    return "admin" if "admin" in roles else roles[0]


def _scrape_tokens(html: str) -> dict[str, str]:
    out = {}
    for k, rx in TOKEN_RE.items():
        m = rx.search(html)
        if m:
            out[k] = m.group(1)
    return out


class _Session:
    """A logged-in test client plus the last HTML seen (for token scraping)."""

    def __init__(self, app, role: str | None):
        self.app = app
        self.role = role
        self.client = app.test_client()
        self.last_html = ""
        if role:
            page = self.client.get("/login")
            tokens = _scrape_tokens(page.get_data(as_text=True))
            resp = self.client.post(
                "/login",
                data={
                    "username": USERNAME_FOR_ROLE[role],
                    "password": PASSWORD_FOR_ROLE[role],
                    **tokens,
                },
            )
            if resp.status_code != 302:
                raise KeyBuildError(f"login failed for role {role}: {resp.status_code}")

    def get(self, url: str, headers: dict | None = None):
        resp = self.client.get(url, headers=headers or {})
        self.last_html = resp.get_data(as_text=True)
        return resp

    def post(
        self,
        url: str,
        form: dict,
        *,
        token_url: str | None,
        with_tokens: bool = True,
        headers: dict | None = None,
    ):
        data = dict(form)
        if with_tokens:
            src = token_url or url
            page = self.client.get(src)
            tokens = _scrape_tokens(page.get_data(as_text=True))
            if "_csrf" not in tokens or "_ft" not in tokens:
                raise KeyBuildError(f"could not scrape form tokens from GET {src}")
            data.setdefault("_csrf", tokens["_csrf"])
            data.setdefault("_ft", tokens["_ft"])
            if "_wiz" in tokens:
                data.setdefault("_wiz", tokens["_wiz"])
        resp = self.client.post(url, data=data, headers=headers or {})
        self.last_html = resp.get_data(as_text=True)
        return resp


def _resolve_url(app, route: RouteInfo, st: State, conn: sqlite3.Connection) -> tuple[str, dict]:
    """Return (path, url_kwargs) for a state: explicit url, or url_for(rule) with fixture SQL row."""
    if st.url:
        path = st.url
    else:
        kwargs = {}
        if st.fixture_sql:
            row = conn.execute(st.fixture_sql).fetchone()
            if row is None:
                raise KeyBuildError(
                    f"fixture SQL returned no rows for {route.endpoint} {st.key}: {st.fixture_sql}"
                )
            kwargs = dict(
                zip([d[0] for d in conn.execute(st.fixture_sql).description], row, strict=True)
            )
        with app.test_request_context():
            from flask import url_for

            path = url_for(route.endpoint, **kwargs)
    if st.query:
        path = path + ("&" if "?" in path else "?") + urlencode(st.query)
    return path, {}


def _url_pattern(routes: list[RouteInfo], st: State | None) -> str:
    pats = sorted({rule_to_regex(r.rule) for r in routes})
    body = "|".join(p[1:-1] for p in pats)
    core = f"(?:{body})" if len(pats) > 1 else body
    if st is not None and st.query:
        state_q = {
            k: v
            for k, v in st.query.items()
            if k in ("modal", "tab", "line_edit", "expired", "saved", "category")
        }
        if state_q:
            k, v = next(iter(state_q.items()))
            return f"^{core}\\?(?:.*&)?{re.escape(k)}={re.escape(str(v))}(?:&.*)?$"
    return f"^{core}(?:\\?.*)?$"


def build_answer_key(base_sqlite: Path | None = None, keep_dir: Path | None = None) -> dict:
    base = Path(base_sqlite) if base_sqlite else packaged_base()
    if not base.exists():
        raise KeyBuildError(f"base snapshot not found: {base}")
    tmp = Path(keep_dir) if keep_dir else Path(tempfile.mkdtemp(prefix="meridian-key-"))
    snaps = tmp / "snapshots"
    snaps.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(base, snaps / "base.sqlite")
    shutil.copyfile(base, tmp / "live.sqlite")
    manifest = base.parent / "seed_manifest.json"
    manifest_sha = hashlib.sha256(manifest.read_bytes()).hexdigest() if manifest.exists() else ""

    app = create_app(
        {
            "DATA_DIR": str(tmp),
            "MAP_COLLECT": True,
            "MAP_HINTS": True,
            "TESTING": True,
            "SECRET_KEY": "answer-key-build",
            "TESTING_NO_DELAY": True,
        }
    )
    last: dict = {}

    @app.after_request
    def _capture(resp):
        last["node"] = collector.page_node_id() if getattr(g, "page_id", None) else None
        last["elements"] = collector.collected()
        return resp

    registry = build_registry(app)
    conn = sqlite3.connect(str(base))
    try:
        return _build(app, registry, conn, last, manifest_sha)
    finally:
        conn.close()
        if not keep_dir:
            shutil.rmtree(tmp, ignore_errors=True)


def _build(app, registry: dict[str, NodeMeta], conn, last: dict, manifest_sha: str) -> dict:
    sessions: dict[str | None, _Session] = {}

    def session_for(role: str | None, fresh: bool = False) -> _Session:
        if fresh or role is None:
            return _Session(app, role)
        if role not in sessions:
            sessions[role] = _Session(app, role)
        return sessions[role]

    global_elems: dict[str, dict] = {}
    global_roles: dict[str, set] = {}
    nodes: dict[str, dict] = {}
    order = [p for p in PAGE_ORDER if p in registry] + sorted(
        p for p in registry if p not in PAGE_ORDER
    )

    for page_id in order:
        meta = registry[page_id]
        for route, st in meta.states:
            if not st.emit:
                continue
            nid = node_id(page_id, st.key)
            roles = (
                [st.role]
                if (st.role is not None or page_id == "auth.login")
                else list(st.roles or meta.roles)
            )
            node = nodes.get(nid)
            if node is None:
                node = {
                    "id": nid,
                    "page": page_id,
                    "kind": meta.kind,
                    "route": route.rule,
                    "url_pattern": _url_pattern(meta.routes, st),
                    "methods": sorted({m for r in meta.routes for m in r.methods}),
                    "state_key": {k: (str(v) if v is not True else "1") for k, v in st.key.items()},
                    "title_pattern": f"^{re.escape(meta.title)}" if meta.title else None,
                    "roles": list(st.roles or meta.roles),
                    "fixtures": [],
                    "signature": [],
                    "elements": [],
                }
                nodes[nid] = node
            elems: dict[str, dict] = {}
            elem_roles: dict[str, set] = {}
            fixture_recorded = False
            for role in roles:
                fresh = page_id.startswith("orders.wizard") or page_id == "auth.logout"
                sess = session_for(role, fresh=fresh)
                path, _ = _resolve_url(app, route, st, conn)
                for step in st.prelude:
                    r = sess.post(step["url"], step["form"], token_url=step["url"])
                    if r.status_code not in (200, 302):
                        raise KeyBuildError(f"prelude {step} for {nid} returned {r.status_code}")
                if st.method == "POST":
                    with_tokens = st.expect != 400
                    token_url = path if "GET" in route.methods else "/dashboard"
                    resp = sess.post(
                        path,
                        st.form,
                        token_url=token_url,
                        with_tokens=with_tokens,
                        headers=st.headers,
                    )
                else:
                    resp = sess.get(path, headers=st.headers)
                if resp.status_code != st.expect:
                    raise KeyBuildError(
                        f"{nid} as {role}: expected {st.expect}, got {resp.status_code} for {st.method} {path}"
                    )
                rendered = last.get("node")
                if resp.status_code in (200, 400, 403, 404, 415) and meta.kind != "download":
                    if rendered != nid:
                        raise KeyBuildError(
                            f"{nid} as {role}: rendered data-page={rendered!r} for {st.method} {path}"
                        )
                    ctype = resp.headers.get("Content-Type", "")
                    if "text/html" not in ctype:
                        raise KeyBuildError(f"{nid}: non-HTML response {ctype}")
                for rec in last.get("elements", []):
                    mid = rec["mid"]
                    if mid.startswith("_global."):
                        global_elems.setdefault(mid, rec)
                        global_roles.setdefault(mid, set()).add(role or "anonymous")
                    else:
                        elems.setdefault(mid, rec)
                        elem_roles.setdefault(mid, set()).add(role or "anonymous")
                if not fixture_recorded:
                    fixture: dict = {"role": role or "anonymous", "method": st.method, "url": path}
                    if st.method == "POST":
                        fixture["form"] = dict(st.form)
                    if st.via:
                        fixture["via"] = st.via
                    if st.prelude:
                        fixture["prelude"] = [dict(p) for p in st.prelude]
                    if st.headers:
                        fixture["headers"] = dict(st.headers)
                    if st.note:
                        fixture["note"] = st.note
                    node["fixtures"].append(fixture)
                    fixture_recorded = True
                if page_id == "auth.login" or fresh:
                    pass
            # merge elements into the node (a node id may be produced by several routes)
            existing = {e["mid"]: e for e in node["elements"]}
            for mid, rec in elems.items():
                out = existing.get(mid)
                if out is None:
                    out = _element_out(rec)
                    node["elements"].append(out)
                    existing[mid] = out
                out["roles"] = sorted(set(out["roles"]) | elem_roles[mid], key=_role_key)

    # _global node
    gnode = {
        "id": "_global",
        "page": "_global",
        "kind": "global",
        "route": None,
        "url_pattern": ".*",
        "methods": ["GET"],
        "state_key": {},
        "title_pattern": None,
        "roles": list(ROLES),
        "fixtures": [{"role": "admin", "method": "GET", "url": "/dashboard"}],
        "signature": [],
        "elements": [],
    }
    for mid, rec in global_elems.items():
        out = _element_out(rec)
        out["roles"] = sorted(global_roles[mid], key=_role_key)
        gnode["elements"].append(out)
    gnode["elements"].sort(key=lambda e: e["mid"])

    all_nodes = list(nodes.values()) + [gnode]
    for n in all_nodes:
        n["elements"].sort(key=lambda e: e["mid"])
        n["signature"] = sorted({f"{e['kind']}:{_norm(e['name'])}" for e in n["elements"]})
        n.pop("route", None) if n["route"] is None else None
        if n.get("title_pattern") is None:
            n.pop("title_pattern", None)

    # edges + dangling check
    node_ids = {n["id"] for n in all_nodes}
    page_ids = {n["page"] for n in all_nodes}
    edges: list[dict] = []
    dangling: list[str] = []
    for n in all_nodes:
        for e in n["elements"]:
            to = [{"when": "ok", "node": t} for t in e.get("_leads_to", [])] + [
                {"when": "invalid", "node": t} for t in e.get("_invalid_to", [])
            ]
            for t in to:
                pid, _ = split_node_id(t["node"])
                if t["node"] not in node_ids and pid not in page_ids:
                    dangling.append(f"{n['id']} via {e['mid']} -> {t['node']}")
            if to:
                edges.append(
                    {
                        "from": n["id"],
                        "via": e["mid"],
                        "action": e.pop("_action"),
                        "to": to,
                        "mutating": e["mutating"],
                        "roles": e["roles"],
                    }
                )
            else:
                e.pop("_action", None)
            e.pop("_leads_to", None)
            e.pop("_invalid_to", None)
    if dangling:
        raise KeyBuildError("dangling leads_to targets:\n  " + "\n  ".join(dangling))

    pages = sorted({n["page"] for n in all_nodes if n["page"] != "_global"})
    key = {
        "meta": {
            "app": "meridian",
            "version": VERSION,
            "generated_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "seed_manifest_sha256": manifest_sha,
            "counts": {
                "pages": len(pages),
                "states": len([n for n in all_nodes if n["page"] != "_global"]),
                "elements": sum(len(n["elements"]) for n in all_nodes),
                "edges": len(edges),
            },
        },
        "roles": list(ROLES),
        "ignore_url_patterns": IGNORE_URL_PATTERNS,
        "state_keys": list(STATE_KEY_ORDER),
        "nodes": all_nodes,
        "edges": edges,
    }
    return key


def _role_key(r: str) -> int:
    return ROLES.index(r) if r in ROLES else 99


def _norm(name: str) -> str:
    return re.sub(r"\s+", " ", name.strip().rstrip(":*").strip()).lower()


def _element_out(rec: dict) -> dict:
    out = {
        "mid": rec["mid"],
        "kind": rec["kind"],
        "aria_role": rec["aria_role"],
        "name": rec["name"],
        "form": rec.get("form"),
        "input_name": rec.get("input_name"),
        "roles": [],
        "mutating": bool(rec.get("mutating")),
        "leads_to": list(rec.get("leads_to") or []),
        "required": bool(rec.get("required")),
        "per_row": bool(rec.get("per_row")),
        "_leads_to": list(rec.get("leads_to") or []),
        "_invalid_to": list(rec.get("invalid_to") or []),
        "_action": rec.get("action") or "click",
    }
    if rec.get("options"):
        out["options"] = list(rec["options"])
    return out
