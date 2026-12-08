"""Settings and the list of supported platforms."""

from __future__ import annotations

import os
import re
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "static"
DATA_DIR = Path(os.getenv("DATA_DIR", BASE_DIR / "data"))
JOBS_DIR = DATA_DIR / "jobs"
COOKIES_DIR = Path(os.getenv("COOKIES_DIR", BASE_DIR / "cookies"))

# Most items a single profile request may list.
MAX_ITEMS = int(os.getenv("MAX_ITEMS", "300"))
# Seconds allowed for listing a profile.
EXTRACT_TIMEOUT = int(os.getenv("EXTRACT_TIMEOUT", "300"))
# Seconds allowed for downloading one item through yt-dlp / gallery-dl.
ITEM_TIMEOUT = int(os.getenv("ITEM_TIMEOUT", "900"))
# Listed profiles and finished downloads are kept this long (seconds).
TTL = int(os.getenv("TTL", "3600"))
# Parallel file downloads inside one job, and jobs running at once.
DOWNLOAD_WORKERS = int(os.getenv("DOWNLOAD_WORKERS", "4"))
MAX_ACTIVE_JOBS = int(os.getenv("MAX_ACTIVE_JOBS", "2"))
MAX_ACTIVE_EXTRACTIONS = int(os.getenv("MAX_ACTIVE_EXTRACTIONS", "3"))
# e.g. "firefox": read login cookies straight from that browser.
COOKIES_FROM_BROWSER = os.getenv("COOKIES_FROM_BROWSER", "").strip()
# Links and accounts taken down at their owners' request (format in blocklist.py).
BLOCKLIST_FILE = Path(os.getenv("BLOCKLIST_FILE", BASE_DIR / "blocklist.txt"))
# Where owners send removal requests; shown on the Terms & copyright page.
CONTACT_EMAIL = os.getenv("CONTACT_EMAIL", "").strip()

PYTHON = sys.executable
FFMPEG = shutil.which("ffmpeg")
# yt-dlp needs a JavaScript runtime for YouTube; it only enables deno by default.
JS_RUNTIME_ARGS = [] if shutil.which("deno") else (["--js-runtimes", "node"] if shutil.which("node") else [])

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/136.0.0.0 Safari/537.36"
)


@dataclass(frozen=True)
class Platform:
    key: str
    name: str
    hosts: re.Pattern
    engines: tuple[str, ...]  # tried in order
    root: str  # sent as Referer when fetching media
    login_needed: bool = False  # whole profiles are only shown to logged-in visitors
    hint: str = ""
    # Sites that need a login for profiles still show single public posts to anyone.
    # Without a login: which engines to try, what works (shown on the page), and the
    # links that point to one post.
    engines_logged_out: tuple[str, ...] = ()
    without_login: str = ""
    post_link: re.Pattern | None = None

    def engines_for(self, logged_in: bool) -> tuple[str, ...]:
        return self.engines if logged_in or not self.engines_logged_out else self.engines_logged_out


def _hosts(pattern: str) -> re.Pattern:
    return re.compile(rf"(?:^|\.)(?:{pattern})$", re.IGNORECASE)


PLATFORMS: tuple[Platform, ...] = (
    Platform("instagram", "Instagram", _hosts(r"instagram\.com"), ("gallery-dl", "yt-dlp"),
             "https://www.instagram.com/", login_needed=True,
             hint="Paste instagram.com/name/reels/ to load reels only.",
             engines_logged_out=("yt-dlp",), without_login="reels and videos",
             post_link=re.compile(r"instagram\.com/(?:[\w.]+/)?(?:p|reels?|tv)/[\w-]+", re.IGNORECASE)),
    Platform("tiktok", "TikTok", _hosts(r"tiktok\.com"), ("yt-dlp", "gallery-dl"),
             "https://www.tiktok.com/"),
    Platform("youtube", "YouTube", _hosts(r"youtube\.com|youtu\.be"), ("yt-dlp",),
             "https://www.youtube.com/",
             hint="Paste youtube.com/@name/shorts to load Shorts only."),
    Platform("x", "X / Twitter", _hosts(r"x\.com|twitter\.com"), ("gallery-dl", "yt-dlp"),
             "https://x.com/", login_needed=True,
             engines_logged_out=("yt-dlp",), without_login="videos",
             post_link=re.compile(r"/status/\d+", re.IGNORECASE)),
    Platform("facebook", "Facebook", _hosts(r"facebook\.com|fb\.watch"), ("gallery-dl", "yt-dlp"),
             "https://www.facebook.com/", login_needed=True,
             engines_logged_out=("yt-dlp", "gallery-dl"), without_login="videos and reels",
             post_link=re.compile(r"fb\.watch/|/videos/(?:[\w.]+/)?\d+|/reel/\d+|/watch/?\?|/share/[vr]/",
                                  re.IGNORECASE)),
    Platform("pinterest", "Pinterest", _hosts(r"pinterest\.[a-z]{2,3}(?:\.[a-z]{2})?|pin\.it"),
             ("gallery-dl",), "https://www.pinterest.com/"),
    Platform("reddit", "Reddit", _hosts(r"reddit\.com|redd\.it"), ("gallery-dl",),
             "https://www.reddit.com/"),
    Platform("tumblr", "Tumblr", _hosts(r"tumblr\.com"), ("gallery-dl",), "https://www.tumblr.com/"),
    Platform("bluesky", "Bluesky", _hosts(r"bsky\.app"), ("gallery-dl",), "https://bsky.app/"),
    Platform("vimeo", "Vimeo", _hosts(r"vimeo\.com"), ("yt-dlp",), "https://vimeo.com/"),
    Platform("flickr", "Flickr", _hosts(r"flickr\.com"), ("gallery-dl",), "https://www.flickr.com/"),
)


def find_platform(url: str) -> Platform | None:
    host = (urlsplit(url).hostname or "").rstrip(".")
    return next((p for p in PLATFORMS if p.hosts.search(host)), None)


def cookie_file(platform: Platform) -> Path | None:
    """cookies/<platform>.txt, else cookies/cookies.txt (Netscape format)."""
    for name in (f"{platform.key}.txt", "cookies.txt"):
        path = COOKIES_DIR / name
        if path.is_file():
            return path
    return None


def cookie_args(platform: Platform) -> list[str]:
    """Same flags work for both gallery-dl and yt-dlp."""
    if path := cookie_file(platform):
        return ["--cookies", str(path)]
    if COOKIES_FROM_BROWSER:
        return ["--cookies-from-browser", COOKIES_FROM_BROWSER]
    return []


def has_login(platform: Platform) -> bool:
    return cookie_file(platform) is not None or bool(COOKIES_FROM_BROWSER)
