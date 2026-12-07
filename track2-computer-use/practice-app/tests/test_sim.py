"""Change simulator: profiles render every fixture page, none is byte-identical, determinism, fairness."""

from __future__ import annotations

import re
import shutil
import sqlite3
import tempfile
from pathlib import Path
from urllib.parse import urlencode

import pytest

from meridian.config import ROLES
from meridian.control import create_control_app
from meridian.db import packaged_base
from meridian.mapmeta import build_registry
from meridian.sim import (
    CATALOG,
    builtin_profile_names,
    implemented_ids,
    load_profile,
    make_mutator,
    resolve_profile,
)

from .conftest import Client, make_app, page_of

PROFILES = builtin_profile_names()
TOKEN_STRIP = re.compile(r'name="(_csrf|_ft|_wiz)" value="[0-9a-f]+"')


def fixture_urls(app) -> list[tuple[str, str]]:
    reg = build_registry(app)
    conn = sqlite3.connect(str(packaged_base()))
    out = []
    for page_id, meta in reg.items():
        if page_id in ("errors", "auth.login", "auth.logout"):
            continue
        for route, st in meta.states:
            if (
                st.method != "GET"
                or not st.emit
                or st.prelude
                or st.role is not None
                or st.expect != 200
            ):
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
            role = "admin" if "admin" in (st.roles or meta.roles) else (st.roles or meta.roles)[0]
            out.append((role, path))
    conn.close()
    return out


@pytest.fixture(scope="module")
def sim_app():
    tmp = Path(tempfile.mkdtemp(prefix="meridian-sim-"))
    app = make_app(tmp)
    yield app
    shutil.rmtree(tmp, ignore_errors=True)


def test_catalog_and_profiles():
    assert len(implemented_ids()) >= 15
    for mid in (
        "rename_labels",
        "shuffle_ids_classes",
        "theme_swap",
        "detach_labels",
        "reorder_form_fields",
        "reorder_columns",
        "move_action_bar",
        "shuffle_select_options",
        "nav_restructure",
        "rename_input_names",
        "paginate_smaller",
        "inject_modal_notice",
        "session_expiry_popup",
        "loading_delay",
        "focus_steal",
        "native_dialog_swap",
        "beforeunload_guard",
        "flaky_submit",
    ):
        assert CATALOG[mid].implemented, mid
    for mid in ("extra_confirm_step", "wizard_step_split", "required_field_added"):
        assert not CATALOG[mid].implemented
    assert set(PROFILES) == {
        "none",
        "P1-cosmetic",
        "P2-structural",
        "P3-behavioral",
        "P4-flow",
        "P5-chaos",
    }
    for name in PROFILES:
        resolved = resolve_profile(load_profile(name))
        assert resolved["profile"] == name
    with pytest.raises(NotImplementedError):
        resolve_profile({"profile": "x", "seed": 1, "mutations": [{"id": "wizard_step_split"}]})
    with pytest.raises(ValueError):
        resolve_profile({"profile": "x", "seed": 1, "mutations": [{"id": "bogus"}]})
    with pytest.raises(ValueError):
        resolve_profile(
            {
                "profile": "x",
                "seed": 1,
                "mutations": [{"id": "rename_labels", "params": {"nope": 1}}],
            }
        )


def test_same_seed_same_state_hash():
    a = make_mutator({"profile": "P2-structural", "seed": 7}).state()
    b = make_mutator({"profile": "P2-structural", "seed": 7}).state()
    c = make_mutator({"profile": "P2-structural", "seed": 8}).state()
    assert a == b and a["state_hash"] == b["state_hash"]
    assert a["state_hash"] != c["state_hash"]
    assert [m["id"] for m in a["mutations"]][:3] == [
        "rename_labels",
        "shuffle_ids_classes",
        "theme_swap",
    ]
    assert a["mutations"][0]["params"] == {"coverage": 0.8, "keep_case": True}


def test_mutator_is_deterministic_and_reversible():
    m1 = make_mutator(
        {
            "profile": "t",
            "seed": 3,
            "mutations": [
                {"id": "rename_labels"},
                {"id": "rename_input_names"},
                {"id": "shuffle_ids_classes"},
                {"id": "reorder_form_fields"},
            ],
        }
    )
    m2 = make_mutator(
        {
            "profile": "t",
            "seed": 3,
            "mutations": [
                {"id": "rename_labels"},
                {"id": "rename_input_names"},
                {"id": "shuffle_ids_classes"},
                {"id": "reorder_form_fields"},
            ],
        }
    )
    assert m1.label("Save") == m2.label("Save") and m1.label("Save") != "Save"
    assert m1.label("Unknown label") == "Unknown label"
    for name in ("name", "credit_limit", "ship_to_address_id", "line_12"):
        mutated = m1.input_name(name)
        assert mutated != name and m1.reverse_input_name(mutated) == name
    assert m1.input_name("_csrf") == "_csrf"
    assert m1.attr_id("x.y") == m2.attr_id("x.y") and m1.attr_id("x.y") != "x-y"
    items = list("abcdefg")
    assert (
        m1.order("form:f1", items) == m2.order("form:f1", items)
        and m1.order("form:f1", items) != items
    )
    camel = make_mutator(
        {
            "profile": "t",
            "seed": 3,
            "mutations": [{"id": "rename_input_names", "params": {"style": "camel"}}],
        }
    )
    assert camel.reverse_input_name(camel.input_name("ship_to_address_id")) == "ship_to_address_id"


def test_none_profile_is_byte_identical(sim_app):
    ctl = create_control_app(sim_app).test_client()
    urls = fixture_urls(sim_app)
    clients = {r: Client(sim_app, r) for r in ROLES}
    drafts = sim_app.extensions["meridian"].wizard_drafts
    baseline = {}
    drafts.clear()
    for role, path in urls:
        baseline[(role, path)] = TOKEN_STRIP.sub("", clients[role].get(path).get_data(as_text=True))
    r = ctl.post("/control/sim/apply", json={"profile": "none", "seed": 0, "mutations": []})
    assert r.get_json()["ok"] and r.get_json()["profile"] == "none"
    drafts.clear()
    for role, path in urls:
        assert (
            TOKEN_STRIP.sub("", clients[role].get(path).get_data(as_text=True))
            == baseline[(role, path)]
        ), path
    ctl.post("/control/sim/clear")


@pytest.mark.parametrize("profile", [p for p in PROFILES if p != "none"])
def test_profile_renders_every_fixture_page(sim_app, profile):
    ctl = create_control_app(sim_app).test_client()
    r = ctl.post("/control/sim/apply", json={"profile": profile})
    body = r.get_json()
    assert (
        r.status_code == 200 and body["ok"] and body["profile"] == profile and body["state_hash"]
    ), body
    st = ctl.get("/control/sim/state").get_json()
    assert st["profile"] == profile and st["state_hash"] == body["state_hash"]
    clients = {r: Client(sim_app, r) for r in ROLES}
    for role, path in fixture_urls(sim_app):
        resp = clients[role].get(path)
        assert resp.status_code == 200, (profile, path, resp.status_code)
        html = resp.get_data(as_text=True)
        # fairness: hints untouched
        assert page_of(resp) is not None and "data-mid=" in html
        assert "fetch(" not in html
    # POST round-trip with renamed input names: the server still understands the form
    admin = clients["admin"]
    page = admin.get("/tickets/1")
    m = re.search(r'name="(body[^"]*)"', page.get_data(as_text=True))
    assert m, "note textarea not found"
    r = admin.post(
        "/tickets/1/notes", {m.group(1): f"note under {profile}"}, token_url="/tickets/1"
    )
    assert r.status_code in (302, 503)  # 503 = flaky_submit retry page
    ctl.post("/control/sim/clear")
    ctl.post("/control/reset")


def test_control_rejects_unimplemented_and_single_profiles(sim_app):
    ctl = create_control_app(sim_app).test_client()
    r = ctl.post(
        "/control/sim/apply",
        json={"profile": "P4-flow", "seed": 4, "mutations": [{"id": "extra_confirm_step"}]},
    )
    assert r.status_code == 400 and r.get_json().get("not_implemented")
    r = ctl.post("/control/sim/apply", json={"profile": "single-rename_labels", "seed": 2})
    assert r.status_code == 200 and r.get_json()["profile"] == "single-rename_labels"
    st = ctl.get("/control/sim/state").get_json()
    assert [m["id"] for m in st["mutations"]] == ["rename_labels"]
    html = Client(sim_app, "admin").get("/customers/new").get_data(as_text=True)
    assert "Save Customer" not in html
    r = ctl.post("/control/sim/apply", json={"profile": "single-nope"})
    assert r.status_code == 400
    r = ctl.post("/control/sim/clear")
    assert r.get_json()["profile"] == "none"
    assert ctl.get("/control/health").get_json()["sim_profile"] == "none"


def test_flaky_and_delay_hooks(sim_app):
    ctl = create_control_app(sim_app).test_client()
    ctl.post(
        "/control/sim/apply",
        json={
            "profile": "t",
            "seed": 1,
            "mutations": [{"id": "flaky_submit", "params": {"every": 2}}],
        },
    )
    admin = Client(sim_app, "admin")
    codes = [
        admin.post("/tickets/1/notes", {"body": f"n{i}"}, token_url="/tickets/1").status_code
        for i in range(4)
    ]
    assert codes.count(503) == 2 and codes.count(302) == 2
    retry_page = None
    for _attempt in range(3):
        r = admin.post("/tickets/1/notes", {"body": "retry-me"}, token_url="/tickets/1")
        if r.status_code == 503:
            retry_page = r.get_data(as_text=True)
            break
    assert retry_page and "Retry" in retry_page and 'name="_ft"' in retry_page
    ctl.post("/control/sim/clear")
    ctl.post("/control/reset")
    m = make_mutator(
        {
            "profile": "t",
            "seed": 1,
            "mutations": [{"id": "loading_delay", "params": {"min_ms": 100, "max_ms": 200}}],
        }
    )
    d = m.request_delay_ms("/customers")
    assert 100 <= d <= 200 and d == m.request_delay_ms("/customers")
    flags = make_mutator("P3-behavioral").flags("/dashboard")
    assert (
        flags["session_popup"]["after_ms"] == 8000
        and flags["dialog_swap"]
        and flags["beforeunload"]
    )


def test_theme_css_route_rewrites_classes(sim_app):
    ctl = create_control_app(sim_app).test_client()
    admin = Client(sim_app, "admin")
    css = admin.get("/ui/theme.css")
    assert (
        css.status_code == 200
        and css.headers["Content-Type"].startswith("text/css")
        and ".action-bar" in css.get_data(as_text=True)
    )
    ctl.post("/control/sim/apply", json={"profile": "single-shuffle_ids_classes", "seed": 5})
    css2 = admin.get("/ui/theme.css").get_data(as_text=True)
    html = admin.get("/orders/1").get_data(as_text=True)
    assert ".action-bar" not in css2
    m = re.search(r'class="([^"]+)"[^>]*>\s*<form', html) or re.search(
        r'<div class="(xc[0-9a-f]+)">', html
    )
    assert m and m.group(1).split()[0] in css2
    ctl.post("/control/sim/clear")
