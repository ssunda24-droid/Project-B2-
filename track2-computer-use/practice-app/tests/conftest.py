"""Shared fixtures: a fresh app + data dir per test module, login helpers, token scraping."""

from __future__ import annotations

import html as _html
import re
import shutil
import sqlite3
import tempfile
from pathlib import Path

import pytest

from meridian import create_app, db
from meridian.auth import PASSWORD_FOR_ROLE, USERNAME_FOR_ROLE
from meridian.control import create_control_app
from meridian.db import packaged_base
from meridian.mapmeta import build_registry

TOKEN_RE = re.compile(r'name="(_csrf|_ft|_wiz)" value="([0-9a-f]+)"')
PAGE_RE = re.compile(r'<body[^>]*data-page="([^"]+)"')


def scrape_tokens(html: str) -> dict[str, str]:
    """First _csrf/_ft/_wiz found in the page (any of the page's one-time tokens is valid)."""
    out: dict[str, str] = {}
    for k, v in TOKEN_RE.findall(html):
        out.setdefault(k, v)
    return out


def page_of(resp) -> str | None:
    m = PAGE_RE.search(resp.get_data(as_text=True))
    return _html.unescape(m.group(1)) if m else None


def make_app(tmp: Path, **cfg):
    snaps = tmp / "snapshots"
    snaps.mkdir(parents=True, exist_ok=True)
    if not (snaps / "base.sqlite").exists():
        shutil.copyfile(packaged_base(), snaps / "base.sqlite")
    app = create_app(
        {
            "DATA_DIR": str(tmp),
            "TESTING": True,
            "MAP_HINTS": True,
            "SECRET_KEY": "test-key",
            "TESTING_NO_DELAY": True,
            **cfg,
        }
    )
    db.init_data_dir(app, force=True)
    return app


@pytest.fixture(scope="module")
def app():
    tmp = Path(tempfile.mkdtemp(prefix="meridian-test-"))
    a = make_app(tmp)
    yield a
    shutil.rmtree(tmp, ignore_errors=True)


@pytest.fixture(scope="module")
def control(app):
    return create_control_app(app).test_client()


@pytest.fixture(scope="module")
def registry(app):
    return build_registry(app)


class Client:
    """Thin wrapper over the Flask test client that knows how to log in and post with tokens."""

    def __init__(self, app, role: str | None = None):
        self.app = app
        self.c = app.test_client()
        self.role = role
        if role:
            self.login(USERNAME_FOR_ROLE[role], PASSWORD_FOR_ROLE[role])

    def login(self, username: str, password: str):
        page = self.c.get("/login")
        tokens = scrape_tokens(page.get_data(as_text=True))
        return self.c.post("/login", data={"username": username, "password": password, **tokens})

    def get(self, url: str, **kw):
        return self.c.get(url, **kw)

    def post(
        self,
        url: str,
        data: dict | None = None,
        *,
        token_url: str | None = None,
        tokens: bool = True,
        **kw,
    ):
        data = dict(data or {})
        if tokens:
            src = token_url or url
            page = self.c.get(src)
            found = scrape_tokens(page.get_data(as_text=True))
            data.setdefault("_csrf", found.get("_csrf", ""))
            data.setdefault("_ft", found.get("_ft", ""))
            if "_wiz" in found:
                data.setdefault("_wiz", found["_wiz"])
        return self.c.post(url, data=data, **kw)

    def session(self):
        return self.c.session_transaction()


@pytest.fixture
def admin(app):
    return Client(app, "admin")


@pytest.fixture
def sales(app):
    return Client(app, "sales")


@pytest.fixture
def mgr(app):
    return Client(app, "sales_mgr")


@pytest.fixture
def wh(app):
    return Client(app, "warehouse")


@pytest.fixture
def svc(app):
    return Client(app, "service")


@pytest.fixture
def viewer(app):
    return Client(app, "viewer")


@pytest.fixture
def anon(app):
    return Client(app, None)


@pytest.fixture
def reset(app, control):
    """Restore base before the test (and give tests a direct sqlite handle)."""
    control.post("/control/reset")
    yield
    control.post("/control/reset")


def live_conn(app) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db.live_path(app)))
    conn.row_factory = sqlite3.Row
    return conn


def q1(app, sql: str, params=()):
    conn = live_conn(app)
    try:
        return conn.execute(sql, params).fetchone()
    finally:
        conn.close()


def qs(app, sql: str, params=()):
    conn = live_conn(app)
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def sql(app, stmt: str, params=()):
    conn = live_conn(app)
    try:
        conn.execute(stmt, params)
        conn.commit()
    finally:
        conn.close()
