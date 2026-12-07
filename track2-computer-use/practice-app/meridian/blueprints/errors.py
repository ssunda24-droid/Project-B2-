"""The `errors` node (403/404/400/415) is produced by the app's error handlers.

This module has no routes; it registers the virtual node so the answer key enumerates the
error states with reproducible fixtures.
"""

from __future__ import annotations

from flask import Blueprint

from ..mapmeta import ALL, NodeMeta, RouteInfo, State, ViewMeta, register_virtual

bp = Blueprint("errors", __name__)

_meta = ViewMeta(
    node="errors",
    kind="error",
    roles=list(ALL),
    title="Error",
    states=[
        State({"code": "403"}, url="/admin/users", role="viewer", expect=403),
        State({"code": "404"}, url="/customers/999999", role="admin", expect=404),
        State(
            {"code": "400"},
            url="/logout",
            method="POST",
            form={},
            role="admin",
            expect=400,
            note="POST without _csrf/_ft: form token expired or duplicate submit",
        ),
        State(
            {"code": "415"},
            url="/dashboard",
            role="admin",
            expect=415,
            headers={"Content-Type": "application/json"},
        ),
    ],
)

register_virtual(
    NodeMeta(
        id="errors",
        kind="error",
        roles=list(ALL),
        title="Error",
        routes=[
            RouteInfo(
                rule="/<path:any>", endpoint="errors.handler", methods=["GET", "POST"], meta=_meta
            )
        ],
    )
)
