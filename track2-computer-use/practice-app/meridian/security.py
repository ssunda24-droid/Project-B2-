"""CSRF (`_csrf`), one-time form tokens (`_ft`), wizard token (`_wiz`), and JSON → 415.

Every rendered form carries ``_csrf`` (bound to the session) and ``_ft`` (issued once per
render, consumed on POST).  Re-submitting a consumed token — e.g. browser refresh on a POST
result — yields the 400 page ("form token expired or duplicate submit").
"""

from __future__ import annotations

import secrets

from flask import abort, current_app, g, request, session

TOKEN_FIELDS = {"_csrf", "_ft", "_wiz", "_reload", "_action"}
FORM_TOKEN_ERROR = "form token expired or duplicate submit"


def _state():
    return current_app.extensions["meridian"]


def session_sid() -> str:
    sid = session.get("sid")
    if not sid:
        sid = secrets.token_hex(16)
        session["sid"] = sid
    return sid


def csrf_token() -> str:
    tok = session.get("csrf")
    if not tok:
        tok = secrets.token_hex(16)
        session["csrf"] = tok
    return tok


def new_form_token() -> str:
    """Issue a fresh one-time token for the current session (called once per rendered form)."""
    tok = secrets.token_hex(12)
    _state().issue_token(tok, session_sid())
    return tok


def verify_form_tokens() -> None:
    """Abort 400 unless the POST carries a valid ``_csrf`` and an unconsumed ``_ft``."""
    if request.method != "POST":
        return
    if getattr(g, "_tokens_verified", False):
        return
    form = request.form
    csrf = form.get("_csrf", "")
    expected = session.get("csrf")
    if not expected or not secrets.compare_digest(csrf, expected):
        abort(400, FORM_TOKEN_ERROR)
    ft = form.get("_ft", "")
    if not ft or not _state().consume_token(ft, session.get("sid", "")):
        abort(400, FORM_TOKEN_ERROR)
    g._tokens_verified = True


def reject_json_requests() -> None:
    """No API: any request that claims a JSON body gets the 415 page."""
    ctype = (request.content_type or "").lower()
    if "application/json" in ctype or ctype.endswith("+json"):
        abort(415)


def is_reload_postback() -> bool:
    return request.method == "POST" and request.form.get("_reload") == "1"


def strip_tokens(form: dict) -> dict:
    return {k: v for k, v in form.items() if k not in TOKEN_FIELDS}
