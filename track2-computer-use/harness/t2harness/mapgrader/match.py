"""Node assignment, element matching and edge matching at one granularity.

Terminology (20-map-schema.md section 6):

* a **unit** is what a student node is matched to: at ``state`` granularity a key node id
  (``orders.detail[status=Draft]``), at ``page`` granularity the page id (``orders.detail``);
* each student node resolves to a multiset of true *states* (one per resolved ``url_examples``
  entry); its **major** state is the most frequent one;
* exactly one distinct state -> *matched*; several -> *under-split* (it still claims its
  major); a second student node whose major is already claimed -> *over-split* (duplicate);
  no resolved URL -> *unresolved*.

The assignment is always made at state level. Page-level metrics collapse it: student nodes
that cover *different* states of the same page are one page entry (not over-split), while a
node duplicating an already-claimed state stays over-split, and a node whose examples span
several pages is under-split at page level.

Recall = claimed units / true units. Precision = claimed units / (claimed units + over-split
nodes + unresolved nodes), which at state level equals claimed / student nodes.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any

from t2harness.mapgrader.load import (
    GLOBAL_ID,
    AnswerKey,
    ElementKey,
    KeyEdge,
    KeyElement,
    KeyNode,
    Submission,
    UrlExample,
)
from t2harness.mapgrader.metrics import adjusted_rand_index, purity, safe_ratio_or_none

Resolved = dict[str, list[tuple[UrlExample, str | None]]]


@dataclass
class NodeAssignment:
    student_id: str
    units: Counter = field(default_factory=Counter)  # unit -> number of url examples
    major: str | None = None  # unit at this granularity
    kind: str = "unresolved"  # matched | under-split | over-split | unresolved | global
    claimed: str | None = None
    unresolved_urls: list[str] = field(default_factory=list)
    state_major: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "student_node": self.student_id,
            "kind": self.kind,
            "units": dict(sorted(self.units.items())),
            "major": self.major,
            "state_major": self.state_major,
            "claimed": self.claimed,
            "unresolved_urls": self.unresolved_urls,
        }


@dataclass
class UnitReport:
    unit: str
    matched: bool
    student_nodes: list[str]
    elements_total: int
    elements_matched: int
    missing_elements: list[str]
    extra_elements: list[str]
    missing_transitions: list[str]

    def to_dict(self) -> dict[str, Any]:
        return self.__dict__.copy()


@dataclass
class GranularityResult:
    granularity: str
    true_units: list[str]
    assignments: list[NodeAssignment]
    node_recall: float | None
    node_precision: float | None
    over_split: int
    under_split: int
    purity: float
    ari: float
    element_recall: float | None
    element_precision: float | None
    element_totals: dict[str, int]
    transition_recall: float | None
    transition_precision: float | None
    transition_totals: dict[str, int]
    mutation_label_accuracy: float | None
    mutation_totals: dict[str, int]
    unit_reports: list[UnitReport]
    global_elements_total: int
    global_elements_matched: int
    missing_global_elements: list[str]
    missing_transitions: list[str]
    extra_transitions: list[str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "granularity": self.granularity,
            "true_units": len(self.true_units),
            "student_nodes": len(
                [a for a in self.assignments if a.kind not in ("global", "ignored")]
            ),
            "node_recall": self.node_recall,
            "node_precision": self.node_precision,
            "over_split": self.over_split,
            "under_split": self.under_split,
            "purity": self.purity,
            "ari": self.ari,
            "element_recall": self.element_recall,
            "element_precision": self.element_precision,
            "element_totals": self.element_totals,
            "transition_recall": self.transition_recall,
            "transition_precision": self.transition_precision,
            "transition_totals": self.transition_totals,
            "mutation_label_accuracy": self.mutation_label_accuracy,
            "mutation_totals": self.mutation_totals,
            "global_elements": {
                "total": self.global_elements_total,
                "matched": self.global_elements_matched,
                "missing": self.missing_global_elements,
            },
            "assignments": [a.to_dict() for a in self.assignments],
            "units": [u.to_dict() for u in self.unit_reports],
            "missing_transitions": self.missing_transitions,
            "extra_transitions": self.extra_transitions,
        }


def _fmt_key(k: ElementKey) -> str:
    return f"{k[0]}:{k[1]}"


def _fmt_triple(t: tuple[str, ElementKey, str]) -> str:
    return f"{t[0]} --[{_fmt_key(t[1])}]--> {t[2]}"


def unit_of(node: KeyNode, granularity: str) -> str:
    if node.is_global:
        return GLOBAL_ID
    return node.id if granularity == "state" else node.page


# --------------------------------------------------------------------------- state-level assignment


@dataclass
class StateAssignment:
    student_id: str
    states: Counter = field(default_factory=Counter)
    major: str | None = None
    kind: str = "unresolved"
    claimed: str | None = None
    unresolved_urls: list[str] = field(default_factory=list)


def assign_states(
    key: AnswerKey, submission: Submission, resolved: Resolved, *, role: str | None
) -> tuple[dict[str, StateAssignment], list[str]]:
    node_by_id = {n.id: n for n in key.nodes}
    visible_states = {n.id for n in key.page_nodes(role)}
    out: dict[str, StateAssignment] = {}
    for sn in submission.nodes:
        a = StateAssignment(student_id=sn.id)
        if sn.is_global:
            a.kind = "global"
            a.major = GLOBAL_ID
            out[sn.id] = a
            continue
        examples = resolved.get(sn.id, [])
        if not examples and sn.url_examples:
            a.kind = "ignored"
            out[sn.id] = a
            continue
        for ex, nid in examples:
            if nid is None or nid not in node_by_id or nid not in visible_states:
                a.unresolved_urls.append(ex.url)
                continue
            a.states[nid] += 1
        if a.states:
            a.major = sorted(a.states.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
        out[sn.id] = a
    claimed: dict[str, str] = {}
    order = sorted(
        (a for a in out.values() if a.kind != "global" and a.major),
        key=lambda a: (-a.states[a.major], -sum(a.states.values()), a.student_id),
    )
    for a in order:
        if a.major not in claimed:
            claimed[a.major] = a.student_id
            a.claimed = a.major
            a.kind = "under-split" if len(a.states) > 1 else "matched"
        else:
            a.kind = "over-split"
    return out, sorted(visible_states)


# --------------------------------------------------------------------------- per-granularity


def match_granularity(
    key: AnswerKey,
    submission: Submission,
    resolved: Resolved,
    *,
    granularity: str,
    role: str | None,
) -> GranularityResult:
    if granularity not in ("page", "state"):
        raise ValueError("granularity must be 'page' or 'state'")
    node_by_id = {n.id: n for n in key.nodes}
    visible_nodes = key.page_nodes(role)
    unit_by_node_id = {n.id: unit_of(n, granularity) for n in key.nodes}
    true_units = sorted({unit_by_node_id[n.id] for n in visible_nodes})

    state_assign, _ = assign_states(key, submission, resolved, role=role)

    # ---- collapse to this granularity
    assignments: list[NodeAssignment] = []
    claimed_units: dict[str, list[str]] = defaultdict(list)
    n_over = n_unresolved = 0
    for sn in submission.nodes:
        sa = state_assign[sn.id]
        a = NodeAssignment(
            student_id=sn.id, unresolved_urls=list(sa.unresolved_urls), state_major=sa.major
        )
        if sa.kind == "global":
            a.kind = "global"
            a.major = GLOBAL_ID
            assignments.append(a)
            continue
        if sa.kind == "ignored":
            a.kind = "ignored"  # every url example matched ignore_url_patterns: not graded
            assignments.append(a)
            continue
        for s, c in sa.states.items():
            a.units[unit_by_node_id[s]] += c
        if sa.major:
            a.major = unit_by_node_id[sa.major]
        if sa.kind == "unresolved":
            a.kind = "unresolved"
            n_unresolved += 1
        elif sa.kind == "over-split":
            a.kind = "over-split"
            n_over += 1
        else:  # matched / under-split at state level -> claims its unit
            a.claimed = a.major
            claimed_units[a.major].append(sn.id)
            a.kind = "under-split" if len(a.units) > 1 else "matched"
        assignments.append(a)
    over_split = n_over
    under_split = sum(1 for a in assignments if a.kind == "under-split")
    node_recall = safe_ratio_or_none(len(claimed_units), len(true_units))
    node_precision = safe_ratio_or_none(
        len(claimed_units), len(claimed_units) + n_over + n_unresolved
    )

    # ---- clustering metrics over resolved url examples
    # At page granularity, student nodes that claimed different states of the same page form one
    # predicted cluster (they are one page entry); over-split duplicates stay separate clusters.
    labels_true: list[str] = []
    labels_pred: list[str] = []
    for a in assignments:
        if a.kind in ("global", "ignored"):
            continue
        cluster = a.student_id
        if granularity == "page" and a.claimed:
            cluster = f"page:{a.claimed}"
        for u, c in a.units.items():
            labels_true.extend([u] * c)
            labels_pred.extend([cluster] * c)
    pur = purity(labels_true, labels_pred)
    ari = adjusted_rand_index(labels_true, labels_pred)

    # ---- elements
    unit_elements: dict[str, dict[ElementKey, KeyElement]] = defaultdict(dict)
    for n in visible_nodes:
        u = unit_by_node_id[n.id]
        for e in n.gradable_elements(role):
            unit_elements[u].setdefault(e.key, e)
    gnode = key.global_node
    global_elements: dict[ElementKey, KeyElement] = {}
    if gnode is not None:
        for e in gnode.gradable_elements(role):
            global_elements.setdefault(e.key, e)

    students_for_unit: dict[str, list[str]] = defaultdict(list)
    for a in assignments:
        if a.major and a.kind in ("matched", "under-split", "over-split"):
            students_for_unit[a.major].append(a.student_id)
    sub_node_by_id = {n.id: n for n in submission.nodes}
    all_student_keys: set[ElementKey] = set()
    for sn in submission.nodes:
        all_student_keys |= sn.element_keys()
    global_matched = {k for k in global_elements if k in all_student_keys}

    student_entries = student_entries_matched = 0
    assign_by_id = {a.student_id: a for a in assignments}
    for sn in submission.nodes:
        a = assign_by_id[sn.id]
        pool = unit_elements.get(a.major, {}) if a.major and a.major != GLOBAL_ID else {}
        for e in sn.elements:
            student_entries += 1
            if e.key in global_elements or e.key in pool:
                student_entries_matched += 1

    unit_reports: list[UnitReport] = []
    elements_total = elements_matched = 0
    for u in true_units:
        keys = unit_elements.get(u, {})
        pooled: set[ElementKey] = set()
        for sid in students_for_unit.get(u, []):
            pooled |= sub_node_by_id[sid].element_keys()
        matched_keys = {k for k in keys if k in pooled}
        elements_total += len(keys)
        elements_matched += len(matched_keys)
        unit_reports.append(
            UnitReport(
                unit=u,
                matched=u in claimed_units,
                student_nodes=students_for_unit.get(u, []),
                elements_total=len(keys),
                elements_matched=len(matched_keys),
                missing_elements=sorted(_fmt_key(k) for k in keys if k not in matched_keys),
                extra_elements=sorted(
                    _fmt_key(k) for k in pooled if k not in keys and k not in global_elements
                ),
                missing_transitions=[],
            )
        )
    element_recall = safe_ratio_or_none(
        elements_matched + len(global_matched), elements_total + len(global_elements)
    )
    element_precision = safe_ratio_or_none(student_entries_matched, student_entries)

    # ---- transitions
    true_triples: dict[tuple[str, ElementKey, str], KeyEdge] = {}
    for edge in key.edges:
        if not edge.visible_to(role):
            continue
        src_node = node_by_id.get(edge.src)
        if src_node is None or not src_node.visible_to(role):
            continue
        found = key.element_by_mid(edge.via)
        if found is None:
            continue
        _, el = found
        if el.kind == "hidden" or not el.visible_to(role):
            continue
        from_u = unit_by_node_id[edge.src]
        for t in edge.to:
            to_node = node_by_id.get(t.node)
            if to_node is None or not to_node.visible_to(role):
                continue
            true_triples.setdefault((from_u, el.key, unit_by_node_id[t.node]), edge)

    def student_unit(sid: str) -> str | None:
        a = assign_by_id.get(sid)
        if a is None:
            return None
        return GLOBAL_ID if a.kind == "global" else a.major

    student_triples: dict[tuple[str, ElementKey, str], list[bool | None]] = defaultdict(list)
    for se in submission.edges:
        ek = se.element_key
        from_u = GLOBAL_ID if ek in global_elements else student_unit(se.src)
        to_u = student_unit(se.to)
        student_triples[(from_u or f"?{se.src}", ek, to_u or f"?{se.to}")].append(se.mutating)
    matched_triples = {t for t in student_triples if t in true_triples}
    transition_recall = safe_ratio_or_none(len(matched_triples), len(true_triples))
    transition_precision = safe_ratio_or_none(len(matched_triples), len(student_triples))
    missing_transitions = sorted(_fmt_triple(t) for t in true_triples if t not in student_triples)
    extra_transitions = sorted(_fmt_triple(t) for t in student_triples if t not in true_triples)
    unit_missing: dict[str, list[str]] = defaultdict(list)
    for t in true_triples:
        if t not in student_triples:
            unit_missing[t[0]].append(_fmt_triple(t))
    for ur in unit_reports:
        ur.missing_transitions = sorted(unit_missing.get(ur.unit, []))

    # ---- mutation labels
    labeled = correct = 0
    for t in matched_triples:
        edge = true_triples[t]
        truth = edge.mutating
        if truth is None:
            found = key.element_by_mid(edge.via)
            truth = found[1].mutating if found else None
        if truth is None:
            continue
        for lab in student_triples[t]:
            if lab is None:
                continue
            labeled += 1
            correct += int(bool(lab) == bool(truth))
    mutation_label_accuracy = safe_ratio_or_none(correct, labeled)

    return GranularityResult(
        granularity=granularity,
        true_units=true_units,
        assignments=assignments,
        node_recall=node_recall,
        node_precision=node_precision,
        over_split=over_split,
        under_split=under_split,
        purity=pur,
        ari=ari,
        element_recall=element_recall,
        element_precision=element_precision,
        element_totals={
            "key_elements": elements_total,
            "key_global_elements": len(global_elements),
            "matched": elements_matched,
            "matched_global": len(global_matched),
            "student_entries": student_entries,
            "student_entries_matched": student_entries_matched,
        },
        transition_recall=transition_recall,
        transition_precision=transition_precision,
        transition_totals={
            "key_transitions": len(true_triples),
            "student_transitions": len(student_triples),
            "matched": len(matched_triples),
        },
        mutation_label_accuracy=mutation_label_accuracy,
        mutation_totals={"labeled": labeled, "correct": correct},
        unit_reports=unit_reports,
        global_elements_total=len(global_elements),
        global_elements_matched=len(global_matched),
        missing_global_elements=sorted(
            _fmt_key(k) for k in global_elements if k not in global_matched
        ),
        missing_transitions=missing_transitions,
        extra_transitions=extra_transitions,
    )
