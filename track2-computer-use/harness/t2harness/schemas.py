"""Load and apply the five JSON schemas in harness/schemas/."""

from __future__ import annotations

import json
from functools import cache
from typing import Any

import jsonschema

from t2harness import SCHEMAS_DIR

SCHEMA_FILES = {
    "task": "task.schema.json",
    "submission": "submission.schema.json",
    "answer-key": "answer-key.schema.json",
    "sim-profile": "sim-profile.schema.json",
    "results": "results.schema.json",
}


class SchemaError(ValueError):
    """A document failed validation against one of the harness schemas."""


@cache
def load_schema(name: str) -> dict[str, Any]:
    path = SCHEMAS_DIR / SCHEMA_FILES[name]
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def validate(name: str, doc: Any, *, label: str | None = None) -> None:
    """Validate ``doc`` against schema ``name``; raise SchemaError listing every problem."""
    validator = jsonschema.Draft202012Validator(load_schema(name))
    errors = sorted(validator.iter_errors(doc), key=lambda e: list(e.absolute_path))
    if not errors:
        return
    lines = []
    for err in errors[:25]:
        where = "/".join(str(p) for p in err.absolute_path) or "<root>"
        lines.append(f"  at {where}: {err.message}")
    more = "" if len(errors) <= 25 else f"\n  ... and {len(errors) - 25} more"
    what = label or name
    raise SchemaError(f"{what} failed {SCHEMA_FILES[name]} validation:\n" + "\n".join(lines) + more)


def errors(name: str, doc: Any) -> list[str]:
    """Return validation messages without raising (empty list when valid)."""
    validator = jsonschema.Draft202012Validator(load_schema(name))
    out = []
    for err in sorted(validator.iter_errors(doc), key=lambda e: list(e.absolute_path)):
        where = "/".join(str(p) for p in err.absolute_path) or "<root>"
        out.append(f"at {where}: {err.message}")
    return out
