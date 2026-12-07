"""Change-simulator profiles the runner sends to ``POST /control/sim/apply``.

The catalogue mirrors the enum in ``schemas/sim-profile.schema.json`` and the severity
classes of the plan (S1 cosmetic, S2 structural, S3 behavioural, S4 flow). Which mutations the
practice app actually implements is configurable: ``--mutations`` on the CLI, the
``T2_SIM_MUTATIONS`` environment variable (comma separated), or ``set_implemented``.

Named profiles: ``none``, ``P1-cosmetic``, ``P2-structural``, ``P3-behavioral``, ``P4-mixed``,
``P5-chaos`` and ``single-<mutation>`` for every implemented mutation. A path to a JSON file is
also accepted anywhere a profile name is (it is validated against the schema).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from t2harness import schemas

# (mutation id, severity)  -- order matches the schema enum.
CATALOG: list[tuple[str, str]] = [
    ("rename_labels", "S1"),
    ("shuffle_ids_classes", "S1"),
    ("theme_swap", "S1"),
    ("detach_labels", "S1"),
    ("reorder_form_fields", "S2"),
    ("reorder_columns", "S2"),
    ("move_action_bar", "S2"),
    ("shuffle_select_options", "S2"),
    ("nav_restructure", "S2"),
    ("rename_input_names", "S2"),
    ("paginate_smaller", "S2"),
    ("inject_modal_notice", "S3"),
    ("session_expiry_popup", "S3"),
    ("loading_delay", "S3"),
    ("focus_steal", "S3"),
    ("native_dialog_swap", "S3"),
    ("beforeunload_guard", "S3"),
    ("flaky_submit", "S3"),
    ("extra_confirm_step", "S4"),
    ("wizard_step_split", "S4"),
    ("required_field_added", "S4"),
]
SEVERITY: dict[str, str] = dict(CATALOG)
ALL_MUTATIONS: list[str] = [m for m, _ in CATALOG]

# Everything the practice app implements: all S1-S3 mutations. The S4 flow mutations are
# registered but not implemented (the control plane answers 400 for them).
DEFAULT_IMPLEMENTED: list[str] = [m for m, s in CATALOG if s != "S4"]
_implemented: list[str] | None = None


def implemented_mutations() -> list[str]:
    if _implemented is not None:
        return list(_implemented)
    env = os.environ.get("T2_SIM_MUTATIONS")
    if env:
        return [m.strip() for m in env.split(",") if m.strip()]
    return list(DEFAULT_IMPLEMENTED)


def set_implemented(mutations: list[str] | None) -> None:
    global _implemented
    if mutations is not None:
        unknown = [m for m in mutations if m not in SEVERITY]
        if unknown:
            raise ValueError(f"unknown mutation ids: {unknown}")
    _implemented = list(mutations) if mutations is not None else None


def _by_severity(*sev: str) -> list[str]:
    impl = set(implemented_mutations())
    return [m for m, s in CATALOG if s in sev and m in impl]


def named_profiles() -> dict[str, list[str]]:
    impl = implemented_mutations()
    impl_set = set(impl)
    mixed = [
        m
        for m in (
            "rename_labels",
            "reorder_form_fields",
            "nav_restructure",
            "inject_modal_notice",
            "loading_delay",
        )
        if m in impl_set
    ]
    return {
        "none": [],
        "P1-cosmetic": _by_severity("S1"),
        "P2-structural": _by_severity("S1", "S2"),
        "P3-behavioral": _by_severity("S3"),
        "P4-mixed": mixed,
        "P5-chaos": _by_severity("S1", "S2", "S3"),
    }


def single_profile_names() -> list[str]:
    return [f"single-{m}" for m in implemented_mutations()]


def profile_names() -> list[str]:
    return list(named_profiles()) + single_profile_names()


def profile_severity(name: str, mutations: list[str] | None = None) -> str:
    """Highest severity in the profile; ``none`` -> S0."""
    if mutations is None:
        mutations = resolve_profile(name, seed=0)["mutations"]
        mutations = [m["id"] for m in mutations]
    if not mutations:
        return "S0"
    return max(SEVERITY.get(m, "S4") for m in mutations)


def severity_rank(sev: str) -> int:
    return int(sev[1:]) if sev and sev[0] == "S" and sev[1:].isdigit() else 9


def resolve_profile(name_or_path: str, *, seed: int) -> dict[str, Any]:
    """Return a schema-valid profile document for a name, ``single-<id>`` or a JSON path."""
    p = Path(name_or_path)
    if p.suffix.lower() == ".json" and p.exists():
        doc = json.loads(p.read_text(encoding="utf-8"))
        doc.setdefault("seed", seed)
        schemas.validate("sim-profile", doc, label=str(p))
        return doc
    named = named_profiles()
    if name_or_path in named:
        muts = named[name_or_path]
        desc = f"{name_or_path} profile ({', '.join(muts) or 'no mutations'})"
    elif name_or_path.startswith("single-"):
        mid = name_or_path[len("single-") :]
        if mid not in SEVERITY:
            raise ValueError(f"unknown mutation in profile name: {name_or_path}")
        muts = [mid]
        desc = f"single mutation {mid} ({SEVERITY[mid]})"
    else:
        raise ValueError(
            f"unknown sim profile '{name_or_path}'; known: {', '.join(profile_names())} or a .json path"
        )
    doc = {
        "profile": name_or_path,
        "seed": int(seed),
        "description": desc,
        "mutations": [{"id": m} for m in muts],
        "fairness": {"never_touch": ["data-mid", "data-page"]},
    }
    schemas.validate("sim-profile", doc, label=name_or_path)
    return doc


def expand_matrix(matrix: str | None, explicit: list[str]) -> list[str]:
    """Turn ``--profile-matrix`` into a profile list (``single`` / ``all`` / None)."""
    if not matrix:
        return explicit or ["none"]
    if matrix == "single":
        return ["none", *single_profile_names()]
    if matrix == "all":
        return profile_names()
    raise ValueError("--profile-matrix must be 'single' or 'all'")
