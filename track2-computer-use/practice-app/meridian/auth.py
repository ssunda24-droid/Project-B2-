"""Login, password hashing, roles/permissions, idle timeout, and session-epoch invalidation."""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import time
from functools import wraps

from flask import abort, g, redirect, request, session, url_for

from . import db
from .config import ROLES
from .security import verify_form_tokens

ALL_ROLES = list(ROLES)

# Capability matrix (SPEC §2). Direct URL access by a disallowed role returns the 403 page.
PERMS: dict[str, list[str]] = {
    "customers.edit": ["admin", "sales", "sales_mgr"],
    "customers.hold": ["admin", "sales_mgr"],
    "orders.edit": ["admin", "sales", "sales_mgr"],
    "orders.approve": ["admin", "sales_mgr"],
    "orders.cancel": ["admin", "sales", "sales_mgr"],  # sales: Draft only (checked in view)
    "shipments.edit": ["admin", "warehouse"],
    "parts.edit": ["admin", "warehouse"],
    "invoices.edit": ["admin", "sales_mgr"],
    "tickets.edit": ["admin", "sales", "sales_mgr", "service"],
    "tickets.work": ["admin", "service"],
    "tickets.note": ["admin", "sales", "sales_mgr", "warehouse", "service"],
    "reports.view": ALL_ROLES,
    "admin": ["admin"],
}

USERNAME_FOR_ROLE = {
    "admin": "admin",
    "sales": "sales1",
    "sales_mgr": "mgr1",
    "warehouse": "wh1",
    "service": "svc1",
    "viewer": "viewer",
}
PASSWORD_FOR_ROLE = {
    "admin": "admin123",
    "sales": "sales123",
    "sales_mgr": "mgr123",
    "warehouse": "wh123",
    "service": "svc123",
    "viewer": "view123",
}


def clock() -> float:
    """Wall clock used for idle-timeout checks (monkeypatched in tests)."""
    return time.time()


# ---------------------------------------------------------------------------------------
# Passwords
# ---------------------------------------------------------------------------------------
def hash_password(
    password: str, *, salt: bytes | None = None, iterations: int | None = None
) -> str:
    iterations = iterations or 100_000
    salt = salt or os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return f"pbkdf2:sha256:{iterations}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, salt_hex, digest_hex = stored.split("$")
        _, _, iters = algo.split(":")
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), int(iters)
        )
        return hmac.compare_digest(digest.hex(), digest_hex)
    except (ValueError, AttributeError):
        return False


# ---------------------------------------------------------------------------------------
# Current user
# ---------------------------------------------------------------------------------------
def current_user():
    if "user" not in g:
        uid = session.get("uid")
        g.user = db.one("SELECT * FROM users WHERE id = ? AND active = 1", (uid,)) if uid else None
    return g.user


def current_user_id() -> int | None:
    u = current_user()
    return int(u["id"]) if u else None


def current_role() -> str | None:
    u = current_user()
    return u["role"] if u else None


def can(perm: str) -> bool:
    role = current_role()
    return role is not None and role in PERMS.get(perm, [])


def has_role(*roles: str) -> bool:
    return current_role() in roles


def roles_for(perm: str) -> list[str]:
    return list(PERMS[perm])


# ---------------------------------------------------------------------------------------
# Login / logout
# ---------------------------------------------------------------------------------------
def login_user(user) -> None:
    session.clear()
    session["uid"] = int(user["id"])
    session["sid"] = secrets.token_hex(16)
    session["csrf"] = secrets.token_hex(16)
    session["epoch"] = int(db.setting("session_epoch", "1") or 1)
    session["last_seen"] = clock()
    g.user = user
    db.execute("UPDATE users SET last_login_at = ? WHERE id = ?", (db.now_ts(), user["id"]))
    db.audit("session", int(user["id"]), "login", {"username": user["username"]})


def logout_user() -> None:
    u = current_user()
    if u is not None:
        db.audit("session", int(u["id"]), "logout", {"username": u["username"]})
    session.clear()
    g.user = None


def expire_session(reason: str = "expired"):
    session.clear()
    return redirect(url_for("auth.login", expired=1))


# ---------------------------------------------------------------------------------------
# Request hooks
# ---------------------------------------------------------------------------------------
OPEN_ENDPOINTS = {"auth.login", "static"}


def enforce_session():
    """Login requirement, idle timeout and session_epoch check for every non-open endpoint."""
    ep = request.endpoint or ""
    if ep in OPEN_ENDPOINTS or ep.startswith("static"):
        return None
    if ep == "errors.not_found":
        return None
    uid = session.get("uid")
    if not uid:
        if request.method == "GET":
            return redirect(url_for("auth.login", next=request.full_path.rstrip("?")))
        return redirect(url_for("auth.login"))
    epoch_db = int(db.setting("session_epoch", "1") or 1)
    if int(session.get("epoch", 0)) != epoch_db:
        return expire_session("epoch")
    timeout_min = int(db.setting("session_timeout_min", "30") or 30)
    last = float(session.get("last_seen") or 0)
    now = clock()
    if last and now - last > timeout_min * 60:
        return expire_session("idle")
    session["last_seen"] = now
    if current_user() is None:
        return expire_session("inactive")
    return None


def requires_perm(perm: str):
    """View decorator: 403 unless the current role has ``perm``; verifies POST tokens after."""

    def deco(fn):
        @wraps(fn)
        def wrapper(*a, **kw):
            if current_user() is None:
                return redirect(url_for("auth.login"))
            if not can(perm):
                abort(403)
            verify_form_tokens()
            return fn(*a, **kw)

        wrapper._perm = perm
        return wrapper

    return deco


def requires_role(*roles: str):
    """View decorator: 403 unless the current role is one of ``roles``; verifies POST tokens."""

    def deco(fn):
        @wraps(fn)
        def wrapper(*a, **kw):
            if current_user() is None:
                return redirect(url_for("auth.login"))
            if roles and current_role() not in roles:
                abort(403)
            verify_form_tokens()
            return fn(*a, **kw)

        wrapper._roles = list(roles)
        return wrapper

    return deco


def any_role(fn):
    """Any logged-in role; still verifies POST tokens."""
    return requires_role(*ALL_ROLES)(fn)
