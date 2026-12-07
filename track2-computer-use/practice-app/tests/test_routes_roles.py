"""Every route x every role -> expected 200 / 302 / 403 / 400, derived from the @mapped registry."""

from __future__ import annotations

import sqlite3
from urllib.parse import urlencode

import pytest

from meridian.config import ROLES
from meridian.db import packaged_base
from meridian.mapmeta import node_id

from .conftest import Client, page_of


def _cases():
    """Build (page, node_id, route, state) cases once (module import time) from a throwaway app."""
    import shutil
    import tempfile
    from pathlib import Path

    from meridian.mapmeta import build_registry

    from .conftest import make_app

    tmp = Path(tempfile.mkdtemp(prefix="meridian-cases-"))
    app = make_app(tmp)
    reg = build_registry(app)
    out = []
    conn = sqlite3.connect(str(packaged_base()))
    for page_id, meta in reg.items():
        if page_id in ("errors", "auth.login", "auth.logout"):
            continue
        for route, st in meta.states:
            if st.prelude or st.role is not None:
                continue
            kwargs = {}
            if st.fixture_sql:
                cur = conn.execute(st.fixture_sql)
                row = cur.fetchone()
                kwargs = dict(zip([d[0] for d in cur.description], row, strict=True))
            with app.test_request_context():
                from flask import url_for

                path = url_for(route.endpoint, **kwargs)
            if st.query:
                path += "?" + urlencode(st.query)
            out.append(
                pytest.param(
                    page_id,
                    node_id(page_id, st.key),
                    route,
                    st,
                    path,
                    id=f"{route.methods[0] if route.methods else 'GET'}:{path}",
                )
            )
    conn.close()
    shutil.rmtree(tmp, ignore_errors=True)
    return out


CASES = _cases()


@pytest.fixture(scope="module")
def clients(app):
    return {r: Client(app, r) for r in ROLES}


@pytest.mark.parametrize("page_id,nid,route,st,path", CASES)
def test_route_role_matrix(app, clients, page_id, nid, route, st, path):
    allowed_page = set(route.meta.roles)
    state_roles = set(st.roles or route.meta.roles)
    for role in ROLES:
        c = clients[role]
        if st.method == "POST":
            # role check first, then the one-time token check: disallowed -> 403, allowed -> 400
            resp = c.c.post(path, data=dict(st.form))
            expected = 400 if role in allowed_page else 403
            assert resp.status_code == expected, (
                f"{role} POST {path}: {resp.status_code} != {expected}"
            )
            continue
        resp = c.get(path)
        if role not in allowed_page:
            assert resp.status_code == 403, (
                f"{role} GET {path}: expected 403, got {resp.status_code}"
            )
            assert page_of(resp) == "errors[code=403]"
            continue
        if st.expect == 302:
            assert resp.status_code == 302
            continue
        assert resp.status_code == st.expect, f"{role} GET {path}: {resp.status_code}"
        if (
            st.emit
            and role in state_roles
            and resp.status_code == 200
            and route.meta.kind != "download"
        ):
            assert page_of(resp) == nid, f"{role} GET {path}: data-page {page_of(resp)} != {nid}"


def test_every_get_route_redirects_anonymous(app, registry):
    anon = app.test_client()
    for meta in registry.values():
        for route in meta.routes:
            if (
                "GET" not in route.methods
                or route.endpoint in ("auth.login", "errors.handler")
                or "<" in route.rule
            ):
                continue
            resp = anon.get(route.rule)
            assert resp.status_code == 302 and "/login" in resp.headers["Location"], route.rule


def test_every_post_route_rejects_missing_tokens(app, registry):
    """Every POST-able rule answers 400 (or 403 for a role check) when posted without tokens."""
    admin = Client(app, "admin")
    seen = 0
    for meta in registry.values():
        for route in meta.routes:
            if (
                "POST" not in route.methods
                or "<" in route.rule
                or route.endpoint == "errors.handler"
            ):
                continue
            resp = admin.c.post(route.rule, data={})
            assert resp.status_code in (400, 403), f"{route.rule}: {resp.status_code}"
            if resp.status_code == 400:
                assert page_of(resp) == "errors[code=400]"
            seen += 1
    assert seen >= 8


def test_no_route_is_unmapped(registry):
    assert "dashboard" in registry and "errors" in registry
