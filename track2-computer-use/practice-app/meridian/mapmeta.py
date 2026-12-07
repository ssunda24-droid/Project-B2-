"""Answer-key metadata: the ``@mapped`` registry of nodes, states and fixtures.

Every view function is tagged with ``@mapped(node_id, kind, roles, states=[State(...)])``.
The answer-key builder walks ``app.url_map`` and fails on any rule whose view is untagged.
A ``State`` describes one page state (its state-key values) and how to *reach* it: which
role, method, URL parameters (resolved from ``fixture_sql`` against the base snapshot),
query string, POST body, optional prelude requests, and the expected HTTP status.

Node ids: ``page[k=v,...]`` with keys in :data:`STATE_KEY_ORDER`; default-valued keys are
omitted, and boolean flags render bare (``orders.list[empty]``).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .config import ROLES

STATE_KEY_ORDER = [
    "mode",
    "status",
    "tab",
    "customer",
    "category",
    "lines",
    "modal",
    "line_edit",
    "validation",
    "results",
    "saved",
    "empty",
    "error",
    "expired",
    "code",
]

ALL = list(ROLES)


def node_id(page: str, state: dict[str, Any] | None) -> str:
    parts = []
    state = state or {}
    for k in STATE_KEY_ORDER:
        if k not in state:
            continue
        v = state[k]
        if v is None or v is False or v == "":
            continue
        if v is True:
            parts.append(k)
        else:
            parts.append(f"{k}={v}")
    extra = sorted(k for k in state if k not in STATE_KEY_ORDER)
    for k in extra:
        v = state[k]
        if v in (None, False, ""):
            continue
        parts.append(k if v is True else f"{k}={v}")
    return f"{page}[{','.join(parts)}]" if parts else page


def split_node_id(nid: str) -> tuple[str, dict[str, str | bool]]:
    m = re.match(r"^([^\[]+)(?:\[(.*)\])?$", nid)
    if not m:
        return nid, {}
    page, inner = m.group(1), m.group(2)
    state: dict[str, str | bool] = {}
    if inner:
        for part in inner.split(","):
            if "=" in part:
                k, v = part.split("=", 1)
                state[k] = v
            else:
                state[part] = True
    return page, state


@dataclass
class State:
    key: dict[str, Any] = field(default_factory=dict)
    fixture_sql: str | None = None
    method: str = "GET"
    query: dict[str, Any] = field(default_factory=dict)
    form: dict[str, Any] = field(default_factory=dict)
    prelude: list[dict] = field(default_factory=list)
    role: str | None = None
    expect: int = 200
    emit: bool = True
    headers: dict[str, str] = field(default_factory=dict)
    url: str | None = None
    via: str | None = None
    note: str = ""
    roles: list[str] | None = None  # override: roles that can reach this state


@dataclass
class ViewMeta:
    node: str
    kind: str
    roles: list[str]
    states: list[State]
    title: str | None = None
    action: bool = False


def mapped(
    node: str,
    kind: str = "page",
    roles: list[str] | None = None,
    states: list[State] | None = None,
    title: str | None = None,
    action: bool = False,
):
    """Tag a view with answer-key metadata (see module docstring)."""

    def deco(fn):
        fn._mapmeta = ViewMeta(
            node=node,
            kind=kind,
            roles=list(roles if roles is not None else ALL),
            states=list(states or []),
            title=title,
            action=action,
        )
        return fn

    return deco


@dataclass
class RouteInfo:
    rule: str
    endpoint: str
    methods: list[str]
    meta: ViewMeta


@dataclass
class NodeMeta:
    id: str
    kind: str
    roles: list[str]
    title: str | None
    routes: list[RouteInfo] = field(default_factory=list)

    @property
    def states(self) -> list[tuple[RouteInfo, State]]:
        out = []
        for r in self.routes:
            for s in r.meta.states:
                out.append((r, s))
        return out


VIRTUAL: dict[str, NodeMeta] = {}
SKIP_ENDPOINTS = {"static", "theme_css"}


def register_virtual(node: NodeMeta) -> None:
    """Nodes without a view function (the ``errors`` node is produced by error handlers)."""
    VIRTUAL[node.id] = node


def build_registry(app) -> dict[str, NodeMeta]:
    """Walk ``app.url_map`` and group every tagged view by node id. Raises on untagged rules."""
    nodes: dict[str, NodeMeta] = {}
    untagged: list[str] = []
    for rule in sorted(app.url_map.iter_rules(), key=lambda r: (r.rule, r.endpoint)):
        if rule.endpoint in SKIP_ENDPOINTS or rule.endpoint.endswith(".static"):
            continue
        view = app.view_functions.get(rule.endpoint)
        meta: ViewMeta | None = getattr(view, "_mapmeta", None)
        if meta is None:
            untagged.append(f"{rule.rule} -> {rule.endpoint}")
            continue
        methods = sorted(m for m in (rule.methods or []) if m in ("GET", "POST"))
        info = RouteInfo(rule=rule.rule, endpoint=rule.endpoint, methods=methods, meta=meta)
        node = nodes.get(meta.node)
        if node is None:
            node = NodeMeta(id=meta.node, kind=meta.kind, roles=list(meta.roles), title=meta.title)
            nodes[meta.node] = node
        else:
            if not meta.action:
                # a second primary route for the same node (e.g. /customers/new + /customers/<id>/edit)
                node.roles = sorted(set(node.roles) | set(meta.roles), key=ALL.index)
                node.title = node.title or meta.title
        node.routes.append(info)
    if untagged:
        raise RuntimeError("routes without @mapped metadata: " + ", ".join(untagged))
    for vid, vnode in VIRTUAL.items():
        nodes.setdefault(vid, vnode)
    return nodes


def rule_to_regex(rule: str) -> str:
    """Flask rule → regex over the path: /orders/<int:order_id> → ^/orders/\\d+$"""
    out = ""
    pos = 0
    for m in re.finditer(r"<(?:(\w+):)?(\w+)>", rule):
        out += re.escape(rule[pos : m.start()])
        conv = m.group(1) or "string"
        out += r"\d+" if conv == "int" else r"[^/]+"
        pos = m.end()
    out += re.escape(rule[pos:])
    return "^" + out + "$"
