"""Takedown list: links and accounts whose owners asked not to be downloadable here.

The file (config.BLOCKLIST_FILE) holds one entry per line, and "#" starts a comment:

    https://www.instagram.com/someone/     a link: blocks it and every page under it
    instagram:someone                      an account on a platform, by its username

Account entries also catch links to single posts, whose address doesn't name the
account (the name is checked once the post has been looked up). The file is read again
whenever it changes, so new entries apply without a restart.
"""

from __future__ import annotations

import threading
from pathlib import Path
from urllib.parse import urlsplit

MESSAGE = "The owner of this content asked us not to make it downloadable here."


def _norm_url(url: str) -> str:
    """host/path, lowercased, without "www." / "m." or a trailing slash."""
    url = url.strip()
    if "://" not in url:
        url = "https://" + url
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    for prefix in ("www.", "m.", "mobile."):
        if host.startswith(prefix):
            host = host[len(prefix):]
            break
    return host + parts.path.rstrip("/").lower()


def _norm_name(name: str) -> str:
    return name.strip().lstrip("@").lower()


class Blocklist:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()
        self._mtime: float | None = None
        self._urls: tuple[str, ...] = ()
        self._accounts: frozenset[tuple[str, str]] = frozenset()

    def _refresh(self) -> None:
        try:
            mtime = self.path.stat().st_mtime
        except OSError:
            mtime = None
        with self._lock:
            if mtime == self._mtime:
                return
            urls, accounts = [], set()
            if mtime is not None:
                for line in self.path.read_text(encoding="utf-8", errors="replace").splitlines():
                    entry = line.split("#", 1)[0].strip()
                    if not entry:
                        continue
                    if "/" in entry or "." in entry.split(":", 1)[0]:
                        urls.append(_norm_url(entry))
                    elif ":" in entry:
                        platform, name = entry.split(":", 1)
                        if name.strip():
                            accounts.add((platform.strip().lower(), _norm_name(name)))
            self._urls, self._accounts, self._mtime = tuple(urls), frozenset(accounts), mtime

    def blocks_url(self, url: str) -> bool:
        self._refresh()
        target = _norm_url(url)
        return any(target == u or target.startswith(u + "/") for u in self._urls)

    def blocks_account(self, platform_key: str, *names: str) -> bool:
        self._refresh()
        return any((platform_key, _norm_name(n)) in self._accounts for n in names if n)
