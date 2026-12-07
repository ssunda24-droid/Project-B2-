"""Helpers shared by the blueprints: paged queries, page rendering, lookups."""

from __future__ import annotations

from flask import abort, flash, redirect, render_template, request

from .. import db
from ..specs import ListSpec
from ..ui import paginate
from ..ui.collector import set_page


def render(template: str, page: str, state: dict | None = None, **ctx):
    """Render a template after declaring the page id + state (drives data-page)."""
    set_page(page, **(state or {}))
    return render_template(template, **ctx)


def paged(
    sql_from: str,
    where: list[str],
    params: list,
    spec: ListSpec,
    select_cols: str = "*",
    tiebreak: str = "id",
):
    """Run a filtered, sorted, paginated query. Returns (rows, pager, sort_key, direction)."""
    sort_key = request.args.get("sort")
    direction = request.args.get("dir")
    keys = {c.key for c in spec.columns if c.sortable}
    sort_key = sort_key if sort_key in keys else spec.default_sort
    sql_sort, sql_dir = spec.sql_sort(sort_key, direction)
    where_sql = (" WHERE " + " AND ".join(where)) if where else ""
    total = int(db.scalar(f"SELECT COUNT(*) FROM {sql_from}{where_sql}", params, 0) or 0)
    pg = paginate(total)
    rows = db.query(
        f"SELECT {select_cols} FROM {sql_from}{where_sql} ORDER BY {sql_sort} {sql_dir}, {tiebreak} {sql_dir} LIMIT ? OFFSET ?",
        [*params, pg.per_page, pg.offset],
    )
    return rows, pg, sort_key, sql_dir


def get_or_404(table: str, row_id: int, extra_sql: str = ""):
    row = db.one(f"SELECT * FROM {table} WHERE id = ?{extra_sql}", (row_id,))
    if row is None:
        abort(404)
    return row


def ok(message: str):
    flash(message, "ok")


def warn(message: str):
    flash(message, "warn")


def back_to(url: str):
    return redirect(url)


def like(term: str) -> str:
    return f"%{term.strip()}%"


def args_dict() -> dict:
    return {k: v for k, v in request.args.items()}


def user_options(role: str | None = None) -> list[tuple[str, str]]:
    sql = "SELECT id, full_name, username FROM users WHERE active = 1"
    params: tuple = ()
    if role:
        sql += " AND role IN (?, 'admin')"
        params = (role,)
    return [
        (str(r["id"]), f"{r['full_name']} ({r['username']})")
        for r in db.query(sql + " ORDER BY full_name", params)
    ]


def user_name(user_id) -> str:
    if not user_id:
        return ""
    r = db.one("SELECT full_name FROM users WHERE id = ?", (user_id,))
    return r["full_name"] if r else ""
