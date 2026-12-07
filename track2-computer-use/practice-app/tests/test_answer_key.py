"""Answer-key builder: schema validation, >= 3 fixture candidates per state, dangling edges."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import jsonschema
import pytest

from meridian.answerkey.builder import KeyBuildError, build_answer_key
from meridian.answerkey.render import render_markdown
from meridian.config import PACKAGE_DIR, ROLES
from meridian.db import packaged_base
from meridian.mapmeta import STATE_KEY_ORDER, node_id, split_node_id

SCHEMA = PACKAGE_DIR.parent.parent / "harness" / "schemas" / "answer-key.schema.json"
GENERATED = PACKAGE_DIR.parent.parent / "answer-key" / "generated" / "meridian.map.json"


@pytest.fixture(scope="module")
def key():
    return build_answer_key()


def test_key_validates_against_schema(key):
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator(schema).validate(key)
    assert key["roles"] == ROLES
    assert key["state_keys"] == STATE_KEY_ORDER
    assert "^/control/" in key["ignore_url_patterns"]
    c = key["meta"]["counts"]
    assert 36 <= c["pages"] <= 42, c
    assert 90 <= c["states"] <= 140, c
    assert c["elements"] > 500 and c["edges"] > 300


def test_every_spec_node_present(key):
    ids = {n["id"] for n in key["nodes"]}
    pages = {n["page"] for n in key["nodes"]}
    for page in [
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
        "reports.invoice_aging",
        "admin.users.list",
        "admin.users.form",
        "admin.settings",
        "admin.audit",
        "help",
        "errors",
        "_global",
    ]:
        assert page in pages, page
    for nid in [
        "auth.login[error]",
        "auth.login[expired]",
        "search.results[empty]",
        "customers.form[mode=new,validation=error]",
        "customers.detail[status=On Hold,modal=release]",
        "customers.detail[status=Active,tab=contacts]",
        "parts.list[category=selected]",
        "parts.detail[status=Superseded]",
        "parts.detail[status=Active,modal=adjust_stock]",
        "orders.detail[status=Cancelled]",
        "orders.detail[status=Submitted,modal=approve]",
        "orders.detail[status=Draft,line_edit=1]",
        "orders.wizard.step1[customer=selected]",
        "orders.wizard.step2[lines=>0]",
        "orders.wizard.step2[lines=>0,validation=error]",
        "orders.wizard.step3[validation=error]",
        "shipments.detail[status=Planned,modal=mark_shipped]",
        "invoices.detail[status=Open,modal=void]",
        "invoices.detail[status=Partially Paid,modal=record_payment]",
        "tickets.form[mode=new,customer=selected]",
        "tickets.detail[status=In Progress,modal=resolve]",
        "reports.sales_by_region[results]",
        "admin.settings[saved]",
        "errors[code=403]",
        "errors[code=404]",
        "errors[code=400]",
        "errors[code=415]",
    ]:
        assert nid in ids, nid
    for n in key["nodes"]:
        page, state = split_node_id(n["id"])
        assert page == n["page"]
        assert node_id(page, {k: (True if v is True else v) for k, v in state.items()}) == n["id"]


def test_every_state_has_at_least_three_candidates(registry):
    conn = sqlite3.connect(str(packaged_base()))
    for page_id, meta in registry.items():
        for _route, st in meta.states:
            if st.fixture_sql:
                n = len(conn.execute(st.fixture_sql).fetchall())
                assert n >= 3, f"{node_id(page_id, st.key)}: {n} candidate rows"
    conn.close()


def test_elements_edges_and_roles(key):
    nodes = {n["id"]: n for n in key["nodes"]}
    node_ids = set(nodes)
    page_ids = {n["page"] for n in key["nodes"]}
    for e in key["edges"]:
        assert e["from"] in node_ids
        for t in e["to"]:
            pid, _ = split_node_id(t["node"])
            assert t["node"] in node_ids or pid in page_ids, t
        mids = {el["mid"] for el in nodes[e["from"]]["elements"]}
        assert e["via"] in mids
    g = nodes["_global"]
    gm = {el["mid"] for el in g["elements"]}
    for mid in [
        "_global.brand",
        "_global.nav.sales",
        "_global.nav.sales.customers",
        "_global.nav.inventory.parts",
        "_global.nav.service.tickets",
        "_global.nav.reports",
        "_global.nav.admin.users",
        "_global.search.q",
        "_global.search.go",
        "_global.user.profile",
        "_global.user.logout",
        "_global.footer.help",
        "_global.footer.about",
        "_global.wizard.resume",
        "_global.wizard.discard",
    ]:
        assert mid in gm, mid
    admin_only = next(el for el in g["elements"] if el["mid"] == "_global.nav.admin.users")
    assert admin_only["roles"] == ["admin"]
    draft = nodes["orders.detail[status=Draft]"]
    by_mid = {el["mid"]: el for el in draft["elements"]}
    assert (
        by_mid["orders.detail.submit"]["roles"] == ["admin", "sales", "sales_mgr"]
        and by_mid["orders.detail.submit"]["mutating"]
    )
    assert by_mid["orders.detail.print"]["mutating"] is False
    assert "orders.detail.approve" not in by_mid
    assert "orders.detail.approve" in {
        el["mid"] for el in nodes["orders.detail[status=Submitted]"]["elements"]
    }
    assert nodes["orders.detail[status=Submitted,modal=approve]"]["roles"] == ["admin", "sales_mgr"]
    assert nodes["orders.detail[status=Draft,modal=cancel]"]["roles"] == [
        "admin",
        "sales",
        "sales_mgr",
    ]
    assert nodes["orders.detail[status=Submitted,modal=cancel]"]["roles"] == ["admin", "sales_mgr"]
    remove = next(el for el in draft["elements"] if el["mid"] == "orders.detail.line.remove")
    assert remove["per_row"] and any(el["kind"] == "dialog-native" for el in draft["elements"])
    assert (
        nodes["customers.list"]["signature"]
        and "row-action:customer no." in nodes["customers.list"]["signature"]
    )
    assert nodes["auth.logout"]["elements"] == []
    assert nodes["reports.stock_below_reorder.export"]["kind"] == "download"
    assert (
        nodes["orders.print"]["kind"] == "new-tab"
        and nodes["reports.frame.sales_by_region"]["kind"] == "frame"
    )
    assert (
        nodes["orders.created"]["kind"] == "interstitial"
        and nodes["errors[code=403]"]["kind"] == "error"
    )
    for n in key["nodes"]:
        if n["kind"] in ("page", "modal") and n["page"] not in ("auth.logout",):
            assert n["fixtures"], n["id"]


def test_builder_fails_on_unmapped_route(tmp_path):
    from meridian import create_app
    from meridian.mapmeta import build_registry

    app = create_app({"DATA_DIR": str(tmp_path), "TESTING": True})

    @app.get("/rogue")
    def rogue():
        return "x"

    with pytest.raises(RuntimeError, match="rogue"):
        build_registry(app)


def test_render_markdown(key):
    md = render_markdown(key)
    assert md.startswith("# Meridian Parts Desk - answer key")
    assert "orders.detail[status=Draft]" in md and "| `orders.detail.submit` |" in md


def test_committed_key_matches_fresh_build(key):
    if not GENERATED.exists():
        pytest.skip("answer key not generated yet (run `meridian answer-key build`)")
    committed = json.loads(GENERATED.read_text(encoding="utf-8"))
    strip = lambda k: {**k, "meta": {**k["meta"], "generated_at": None}}  # noqa: E731
    assert strip(committed) == strip(key), (
        "committed meridian.map.json is stale: run `meridian answer-key build`"
    )


def test_keybuilderror_is_runtime_error():
    assert issubclass(KeyBuildError, RuntimeError)
    assert Path(SCHEMA).exists()
