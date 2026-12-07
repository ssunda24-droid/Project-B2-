"""Element registry consulted by every UI macro.

``el()`` is the single choke point through which every interactive element is rendered:
it (a) applies the change-simulator ``Mutator`` (label, DOM id, input name, option order),
(b) appends a record to the per-request collector when ``MAP_COLLECT`` is on, and
(c) returns the attributes the macro needs, including ``data-mid`` only when hints are on.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from flask import current_app, g
from markupsafe import Markup, escape

from ..mapmeta import node_id

KIND_ARIA = {
    "link": "link",
    "button": "button",
    "submit": "button",
    "text": "textbox",
    "textarea": "textbox",
    "password": "textbox",
    "date": "textbox",
    "file": "textbox",
    "select": "combobox",
    "checkbox": "checkbox",
    "radio": "radio",
    "menu": "menu",
    "tab": "tab",
    "row-action": "link",
    "dialog-native": "dialog",
    "hidden": "hidden",
}


def mutator():
    return current_app.extensions["meridian"].mutator


def hints_on() -> bool:
    return bool(current_app.config.get("MAP_HINTS"))


def collecting() -> bool:
    return bool(current_app.config.get("MAP_COLLECT"))


@dataclass
class ElView:
    mid: str
    kind: str
    name: str
    dom_id: str
    input_name: str | None
    attrs: Markup
    options: list[tuple[str, str]] = field(default_factory=list)
    required: bool = False
    form: str | None = None


def _pairs(options) -> list[tuple[str, str]]:
    out = []
    for o in options or []:
        if isinstance(o, (tuple, list)):
            out.append((str(o[0]), str(o[1])))
        else:
            out.append((str(o), str(o)))
    return out


def _listify(v) -> list[str]:
    if v is None:
        return []
    if isinstance(v, str):
        return [v]
    return [str(x) for x in v if x]


# ---- per-request state ----------------------------------------------------------------
def begin_request() -> None:
    g.map_elements = {}
    g.form_stack = []
    g.page_id = None
    g.page_state = {}


def set_page(page: str, **state) -> None:
    """Declare the page id and state of the response being rendered (drives data-page)."""
    g.page_id = page
    g.page_state = {k: v for k, v in state.items() if v not in (None, False, "")}


def page_id() -> str:
    return getattr(g, "page_id", None) or "_unknown"


def page_node_id() -> str:
    return node_id(page_id(), getattr(g, "page_state", {}) or {})


def form_begin(form_id: str, method: str = "post") -> str:
    if not hasattr(g, "form_stack"):
        g.form_stack = []
    g.form_stack.append({"id": form_id, "method": (method or "post").lower()})
    return ""


def form_end() -> str:
    stack = getattr(g, "form_stack", None)
    if stack:
        stack.pop()
    return ""


def current_form() -> dict | None:
    stack = getattr(g, "form_stack", None)
    return stack[-1] if stack else None


# ---- the choke point ------------------------------------------------------------------
def el(
    mid: str,
    kind: str,
    name: str,
    *,
    input_name: str | None = None,
    mutating: bool = False,
    leads_to=None,
    invalid_to=None,
    options=None,
    required: bool = False,
    per_row: bool = False,
    action: str | None = None,
    aria_role: str | None = None,
    dom_id: str | None = None,
) -> ElView:
    mut = mutator()
    form = current_form()
    form_id = form["id"] if form else None
    in_post_form = bool(form) and form["method"] == "post"
    shown_name = mut.label(name)
    shown_input = mut.input_name(input_name) if (input_name and in_post_form) else input_name
    dom = mut.attr_id(dom_id or mid)
    attrs = Markup(f' data-mid="{escape(mid)}"') if hints_on() else Markup("")
    base_pairs = _pairs(options)
    shown_pairs = mut.options(mid, base_pairs) if base_pairs else []
    if collecting():
        if not hasattr(g, "map_elements"):
            g.map_elements = {}
        store = g.map_elements
        if mid not in store:
            if action is None:
                action = "submit" if kind == "submit" else "click"
            store[mid] = {
                "mid": mid,
                "kind": kind,
                "aria_role": aria_role or KIND_ARIA.get(kind, kind),
                "name": name,
                "form": form_id,
                "input_name": input_name,
                "mutating": bool(mutating),
                "leads_to": _listify(leads_to),
                "invalid_to": _listify(invalid_to),
                "options": [label for _, label in base_pairs] if base_pairs else None,
                "required": bool(required),
                "per_row": bool(per_row),
                "action": action,
            }
    return ElView(
        mid=mid,
        kind=kind,
        name=shown_name,
        dom_id=dom,
        input_name=shown_input,
        attrs=attrs,
        options=shown_pairs,
        required=required,
        form=form_id,
    )


def collected() -> list[dict]:
    return list(getattr(g, "map_elements", {}).values())
