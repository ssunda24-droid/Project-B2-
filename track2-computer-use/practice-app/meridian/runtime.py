"""Process-wide runtime state shared by the app (port 5050) and the control plane (5051).

One ``RuntimeState`` is created per ``create_app`` call and stored in
``app.extensions["meridian"]``.  It owns:

* the restore lock (readers = request handlers, writer = snapshot restore / control SQL),
* the in-memory one-time form tokens and wizard drafts (cleared on restore),
* the active change-simulator ``Mutator``.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any


class RWLock:
    """Writer-preferring readers/writer lock (no fork on Windows; threads only)."""

    def __init__(self) -> None:
        self._cond = threading.Condition(threading.Lock())
        self._readers = 0
        self._writer = False
        self._writers_waiting = 0

    def acquire_read(self) -> None:
        with self._cond:
            while self._writer or self._writers_waiting:
                self._cond.wait()
            self._readers += 1

    def release_read(self) -> None:
        with self._cond:
            self._readers -= 1
            if self._readers == 0:
                self._cond.notify_all()

    def acquire_write(self) -> None:
        with self._cond:
            self._writers_waiting += 1
            while self._writer or self._readers:
                self._cond.wait()
            self._writers_waiting -= 1
            self._writer = True

    def release_write(self) -> None:
        with self._cond:
            self._writer = False
            self._cond.notify_all()

    class _Ctx:
        def __init__(self, lock: RWLock, write: bool) -> None:
            self.lock, self.write = lock, write

        def __enter__(self):
            (self.lock.acquire_write if self.write else self.lock.acquire_read)()
            return self

        def __exit__(self, *exc):
            (self.lock.release_write if self.write else self.lock.release_read)()

    def read(self) -> _Ctx:
        return RWLock._Ctx(self, False)

    def write(self) -> _Ctx:
        return RWLock._Ctx(self, True)


@dataclass
class WizardDraft:
    token: str
    customer_id: int | None = None
    contact_id: int | None = None
    ship_to_address_id: int | None = None
    lines: list[dict] = field(default_factory=list)
    po_number: str = ""
    priority: str = "Normal"
    requested_date: str = ""
    notes: str = ""
    step: int = 1


@dataclass
class RuntimeState:
    lock: RWLock = field(default_factory=RWLock)
    form_tokens: dict[str, tuple[str, float]] = field(default_factory=dict)
    wizard_drafts: dict[str, WizardDraft] = field(default_factory=dict)
    mutator: Any = None  # meridian.sim.mutator.Mutator
    post_counter: int = 0
    token_ttl_s: float = 4 * 3600.0
    _tok_lock: threading.Lock = field(default_factory=threading.Lock)

    # ---- form tokens -------------------------------------------------------------------
    def issue_token(self, token: str, sid: str) -> None:
        with self._tok_lock:
            now = time.time()
            if len(self.form_tokens) > 20000:
                for k, (_, exp) in list(self.form_tokens.items()):
                    if exp < now:
                        self.form_tokens.pop(k, None)
            self.form_tokens[token] = (sid, now + self.token_ttl_s)

    def consume_token(self, token: str, sid: str) -> bool:
        with self._tok_lock:
            entry = self.form_tokens.pop(token, None)
        if entry is None:
            return False
        owner, exp = entry
        return owner == sid and exp >= time.time()

    def peek_token(self, token: str, sid: str) -> bool:
        with self._tok_lock:
            entry = self.form_tokens.get(token)
        return bool(entry) and entry[0] == sid and entry[1] >= time.time()

    def clear_transient(self) -> None:
        with self._tok_lock:
            self.form_tokens.clear()
        self.wizard_drafts.clear()
