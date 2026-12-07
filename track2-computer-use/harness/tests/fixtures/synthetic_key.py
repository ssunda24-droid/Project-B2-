"""A deterministic ~30-state synthetic answer key (12 pages) for grader self-tests.

Every state has a distinct signature (state-specific action names) and two fixture URLs, so
both the fixture-lookup and the pattern+Jaccard resolvers can be exercised.
"""

from __future__ import annotations

from typing import Any

# page id -> (url_pattern, route-ish example prefix, [ (state suffix or "", state_key dict, extra element names) ])
PAGES: list[tuple[str, str, str, list[tuple[str, dict[str, str], list[str]]]]] = [
    (
        "auth.login",
        r"^/login$",
        "/login",
        [("", {}, ["Sign in"]), ("[error]", {"error": "1"}, ["Sign in", "Forgot password"])],
    ),
    (
        "things.list",
        r"^/things(\?.*)?$",
        "/things",
        [
            ("", {}, ["Search", "New thing", "View"]),
            ("[empty]", {"empty": "1"}, ["Search", "New thing"]),
        ],
    ),
    (
        "things.detail",
        r"^/things/\d+$",
        "/things/{n}",
        [
            ("[status=Draft]", {"status": "Draft"}, ["Submit", "Edit", "Delete"]),
            ("[status=Submitted]", {"status": "Submitted"}, ["Approve", "Hold"]),
            ("[status=Approved]", {"status": "Approved"}, ["Ship", "Hold"]),
            ("[status=Closed]", {"status": "Closed"}, ["Reopen", "Print"]),
        ],
    ),
    (
        "things.form",
        r"^/things/(new|\d+/edit)$",
        "/things/new",
        [
            ("[mode=new]", {"mode": "new"}, ["Name *", "Kind", "Save", "Cancel"]),
            ("[mode=edit]", {"mode": "edit"}, ["Name *", "Kind", "Save", "Cancel", "Archive"]),
            (
                "[mode=new,validation=error]",
                {"mode": "new", "validation": "error"},
                ["Name *", "Kind", "Save", "Cancel", "Dismiss errors"],
            ),
        ],
    ),
    (
        "widgets.list",
        r"^/widgets(\?.*)?$",
        "/widgets",
        [
            ("", {}, ["Filter", "New widget", "Open"]),
            ("[empty]", {"empty": "1"}, ["Filter", "New widget"]),
        ],
    ),
    (
        "widgets.detail",
        r"^/widgets/\d+$",
        "/widgets/{n}",
        [
            ("[status=Active]", {"status": "Active"}, ["Retire", "Adjust"]),
            ("[status=Retired]", {"status": "Retired"}, ["Reactivate"]),
            (
                "[modal=adjust]",
                {"modal": "adjust"},
                ["Delta", "Reason", "Apply adjustment", "Close dialog"],
            ),
        ],
    ),
    (
        "widgets.form",
        r"^/widgets/(new|\d+/edit)$",
        "/widgets/new",
        [
            ("[mode=new]", {"mode": "new"}, ["Code *", "Price", "Create"]),
            ("[mode=edit]", {"mode": "edit"}, ["Code *", "Price", "Update"]),
        ],
    ),
    (
        "wizard.step1",
        r"^/wizard/step1$",
        "/wizard/step1",
        [
            ("[customer=unselected]", {"customer": "unselected"}, ["Customer", "Next"]),
            (
                "[customer=selected]",
                {"customer": "selected"},
                ["Customer", "Contact", "Ship to", "Next"],
            ),
        ],
    ),
    (
        "wizard.step2",
        r"^/wizard/step2$",
        "/wizard/step2",
        [
            ("[lines=0]", {"lines": "0"}, ["Part", "Qty", "Add line", "Back"]),
            ("[lines=>0]", {"lines": ">0"}, ["Part", "Qty", "Add line", "Remove", "Back", "Next"]),
        ],
    ),
    (
        "reports.index",
        r"^/reports$",
        "/reports",
        [("", {}, ["Sales by region", "Stock below reorder"])],
    ),
    (
        "reports.sales",
        r"^/reports/sales(\?.*)?$",
        "/reports/sales",
        [
            ("", {}, ["From", "To", "Run report"]),
            ("[results]", {"results": "1"}, ["From", "To", "Run report", "Export CSV"]),
        ],
    ),
    (
        "errors",
        r"^/errors/\d+$",
        "/errors/{n}",
        [
            ("[code=403]", {"code": "403"}, ["Go to dashboard"]),
            ("[code=404]", {"code": "404"}, ["Go home"]),
        ],
    ),
    ("dashboard", r"^/dashboard$", "/dashboard", [("", {}, ["Open things", "Open widgets"])]),
    ("help", r"^/help$", "/help", [("", {}, ["Contact support"])]),
    (
        "things.cancel",
        r"^/things/\d+\?modal=cancel$",
        "/things/{n}?modal=cancel",
        [
            (
                "[modal=cancel]",
                {"modal": "cancel"},
                ["Cancel reason", "Confirm cancel", "Keep thing"],
            )
        ],
    ),
]

GLOBAL_ELEMENTS = [
    ("global.nav.things", "link", "Things", "things.list"),
    ("global.nav.widgets", "link", "Widgets", "widgets.list"),
    ("global.nav.reports", "link", "Reports", "reports.index"),
    ("global.search", "text", "Quick search", None),
    ("global.logout", "submit", "Logout", "auth.login"),
]


def _kind(name: str) -> str:
    if name.endswith("*") or name in (
        "Delta",
        "Reason",
        "From",
        "To",
        "Qty",
        "Price",
        "Search",
        "Filter",
        "Cancel reason",
    ):
        return "text"
    if name in ("Kind", "Customer", "Contact", "Ship to", "Part"):
        return "select"
    if name in ("View", "Open"):
        return "row-action"
    if name in (
        "Edit",
        "New thing",
        "New widget",
        "Sales by region",
        "Stock below reorder",
        "Forgot password",
        "Cancel",
        "Back",
        "Go home",
        "Go to dashboard",
        "Print",
        "Open things",
        "Open widgets",
        "Contact support",
        "Keep thing",
    ):
        return "link"
    return "submit"


def make_key() -> dict[str, Any]:
    nodes: list[dict[str, Any]] = [
        {
            "id": "_global",
            "page": "_global",
            "kind": "global",
            "url_pattern": "^",
            "roles": ["admin"],
            "elements": [
                {
                    "mid": mid,
                    "kind": kind,
                    "name": name,
                    "mutating": False,
                    "leads_to": [to] if to else [],
                }
                for mid, kind, name, to in GLOBAL_ELEMENTS
            ],
        }
    ]
    edges: list[dict[str, Any]] = [
        {
            "from": "_global",
            "via": mid,
            "action": "click",
            "to": [{"when": "ok", "node": to}],
            "mutating": False,
        }
        for mid, _, _, to in GLOBAL_ELEMENTS
        if to
    ]
    counter = 1
    for page, pattern, example, states in PAGES:
        for si, (suffix, state_key, names) in enumerate(states):
            nid = page + suffix
            fixtures = []
            for _ in range(2):
                if "{n}" in example:
                    url = example.replace("{n}", str(counter))
                    counter += 1
                elif suffix == "[empty]":
                    url = example + f"?q=nothing{counter}"
                    counter += 1
                elif suffix == "[results]":
                    url = example + f"?from=2026-0{1 + counter % 8}-01"
                    counter += 1
                elif suffix == "[mode=edit]":
                    url = example.replace("/new", f"/{counter}/edit")
                    counter += 1
                elif state_key.get("validation") == "error":
                    url = example
                else:
                    url = example if not fixtures else example + f"?page={counter}"
                    counter += 1
                method = (
                    "POST"
                    if state_key.get("validation") == "error"
                    or state_key.get("customer") == "selected"
                    else "GET"
                )
                fx: dict[str, Any] = {"role": "admin", "method": method, "url": url}
                if method == "POST":
                    fx["form"] = {"_reload": "1"} if state_key.get("customer") else {"name": ""}
                if fx not in fixtures:
                    fixtures.append(fx)
            elements = []
            for name in names:
                kind = _kind(name)
                mid = f"{page}.{name.lower().replace(' ', '_').replace('*', '').strip('_')}"
                leads = []
                if kind in ("submit", "link", "row-action"):
                    # deterministic target: the next state of the same page, else the page list
                    nxt = states[(si + 1) % len(states)]
                    leads = [page + nxt[0]] if len(states) > 1 else ["things.list"]
                elements.append(
                    {
                        "mid": mid,
                        "kind": kind,
                        "name": name,
                        "mutating": kind == "submit",
                        "leads_to": leads,
                    }
                )
                for to in leads:
                    edges.append(
                        {
                            "from": nid,
                            "via": mid,
                            "action": "submit" if kind == "submit" else "click",
                            "to": [{"when": "ok", "node": to}],
                            "mutating": kind == "submit",
                        }
                    )
            nodes.append(
                {
                    "id": nid,
                    "page": page,
                    "kind": "page",
                    "url_pattern": pattern,
                    "methods": ["POST"] if fixtures[0]["method"] == "POST" else ["GET"],
                    "state_key": state_key,
                    "roles": ["admin"],
                    "fixtures": fixtures,
                    "signature": sorted(f"{e['kind']}:{e['name']}" for e in elements),
                    "elements": elements,
                }
            )
    n_states = len(nodes) - 1
    return {
        "meta": {
            "app": "synthetic",
            "version": "1",
            "generated_at": "2026-09-07T00:00:00Z",
            "counts": {
                "pages": len(PAGES),
                "states": n_states,
                "elements": sum(len(n["elements"]) for n in nodes),
                "edges": len(edges),
            },
        },
        "roles": ["admin"],
        "ignore_url_patterns": ["^/static/"],
        "state_keys": [
            "status",
            "mode",
            "validation",
            "error",
            "empty",
            "modal",
            "customer",
            "lines",
            "results",
            "code",
        ],
        "nodes": nodes,
        "edges": edges,
    }


if __name__ == "__main__":
    import json

    k = make_key()
    print(json.dumps(k["meta"], indent=1))
