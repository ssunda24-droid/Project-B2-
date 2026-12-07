"""Render meridian.map.json as a human-readable Markdown document."""

from __future__ import annotations

from collections import defaultdict


def render_markdown(key: dict) -> str:
    meta = key["meta"]
    c = meta.get("counts", {})
    out: list[str] = []
    out.append("# Meridian Parts Desk - answer key (application map)\n")
    out.append(
        f"Generated {meta.get('generated_at', '')} from app version {meta.get('version', '')}.  "
    )
    out.append(
        f"**{c.get('pages', 0)} pages, {c.get('states', 0)} page-states, {c.get('elements', 0)} elements, {c.get('edges', 0)} edges.**\n"
    )
    out.append(
        "Node ids are `page[state]`; default-valued state keys are omitted. Elements are matched by `(kind, name)`; "
    )
    out.append(
        "`mutating` says whether activating the element can write business data. `roles` lists who sees the element.\n"
    )
    out.append(f"State keys: {', '.join('`' + k + '`' for k in key.get('state_keys', []))}.\n")
    out.append(f"Roles: {', '.join(key.get('roles', []))}.\n")

    by_page: dict[str, list[dict]] = defaultdict(list)
    for n in key["nodes"]:
        by_page[n["page"]].append(n)
    edges_from: dict[str, list[dict]] = defaultdict(list)
    for e in key["edges"]:
        edges_from[e["from"]].append(e)

    out.append("\n## Pages and states\n")
    out.append("| Page | States | Kind | Roles |")
    out.append("|---|---|---|---|")
    for page, nodes in by_page.items():
        out.append(
            f"| `{page}` | {len(nodes)} | {nodes[0]['kind']} | {', '.join(nodes[0]['roles'])} |"
        )

    for page, nodes in by_page.items():
        out.append(f"\n## `{page}`\n")
        for n in nodes:
            fx = n.get("fixtures") or []
            fx_txt = ""
            if fx:
                f0 = fx[0]
                fx_txt = f"`{f0['method']} {f0['url']}` as {f0['role']}"
                if f0.get("form"):
                    fx_txt += f" with form `{f0['form']}`"
                if f0.get("prelude"):
                    fx_txt += f" (after {len(f0['prelude'])} prelude request(s))"
            out.append(f"### `{n['id']}`  ({n['kind']})\n")
            if n.get("route"):
                out.append(
                    f"Route `{n['route']}`; url pattern `{n['url_pattern']}`; methods {', '.join(n.get('methods', []))}.  "
                )
            if fx_txt:
                out.append(f"Fixture: {fx_txt}.\n")
            else:
                out.append("")
            if n["elements"]:
                out.append("| mid | kind | name | input | mutating | leads to | roles |")
                out.append("|---|---|---|---|---|---|---|")
                for e in n["elements"]:
                    leads = ", ".join(f"`{t}`" for t in e.get("leads_to", []))
                    out.append(
                        f"| `{e['mid']}` | {e['kind']}{' (per row)' if e.get('per_row') else ''} | {e['name']} | {e.get('input_name') or ''} | {'yes' if e.get('mutating') else ''} | {leads} | {', '.join(e.get('roles', []))} |"
                    )
            else:
                out.append("_No interactive elements._")
            invalid = [
                e
                for e in edges_from.get(n["id"], [])
                if any(t["when"] == "invalid" for t in e["to"])
            ]
            if invalid:
                out.append("")
                out.append(
                    "Validation outcomes: "
                    + "; ".join(
                        f"`{e['via']}` -> "
                        + ", ".join(f"`{t['node']}`" for t in e["to"] if t["when"] == "invalid")
                        for e in invalid
                    )
                )
            out.append("")

    out.append("\n## Edges (summary)\n")
    out.append("| from | via | action | to | mutating |")
    out.append("|---|---|---|---|---|")
    for e in key["edges"]:
        to = ", ".join(f"{t['node']} ({t['when']})" for t in e["to"])
        out.append(
            f"| `{e['from']}` | `{e['via']}` | {e['action']} | {to} | {'yes' if e.get('mutating') else ''} |"
        )
    out.append("")
    return "\n".join(out)
