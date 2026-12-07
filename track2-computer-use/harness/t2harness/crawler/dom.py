"""Shared DOM enumeration (one ``page.evaluate`` call) and URL templating helpers.

The enumeration approximates Playwright's ``get_by_role`` view of the page: every visible
``a[href]``, ``button``, ``input``, ``select``, ``textarea`` or ``[role]`` element with an
ARIA-like role and an accessible name derived from ``aria-label``, its ``<label>``, its text,
its value, or its title/placeholder/name.
"""

from __future__ import annotations

import glob
import os
import re
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

ENUMERATE_JS = r"""
() => {
  const out = [];
  const clean = (s) => (s || '').replace(/\s+/g, ' ').trim();
  const label = (el) => {
    const aria = el.getAttribute('aria-label'); if (aria) return clean(aria);
    const lb = el.getAttribute('aria-labelledby');
    if (lb) { const t = document.getElementById(lb); if (t) return clean(t.textContent); }
    if (el.labels && el.labels.length) return clean(el.labels[0].textContent);
    if (el.id) { try { const l = document.querySelector('label[for="' + CSS.escape(el.id) + '"]'); if (l) return clean(l.textContent); } catch (e) {} }
    const tag = el.tagName.toLowerCase();
    if (tag === 'input' && ['submit', 'button', 'reset', 'image'].includes((el.type || '').toLowerCase())) return clean(el.value || el.getAttribute('alt'));
    if (tag === 'select' || tag === 'textarea' || tag === 'input') {
      const p = el.closest('td, th, div, p, li, label');
      if (p) { const l = p.querySelector('label'); if (l) return clean(l.textContent); }
      return clean(el.getAttribute('title') || el.getAttribute('placeholder') || el.name);
    }
    const t = clean(el.textContent); if (t) return t;
    const img = el.querySelector('img[alt]'); if (img) return clean(img.getAttribute('alt'));
    return clean(el.getAttribute('title') || el.name);
  };
  const roleOf = (el) => {
    const r = el.getAttribute('role'); if (r) return r;
    const tag = el.tagName.toLowerCase();
    if (tag === 'a') return el.hasAttribute('href') ? 'link' : null;
    if (tag === 'button') return 'button';
    if (tag === 'select') return 'combobox';
    if (tag === 'textarea') return 'textbox';
    if (tag === 'input') {
      const t = (el.type || 'text').toLowerCase();
      if (['submit', 'button', 'reset', 'image'].includes(t)) return 'button';
      if (t === 'checkbox') return 'checkbox';
      if (t === 'radio') return 'radio';
      if (t === 'hidden') return null;
      if (t === 'file') return 'file';
      return 'textbox';
    }
    return null;
  };
  document.querySelectorAll('a[href], button, input, select, textarea, [role]').forEach((el) => {
    const role = roleOf(el); if (!role) return;
    const cs = window.getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden') return;
    const tag = el.tagName.toLowerCase();
    out.push({
      role: role,
      name: label(el),
      input_name: (tag === 'input' || tag === 'select' || tag === 'textarea') ? (el.name || null) : null,
      href: tag === 'a' ? el.getAttribute('href') : null,
      target: tag === 'a' ? (el.getAttribute('target') || null) : null,
      mid: el.getAttribute('data-mid'),
      form: el.form ? (el.form.getAttribute('id') || el.form.getAttribute('action') || 'form') : null,
      method: el.form ? (el.form.getAttribute('method') || 'get').toLowerCase() : null,
    });
  });
  return { page: document.body ? (document.body.getAttribute('data-page') || null) : null,
           title: document.title || '', elements: out };
}
"""

_NUM = re.compile(r"^\d+$")


def path_template(url: str) -> str:
    """``/orders/12?sort=date`` -> ``/orders/{id}`` (numeric path segments collapsed)."""
    path = urlsplit(url).path or "/"
    parts = [("{id}" if _NUM.match(p) else p) for p in path.split("/")]
    tmpl = "/".join(parts)
    if len(tmpl) > 1 and tmpl.endswith("/"):
        tmpl = tmpl[:-1]
    return tmpl or "/"


def template_to_pattern(template: str) -> str:
    return "^" + re.escape(template).replace(r"\{id\}", r"\d+") + "$"


def relative_url(url: str, app_url: str) -> str | None:
    """Path+query of ``url`` when it is on the app origin, else None."""
    u = urlsplit(url)
    a = urlsplit(app_url)
    if u.scheme and u.netloc and (u.scheme, u.netloc) != (a.scheme, a.netloc):
        return None
    if u.scheme in ("mailto", "tel", "javascript"):
        return None
    path = u.path or "/"
    return path + (f"?{u.query}" if u.query else "")


def _candidate_chromium_paths() -> list[str]:
    roots = []
    if os.environ.get("PLAYWRIGHT_BROWSERS_PATH"):
        roots.append(os.environ["PLAYWRIGHT_BROWSERS_PATH"])
    if sys.platform.startswith("win"):
        roots.append(os.path.join(os.environ.get("LOCALAPPDATA", ""), "ms-playwright"))
    elif sys.platform == "darwin":
        roots.append(os.path.expanduser("~/Library/Caches/ms-playwright"))
    else:
        roots.append(os.path.expanduser("~/.cache/ms-playwright"))
    names = [
        "chrome-headless-shell.exe",
        "chrome.exe",
        "chrome-headless-shell",
        "chrome",
        "Chromium.app/Contents/MacOS/Chromium",
    ]
    out: list[str] = []
    for root in roots:
        if not root or not os.path.isdir(root):
            continue
        for name in names:
            out.extend(sorted(glob.glob(os.path.join(root, "chromium*", "*", name)), reverse=True))
    return out


def launch_chromium(pw: Any, *, headless: bool = True, **kwargs: Any) -> Any:
    """``pw.chromium.launch`` that survives a driver/browser revision mismatch.

    Order: ``T2_CHROMIUM_PATH`` (explicit executable) -> Playwright's default -> any chromium
    found under the ms-playwright cache (``PLAYWRIGHT_BROWSERS_PATH`` or the platform default).
    Corporate proxies often block ``playwright install``; an older/newer revision on disk
    usually works fine over CDP.
    """
    explicit = os.environ.get("T2_CHROMIUM_PATH")
    if explicit:
        return pw.chromium.launch(headless=headless, executable_path=explicit, **kwargs)
    try:
        return pw.chromium.launch(headless=headless, **kwargs)
    except Exception as first:
        last: Exception = first
    for exe in _candidate_chromium_paths():
        if not Path(exe).exists():
            continue
        try:
            return pw.chromium.launch(headless=headless, executable_path=exe, **kwargs)
        except Exception as exc:  # try the next one
            last = exc
    raise last
