"""The ``Mutator``: a seeded, side-effect-free view of an applied change-simulator profile.

The UI macros consult it at render time (labels, order, ids/classes, options, input names,
nav layout, theme, page size, action-bar position); the request hooks consult it for
behavioural mutations (loading delay, flaky submit, input-name reverse mapping); the base
template publishes ``flags()`` for the JS behaviours in ``static/sim.js``.

Every decision is derived from ``sha256(seed | mutation | key)`` so two processes with the
same profile and seed render identically regardless of request order.

Fairness rules: never touches ``data-mid``/``data-page``, the DB schema, or business rules.
"""

from __future__ import annotations

import hashlib
import json
import random
import re
from pathlib import Path

import yaml

from .catalog import CATALOG

PROFILES_DIR = Path(__file__).resolve().parent / "profiles"
SYNONYMS_PATH = Path(__file__).resolve().parent / "synonyms.yaml"

_SYNONYMS: dict[str, list[str]] | None = None


def synonyms() -> dict[str, list[str]]:
    global _SYNONYMS
    if _SYNONYMS is None:
        raw = yaml.safe_load(SYNONYMS_PATH.read_text(encoding="utf-8")) or {}
        _SYNONYMS = {str(k).strip().lower(): [str(x) for x in v] for k, v in raw.items()}
    return _SYNONYMS


def _norm_label(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().rstrip(":*").strip()).lower()


# ---------------------------------------------------------------------------------------
# Profiles
# ---------------------------------------------------------------------------------------
def builtin_profile_names() -> list[str]:
    return sorted(p.stem for p in PROFILES_DIR.glob("*.yaml"))


def load_profile(name_or_path: str | Path | None) -> dict:
    """Return a raw profile dict from a builtin name, a ``single-<id>`` name, or a YAML/JSON path."""
    if name_or_path in (None, "", "none"):
        return {"profile": "none", "seed": 0, "mutations": []}
    s = str(name_or_path)
    if s.startswith("single-"):
        mid = s[len("single-") :]
        if mid not in CATALOG:
            raise ValueError(f"unknown mutation id: {mid}")
        return {"profile": s, "seed": 1, "mutations": [{"id": mid}]}
    p = Path(s)
    if p.suffix.lower() in (".yaml", ".yml", ".json") and p.exists():
        text = p.read_text(encoding="utf-8")
        return yaml.safe_load(text) if p.suffix.lower() != ".json" else json.loads(text)
    builtin = PROFILES_DIR / f"{s}.yaml"
    if builtin.exists():
        return yaml.safe_load(builtin.read_text(encoding="utf-8"))
    raise FileNotFoundError(f"unknown sim profile: {s}")


def resolve_profile(raw: dict) -> dict:
    """Validate a raw profile against the catalog; fill parameter defaults.

    Raises ``ValueError`` for unknown ids/params and ``NotImplementedError`` for catalogued
    but unimplemented mutations.
    """
    if not isinstance(raw, dict):
        raise ValueError("profile must be an object")
    name = str(raw.get("profile") or "custom")
    seed = int(raw.get("seed", 1) or 0)
    if seed < 0:
        raise ValueError("seed must be >= 0")
    mutations_raw = raw.get("mutations")
    if mutations_raw is None and name.startswith("single-"):
        mutations_raw = [{"id": name[len("single-") :]}]
    if mutations_raw is None and name in builtin_profile_names():
        mutations_raw = load_profile(name).get("mutations", [])
        seed = int(raw.get("seed", load_profile(name).get("seed", 1)))
    if mutations_raw is None:
        mutations_raw = []
    resolved = []
    for m in mutations_raw:
        if isinstance(m, str):
            m = {"id": m}
        mid = m.get("id")
        if mid not in CATALOG:
            raise ValueError(f"unknown mutation id: {mid}")
        spec = CATALOG[mid]
        if not spec.implemented:
            raise NotImplementedError(f"mutation not implemented: {mid}")
        resolved.append(
            {"id": mid, "severity": spec.severity, "params": spec.resolve_params(m.get("params"))}
        )
    fairness = raw.get("fairness") or {"never_touch": ["data-mid", "data-page"]}
    return {
        "profile": name,
        "seed": seed,
        "description": str(raw.get("description") or ""),
        "mutations": resolved,
        "fairness": fairness,
    }


# ---------------------------------------------------------------------------------------
# Mutator
# ---------------------------------------------------------------------------------------
class Mutator:
    NAV_BASE = [
        ("sales", "Sales", ["customers", "orders", "invoices"]),
        ("inventory", "Inventory", ["parts", "shipments"]),
        ("service", "Service", ["tickets"]),
        ("reports", "Reports", None),
        ("admin", "Admin", ["users", "settings", "audit"]),
    ]
    # Restructured layouts reuse the base group keys so every menu data-mid stays a subset of
    # the base set (fairness: never introduce or rename hints). Groups with label None are
    # rendered as top-level links (no menu element at all).
    NAV_LAYOUTS = {
        "ops_accounts": [
            ("sales", "Operations", ["orders", "shipments", "parts"]),
            ("inventory", "Accounts", ["customers", "invoices"]),
            ("service", "Field Service", ["tickets"]),
            ("reports", "Reports", None),
            ("admin", "System", ["users", "settings", "audit"]),
        ],
        "flat": [
            ("customers", None, ["customers"]),
            ("orders", None, ["orders"]),
            ("invoices", None, ["invoices"]),
            ("parts", None, ["parts"]),
            ("shipments", None, ["shipments"]),
            ("tickets", None, ["tickets"]),
            ("reports", "Reports", None),
            ("admin", "Admin", ["users", "settings", "audit"]),
        ],
        "by_verb": [
            ("sales", "Records", ["customers", "parts", "users"]),
            ("inventory", "Transactions", ["orders", "shipments", "invoices", "tickets"]),
            ("reports", "Reports", None),
            ("admin", "Setup", ["settings", "audit"]),
        ],
    }

    def __init__(self, resolved: dict | None = None) -> None:
        self.resolved = resolved or {"profile": "none", "seed": 0, "mutations": [], "fairness": {}}
        self.profile = self.resolved["profile"]
        self.seed = int(self.resolved.get("seed", 0))
        self.active: dict[str, dict] = {
            m["id"]: m["params"] for m in self.resolved.get("mutations", [])
        }

    # ---- identity ---------------------------------------------------------------------
    @property
    def is_none(self) -> bool:
        return not self.active

    def has(self, mid: str) -> bool:
        return mid in self.active

    def params(self, mid: str) -> dict:
        return self.active.get(mid, {})

    def state(self) -> dict:
        body = {
            "profile": self.profile,
            "seed": self.seed,
            "mutations": [
                {"id": m["id"], "severity": m["severity"], "params": m["params"]}
                for m in self.resolved.get("mutations", [])
            ],
            "fairness": self.resolved.get("fairness", {"never_touch": ["data-mid", "data-page"]}),
        }
        digest = hashlib.sha256(json.dumps(body, sort_keys=True).encode("utf-8")).hexdigest()
        body["state_hash"] = digest
        return body

    def _rng(self, *key: object) -> random.Random:
        h = hashlib.sha256(f"{self.seed}|{'|'.join(str(k) for k in key)}".encode()).digest()
        return random.Random(int.from_bytes(h[:8], "big"))

    # ---- S1 cosmetic ------------------------------------------------------------------
    def label(self, text: str) -> str:
        if "rename_labels" not in self.active or not text:
            return text
        p = self.active["rename_labels"]
        key = _norm_label(text)
        choices = synonyms().get(key)
        if not choices:
            return text
        rng = self._rng("rename_labels", key)
        if rng.random() > float(p.get("coverage", 1.0)):
            return text
        new = rng.choice(choices)
        if p.get("keep_case", True) and text.isupper():
            new = new.upper()
        return new

    def attr_id(self, logical: str) -> str:
        base = re.sub(r"[^a-zA-Z0-9_-]+", "-", logical).strip("-")
        if "shuffle_ids_classes" not in self.active:
            return base
        prefix = self.active["shuffle_ids_classes"].get("prefix", "x")
        return f"{prefix}{self._rng('ids', logical).getrandbits(32):08x}"

    def attr_class(self, cls: str) -> str:
        if "shuffle_ids_classes" not in self.active or not cls:
            return cls
        prefix = self.active["shuffle_ids_classes"].get("prefix", "x")
        return " ".join(f"{prefix}c{self._rng('cls', c).getrandbits(24):06x}" for c in cls.split())

    def theme(self) -> str:
        if (
            "theme_swap" in self.active
            and self.active["theme_swap"].get("theme", "alt") != "classic"
        ):
            return "theme-alt.css"
        return "legacy.css"

    def labels_detached(self) -> str | None:
        if "detach_labels" not in self.active:
            return None
        return str(self.active["detach_labels"].get("mode", "no_for"))

    # ---- S2 structural ----------------------------------------------------------------
    def order(self, key: str, items: list) -> list:
        items = list(items)
        kind, _, name = key.partition(":")
        mid = {"form": "reorder_form_fields", "table": "reorder_columns"}.get(kind)
        if not mid or mid not in self.active or len(items) < 2:
            return items
        scope = self.active[mid].get("forms" if kind == "form" else "tables", ["all"])
        if "all" not in scope and name not in scope:
            return items
        self._rng(mid, key).shuffle(items)
        return items

    def options(self, key: str, opts: list) -> list:
        opts = list(opts)
        if "shuffle_select_options" not in self.active or len(opts) < 2:
            return opts
        self._rng("shuffle_select_options", key).shuffle(opts)
        return opts

    def input_name(self, name: str) -> str:
        if "rename_input_names" not in self.active or not name or name.startswith("_"):
            return name
        style = self.active["rename_input_names"].get("style", "suffix")
        suffix = f"{self._rng('input', name).getrandbits(16):04x}"
        if style == "camel":
            parts = name.split("_")
            camel = parts[0] + "".join(p.capitalize() for p in parts[1:])
            return f"{camel}_{suffix}"
        return f"{name}_{suffix}"

    def reverse_input_name(self, name: str) -> str:
        if "rename_input_names" not in self.active:
            return name
        m = re.match(r"^(.+)_([0-9a-f]{4})$", name or "")
        if not m:
            return name
        style = self.active["rename_input_names"].get("style", "suffix")
        candidate = m.group(1)
        if style == "camel":
            candidate = re.sub(r"([A-Z])", lambda x: "_" + x.group(1).lower(), candidate)
        if self.input_name(candidate) == name:
            return candidate
        return name

    def nav(self) -> list[tuple[str, str | None, list[str] | None]]:
        if "nav_restructure" not in self.active:
            return list(self.NAV_BASE)
        layout = self.active["nav_restructure"].get("layout", "auto")
        if layout == "auto":
            layout = self._rng("nav_restructure").choice(sorted(self.NAV_LAYOUTS))
        return list(self.NAV_LAYOUTS.get(layout, self.NAV_BASE))

    def page_size(self, default: int) -> int:
        if "paginate_smaller" in self.active:
            return max(1, int(self.active["paginate_smaller"].get("rows", 10)))
        return default

    def action_bar_position(self) -> str:
        if "move_action_bar" in self.active:
            return str(self.active["move_action_bar"].get("position", "bottom"))
        return "top"

    # ---- S3 behavioural ---------------------------------------------------------------
    def request_delay_ms(self, path: str) -> int:
        if "loading_delay" not in self.active:
            return 0
        p = self.active["loading_delay"]
        lo, hi = int(p.get("min_ms", 300)), int(p.get("max_ms", 1500))
        if hi < lo:
            lo, hi = hi, lo
        return self._rng("loading_delay", path).randint(lo, hi)

    def flaky_every(self) -> int:
        if "flaky_submit" not in self.active:
            return 0
        return max(2, int(self.active["flaky_submit"].get("every", 4)))

    def flags(self, path: str) -> dict:
        """JS-visible behaviour flags for this request path (published as <meta name=sim-flags>)."""
        out: dict = {}
        if "inject_modal_notice" in self.active:
            p = self.active["inject_modal_notice"]
            if self._rng("inject_modal_notice", path).random() < float(p.get("probability", 0.5)):
                out["modal_notice"] = {"title": p.get("title", "System notice")}
        if "session_expiry_popup" in self.active:
            out["session_popup"] = {
                "after_ms": int(self.active["session_expiry_popup"].get("after_ms", 8000))
            }
        if "focus_steal" in self.active:
            out["focus_steal"] = {"after_ms": int(self.active["focus_steal"].get("after_ms", 700))}
        if "native_dialog_swap" in self.active:
            out["dialog_swap"] = True
        if "beforeunload_guard" in self.active:
            out["beforeunload"] = True
        return out


NONE = Mutator()


def make_mutator(raw_or_name) -> Mutator:
    """Build a Mutator from a profile name/path or raw profile dict."""
    raw = raw_or_name if isinstance(raw_or_name, dict) else load_profile(raw_or_name)
    return Mutator(resolve_profile(raw))
