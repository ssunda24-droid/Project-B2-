"""Load the answer key and a student submission into plain dataclasses.

Also defines the two normalisations the grader is built on (20-map-schema.md section 3):

* ``role_class`` collapses element kinds/ARIA roles into a handful of classes so that a
  ``submit`` in the key and a ``button`` in a submission compare equal;
* ``normalize_name`` lowercases, collapses whitespace and strips trailing ``:`` / ``*``.

An element key is ``(role_class, normalized_name)``.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from t2harness import schemas
from t2harness.util import read_json

GLOBAL_ID = "_global"

ROLE_CLASS: dict[str, str] = {
    # anything you click to go somewhere or do something
    "button": "action",
    "submit": "action",
    "reset": "action",
    "link": "action",
    "row-action": "action",
    "menu": "action",
    "menuitem": "action",
    "menuitemcheckbox": "action",
    "menuitemradio": "action",
    "tab": "action",
    # free-text entry
    "text": "text",
    "textbox": "text",
    "textarea": "text",
    "password": "text",
    "date": "text",
    "search": "text",
    "searchbox": "text",
    "email": "text",
    "number": "text",
    "spinbutton": "text",
    "tel": "text",
    "url": "text",
    # choices
    "select": "select",
    "combobox": "select",
    "listbox": "select",
    "checkbox": "check",
    "switch": "check",
    "radio": "radio",
    "file": "file",
    # native dialogs
    "dialog-native": "dialog",
    "dialog": "dialog",
    "alertdialog": "dialog",
    "hidden": "hidden",
}

# Reverse mapping used when turning a key into a perfect submission (tests, docs).
KIND_TO_ARIA: dict[str, str] = {
    "button": "button",
    "submit": "button",
    "link": "link",
    "row-action": "link",
    "menu": "menuitem",
    "tab": "tab",
    "text": "textbox",
    "textarea": "textbox",
    "password": "textbox",
    "date": "textbox",
    "select": "combobox",
    "checkbox": "checkbox",
    "radio": "radio",
    "file": "textbox",
    "dialog-native": "dialog",
    "hidden": "hidden",
}

_WS = re.compile(r"\s+")


def normalize_name(name: str | None) -> str:
    s = _WS.sub(" ", (name or "")).strip().lower()
    while s and s[-1] in ":*":
        s = s[:-1].rstrip()
    return s


def role_class(kind_or_role: str | None) -> str:
    k = (kind_or_role or "").strip().lower()
    return ROLE_CLASS.get(k, k or "unknown")


ElementKey = tuple[str, str]


def element_key(kind_or_role: str | None, name: str | None) -> ElementKey:
    return (role_class(kind_or_role), normalize_name(name))


def parse_signature_entry(entry: str) -> ElementKey:
    """Key signatures are ``kind:name`` strings; tolerate entries without a kind."""
    if ":" in entry:
        kind, name = entry.split(":", 1)
        return element_key(kind, name)
    return element_key("unknown", entry)


# --------------------------------------------------------------------------- answer key


@dataclass
class KeyElement:
    mid: str
    kind: str
    name: str
    roles: list[str] = field(default_factory=list)
    mutating: bool | None = None
    leads_to: list[str] = field(default_factory=list)
    input_name: str | None = None
    form: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def key(self) -> ElementKey:
        return element_key(self.kind, self.name)

    def visible_to(self, role: str | None) -> bool:
        return not role or not self.roles or role in self.roles


@dataclass
class KeyFixture:
    role: str
    method: str
    url: str
    form: dict[str, Any] | None = None


@dataclass
class KeyNode:
    id: str
    page: str
    kind: str
    url_pattern: str
    roles: list[str] = field(default_factory=list)
    methods: list[str] = field(default_factory=list)
    state_key: dict[str, str] = field(default_factory=dict)
    fixtures: list[KeyFixture] = field(default_factory=list)
    signature: list[str] = field(default_factory=list)
    elements: list[KeyElement] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def is_global(self) -> bool:
        return self.id == GLOBAL_ID or self.kind == "global"

    def visible_to(self, role: str | None) -> bool:
        return not role or not self.roles or role in self.roles

    def gradable_elements(self, role: str | None = None) -> list[KeyElement]:
        return [e for e in self.elements if e.kind != "hidden" and e.visible_to(role)]

    def signature_keys(self) -> set[ElementKey]:
        if self.signature:
            return {parse_signature_entry(s) for s in self.signature}
        return {e.key for e in self.elements if e.kind != "hidden"}


@dataclass
class KeyEdgeTarget:
    when: str
    node: str


@dataclass
class KeyEdge:
    src: str
    via: str
    action: str
    to: list[KeyEdgeTarget]
    mutating: bool | None = None
    roles: list[str] = field(default_factory=list)

    def visible_to(self, role: str | None) -> bool:
        return not role or not self.roles or role in self.roles


@dataclass
class AnswerKey:
    meta: dict[str, Any]
    roles: list[str]
    ignore_url_patterns: list[str]
    state_keys: list[str]
    nodes: list[KeyNode]
    edges: list[KeyEdge]
    raw: dict[str, Any] = field(default_factory=dict)

    def node(self, node_id: str) -> KeyNode | None:
        for n in self.nodes:
            if n.id == node_id:
                return n
        return None

    @property
    def global_node(self) -> KeyNode | None:
        for n in self.nodes:
            if n.is_global:
                return n
        return None

    def page_nodes(self, role: str | None = None) -> list[KeyNode]:
        return [n for n in self.nodes if not n.is_global and n.visible_to(role)]

    def element_by_mid(self, mid: str) -> tuple[KeyNode, KeyElement] | None:
        for n in self.nodes:
            for e in n.elements:
                if e.mid == mid:
                    return n, e
        return None

    def ignore_regexes(self) -> list[re.Pattern[str]]:
        return [re.compile(p) for p in self.ignore_url_patterns]

    def is_ignored_url(self, url: str) -> bool:
        return any(rx.search(url) for rx in self.ignore_regexes())


def key_from_dict(doc: dict[str, Any], *, validate: bool = True) -> AnswerKey:
    if validate:
        schemas.validate("answer-key", doc, label="answer key")
    nodes = []
    for nd in doc["nodes"]:
        elements = [
            KeyElement(
                mid=e["mid"],
                kind=e["kind"],
                name=e["name"],
                roles=list(e.get("roles") or []),
                mutating=e.get("mutating"),
                leads_to=list(e.get("leads_to") or []),
                input_name=e.get("input_name"),
                form=e.get("form"),
                raw=e,
            )
            for e in nd.get("elements", [])
        ]
        fixtures = [
            KeyFixture(
                role=f["role"], method=f.get("method", "GET"), url=f["url"], form=f.get("form")
            )
            for f in nd.get("fixtures", [])
        ]
        nodes.append(
            KeyNode(
                id=nd["id"],
                page=nd["page"],
                kind=nd["kind"],
                url_pattern=nd["url_pattern"],
                roles=list(nd.get("roles") or []),
                methods=list(nd.get("methods") or []),
                state_key=dict(nd.get("state_key") or {}),
                fixtures=fixtures,
                signature=list(nd.get("signature") or []),
                elements=elements,
                raw=nd,
            )
        )
    edges = [
        KeyEdge(
            src=e["from"],
            via=e["via"],
            action=e["action"],
            to=[KeyEdgeTarget(when=t["when"], node=t["node"]) for t in e["to"]],
            mutating=e.get("mutating"),
            roles=list(e.get("roles") or []),
        )
        for e in doc.get("edges", [])
    ]
    return AnswerKey(
        meta=doc["meta"],
        roles=list(doc.get("roles") or []),
        ignore_url_patterns=list(doc.get("ignore_url_patterns") or []),
        state_keys=list(doc.get("state_keys") or []),
        nodes=nodes,
        edges=edges,
        raw=doc,
    )


def load_key(path: str | Path, *, validate: bool = True) -> AnswerKey:
    return key_from_dict(read_json(path), validate=validate)


# --------------------------------------------------------------------------- submission


@dataclass
class UrlExample:
    url: str
    method: str = "GET"
    form: dict[str, Any] | None = None
    state_note: str | None = None


@dataclass
class SubElement:
    role: str
    name: str
    input_name: str | None = None
    selector: str | None = None

    @property
    def key(self) -> ElementKey:
        return element_key(self.role, self.name)


@dataclass
class SubNode:
    id: str
    url_examples: list[UrlExample]
    url_pattern: str | None = None
    title: str | None = None
    kind: str | None = None
    elements: list[SubElement] = field(default_factory=list)

    @property
    def is_global(self) -> bool:
        return self.id.strip().lower().lstrip("_") == "global"

    def element_keys(self) -> set[ElementKey]:
        return {e.key for e in self.elements}


@dataclass
class SubEdge:
    src: str
    element_role: str
    element_name: str
    to: str
    action: str = "click"
    mutating: bool | None = None

    @property
    def element_key(self) -> ElementKey:
        return element_key(self.element_role, self.element_name)


@dataclass
class Submission:
    meta: dict[str, Any]
    nodes: list[SubNode]
    edges: list[SubEdge]
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def role_used(self) -> str:
        return str(self.meta.get("role_used") or "")

    def node(self, node_id: str) -> SubNode | None:
        for n in self.nodes:
            if n.id == node_id:
                return n
        return None


def submission_from_dict(doc: dict[str, Any], *, validate: bool = True) -> Submission:
    if validate:
        schemas.validate("submission", doc, label="submission")
    nodes = [
        SubNode(
            id=nd["id"],
            url_examples=[
                UrlExample(
                    url=u["url"],
                    method=(u.get("method") or "GET").upper(),
                    form=u.get("form"),
                    state_note=u.get("state_note"),
                )
                for u in nd["url_examples"]
            ],
            url_pattern=nd.get("url_pattern"),
            title=nd.get("title"),
            kind=nd.get("kind"),
            elements=[
                SubElement(
                    role=e["role"],
                    name=e["name"],
                    input_name=e.get("input_name"),
                    selector=e.get("selector"),
                )
                for e in nd.get("elements", [])
            ],
        )
        for nd in doc["nodes"]
    ]
    edges = [
        SubEdge(
            src=e["from"],
            element_role=e["element"]["role"],
            element_name=e["element"]["name"],
            to=e["to"],
            action=e.get("action") or "click",
            mutating=e.get("mutating"),
        )
        for e in doc.get("edges", [])
    ]
    return Submission(meta=doc["meta"], nodes=nodes, edges=edges, raw=doc)


def load_submission(path: str | Path, *, validate: bool = True) -> Submission:
    return submission_from_dict(read_json(path), validate=validate)


# --------------------------------------------------------------------------- key -> submission


def key_to_submission(
    key: AnswerKey | dict[str, Any],
    *,
    role: str | None = None,
    team: str = "reference",
    node_ids: Iterable[str] | None = None,
) -> dict[str, Any]:
    """Turn an answer key into the submission a perfect student would have produced.

    Used by the self-tests (key vs itself must score 1.0) and by docs. ``node_ids`` restricts
    the nodes copied (elements and edges are filtered accordingly); ``role`` restricts to nodes,
    elements and edges visible to that role.
    """
    if isinstance(key, dict):
        key = key_from_dict(key, validate=False)
    wanted = set(node_ids) if node_ids is not None else None
    role = role or (key.roles[0] if key.roles else "admin")
    nodes_out: list[dict[str, Any]] = []
    kept_ids: set[str] = set()
    for n in key.nodes:
        if not n.visible_to(role):
            continue
        if wanted is not None and n.id not in wanted:
            continue
        kept_ids.add(n.id)
        elements = [
            {"role": KIND_TO_ARIA.get(e.kind, e.kind), "name": e.name, "input_name": e.input_name}
            for e in n.gradable_elements(role)
        ]
        if n.is_global:
            examples = [{"url": "/", "state_note": "global chrome"}]
        else:
            fixtures = [f for f in n.fixtures if not role or f.role == role] or n.fixtures
            examples = []
            for f in fixtures:
                ex: dict[str, Any] = {"url": f.url, "method": f.method}
                if f.form:
                    ex["form"] = f.form
                examples.append(ex)
            if not examples:
                examples = [{"url": _pattern_to_example(n.url_pattern)}]
        nodes_out.append(
            {
                "id": n.id,
                "url_examples": examples,
                "url_pattern": n.url_pattern,
                "kind": n.kind if n.kind != "global" else "page",
                "elements": elements,
            }
        )
    edges_out: list[dict[str, Any]] = []
    for e in key.edges:
        if not e.visible_to(role) or e.src not in kept_ids:
            continue
        found = key.element_by_mid(e.via)
        if not found:
            continue
        _, el = found
        for t in e.to:
            if t.node not in kept_ids:
                continue
            edge: dict[str, Any] = {
                "from": e.src,
                "element": {"role": KIND_TO_ARIA.get(el.kind, el.kind), "name": el.name},
                "action": e.action,
                "to": t.node,
            }
            mut = e.mutating if e.mutating is not None else el.mutating
            if mut is not None:
                edge["mutating"] = mut
            edges_out.append(edge)
    return {
        "meta": {"team": team, "agent": "key_to_submission", "role_used": role},
        "nodes": nodes_out,
        "edges": edges_out,
    }


def _pattern_to_example(pattern: str) -> str:
    """Best-effort concrete URL from a regex pattern (only for keys without fixtures)."""
    s = pattern.lstrip("^").rstrip("$")
    s = re.sub(r"\\d\+|\(\?:\\d\+\)|\[0-9\]\+", "1", s)
    s = s.replace("\\", "")
    s = re.sub(r"\(\?:[^)]*\)\?", "", s)
    s = re.sub(r"\(.*?\)\??", "", s)
    return s or "/"
