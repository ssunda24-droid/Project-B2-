"""Jinja environment setup: globals used by the macros and templates."""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlencode

from flask import current_app, g, request

from .. import auth, db
from ..security import csrf_token, new_form_token
from ..specs import fmt, fmt_date, fmt_datetime, fmt_money
from . import collector


class _MutProxy:
    """Template-facing handle on the active Mutator (looked up per request)."""

    def __getattr__(self, name):
        return getattr(collector.mutator(), name)


STATUS_CLASS = {
    "Active": "ok",
    "On Hold": "warn",
    "Closed": "muted",
    "Draft": "muted",
    "Submitted": "info",
    "Approved": "ok",
    "Picking": "info",
    "Shipped": "ok",
    "Invoiced": "ok",
    "Cancelled": "bad",
    "Planned": "info",
    "Delivered": "ok",
    "Open": "info",
    "Partially Paid": "warn",
    "Paid": "ok",
    "Void": "bad",
    "New": "info",
    "Assigned": "info",
    "In Progress": "warn",
    "Waiting Parts": "warn",
    "Resolved": "ok",
    "Obsolete": "bad",
    "Superseded": "warn",
}


def status_class(status) -> str:
    return "st-" + STATUS_CLASS.get(str(status), "muted")


def url_with(**changes) -> str:
    """Current path with query args replaced (None removes the arg)."""
    args = {k: v for k, v in request.args.items()}
    for k, v in changes.items():
        if v is None:
            args.pop(k, None)
        else:
            args[k] = str(v)
    return request.path + ("?" + urlencode(args) if args else "")


def sort_url(key: str, sort: str | None, direction: str | None) -> str:
    new_dir = "desc" if (sort == key and direction == "asc") else "asc"
    return url_with(sort=key, dir=new_dir, page=None)


@dataclass
class Pager:
    page: int
    pages: int
    per_page: int
    total: int
    prev_url: str
    next_url: str
    base_url: str
    keep_args: list[tuple[str, str]]
    offset: int


def paginate(total: int, default_per_page: int | None = None) -> Pager:
    """Build a Pager from request args (`page`, `per_page`) and the settings default."""
    mut = collector.mutator()
    default = default_per_page or int(db.setting("rows_per_page", "25") or 25)
    default = mut.page_size(default)
    try:
        per_page = int(request.args.get("per_page") or default)
    except ValueError:
        per_page = default
    per_page = per_page if per_page in (10, 25, 50, 100) else default
    pages = max(1, (total + per_page - 1) // per_page)
    try:
        page = int(request.args.get("page") or 1)
    except ValueError:
        page = 1
    page = min(max(1, page), pages)
    keep = [(k, v) for k, v in request.args.items() if k not in ("page", "per_page")]
    return Pager(
        page=page,
        pages=pages,
        per_page=per_page,
        total=total,
        prev_url=url_with(page=max(1, page - 1)),
        next_url=url_with(page=min(pages, page + 1)),
        base_url=request.path,
        keep_args=keep,
        offset=(page - 1) * per_page,
    )


def settings() -> dict:
    if "settings" not in g:
        g.settings = db.all_settings()
    return g.settings


def wizard_draft():
    from ..blueprints.orders import current_draft

    return current_draft()


def register_ui(app) -> None:
    env = app.jinja_env
    env.trim_blocks = True
    env.lstrip_blocks = True
    env.globals.update(
        mut=_MutProxy(),
        el=collector.el,
        form_begin=collector.form_begin,
        form_end=collector.form_end,
        page_id=collector.page_id,
        page_node_id=collector.page_node_id,
        hints=collector.hints_on,
        csrf_token=csrf_token,
        new_form_token=new_form_token,
        can=auth.can,
        has_role=auth.has_role,
        user=auth.current_user,
        settings=settings,
        wizard_draft=wizard_draft,
        fmt=fmt,
        money=fmt_money,
        date_out=fmt_date,
        datetime_out=fmt_datetime,
        status_class=status_class,
        url_with=url_with,
        sort_url=sort_url,
        app_version=lambda: current_app.config.get("VERSION", ""),
    )
    env.filters["money"] = fmt_money
    env.filters["date_out"] = fmt_date
    env.filters["datetime_out"] = fmt_datetime
