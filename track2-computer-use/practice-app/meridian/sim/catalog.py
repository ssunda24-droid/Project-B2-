"""Change-simulator catalog: every mutation id, severity, params schema, and what it breaks.

Ids match ``harness/schemas/sim-profile.schema.json``.  Mutations flagged
``implemented=False`` are registered so the control plane can answer 400 for them.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Param:
    name: str
    type: str
    default: object
    description: str


@dataclass(frozen=True)
class Mutation:
    id: str
    severity: str  # S1 cosmetic, S2 structural, S3 behavioral, S4 flow
    description: str
    breaks: str
    params: tuple[Param, ...] = field(default_factory=tuple)
    implemented: bool = True

    def resolve_params(self, given: dict | None) -> dict:
        given = dict(given or {})
        out = {}
        for p in self.params:
            v = given.pop(p.name, p.default)
            out[p.name] = _coerce(p, v)
        if given:
            raise ValueError(f"{self.id}: unknown params {sorted(given)}")
        return out


def _coerce(p: Param, v):
    if p.type == "number":
        return float(v)
    if p.type == "integer":
        return int(v)
    if p.type == "boolean":
        return bool(v)
    if p.type == "string":
        return str(v)
    if p.type == "list":
        return list(v) if isinstance(v, (list, tuple)) else [v]
    return v


CATALOG: dict[str, Mutation] = {}


def _reg(m: Mutation) -> None:
    CATALOG[m.id] = m


_reg(
    Mutation(
        "rename_labels",
        "S1",
        "Replace visible labels (buttons, links, field labels, column headers, menu names) with synonyms from synonyms.yaml.",
        "Selectors and heuristics keyed on exact visible text ('click the Save button').",
        (
            Param("coverage", "number", 1.0, "fraction of renamable labels actually renamed (0-1)"),
            Param("keep_case", "boolean", True, "keep the original capitalisation style"),
        ),
    )
)
_reg(
    Mutation(
        "shuffle_ids_classes",
        "S1",
        "Replace DOM id and class attributes with seeded opaque tokens (data-mid/data-page untouched).",
        "CSS/id selectors recorded from the base app.",
        (Param("prefix", "string", "x", "prefix for generated ids/classes"),),
    )
)
_reg(
    Mutation(
        "theme_swap",
        "S1",
        "Serve theme-alt.css (different palette, fonts, spacing) instead of legacy.css.",
        "Pixel/colour-based visual matching; screenshot templates.",
        (Param("theme", "string", "alt", "alt | classic"),),
    )
)
_reg(
    Mutation(
        "detach_labels",
        "S1",
        "Render field labels without for= (or as plain spans) so labels are not programmatically associated with inputs.",
        "Accessibility-tree lookups such as getByLabel().",
        (Param("mode", "string", "no_for", "no_for | span"),),
    )
)
_reg(
    Mutation(
        "reorder_form_fields",
        "S2",
        "Shuffle the order of fields inside every form (seeded per form).",
        "Tab-order scripts and positional field addressing (nth input).",
        (Param("forms", "list", ["all"], "form ids to shuffle, or ['all']"),),
    )
)
_reg(
    Mutation(
        "reorder_columns",
        "S2",
        "Shuffle list/table column order (seeded per table).",
        "Column-index based row parsing.",
        (Param("tables", "list", ["all"], "table ids to shuffle, or ['all']"),),
    )
)
_reg(
    Mutation(
        "move_action_bar",
        "S2",
        "Move the detail-page action bar from the top to the bottom of the content.",
        "Scripts that assume actions are above the fold / first in DOM order.",
        (Param("position", "string", "bottom", "bottom | top"),),
    )
)
_reg(
    Mutation(
        "shuffle_select_options",
        "S2",
        "Shuffle option order in every <select> (placeholder stays first).",
        "Selecting options by index.",
        (),
    )
)
_reg(
    Mutation(
        "rename_input_names",
        "S2",
        "Rename form input name= attributes (reversibly; the server maps them back).",
        "Form-filling by input name; recorded POST bodies.",
        (Param("style", "string", "suffix", "suffix (name_a1b2) | camel (camelCase + suffix)"),),
    )
)
_reg(
    Mutation(
        "nav_restructure",
        "S2",
        "Regroup and rename the header navigation (items keep their targets; groups change).",
        "Navigation scripts that hover 'Sales' then click 'Orders'.",
        (Param("layout", "string", "auto", "auto | ops_accounts | flat"),),
    )
)
_reg(
    Mutation(
        "paginate_smaller",
        "S2",
        "Reduce the default rows per page so lists span more pages.",
        "Scripts that expect a record on page 1.",
        (Param("rows", "integer", 10, "default rows per page"),),
    )
)
_reg(
    Mutation(
        "inject_modal_notice",
        "S3",
        "Show a dismissable notice overlay on page load (seeded per path).",
        "First click lands on the overlay instead of the target.",
        (
            Param("probability", "number", 0.5, "fraction of paths that show the notice"),
            Param("title", "string", "System notice", "overlay title"),
        ),
    )
)
_reg(
    Mutation(
        "session_expiry_popup",
        "S3",
        "After a delay, show a 'session about to expire' dialog that must be dismissed.",
        "Long-running steps interrupted by an unexpected dialog.",
        (Param("after_ms", "integer", 8000, "delay before the popup"),),
    )
)
_reg(
    Mutation(
        "loading_delay",
        "S3",
        "Add a seeded server-side delay to every response.",
        "Fixed sleeps and premature 'page ready' assumptions.",
        (
            Param("min_ms", "integer", 300, "minimum delay"),
            Param("max_ms", "integer", 1500, "maximum delay"),
        ),
    )
)
_reg(
    Mutation(
        "focus_steal",
        "S3",
        "Move keyboard focus to the header search box shortly after load.",
        "Typing into the 'current' field without re-focusing.",
        (Param("after_ms", "integer", 700, "delay before focus moves"),),
    )
)
_reg(
    Mutation(
        "native_dialog_swap",
        "S3",
        "Replace native confirm()/alert() with in-page HTML dialogs.",
        "Dialog handlers that only listen for native dialogs.",
        (),
    )
)
_reg(
    Mutation(
        "beforeunload_guard",
        "S3",
        "Register a beforeunload prompt on every page that has a form.",
        "Navigation that does not expect a leave-page prompt.",
        (),
    )
)
_reg(
    Mutation(
        "flaky_submit",
        "S3",
        "Every n-th POST answers a 'temporary error, retry' page instead of processing (token not consumed).",
        "Fire-and-forget submits with no result verification.",
        (Param("every", "integer", 4, "fail every n-th POST"),),
    )
)
_reg(
    Mutation(
        "extra_confirm_step",
        "S4",
        "Insert an extra confirmation page before mutating actions.",
        "Flows that assume one click completes an action.",
        (),
        implemented=False,
    )
)
_reg(
    Mutation(
        "wizard_step_split",
        "S4",
        "Split the order wizard's step 3 into two pages.",
        "Hard-coded wizard step counts.",
        (),
        implemented=False,
    )
)
_reg(
    Mutation(
        "required_field_added",
        "S4",
        "Add a new required field to selected forms.",
        "Form fillers that only know the original fields.",
        (),
        implemented=False,
    )
)

SEVERITY_ORDER = ["S1", "S2", "S3", "S4"]


def implemented_ids() -> list[str]:
    return [m.id for m in CATALOG.values() if m.implemented]
