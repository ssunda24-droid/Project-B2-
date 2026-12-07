"""``meridian`` command-line interface (typer)."""

from __future__ import annotations

import json
import os
import sys
import threading
from pathlib import Path

import typer

from .config import DEFAULT_DATA_DIR, PACKAGE_DIR, VERSION

app = typer.Typer(
    help="Meridian Parts Desk: practice app, change simulator, answer key.", no_args_is_help=True
)
snapshot_app = typer.Typer(help="Save / restore / list database snapshots.", no_args_is_help=True)
sim_app = typer.Typer(help="Change simulator profiles.", no_args_is_help=True)
key_app = typer.Typer(help="Answer key (application map).", no_args_is_help=True)
app.add_typer(snapshot_app, name="snapshot")
app.add_typer(sim_app, name="sim")
app.add_typer(key_app, name="answer-key")

DEFAULT_KEY_OUT = PACKAGE_DIR.parent.parent / "answer-key" / "generated" / "meridian.map.json"


def _data_dir(override: str | None) -> Path:
    return Path(override or os.environ.get("MERIDIAN_DATA_DIR") or DEFAULT_DATA_DIR)


def _make_app(data_dir: Path, **cfg):
    from . import create_app

    return create_app({"DATA_DIR": str(data_dir), **cfg})


DataDirOpt = typer.Option(
    None, "--data-dir", help="data directory (default: MERIDIAN_DATA_DIR or meridian/data)"
)


@app.callback()
def _root():
    """Meridian Parts Desk CLI."""


@app.command()
def version():
    """Print the version."""
    typer.echo(VERSION)


@app.command()
def init(
    data_dir: str | None = DataDirOpt,
    force: bool = typer.Option(False, help="overwrite live.sqlite"),
):
    """Create data/ and copy base.sqlite to live.sqlite."""
    from . import db

    a = _make_app(_data_dir(data_dir))
    live = db.init_data_dir(a, force=force)
    typer.echo(f"initialized {live}")


@app.command()
def run(
    port: int = typer.Option(5050, help="app port (loopback)"),
    control: bool = typer.Option(False, "--control", help="also start the control plane"),
    control_port: int = typer.Option(5051, help="control-plane port"),
    sim_profile: str | None = typer.Option(
        None, "--sim-profile", help="profile name or YAML/JSON path to apply at startup"
    ),
    hints: bool = typer.Option(False, "--hints", help="emit data-page / data-mid hints"),
    host: str = typer.Option("127.0.0.1", help="bind address"),
    data_dir: str | None = DataDirOpt,
    threads: int = typer.Option(8, help="waitress worker threads"),
):
    """Serve the app with waitress (and optionally the control plane in a background thread)."""
    from waitress import create_server

    from . import db
    from .control import create_control_app

    cfg = {}
    if hints:
        cfg["MAP_HINTS"] = True
    if sim_profile:
        cfg["SIM_PROFILE"] = sim_profile
    a = _make_app(_data_dir(data_dir), **cfg)
    db.init_data_dir(a)
    if control:
        ctl = create_control_app(a)
        ctl_server = create_server(
            ctl, host="127.0.0.1", port=control_port, threads=2, ident="meridian-control"
        )
        threading.Thread(target=ctl_server.run, name="control-plane", daemon=True).start()
        typer.echo(f"control plane on http://127.0.0.1:{control_port}/control/health")
    typer.echo(
        f"Meridian Parts Desk {VERSION} on http://{host}:{port}  (hints={'on' if hints else 'off'}, sim={a.extensions['meridian'].mutator.profile})"
    )
    server = create_server(a, host=host, port=port, threads=threads, ident="meridian")
    try:
        server.run()
    except KeyboardInterrupt:
        pass


@app.command()
def seed(
    out: str | None = typer.Option(
        None, help="output directory (default: the packaged data/snapshots)"
    ),
):
    """Regenerate base.sqlite + seed_manifest.json (deterministic, seed 4242)."""
    from .seed.generate import generate

    out_dir = Path(out) if out else PACKAGE_DIR / "data" / "snapshots"
    manifest = generate(out_dir)
    typer.echo(f"wrote {out_dir / 'base.sqlite'}")
    for t, n in manifest["counts"].items():
        typer.echo(f"  {t:<20} {n:>6}")


@snapshot_app.command("save")
def snapshot_save(name: str, data_dir: str | None = DataDirOpt):
    """Save live.sqlite as snapshots/<name>.sqlite."""
    from . import db

    a = _make_app(_data_dir(data_dir))
    db.init_data_dir(a)
    typer.echo(f"saved {db.save_snapshot(a, name)}")


@snapshot_app.command("restore")
def snapshot_restore(name: str, data_dir: str | None = DataDirOpt):
    """Restore snapshots/<name>.sqlite into live.sqlite."""
    from . import db

    a = _make_app(_data_dir(data_dir))
    ms = db.restore_snapshot(a, name)
    typer.echo(f"restored {name} in {ms:.0f} ms")


@snapshot_app.command("list")
def snapshot_list(data_dir: str | None = DataDirOpt):
    """List snapshots."""
    from . import db

    a = _make_app(_data_dir(data_dir))
    for n in db.list_snapshots(a):
        typer.echo(n)


@app.command()
def reset(data_dir: str | None = DataDirOpt):
    """Restore the base snapshot (= snapshot restore base)."""
    from . import db

    a = _make_app(_data_dir(data_dir))
    db.init_data_dir(a)
    ms = db.restore_snapshot(a, "base")
    typer.echo(f"reset to base in {ms:.0f} ms")


@sim_app.command("apply")
def sim_apply(
    profile: str | None = typer.Argument(
        None, help="profile name (none, P1-cosmetic, ...) or YAML/JSON path"
    ),
    single: str | None = typer.Option(
        None, "--single", help="apply a single mutation id (single-<id> profile)"
    ),
    seed: int | None = typer.Option(None, help="override the seed"),
    control_url: str = typer.Option("http://127.0.0.1:5051", help="control plane of a running app"),
):
    """Resolve a profile and apply it to a running app via the control plane (prints the state)."""
    import urllib.request

    from .sim import load_profile, resolve_profile

    if single:
        profile = f"single-{single}"
    raw = load_profile(profile or "none")
    if seed is not None:
        raw["seed"] = seed
    try:
        resolved = resolve_profile(raw)
    except NotImplementedError as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(2) from None
    body = json.dumps(
        {
            "profile": resolved["profile"],
            "seed": resolved["seed"],
            "mutations": [{"id": m["id"], "params": m["params"]} for m in resolved["mutations"]],
        }
    ).encode()
    req = urllib.request.Request(
        control_url.rstrip("/") + "/control/sim/apply",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            typer.echo(resp.read().decode())
    except OSError as e:
        typer.echo(f"control plane not reachable at {control_url}: {e}", err=True)
        raise typer.Exit(1) from None


@sim_app.command("clear")
def sim_clear(control_url: str = typer.Option("http://127.0.0.1:5051")):
    """Clear the simulator on a running app."""
    import urllib.request

    req = urllib.request.Request(
        control_url.rstrip("/") + "/control/sim/clear", data=b"", method="POST"
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        typer.echo(resp.read().decode())


@sim_app.command("state")
def sim_state(
    profile: str | None = typer.Option(
        None, help="resolve a profile locally instead of asking a running app"
    ),
    control_url: str = typer.Option("http://127.0.0.1:5051"),
):
    """Show the resolved mutation list and state_hash (local profile or running app)."""
    if profile:
        from .sim import make_mutator

        typer.echo(json.dumps(make_mutator(profile).state(), indent=2))
        return
    import urllib.request

    with urllib.request.urlopen(control_url.rstrip("/") + "/control/sim/state", timeout=10) as resp:
        typer.echo(resp.read().decode())


@sim_app.command("catalog")
def sim_catalog():
    """List every mutation in the catalog."""
    from .sim import CATALOG

    for m in CATALOG.values():
        typer.echo(
            f"{m.id:<24} {m.severity}  {'implemented' if m.implemented else 'NOT IMPLEMENTED'}  {m.description}"
        )


@key_app.command("build")
def key_build(
    out: str = typer.Option(str(DEFAULT_KEY_OUT), "--out", help="output JSON path"),
    render_md: bool = typer.Option(True, help="also write the .md next to it"),
):
    """Build the answer key by rendering every node x state x role against the base snapshot."""
    from .answerkey.builder import build_answer_key
    from .answerkey.render import render_markdown

    key = build_answer_key()
    out_path = Path(out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(key, fh, indent=2, sort_keys=False)
        fh.write("\n")
    c = key["meta"]["counts"]
    typer.echo(
        f"wrote {out_path}: {c['pages']} pages, {c['states']} states, {c['elements']} elements, {c['edges']} edges"
    )
    if render_md:
        md_path = out_path.with_suffix(".md")
        with open(md_path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(render_markdown(key))
        typer.echo(f"wrote {md_path}")


@key_app.command("render")
def key_render(key: str = typer.Option(str(DEFAULT_KEY_OUT), "--key", help="answer key JSON")):
    """Render meridian.map.md from an existing meridian.map.json."""
    from .answerkey.render import render_markdown

    key_path = Path(key)
    data = json.loads(key_path.read_text(encoding="utf-8"))
    md_path = key_path.with_suffix(".md")
    with open(md_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(render_markdown(data))
    typer.echo(f"wrote {md_path}")


@app.command("clean")
def clean(data_dir: str | None = DataDirOpt, yes: bool = typer.Option(False, "--yes")):
    """Delete live.sqlite (keeps snapshots)."""
    d = _data_dir(data_dir)
    live = d / "live.sqlite"
    if live.exists() and (yes or typer.confirm(f"delete {live}?")):
        live.unlink()
        typer.echo("deleted")


def main() -> None:
    if sys.platform == "win32":
        os.environ.setdefault("PYTHONUTF8", "1")
    app()


if __name__ == "__main__":
    main()
