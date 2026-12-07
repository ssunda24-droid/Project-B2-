"""Resolve a student's URL example to a true node id of the answer key.

Three implementations behind one ``NodeResolver`` interface:

``MeridianRenderResolver`` (authoritative)
    Renders the URL with the practice app's Flask test client against a *copy* of the base
    snapshot and reads the node id the app reports. Imported lazily. Two strategies, tried in
    order (see docs/40-grader-usage.md for the integration contract):

    1. ``meridian.mapmeta.resolve_request(app, method, url, role, form) -> str | None`` when
       the practice app provides it (preferred: it can use the collector directly);
    2. otherwise the app is created with ``MAP_HINTS`` on, the resolver logs in as ``role``
       through ``/login`` (scraping ``_csrf``/``_ft`` tokens), performs the request and reads
       ``<body data-page="...">`` from the response.

``FixtureLookupResolver``
    Exact match against the key's per-node ``fixtures`` (method + path + query subset). Free,
    deterministic, and what makes "key vs itself" trivially 1.0.

``PatternSignatureResolver`` (fallback, used by the tests)
    ``url_pattern`` regex (full URL first, then path only), narrowed by ``methods``; ties between
    state nodes of the same page are broken by Jaccard similarity between the student's element
    keys and the node's ``signature`` (threshold 0.4, else the page's default state).

``ChainResolver`` tries them in order and takes the first answer.
"""

from __future__ import annotations

import re
import shutil
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import parse_qs, urlsplit

from t2harness.mapgrader.load import GLOBAL_ID, AnswerKey, ElementKey, KeyNode, UrlExample
from t2harness.mapgrader.metrics import jaccard

JACCARD_THRESHOLD = 0.4

# SPEC-practice-app.md section 2 (duplicated here to keep mapgrader independent of taskrunner)
ROLE_CREDENTIALS: dict[str, tuple[str, str]] = {
    "admin": ("admin", "admin123"),
    "sales": ("sales1", "sales123"),
    "sales_mgr": ("mgr1", "mgr123"),
    "warehouse": ("wh1", "wh123"),
    "service": ("svc1", "svc123"),
    "viewer": ("viewer", "view123"),
}


@dataclass(frozen=True)
class ParsedUrl:
    path: str
    query: dict[str, str]
    full: str  # path + '?' + query as given (normalised)

    @classmethod
    def parse(cls, url: str) -> ParsedUrl:
        parts = urlsplit(url.strip())
        path = parts.path or "/"
        if len(path) > 1 and path.endswith("/"):
            path = path.rstrip("/")
        q = {k: v[-1] for k, v in parse_qs(parts.query, keep_blank_values=True).items()}
        full = path + (f"?{parts.query}" if parts.query else "")
        return cls(path=path, query=q, full=full)


class NodeResolver(Protocol):
    name: str

    def resolve(
        self, example: UrlExample, elements: set[ElementKey], role: str | None
    ) -> str | None: ...


class ChainResolver:
    name = "chain"

    def __init__(self, resolvers: Iterable[NodeResolver]):
        self.resolvers = list(resolvers)
        self.name = "+".join(r.name for r in self.resolvers)

    def resolve(
        self, example: UrlExample, elements: set[ElementKey], role: str | None
    ) -> str | None:
        for r in self.resolvers:
            node = r.resolve(example, elements, role)
            if node:
                return node
        return None

    def close(self) -> None:
        for r in self.resolvers:
            close = getattr(r, "close", None)
            if close:
                close()


class FixtureLookupResolver:
    name = "fixture"

    def __init__(self, key: AnswerKey, role: str | None = None):
        self.key = key
        self.role = role
        self._index: list[tuple[str, ParsedUrl, KeyNode]] = []
        for n in key.nodes:
            if n.is_global:
                continue
            for f in n.fixtures:
                self._index.append((f.method.upper(), ParsedUrl.parse(f.url), n))

    def resolve(
        self, example: UrlExample, elements: set[ElementKey], role: str | None
    ) -> str | None:
        target = ParsedUrl.parse(example.url)
        method = (example.method or "GET").upper()
        best: list[tuple[int, KeyNode]] = []
        for m, fixture_url, node in self._index:
            if m != method or fixture_url.path != target.path:
                continue
            if role and not node.visible_to(role):
                continue
            if all(target.query.get(k) == v for k, v in fixture_url.query.items()):
                best.append((len(fixture_url.query), node))
        if not best:
            return None
        top = max(s for s, _ in best)
        candidates = sorted({n.id: n for s, n in best if s == top}.values(), key=lambda n: n.id)
        if len(candidates) == 1:
            return candidates[0].id
        return _pick_by_signature(candidates, elements)


class PatternSignatureResolver:
    name = "pattern"

    def __init__(
        self, key: AnswerKey, role: str | None = None, threshold: float = JACCARD_THRESHOLD
    ):
        self.key = key
        self.role = role
        self.threshold = threshold
        self._nodes: list[tuple[re.Pattern[str], KeyNode]] = []
        for n in key.nodes:
            if n.is_global:
                continue
            try:
                rx = re.compile(n.url_pattern)
            except re.error:
                rx = re.compile(re.escape(n.url_pattern))
            self._nodes.append((rx, n))

    def resolve(
        self, example: UrlExample, elements: set[ElementKey], role: str | None
    ) -> str | None:
        target = ParsedUrl.parse(example.url)
        method = (example.method or "GET").upper()
        visible = [(rx, n) for rx, n in self._nodes if not role or n.visible_to(role)]
        full = [n for rx, n in visible if rx.search(target.full)]
        if not full:
            full = [n for rx, n in visible if rx.search(target.path)]
        candidates = full
        by_method = [n for n in candidates if not n.methods or method in n.methods]
        if by_method:
            candidates = by_method
        if not candidates:
            # last resort: signature only, across every node
            scored = [(jaccard(elements, n.signature_keys()), n) for _, n in visible]
            scored = [(s, n) for s, n in scored if s >= self.threshold]
            if not scored:
                return None
            scored.sort(key=lambda t: (-t[0], t[1].id))
            return scored[0][1].id
        if len(candidates) == 1:
            return candidates[0].id
        return _pick_by_signature(candidates, elements, self.threshold)


def _pick_by_signature(
    candidates: list[KeyNode], elements: set[ElementKey], threshold: float = JACCARD_THRESHOLD
) -> str:
    scored = sorted(
        ((jaccard(elements, n.signature_keys()), n) for n in candidates),
        key=lambda t: (-t[0], t[1].id),
    )
    best_score, best = scored[0]
    if best_score >= threshold:
        return best.id  # ties above the threshold: deterministic lexical pick
    # below threshold: default state of the page (id == page) if it is among the candidates
    for n in candidates:
        if n.id == n.page:
            return n.id
    return sorted(candidates, key=lambda n: n.id)[0].id


_DATA_PAGE = re.compile(r'<body[^>]*\bdata-page="([^"]+)"')
_TOKEN = re.compile(r'<input[^>]*name="(_csrf|_ft|_wiz)"[^>]*value="([^"]*)"')
_TOKEN_REV = re.compile(r'<input[^>]*value="([^"]*)"[^>]*name="(_csrf|_ft|_wiz)"')


class MeridianRenderResolver:
    """Authoritative resolver backed by the practice app (lazy import)."""

    name = "meridian"

    def __init__(
        self,
        snapshot: str | Path | None = None,
        *,
        credentials: dict[str, tuple[str, str]] | None = None,
        keep_temp: bool = False,
    ):
        try:
            import meridian  # type: ignore[import-not-found]
        except ImportError as exc:  # pragma: no cover - depends on optional package
            raise RuntimeError(
                "MeridianRenderResolver needs the practice app installed (pip install -e track2-computer-use/practice-app)"
            ) from exc
        try:
            from meridian.mapmeta import resolve_request  # type: ignore[import-not-found]
        except ImportError:
            resolve_request = None
        self._resolve_request = resolve_request
        self._credentials = credentials or ROLE_CREDENTIALS
        self._keep_temp = keep_temp
        self._tmpdir = tempfile.mkdtemp(prefix="t2-meridian-")
        data_dir = Path(self._tmpdir)
        (data_dir / "snapshots").mkdir()
        if snapshot is None:
            from t2harness import PRACTICE_BASE_SNAPSHOT

            snapshot = PRACTICE_BASE_SNAPSHOT
        # never render against the committed snapshot itself
        shutil.copyfile(snapshot, data_dir / "live.sqlite")
        shutil.copyfile(snapshot, data_dir / "snapshots" / "base.sqlite")
        config = {
            "DATA_DIR": str(data_dir),
            "MAP_HINTS": True,
            "MAP_COLLECT": True,
            "TESTING": True,
            "TESTING_NO_DELAY": True,
        }
        try:
            self._app = meridian.create_app(config=config)
        except TypeError:  # older signature
            self._app = meridian.create_app()
        self._clients: dict[str, Any] = {}
        self._cache: dict[tuple[str, str, str, str], str | None] = {}

    # -- strategy 2 helpers
    def _client(self, role: str) -> Any:
        if role in self._clients:
            return self._clients[role]
        client = self._app.test_client()
        user, pw = self._credentials.get(role, self._credentials["admin"])
        page = client.get("/login")
        tokens = _tokens(page.get_data(as_text=True))
        client.post(
            "/login", data={"username": user, "password": pw, **tokens}, follow_redirects=True
        )
        self._clients[role] = client
        return client

    def _render(self, method: str, url: str, role: str, form: dict[str, Any] | None) -> str | None:
        client = self._client(role)
        if method == "POST":
            get = client.get(url)
            tokens = _tokens(get.get_data(as_text=True))
            resp = client.post(url, data={**tokens, **(form or {})}, follow_redirects=True)
        else:
            resp = client.get(url, follow_redirects=True)
        m = _DATA_PAGE.search(resp.get_data(as_text=True))
        return m.group(1) if m else None

    def resolve(
        self, example: UrlExample, elements: set[ElementKey], role: str | None
    ) -> str | None:
        role = role or "admin"
        method = (example.method or "GET").upper()
        key = (method, example.url, role, repr(sorted((example.form or {}).items())))
        if key in self._cache:
            return self._cache[key]
        node: str | None = None
        try:
            if self._resolve_request is not None:
                node = (
                    self._resolve_request(self._app, method, example.url, role, example.form)
                    or None
                )
            else:
                node = self._render(method, example.url, role, example.form)
        except Exception:  # app-side failure: let the chain continue
            node = None
        self._cache[key] = node
        return node

    def close(self) -> None:
        if self._tmpdir and not self._keep_temp:
            shutil.rmtree(self._tmpdir, ignore_errors=True)
            self._tmpdir = None


def _tokens(html: str) -> dict[str, str]:
    out = {name: value for name, value in _TOKEN.findall(html)}
    for value, name in _TOKEN_REV.findall(html):
        out.setdefault(name, value)
    return out


def meridian_available() -> bool:
    try:
        import meridian  # type: ignore[import-not-found]  # noqa: F401
    except Exception:
        return False
    return True


def build_resolver(
    key: AnswerKey,
    *,
    mode: str = "auto",
    role: str | None = None,
    snapshot: str | Path | None = None,
) -> NodeResolver:
    """``mode``: auto (meridian if importable, else pattern), meridian, pattern, fixture."""
    fixture = FixtureLookupResolver(key, role)
    pattern = PatternSignatureResolver(key, role)
    if mode == "fixture":
        return ChainResolver([fixture])
    if mode == "pattern":
        return ChainResolver([fixture, pattern])
    if mode == "meridian" or (mode == "auto" and meridian_available()):
        try:
            return ChainResolver([MeridianRenderResolver(snapshot), fixture, pattern])
        except (RuntimeError, OSError):
            if mode == "meridian":
                raise
    return ChainResolver([fixture, pattern])


def resolve_all(
    resolver: NodeResolver,
    key: AnswerKey,
    nodes: Iterable[Any],
    role: str | None,
) -> dict[str, list[tuple[UrlExample, str | None]]]:
    """Resolve every url example of every submission node; ignorable URLs are omitted."""
    out: dict[str, list[tuple[UrlExample, str | None]]] = {}
    for sn in nodes:
        results: list[tuple[UrlExample, str | None]] = []
        if sn.is_global:
            out[sn.id] = [(ex, GLOBAL_ID) for ex in sn.url_examples]
            continue
        keys = sn.element_keys()
        for ex in sn.url_examples:
            if key.is_ignored_url(ex.url):
                continue
            results.append((ex, resolver.resolve(ex, keys, role)))
        out[sn.id] = results
    return out
