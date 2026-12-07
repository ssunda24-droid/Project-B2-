"""Login / logout."""

from __future__ import annotations

from flask import Blueprint, current_app, redirect, request, session, url_for

from .. import auth, db
from ..mapmeta import State, mapped
from ..security import verify_form_tokens
from .common import render

bp = Blueprint("auth", __name__)


def _safe_next(target: str | None) -> str:
    if target and target.startswith("/") and not target.startswith("//"):
        return target
    return url_for("dashboard.index")


@bp.route("/login", methods=["GET", "POST"])
@mapped(
    "auth.login",
    kind="page",
    title="Sign In",
    states=[
        State({}, role=None),
        State(
            {"error": True},
            method="POST",
            form={"username": "admin", "password": "wrong-password"},
            via="auth.login.submit",
            role=None,
        ),
        State({"expired": True}, query={"expired": "1"}, role=None),
    ],
)
def login():
    if request.method == "POST":
        verify_form_tokens()
        username = (request.form.get("username") or "").strip()
        password = request.form.get("password") or ""
        user = db.one("SELECT * FROM users WHERE username = ? AND active = 1", (username,))
        if user is None or not auth.verify_password(password, user["password_hash"]):
            return render(
                "login.html",
                "auth.login",
                {"error": True},
                error="Invalid username or password.",
                username=username,
                app_name=db.setting("company_name", "Meridian Parts Desk"),
            ), 200
        auth.login_user(user)
        return redirect(_safe_next(request.form.get("next")))
    if session.get("uid") and auth.current_user() is not None:
        return redirect(url_for("dashboard.index"))
    expired = request.args.get("expired") == "1"
    return render(
        "login.html",
        "auth.login",
        {"expired": expired},
        error=None,
        expired=expired,
        username="",
        next=request.args.get("next", ""),
        app_name=db.setting("company_name", "Meridian Parts Desk"),
    )


@bp.post("/logout")
@mapped("auth.logout", kind="page", title="Logout", states=[State({}, method="POST", expect=302)])
def logout():
    verify_form_tokens()
    auth.logout_user()
    return redirect(url_for("auth.login"))


@bp.app_context_processor
def _inject():
    return {"app_version": current_app.config.get("VERSION", "")}
