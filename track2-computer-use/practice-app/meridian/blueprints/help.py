"""Help and About pages (one node: `help`)."""

from __future__ import annotations

from flask import Blueprint, current_app

from .. import auth
from ..mapmeta import State, mapped
from .common import render

bp = Blueprint("help", __name__)


@bp.get("/help")
@auth.any_role
@mapped("help", title="Help", states=[State({})])
def help_page():
    return render("help.html", "help", about=False, version=current_app.config.get("VERSION"))


@bp.get("/about")
@auth.any_role
@mapped("help", title="Help", states=[State({}, emit=False)])
def about():
    return render("help.html", "help", about=True, version=current_app.config.get("VERSION"))
