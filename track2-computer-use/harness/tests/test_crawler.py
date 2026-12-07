"""Browser tests against the toy app: naive crawler, answer-key verification, record helpers."""

import socket
import sys
import threading
import time
import urllib.request

import pytest
from conftest import TOYAPP

from t2harness import schemas
from t2harness.crawler.dom import launch_chromium, path_template, relative_url, template_to_pattern
from t2harness.mapgrader import grade

sys.path.insert(0, str(TOYAPP))


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _browser_available() -> bool:
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            b = launch_chromium(pw, headless=True)
            b.close()
        return True
    except Exception:
        return False


@pytest.fixture(scope="module")
def toyapp_server():
    import app as toy
    from werkzeug.serving import make_server

    application = toy.create_app(hints=True)
    port = _free_port()
    srv = make_server("127.0.0.1", port, application)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    url = f"http://127.0.0.1:{port}"
    for _ in range(50):
        try:
            urllib.request.urlopen(url + "/login", timeout=1)
            break
        except Exception:
            time.sleep(0.1)
    yield url
    srv.shutdown()


def test_url_helpers():
    assert path_template("/orders/12?sort=date") == "/orders/{id}"
    assert path_template("/customers/3/contacts/new") == "/customers/{id}/contacts/new"
    assert template_to_pattern("/orders/{id}") == r"^/orders/\d+$"
    assert relative_url("http://127.0.0.1:5050/a?b=1", "http://127.0.0.1:5050") == "/a?b=1"
    assert relative_url("http://other.example/x", "http://127.0.0.1:5050") is None
    assert relative_url("mailto:x@y", "http://127.0.0.1:5050") is None


@pytest.mark.slow
@pytest.mark.skipif(not _browser_available(), reason="Playwright chromium not installed")
def test_naive_crawler_on_toyapp_is_valid_and_low(toyapp_server, toy_key_path, tmp_path):
    from t2harness.crawler.naive_crawler import crawl

    sub = crawl(toyapp_server, "demo", "demo123", role_used="admin", max_pages=50)
    schemas.validate("submission", sub)
    ids = {n["id"] for n in sub["nodes"]}
    assert "/items" in ids and "/items/{id}" in ids and "/items/new" in ids
    assert sub["meta"]["llm_calls"] == 0 and sub["meta"]["actions"] > 0
    r = grade(toy_key_path, sub, granularity="state", resolver_mode="pattern")
    m = r.report["metrics"]
    assert m["page_recall"] >= 0.75  # links reach list, detail, form (login seen before auth)
    assert m["state_recall"] <= 0.75  # never sees POST-only / status-split states
    assert m["under_split"] >= 1  # /items/{id} merges open+closed
    assert r.map_score < 0.9
    # transitions are link-only
    assert all(e["element"]["role"] == "link" for e in sub["edges"])


@pytest.mark.slow
@pytest.mark.skipif(not _browser_available(), reason="Playwright chromium not installed")
def test_verify_answer_key_against_toyapp_with_hints(toyapp_server, toy_key_path):
    from t2harness.crawler.verify_answer_key import verify_key

    report = verify_key(toy_key_path, toyapp_server, credentials={"admin": ("demo", "demo123")})
    assert report["ok"], report["failures"]
    assert report["fixtures_checked"] == 10 and report["nodes_checked"] == 8
    post_checks = [r for r in report["results"] if r["method"] == "POST"]
    assert len(post_checks) == 2 and all(r["ok"] for r in post_checks)
