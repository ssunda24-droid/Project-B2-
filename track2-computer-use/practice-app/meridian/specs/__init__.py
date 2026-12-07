"""Declarative UI specs: forms (fields + outcomes), lists (columns + filters), validation.

The templates render these through ``ui/macros.html``; the answer-key builder never reads them
directly — it collects what the macros emit — but ``FormSpec.on_success/on_invalid`` give the
submit buttons their ``leads_to`` outcomes.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime

KIND_FOR_TYPE = {
    "text": "text",
    "textarea": "textarea",
    "select": "select",
    "checkbox": "checkbox",
    "radio": "radio",
    "password": "password",
    "date": "date",
    "currency": "text",
    "number": "text",
    "email": "text",
}


@dataclass
class Field:
    name: str
    label: str
    type: str = "text"
    required: bool = False
    options: list | None = None  # [(value, label)] or [value]
    placeholder: str | None = None  # select: first empty option text
    autosubmit: bool = False
    size: int | None = None
    rows: int = 3
    cols: int = 60
    help: str | None = None
    leads_to: list[str] | None = None
    maxlength: int | None = None
    readonly: bool = False
    min: float | None = None
    max: float | None = None

    @property
    def kind(self) -> str:
        return KIND_FOR_TYPE.get(self.type, "text")


@dataclass
class FormSpec:
    id: str
    fields: list[Field]
    submit_label: str = "Save"
    on_success: list[str] = field(default_factory=list)
    on_invalid: list[str] = field(default_factory=list)

    def field(self, name: str) -> Field:
        for f in self.fields:
            if f.name == name:
                return f
        raise KeyError(name)


@dataclass
class Column:
    key: str
    label: str
    sortable: bool = True
    fmt: str = "text"  # text | money | date | datetime | int | status | bool
    link_endpoint: str | None = None
    link_param: str = "id"
    link_key: str = "id"
    link_mid: str = "open"
    leads_to: str | None = None
    align: str | None = None


@dataclass
class ListSpec:
    id: str
    columns: list[Column]
    filters: list[Field] = field(default_factory=list)
    default_sort: str = "id"
    default_dir: str = "asc"
    sort_map: dict[str, str] = field(default_factory=dict)  # column key -> SQL expression

    def sql_sort(self, key: str | None, direction: str | None) -> tuple[str, str]:
        keys = {c.key for c in self.columns if c.sortable}
        key = key if key in keys else self.default_sort
        direction = direction if direction in ("asc", "desc") else self.default_dir
        return self.sort_map.get(key, key), direction


# ---------------------------------------------------------------------------------------
# Parsing helpers (legacy UI: dates MM/DD/YYYY, money $1,234.50)
# ---------------------------------------------------------------------------------------
class ParseError(ValueError):
    pass


def parse_date(text: str | None) -> str | None:
    """MM/DD/YYYY (also accepts ISO) → 'YYYY-MM-DD'; empty → None."""
    s = (text or "").strip()
    if not s:
        return None
    m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})$", s)
    if m:
        mo, d, y = (int(x) for x in m.groups())
    else:
        m = re.match(r"^(\d{4})-(\d{2})-(\d{2})$", s)
        if not m:
            raise ParseError("Enter the date as MM/DD/YYYY")
        y, mo, d = (int(x) for x in m.groups())
    try:
        return date(y, mo, d).isoformat()
    except ValueError as e:
        raise ParseError("Enter a valid date as MM/DD/YYYY") from e


def parse_money(text: str | None) -> float | None:
    s = (text or "").strip().replace("$", "").replace(",", "")
    if not s:
        return None
    try:
        return round(float(s), 2)
    except ValueError as e:
        raise ParseError("Enter an amount like $1,234.50") from e


def parse_int(text: str | None) -> int | None:
    s = (text or "").strip().replace(",", "")
    if not s:
        return None
    if not re.match(r"^-?\d+$", s):
        raise ParseError("Enter a whole number")
    return int(s)


def parse_number(text: str | None) -> float | None:
    s = (text or "").strip().replace(",", "")
    if not s:
        return None
    try:
        return float(s)
    except ValueError as e:
        raise ParseError("Enter a number") from e


def fmt_money(v) -> str:
    if v is None or v == "":
        return ""
    v = float(v)
    sign = "-" if v < 0 else ""
    return f"{sign}${abs(v):,.2f}"


def fmt_date(v) -> str:
    if not v:
        return ""
    s = str(v)[:10]
    try:
        d = date.fromisoformat(s)
    except ValueError:
        return s
    return f"{d.month:02d}/{d.day:02d}/{d.year}"


def fmt_datetime(v) -> str:
    if not v:
        return ""
    s = str(v)
    try:
        d = datetime.strptime(s[:19], "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return fmt_date(s)
    return f"{d.month:02d}/{d.day:02d}/{d.year} {d.hour:02d}:{d.minute:02d}"


def fmt(v, kind: str = "text") -> str:
    if kind == "money":
        return fmt_money(v)
    if kind == "date":
        return fmt_date(v)
    if kind == "datetime":
        return fmt_datetime(v)
    if kind == "int":
        return "" if v is None else f"{int(v):,}"
    if kind == "bool":
        return "Yes" if v else "No"
    return "" if v is None else str(v)


def validate(spec: FormSpec, form, *, skip: set[str] | None = None) -> tuple[dict, dict, dict]:
    """Required + type validation. Returns (raw, clean, errors)."""
    skip = skip or set()
    raw: dict = {}
    clean: dict = {}
    errors: dict = {}
    for f in spec.fields:
        if f.name in skip:
            continue
        if f.type == "checkbox":
            raw[f.name] = 1 if form.get(f.name) else 0
            clean[f.name] = raw[f.name]
            continue
        val = (form.get(f.name) or "").strip()
        raw[f.name] = val
        if f.required and not val:
            errors[f.name] = f"{f.label} is required"
            continue
        try:
            if f.type == "date":
                clean[f.name] = parse_date(val)
            elif f.type == "currency":
                clean[f.name] = parse_money(val)
            elif f.type == "number":
                clean[f.name] = parse_number(val)
            elif f.type == "email":
                if val and not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", val):
                    raise ParseError("Enter a valid email address")
                clean[f.name] = val or None
            elif f.type == "select" and f.options and val:
                allowed = {str(o[0]) if isinstance(o, (tuple, list)) else str(o) for o in f.options}
                if val not in allowed:
                    raise ParseError(f"{f.label}: invalid choice")
                clean[f.name] = val
            else:
                clean[f.name] = val or None
        except ParseError as e:
            errors[f.name] = f"{f.label}: {e}"
            continue
        v = clean.get(f.name)
        if v is not None and isinstance(v, (int, float)) and not isinstance(v, bool):
            if f.min is not None and v < f.min:
                errors[f.name] = f"{f.label} must be at least {f.min:g}"
            if f.max is not None and v > f.max:
                errors[f.name] = f"{f.label} must be at most {f.max:g}"
    return raw, clean, errors
