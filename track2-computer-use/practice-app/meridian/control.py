"""Control plane (port 5051, loopback only, JSON). Never exposed on the app port.

Endpoints exactly as SPEC-practice-app.md section 8.
"""

from __future__ import annotations

from flask import Flask, jsonify, request

from . import db
from .config import VERSION
from .sim import Mutator, make_mutator, resolve_profile


def create_control_app(app: Flask) -> Flask:
    """Build the control-plane Flask app sharing ``app``'s RuntimeState and data dir."""
    state = app.extensions["meridian"]
    ctl = Flask("meridian-control")
    ctl.config["JSON_SORT_KEYS"] = False

    def _sim_name() -> str:
        m = state.mutator
        return "none" if m is None or m.is_none else m.profile

    @ctl.get("/control/health")
    def health():
        return jsonify(
            {
                "ok": True,
                "version": VERSION,
                "db_path": str(db.live_path(app)),
                "sim_profile": _sim_name(),
                "hints": bool(app.config.get("MAP_HINTS")),
            }
        )

    @ctl.post("/control/reset")
    def reset():
        ms = db.restore_snapshot(app, "base")
        return jsonify({"ok": True, "restored": "base", "ms": round(ms, 1)})

    @ctl.post("/control/snapshot/<name>")
    def snapshot(name: str):
        try:
            path = db.save_snapshot(app, name)
        except ValueError as e:
            return jsonify({"ok": False, "error": str(e)}), 400
        return jsonify({"ok": True, "snapshot": name, "path": str(path)})

    @ctl.post("/control/restore/<name>")
    def restore(name: str):
        try:
            ms = db.restore_snapshot(app, name)
        except FileNotFoundError:
            return jsonify({"ok": False, "error": f"unknown snapshot: {name}"}), 404
        except ValueError as e:
            return jsonify({"ok": False, "error": str(e)}), 400
        return jsonify({"ok": True, "restored": name, "ms": round(ms, 1)})

    @ctl.get("/control/snapshots")
    def snapshots():
        return jsonify({"snapshots": db.list_snapshots(app)})

    @ctl.post("/control/sql")
    def sql():
        body = request.get_json(silent=True) or {}
        statements = body.get("statements")
        if not isinstance(statements, list) or not all(isinstance(s, str) for s in statements):
            return jsonify({"ok": False, "error": 'body must be {"statements": ["..."]}'}), 400
        try:
            affected = db.run_control_sql(app, statements)
        except Exception as e:  # sqlite errors surface as 400 with the message
            return jsonify({"ok": False, "error": str(e)}), 400
        return jsonify({"ok": True, "rows_affected": affected})

    @ctl.get("/control/db-path")
    def db_path():
        return jsonify({"db_path": str(db.live_path(app))})

    @ctl.post("/control/sim/apply")
    def sim_apply():
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return jsonify({"ok": False, "error": "body must be a sim profile object"}), 400
        try:
            resolved = resolve_profile(body)
        except NotImplementedError as e:
            return jsonify({"ok": False, "error": str(e), "not_implemented": True}), 400
        except (ValueError, FileNotFoundError, TypeError) as e:
            return jsonify({"ok": False, "error": str(e)}), 400
        state.mutator = Mutator(resolved)
        state.post_counter = 0
        st = state.mutator.state()
        return jsonify(
            {
                "ok": True,
                "profile": st["profile"],
                "seed": st["seed"],
                "state_hash": st["state_hash"],
            }
        )

    @ctl.post("/control/sim/clear")
    def sim_clear():
        state.mutator = make_mutator("none")
        state.post_counter = 0
        return jsonify({"ok": True, "profile": "none"})

    @ctl.get("/control/sim/state")
    def sim_state():
        return jsonify(state.mutator.state())

    @ctl.errorhandler(404)
    def _nf(e):
        return jsonify({"ok": False, "error": "not found"}), 404

    @ctl.errorhandler(405)
    def _na(e):
        return jsonify({"ok": False, "error": "method not allowed"}), 405

    return ctl
