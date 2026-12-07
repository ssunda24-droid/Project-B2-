"""A stand-in for the practice app's control plane (SPEC-practice-app.md section 8).

Implements every endpoint over a plain directory layout (``live.sqlite`` + ``snapshots/``)
with stdlib ``http.server`` so the runner can be tested end to end without the app.

    python stub_control.py --base base.sqlite --data-dir /tmp/x --port 5051

or, from tests, ``with StubControl(base_db) as ctl: ctl.url``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sqlite3
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any


class ControlState:
    def __init__(self, data_dir: Path, base_db: Path):
        self.data_dir = data_dir
        self.snap_dir = data_dir / "snapshots"
        self.snap_dir.mkdir(parents=True, exist_ok=True)
        self.live = data_dir / "live.sqlite"
        shutil.copyfile(base_db, self.snap_dir / "base.sqlite")
        shutil.copyfile(base_db, self.live)
        self.lock = threading.Lock()
        self.sim_profile: dict[str, Any] | None = None
        self.epoch = 1
        self.calls: list[str] = []

    def restore(self, name: str) -> None:
        src = self.snap_dir / f"{name}.sqlite"
        if not src.exists():
            raise FileNotFoundError(name)
        with self.lock:
            shutil.copyfile(src, self.live)
            self.epoch += 1
            conn = sqlite3.connect(str(self.live))
            try:
                conn.execute(
                    "UPDATE app_settings SET value=? WHERE key='session_epoch'", (str(self.epoch),)
                )
                conn.commit()
            finally:
                conn.close()

    def snapshot(self, name: str) -> None:
        with self.lock:
            shutil.copyfile(self.live, self.snap_dir / f"{name}.sqlite")

    def sql(self, statements: list[str]) -> list[int]:
        with self.lock:
            conn = sqlite3.connect(str(self.live))
            try:
                conn.execute("PRAGMA foreign_keys = ON")
                out = []
                for s in statements:
                    cur = conn.execute(s)
                    out.append(cur.rowcount)
                conn.commit()
            except sqlite3.Error:
                conn.rollback()
                raise
            finally:
                conn.close()
        return out

    def state_hash(self) -> str:
        blob = json.dumps(self.sim_profile, sort_keys=True).encode()
        return hashlib.sha256(blob).hexdigest()[:16]


class Handler(BaseHTTPRequestHandler):
    state: ControlState  # set by make_server

    def log_message(self, fmt: str, *args: Any) -> None:  # quiet
        pass

    def _send(self, status: int, doc: Any) -> None:
        body = json.dumps(doc).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self) -> Any:
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return None
        return json.loads(self.rfile.read(n).decode("utf-8"))

    def do_GET(self) -> None:  # noqa: N802
        st = self.state
        st.calls.append(f"GET {self.path}")
        if self.path == "/control/health":
            self._send(
                200,
                {
                    "ok": True,
                    "version": "stub",
                    "db_path": str(st.live),
                    "sim_profile": (st.sim_profile or {}).get("profile", "none"),
                    "hints": False,
                },
            )
        elif self.path == "/control/snapshots":
            self._send(200, {"snapshots": sorted(p.stem for p in st.snap_dir.glob("*.sqlite"))})
        elif self.path == "/control/db-path":
            self._send(200, {"db_path": str(st.live)})
        elif self.path == "/control/sim/state":
            muts = (st.sim_profile or {}).get("mutations", [])
            self._send(
                200,
                {
                    "profile": (st.sim_profile or {}).get("profile", "none"),
                    "mutations": muts,
                    "state_hash": st.state_hash(),
                },
            )
        else:
            self._send(404, {"ok": False, "error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        st = self.state
        st.calls.append(f"POST {self.path}")
        try:
            if self.path == "/control/reset":
                st.restore("base")
                self._send(200, {"ok": True, "restored": "base", "ms": 1})
            elif self.path.startswith("/control/snapshot/"):
                st.snapshot(self.path.rsplit("/", 1)[1])
                self._send(200, {"ok": True})
            elif self.path.startswith("/control/restore/"):
                name = self.path.rsplit("/", 1)[1]
                st.restore(name)
                self._send(200, {"ok": True, "restored": name, "ms": 1})
            elif self.path == "/control/sql":
                body = self._body() or {}
                rows = st.sql(list(body.get("statements", [])))
                self._send(200, {"ok": True, "rows_affected": rows})
            elif self.path == "/control/sim/apply":
                body = self._body() or {}
                st.sim_profile = body
                self._send(
                    200,
                    {
                        "ok": True,
                        "profile": body.get("profile"),
                        "seed": body.get("seed"),
                        "state_hash": st.state_hash(),
                    },
                )
            elif self.path == "/control/sim/clear":
                st.sim_profile = None
                self._send(200, {"ok": True, "profile": "none"})
            else:
                self._send(404, {"ok": False, "error": "not found"})
        except FileNotFoundError as exc:
            self._send(404, {"ok": False, "error": f"unknown snapshot {exc}"})
        except sqlite3.Error as exc:
            self._send(400, {"ok": False, "error": str(exc)})


class StubControl:
    """Context manager that serves the control plane on a free loopback port."""

    def __init__(self, base_db: Path, data_dir: Path | None = None, port: int = 0):
        self.base_db = Path(base_db)
        self.data_dir = Path(data_dir) if data_dir else None
        self.port = port
        self._tmp: str | None = None
        self.state: ControlState | None = None
        self.server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    def __enter__(self) -> StubControl:
        import tempfile

        if self.data_dir is None:
            self._tmp = tempfile.mkdtemp(prefix="t2stubctl-")
            self.data_dir = Path(self._tmp)
        self.state = ControlState(self.data_dir, self.base_db)
        handler = type("BoundHandler", (Handler,), {"state": self.state})
        self.server = ThreadingHTTPServer(("127.0.0.1", self.port), handler)
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *exc: Any) -> None:
        if self.server:
            self.server.shutdown()
            self.server.server_close()
        if self._tmp:
            shutil.rmtree(self._tmp, ignore_errors=True)

    @property
    def url(self) -> str:
        assert self.server is not None
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    @property
    def live_db(self) -> Path:
        assert self.state is not None
        return self.state.live


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--base", required=True, help="base.sqlite to serve")
    ap.add_argument("--data-dir", default=None)
    ap.add_argument("--port", type=int, default=5051)
    args = ap.parse_args()
    with StubControl(
        Path(args.base), Path(args.data_dir) if args.data_dir else None, args.port
    ) as ctl:
        print(f"stub control plane at {ctl.url} (live db {ctl.live_db})", flush=True)
        try:
            threading.Event().wait()
        except KeyboardInterrupt:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
