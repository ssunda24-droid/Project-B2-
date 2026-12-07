"""Meridian Parts Desk: a fictional 2008-era enterprise web app with no API.

``create_app(config=None)`` builds the Flask app for port 5050.  The control plane (port
5051) is a separate Flask app built by :func:`meridian.control.create_control_app` that
shares this app's ``RuntimeState``.
"""

from __future__ import annotations

import re
import time
from pathlib import Path

from flask import Flask, g, render_template, request
from jinja2 import ChoiceLoader, FileSystemLoader
from werkzeug.datastructures import ImmutableMultiDict
from werkzeug.exceptions import HTTPException

from . import auth, db
from .config import PACKAGE_DIR, VERSION, build_config
from .runtime import RuntimeState
from .security import reject_json_requests
from .sim import NONE, make_mutator
from .ui import collector, register_ui

__version__ = VERSION


def create_app(config: dict | None = None) -> Flask:
    app = Flask(
        "meridian",
        template_folder=str(PACKAGE_DIR / "templates"),
        static_folder=str(PACKAGE_DIR / "static"),
        static_url_path="/static",
    )
    app.config.update(build_config(config))
    app.config["VERSION"] = VERSION
    app.jinja_loader = ChoiceLoader(
        [
            FileSystemLoader(str(PACKAGE_DIR / "templates")),
            FileSystemLoader(str(PACKAGE_DIR / "ui")),
        ]
    )

    state = RuntimeState()
    app.extensions["meridian"] = state
    profile = app.config.get("SIM_PROFILE")
    state.mutator = make_mutator(profile) if profile else NONE

    register_ui(app)

    from .blueprints import register_blueprints

    register_blueprints(app)

    @app.get("/ui/theme.css", endpoint="theme_css")
    def theme_css():
        """Theme stylesheet; class selectors are rewritten with the simulator's class mapping."""
        from flask import Response

        mut = state.mutator
        css = (PACKAGE_DIR / "static" / mut.theme()).read_text(encoding="utf-8")
        if mut.has("shuffle_ids_classes"):
            css = re.sub(
                r"\.([A-Za-z_-][A-Za-z0-9_-]*)", lambda mm: "." + mut.attr_class(mm.group(1)), css
            )
        return Response(css, mimetype="text/css", headers={"Cache-Control": "no-store"})

    # ---- request lifecycle ---------------------------------------------------------------
    @app.before_request
    def _begin():
        collector.begin_request()
        g._lock_held = False
        reject_json_requests()
        state.lock.acquire_read()
        g._lock_held = True
        mut = state.mutator
        delay = mut.request_delay_ms(request.path)
        if delay and not app.config.get("TESTING_NO_DELAY"):
            time.sleep(delay / 1000.0)
        if request.method == "POST" and mut.has("rename_input_names"):
            items = [(mut.reverse_input_name(k), v) for k, v in request.form.items(multi=True)]
            request.form = ImmutableMultiDict(items)

    @app.before_request
    def _session():
        return auth.enforce_session()

    @app.before_request
    def _flaky():
        mut = state.mutator
        every = mut.flaky_every()
        if (
            not every
            or request.method != "POST"
            or request.endpoint in ("auth.login", "auth.logout")
        ):
            return None
        state.post_counter += 1
        if state.post_counter % every == 0:
            collector.set_page("errors", code="retry")
            return render_template("retry.html", fields=list(request.form.items(multi=True))), 503
        return None

    @app.teardown_request
    def _end(exc):
        db.close_db(exc)
        if getattr(g, "_lock_held", False):
            g._lock_held = False
            state.lock.release_read()

    @app.context_processor
    def _sim_flags():
        flags = state.mutator.flags(request.path)
        return {"sim_flags": flags or None}

    @app.after_request
    def _headers(resp):
        resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        resp.headers.setdefault("Cache-Control", "no-store")
        return resp

    # ---- error pages (node `errors[code=...]`) --------------------------------------------
    def _error_page(code: int, message: str | None):
        collector.set_page("errors", code=str(code))
        titles = {
            400: "Bad Request",
            403: "Access Denied",
            404: "Page Not Found",
            405: "Method Not Allowed",
            415: "Unsupported Media Type",
            500: "Server Error",
        }
        return render_template(
            "error.html", code=code, title=titles.get(code, "Error"), message=message
        ), code

    @app.errorhandler(HTTPException)
    def _http_error(e: HTTPException):
        code = e.code or 500
        message = e.description if code == 400 else None  # e.g. FORM_TOKEN_ERROR
        return _error_page(code, message)

    @app.errorhandler(Exception)
    def _unexpected(e: Exception):
        if app.config.get("TESTING") or app.config.get("PROPAGATE_EXCEPTIONS"):
            raise e
        app.logger.exception("unhandled error")
        g.db_rollback = True
        return _error_page(500, None)

    return app


def data_dir_of(app: Flask) -> Path:
    return Path(app.config["DATA_DIR"])
