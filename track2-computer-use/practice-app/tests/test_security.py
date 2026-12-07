"""CSRF and one-time-token rejections (400), JSON bodies (415), login states, no JSON routes."""

from __future__ import annotations

import json

from .conftest import Client, page_of, q1, scrape_tokens


def test_login_error_and_expired_states(app, anon):
    r = anon.get("/login")
    assert r.status_code == 200 and page_of(r) == "auth.login"
    r = anon.get("/login?expired=1")
    assert page_of(r) == "auth.login[expired]"
    r = anon.post("/login", {"username": "admin", "password": "nope"})
    assert r.status_code == 200 and page_of(r) == "auth.login[error]"
    r = anon.post("/login", {"username": "admin", "password": "admin123"})
    assert r.status_code == 302 and r.headers["Location"].endswith("/dashboard")
    assert (
        q1(app, "SELECT COUNT(*) FROM audit_log WHERE entity='session' AND action='login'")[0] >= 1
    )


def test_login_without_tokens_is_400(app):
    c = app.test_client()
    r = c.post("/login", data={"username": "admin", "password": "admin123"})
    assert r.status_code == 400 and page_of(r) == "errors[code=400]"
    assert "form token expired or duplicate submit" in r.get_data(as_text=True)


def test_csrf_mismatch_rejected(admin):
    page = admin.get("/customers/1?modal=hold")
    tokens = scrape_tokens(page.get_data(as_text=True))
    r = admin.c.post(
        "/customers/1/hold", data={"reason": "x", "_csrf": "0" * 32, "_ft": tokens["_ft"]}
    )
    assert r.status_code == 400


def test_one_time_token_cannot_be_reused(app, reset, admin):
    page = admin.get("/tickets/1")
    tokens = scrape_tokens(page.get_data(as_text=True))
    data = {"body": "first note", "_csrf": tokens["_csrf"], "_ft": tokens["_ft"]}
    r1 = admin.c.post("/tickets/1/notes", data=data)
    assert r1.status_code == 302
    r2 = admin.c.post("/tickets/1/notes", data=data)  # refresh / duplicate submit
    assert r2.status_code == 400 and page_of(r2) == "errors[code=400]"
    assert q1(app, "SELECT COUNT(*) FROM ticket_notes WHERE body='first note'")[0] == 1


def test_token_belongs_to_session(app, admin, sales):
    page = admin.get("/tickets/1")
    tokens = scrape_tokens(page.get_data(as_text=True))
    with sales.session() as s:
        sales_csrf = s["csrf"]
    r = sales.c.post(
        "/tickets/1/notes", data={"body": "x", "_csrf": sales_csrf, "_ft": tokens["_ft"]}
    )
    assert r.status_code == 400


def test_json_body_is_415(app, admin):
    r = admin.c.get("/dashboard", headers={"Content-Type": "application/json"})
    assert r.status_code == 415 and page_of(r) == "errors[code=415]"
    r = admin.c.post(
        "/tickets/1/notes", data=json.dumps({"body": "x"}), content_type="application/json"
    )
    assert r.status_code == 415
    r = app.test_client().post("/login", data="{}", content_type="application/json")
    assert r.status_code == 415


def test_every_response_is_html(app, admin, registry):
    for meta in registry.values():
        for route in meta.routes:
            if (
                "GET" not in route.methods
                or "<" in route.rule
                or route.endpoint == "errors.handler"
            ):
                continue
            r = admin.get(route.rule)
            assert r.headers["Content-Type"].startswith("text/html"), route.rule


def test_csv_export_is_attachment(admin):
    r = admin.post("/reports/stock-below-reorder/export", token_url="/reports/stock-below-reorder")
    assert r.status_code == 200
    assert r.headers["Content-Type"].startswith("text/csv")
    assert "attachment" in r.headers["Content-Disposition"]
    assert r.get_data(as_text=True).splitlines()[0].startswith("part_no,")


def test_404_page(admin):
    r = admin.get("/customers/999999")
    assert r.status_code == 404 and page_of(r) == "errors[code=404]"


def test_403_for_wrong_role(viewer, wh):
    assert viewer.get("/admin/users").status_code == 403
    assert wh.get("/customers/new").status_code == 403
    assert page_of(wh.get("/customers/new")) == "errors[code=403]"


def test_hints_off_by_default(tmp_path):
    from .conftest import make_app

    app = make_app(tmp_path, MAP_HINTS=False)
    c = Client(app, "admin")
    html = c.get("/dashboard").get_data(as_text=True)
    assert "data-page" not in html and "data-mid" not in html


def test_no_fetch_or_xhr_in_javascript():
    from meridian.config import PACKAGE_DIR

    for name in ("legacy.js", "sim.js"):
        js = (PACKAGE_DIR / "static" / name).read_text(encoding="utf-8")
        assert "fetch(" not in js and "XMLHttpRequest" not in js, name
