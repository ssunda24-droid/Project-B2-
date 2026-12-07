"""Client for the practice app's control plane (SPEC-practice-app.md section 8).

Stdlib only (urllib) so the runner has no network dependency beyond the interpreter. The
control plane is loopback-only JSON on port 5051; every method raises ``ControlError`` on a
non-2xx response or a connection failure.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any


class ControlError(RuntimeError):
    def __init__(self, message: str, status: int | None = None, body: Any = None):
        super().__init__(message)
        self.status = status
        self.body = body


class ControlClient:
    def __init__(self, base_url: str = "http://127.0.0.1:5051", timeout: float = 60.0):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    # ------------------------------------------------------------------ transport
    def _request(self, method: str, path: str, body: Any | None = None) -> Any:
        url = f"{self.base_url}{path}"
        data = None
        headers = {"Accept": "application/json"}
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:  # noqa: S310 - loopback
                raw = resp.read()
                status = resp.status
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            try:
                parsed = json.loads(raw.decode("utf-8")) if raw else None
            except ValueError:
                parsed = raw.decode("utf-8", "replace")
            raise ControlError(
                f"{method} {path} -> HTTP {exc.code}: {parsed}", status=exc.code, body=parsed
            ) from exc
        except urllib.error.URLError as exc:
            raise ControlError(
                f"{method} {path}: cannot reach control plane at {self.base_url} ({exc.reason})"
            ) from exc
        if not raw:
            return {}
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except ValueError as exc:
            raise ControlError(
                f"{method} {path}: non-JSON response ({raw[:80]!r})", status=status
            ) from exc
        if isinstance(parsed, dict) and parsed.get("ok") is False:
            raise ControlError(f"{method} {path}: {parsed}", status=status, body=parsed)
        return parsed

    # ------------------------------------------------------------------ endpoints
    def health(self) -> dict[str, Any]:
        return self._request("GET", "/control/health")

    def reset(self) -> dict[str, Any]:
        return self._request("POST", "/control/reset")

    def snapshot(self, name: str) -> dict[str, Any]:
        return self._request("POST", f"/control/snapshot/{name}")

    def restore(self, name: str) -> dict[str, Any]:
        return self._request("POST", f"/control/restore/{name}")

    def snapshots(self) -> list[str]:
        return list(self._request("GET", "/control/snapshots").get("snapshots", []))

    def sql(self, statements: list[str]) -> dict[str, Any]:
        if not statements:
            return {"ok": True, "rows_affected": []}
        return self._request("POST", "/control/sql", {"statements": list(statements)})

    def db_path(self) -> str:
        return str(self._request("GET", "/control/db-path")["db_path"])

    def sim_apply(self, profile: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", "/control/sim/apply", profile)

    def sim_clear(self) -> dict[str, Any]:
        return self._request("POST", "/control/sim/clear")

    def sim_state(self) -> dict[str, Any]:
        return self._request("GET", "/control/sim/state")

    def is_up(self) -> bool:
        try:
            return bool(self.health().get("ok", True))
        except ControlError:
            return False
