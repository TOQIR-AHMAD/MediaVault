"""List the photos and videos on a profile with gallery-dl or yt-dlp.

Both tools run as subprocesses in "print JSON, don't download" mode, and their
output is normalised into MediaItem objects.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import dataclass, field
from datetime import datetime, timezone
from urllib.parse import urlsplit

from . import config
from .config import Platform

VIDEO_EXT = {"mp4", "webm", "mov", "m4v", "mkv", "avi", "flv", "3gp", "ts"}
IMAGE_EXT = {"jpg", "jpeg", "png", "webp", "gif", "avif", "heic", "bmp"}
# gallery-dl sub-extractors that handle a link to one single post
SINGLE_POST_SUBCATEGORIES = {"post", "reel", "tweet", "pin", "submission", "image", "video", "photo"}


class ExtractError(Exception):
    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.status = status


class Unsupported(Exception):
    """The engine does not recognise this URL; try the next one."""


@dataclass
class MediaItem:
    id: str
    kind: str  # "video" | "image"
    engine: str
    filename: str  # without extension
    ext: str
    media_url: str | None = None  # direct file URL, when the engine gave one
    page_url: str | None = None  # the post itself; used for fallback downloads
    thumb_url: str | None = None
    title: str = ""
    date: str | None = None
    duration: float | None = None
    part: str | None = None  # "2/5" for an item inside a carousel post
    num: int | None = None
    author: str = ""
    width: int | None = None
    height: int | None = None
    views: int | None = None
    likes: int | None = None
    comments: int | None = None
    size: int | None = None  # bytes, when known
    headers: dict = field(default_factory=dict)

    def public(self) -> dict:
        return {
            "id": self.id,
            "kind": self.kind,
            "title": self.title,
            "date": self.date,
            "duration": self.duration,
            "part": self.part,
            "page_url": self.page_url,
            "has_thumb": bool(self.thumb_url),
            "author": self.author,
            "width": self.width,
            "height": self.height,
            "views": self.views,
            "likes": self.likes,
            "comments": self.comments,
            "size": self.size,
        }


@dataclass
class Listing:
    platform: Platform
    profile: str
    engine: str
    items: list[MediaItem]
    mode: str = "profile"  # "profile" (many posts) | "post" (one post / reel / video)
    warnings: list[str] = field(default_factory=list)
    avatar_url: str | None = None
    source_url: str = ""


# --------------------------------------------------------------------------- #
# helpers


def run_tool(args: list[str], timeout: int) -> subprocess.CompletedProcess:
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    return subprocess.run(
        [config.PYTHON, "-m", *args],
        capture_output=True, timeout=timeout, env=env, creationflags=flags,
    )


def _text(data: bytes) -> str:
    return data.decode("utf-8", errors="replace")


def _last_error_line(stderr: str) -> str:
    lines = [ln.strip() for ln in stderr.splitlines() if "error" in ln.lower()]
    if not lines:
        return ""
    line = lines[-1]
    return re.sub(r"^(\[[^\]]*\])+\s*|^ERROR:\s*", "", line)[:300]


def safe_name(value: str, limit: int = 80) -> str:
    value = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", str(value))
    value = re.sub(r"\s+", " ", value).strip(" ._")
    return value[:limit] or "file"


def _clean_title(*candidates) -> str:
    for c in candidates:
        if isinstance(c, str) and c.strip():
            text = re.sub(r"[ \t]+", " ", c)
            return re.sub(r"\n{3,}", "\n\n", text).strip()[:2000]
    return ""


def _http(value) -> str | None:
    return value if isinstance(value, str) and value.startswith(("https://", "http://")) else None


def _number(value) -> float | None:
    return float(value) if isinstance(value, (int, float)) and value > 0 else None


def _count(*candidates) -> int | None:
    """First usable count (views, likes...) among the candidates."""
    for c in candidates:
        if isinstance(c, bool):
            continue
        if isinstance(c, (int, float)) and c >= 0:
            return int(c)
        if isinstance(c, str) and c.isdigit():
            return int(c)
    return None


def _iso_date(value) -> str | None:
    if isinstance(value, str) and re.match(r"\d{4}-\d{2}-\d{2}", value):
        return value.replace(" ", "T")[:19] + "Z"
    return None


def _kind_from_ext(ext: str) -> str | None:
    if ext in VIDEO_EXT:
        return "video"
    if ext in IMAGE_EXT:
        return "image"
    return None


def _profile_from_url(url: str) -> str:
    parts = [p for p in urlsplit(url).path.split("/") if p]
    return parts[0].lstrip("@") if parts else (urlsplit(url).hostname or "profile")


# --------------------------------------------------------------------------- #
# gallery-dl


def _gdl_owner(meta: dict) -> str:
    for key in ("username", "user", "blog_name", "author", "uploader", "owner"):
        val = meta.get(key)
        if isinstance(val, str) and val:
            return val
        if isinstance(val, dict):
            for sub in ("name", "handle", "username", "uniqueId", "nick"):
                if isinstance(val.get(sub), str) and val[sub]:
                    return val[sub]
    return ""


def _gdl_avatar(meta: dict) -> str | None:
    for owner_key in ("author", "user", "owner"):
        owner = meta.get(owner_key)
        if isinstance(owner, dict):
            for key in ("avatarLarger", "avatarMedium", "avatarThumb", "avatar",
                        "profile_pic_url", "profile_image", "profile_image_url"):
                if url := _http(owner.get(key)):
                    return url
    return None


def _gdl_page_url(meta: dict) -> str | None:
    if url := _http(meta.get("post_url")):
        return url
    cat = meta.get("category")
    if cat == "instagram" and meta.get("post_shortcode"):
        return f"https://www.instagram.com/p/{meta['post_shortcode']}/"
    if cat == "tiktok" and meta.get("id"):
        user = meta["user"] if isinstance(meta.get("user"), str) else ""
        return f"https://www.tiktok.com/@{user}/video/{meta['id']}"
    if cat == "twitter" and meta.get("tweet_id"):
        author = (meta.get("author") or {}).get("name") or "i"
        return f"https://x.com/{author}/status/{meta['tweet_id']}"
    if cat == "reddit" and isinstance(meta.get("permalink"), str):
        link = meta["permalink"]
        return link if link.startswith("http") else "https://www.reddit.com" + link
    if cat == "bluesky" and isinstance(meta.get("uri"), str):
        handle = (meta.get("author") or {}).get("handle")
        if handle:
            return f"https://bsky.app/profile/{handle}/post/{meta['uri'].rsplit('/', 1)[-1]}"
    if cat == "pinterest" and meta.get("id"):
        return f"https://www.pinterest.com/pin/{meta['id']}/"
    return None


def _gdl_thumb(meta: dict) -> str | None:
    video = meta.get("video") if isinstance(meta.get("video"), dict) else {}
    for c in (meta.get("display_url"), meta.get("thumbnail"), meta.get("thumbnail_url"),
              meta.get("poster"), meta.get("preview"), video.get("cover"),
              video.get("originCover"), meta.get("cover")):
        if url := _http(c):
            return url
    # Bluesky: the video service serves a poster frame per video blob
    embed = meta.get("embed") if isinstance(meta.get("embed"), dict) else {}
    blob = embed.get("video") if isinstance(embed.get("video"), dict) else {}
    cid = (blob.get("ref") or {}).get("$link") if isinstance(blob.get("ref"), dict) else None
    did = (meta.get("author") or {}).get("did") if isinstance(meta.get("author"), dict) else None
    if meta.get("category") == "bluesky" and cid and did:
        return f"https://video.bsky.app/watch/{did}/{cid}/thumbnail.jpg"
    return None


def _gdl_item(idx: int, url: str, meta: dict) -> MediaItem | None:
    ext = str(meta.get("extension") or "").lower()
    media_url, page_url = url, _gdl_page_url(meta)
    if url.startswith("ytdl:"):  # gallery-dl hands this file to yt-dlp
        media_url, page_url = None, url[5:]
        kind, ext = "video", (ext if ext in VIDEO_EXT else "mp4")
    else:
        kind = _kind_from_ext(ext)
        if kind is None:
            if meta.get("type") == "video" or url == meta.get("video_url"):
                kind, ext = "video", "mp4"
            elif meta.get("type") in ("image", "photo"):
                kind, ext = "image", "jpg"
            else:
                return None  # audio, text, archives...

    thumb = media_url if kind == "image" else _gdl_thumb(meta)
    count = meta.get("count") if isinstance(meta.get("count"), int) else 0
    num = meta.get("num") if isinstance(meta.get("num"), int) else None
    post_id = next((str(meta[k]) for k in ("post_shortcode", "tweet_id", "post_id", "id")
                    if meta.get(k)), str(idx))
    owner = _gdl_owner(meta)
    name = f"{owner}_{post_id}" if owner else post_id
    if count > 1 and num:
        name += f"_{num}"
    video = meta.get("video") if isinstance(meta.get("video"), dict) else {}
    stats = meta.get("stats") if isinstance(meta.get("stats"), dict) else {}

    return MediaItem(
        author=owner,
        width=_count(meta.get("width")) or None,
        height=_count(meta.get("height")) or None,
        views=_count(meta.get("view_count"), meta.get("views"), stats.get("playCount")),
        likes=_count(meta.get("likes"), meta.get("like_count"), meta.get("favorite_count"),
                     meta.get("likeCount"), stats.get("diggCount"), meta.get("score")),
        comments=_count(meta.get("comment_count"), meta.get("reply_count"), meta.get("replyCount"),
                        meta.get("num_comments"), stats.get("commentCount")),
        id=str(idx),
        kind=kind,
        engine="gallery-dl",
        filename=safe_name(name),
        ext=ext,
        media_url=media_url,
        page_url=page_url,
        thumb_url=thumb,
        title=_clean_title(meta.get("text"), meta.get("description"), meta.get("desc"),
                           meta.get("content"), meta.get("title")),
        date=_iso_date(meta.get("date")),
        duration=_number(meta.get("video_duration") or meta.get("duration") or video.get("duration")),
        part=f"{num}/{count}" if count > 1 and num else None,
        num=num if count > 1 else None,
    )


def _list_gallery_dl(url: str, platform: Platform, limit: int) -> Listing:
    args = [
        "gallery_dl", "--config-ignore", "-J", "--range", f"1-{limit}",
        "-o", "extractor.tiktok.include=posts",
        "-o", f"extractor.tiktok.tiktok-range=1-{limit}",
        "-o", "extractor.tiktok.audio=false",
        *config.cookie_args(platform), "--", url,
    ]
    proc = run_tool(args, config.EXTRACT_TIMEOUT)
    stderr = _text(proc.stderr)
    if "Unsupported URL" in stderr:
        raise Unsupported(url)
    try:
        messages = json.loads(_text(proc.stdout) or "[]")
    except json.JSONDecodeError:
        raise ExtractError(_last_error_line(stderr) or "gallery-dl returned unreadable output")

    items: list[MediaItem] = []
    errors: list[str] = []
    for msg in messages:
        if not isinstance(msg, list) or not msg:
            continue
        if msg[0] == -1 and isinstance(msg[-1], dict):
            errors.append(f"{msg[-1].get('error', 'Error')}: {msg[-1].get('message', '')}")
        elif msg[0] == 3 and len(msg) >= 3 and isinstance(msg[1], str):
            if item := _gdl_item(len(items), msg[1], msg[2] if isinstance(msg[2], dict) else {}):
                items.append(item)
        if len(items) >= limit:
            break

    if not items:
        raise ExtractError(errors[-1] if errors else _last_error_line(stderr) or "")

    metas = [m[2] for m in messages if isinstance(m, list) and len(m) >= 3 and isinstance(m[2], dict)]
    profile = next((o for o in map(_gdl_owner, metas) if o), _profile_from_url(url))
    # A link to one post/reel/pin: every file comes from the same post.
    subcats = {m.get("subcategory") for m in metas}
    pages = {i.page_url for i in items}
    single = subcats <= SINGLE_POST_SUBCATEGORIES or (len(pages) == 1 and None not in pages)
    avatar = next((a for a in map(_gdl_avatar, metas) if a), None)
    return Listing(platform, profile, "gallery-dl", items, "post" if single else "profile", errors[:5],
                   avatar_url=avatar)


# --------------------------------------------------------------------------- #
# yt-dlp


def _ytdlp_flatten(entries: list, out: list, limit: int) -> None:
    def rank(e: dict) -> int:
        if not isinstance(e, dict) or e.get("entries") is None:
            return 0
        tab = str(e.get("webpage_url") or "")
        return 0 if tab.endswith("/shorts") else 1 if tab.endswith("/videos") else 3 if tab.endswith("/streams") else 2

    for e in sorted((e for e in entries if isinstance(e, dict)), key=rank):
        if len(out) >= limit:
            return
        if e.get("entries") is not None:
            _ytdlp_flatten(e["entries"], out, limit)
        else:
            out.append(e)


def _ytdlp_text(e: dict) -> str:
    """Title, or the full caption when the title is just its shortened start (TikTok)."""
    title = e.get("title") if isinstance(e.get("title"), str) else ""
    desc = e.get("description") if isinstance(e.get("description"), str) else ""
    if desc and (not title or desc.startswith(title.rstrip(".… ")[:40])):
        return desc
    return title or desc


def _ytdlp_item(idx: int, e: dict, platform: Platform, owner_default: str) -> MediaItem | None:
    page = _http(e.get("webpage_url")) or _http(e.get("url")) or _http(e.get("original_url"))
    if not page:
        return None
    thumbs = [t.get("url") for t in (e.get("thumbnails") or []) if isinstance(t, dict) and _http(t.get("url"))]
    thumb = _http(e.get("thumbnail")) or (thumbs[-1] if thumbs else None)
    duration = _number(e.get("duration"))
    kind = "video"
    if platform.key == "tiktok" and not duration and thumb and "photomode" in thumb:
        kind = "image"  # TikTok photo slideshow; fetched with gallery-dl later

    date = None
    if isinstance(e.get("timestamp"), (int, float)):
        date = datetime.fromtimestamp(e["timestamp"], tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    elif isinstance(e.get("upload_date"), str) and len(e["upload_date"]) == 8:
        d = e["upload_date"]
        date = f"{d[:4]}-{d[4:6]}-{d[6:]}T00:00:00Z"

    owner = next((e[k] for k in ("uploader", "channel", "uploader_id") if isinstance(e.get(k), str) and e[k]),
                 owner_default)
    vid = str(e.get("id") or idx)
    return MediaItem(
        author=owner,
        width=_count(e.get("width")) or None,
        height=_count(e.get("height")) or None,
        views=_count(e.get("view_count")),
        likes=_count(e.get("like_count")),
        comments=_count(e.get("comment_count")),
        size=_count(e.get("filesize"), e.get("filesize_approx")) or None,
        id=str(idx),
        kind=kind,
        engine="yt-dlp",
        filename=safe_name(f"{owner}_{vid}" if owner else vid),
        ext="mp4" if kind == "video" else "jpg",
        page_url=page,
        thumb_url=thumb,
        title=_clean_title(_ytdlp_text(e), vid),
        date=date,
        duration=duration,
    )


def _list_yt_dlp(url: str, platform: Platform, limit: int) -> Listing:
    args = [
        "yt_dlp", "-J", "--flat-playlist", "--playlist-end", str(limit),
        "--ies", "default,-generic", "--no-warnings", "--ignore-config",
        *config.JS_RUNTIME_ARGS, *config.cookie_args(platform), "--", url,
    ]
    proc = run_tool(args, config.EXTRACT_TIMEOUT)
    stderr = _text(proc.stderr)
    if "Unsupported URL" in stderr:
        raise Unsupported(url)
    try:
        data = json.loads(_text(proc.stdout) or "null")
    except json.JSONDecodeError:
        data = None
    if not isinstance(data, dict):
        raise ExtractError(_last_error_line(stderr) or "")

    raw: list[dict] = []
    entries = data.get("entries")
    # One post holding several videos (an Instagram carousel) also comes back as a list,
    # but every entry in it points back to the post itself.
    carousel = bool(entries) and bool(data.get("webpage_url")) and all(
        isinstance(e, dict) and e.get("webpage_url") == data["webpage_url"] for e in entries)
    single = entries is None or carousel  # a link to one video / reel / short / post
    if entries is None:
        raw = [data]
    else:
        _ytdlp_flatten(entries, raw, limit)

    owner = next((data[k] for k in ("uploader", "channel", "uploader_id")
                  if isinstance(data.get(k), str) and data[k]), "")
    items, seen = [], set()
    for e in raw:
        key = e.get("id") or e.get("url")
        if key in seen:
            continue
        seen.add(key)
        if item := _ytdlp_item(len(items), e, platform, owner):
            if carousel:  # remember its place, so only this one is downloaded later
                item.num = e.get("playlist_index") if isinstance(e.get("playlist_index"), int) else len(items) + 1
                item.part = f"{item.num}/{len(raw)}"
            items.append(item)
    if not items:
        raise ExtractError(_last_error_line(stderr) or "")
    profile = owner or str(data.get("title") or "") or _profile_from_url(url)
    avatar = None
    if not single:  # YouTube channels list their avatar among the thumbnails
        thumbs = [t for t in data.get("thumbnails") or [] if isinstance(t, dict)]
        avatar = next((_http(t.get("url")) for t in thumbs if "avatar" in str(t.get("id", ""))), None)
    return Listing(platform, profile, "yt-dlp", items, "post" if single else "profile", avatar_url=avatar)


# --------------------------------------------------------------------------- #


ENGINES = {"gallery-dl": _list_gallery_dl, "yt-dlp": _list_yt_dlp}


def list_profile(url: str, limit: int) -> Listing:
    url = url.strip()
    if not re.match(r"^https?://", url, re.IGNORECASE):
        url = "https://" + url
    parts = urlsplit(url)
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        raise ExtractError("That doesn't look like a link.", 400)
    platform = config.find_platform(url)
    if platform is None:
        names = ", ".join(p.name for p in config.PLATFORMS)
        raise ExtractError(f"This site isn't supported. Supported: {names}.", 400)

    limit = max(1, min(limit, config.MAX_ITEMS))
    logged_in = config.has_login(platform)
    last_error = ""
    for engine in platform.engines_for(logged_in):
        try:
            listing = ENGINES[engine](url, platform, limit)
            listing.source_url = url
            return listing
        except Unsupported:
            continue
        except subprocess.TimeoutExpired:
            last_error = "timeout"
        except ExtractError as exc:
            last_error = str(exc)

    if last_error == "timeout":
        raise ExtractError(f"{platform.name} took too long to answer. Try fewer items or try again later.", 504)
    if platform.login_needed and not logged_in:
        if platform.post_link and platform.post_link.search(url):
            raise ExtractError(
                f"Couldn't load this post. Without a login, {platform.name} only shares "
                f"{platform.without_login} from public accounts, so photo posts and private "
                "accounts can't be loaded here. The post may also have been deleted.", 404)
        raise ExtractError(
            f"{platform.name} only shows whole profiles to logged-in visitors, so profiles can't "
            f"be loaded here. Paste a link to a single post instead: {platform.without_login} "
            "work without a login.", 401)
    if not last_error:
        raise ExtractError(
            "No photos or videos found. The profile may be private or empty, the link may "
            f"point to an unsupported page, or {platform.name} blocked the request "
            "(wait a few minutes and try again).", 404)
    raise ExtractError(f"{platform.name} said: {last_error}", 502)
