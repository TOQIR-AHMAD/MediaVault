"""Web server: list a profile or post, proxy images, measure sizes, run download jobs."""

from __future__ import annotations

import asyncio
import re
import secrets
import shutil
import threading
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, field

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import blocklist as takedown
from . import config
from .download import JobManager, media_type
from .extract import ExtractError, Listing, MediaItem, list_profile

MAX_IMAGE_BYTES = 15 * 1024 * 1024


@dataclass
class Session:
    id: str
    listing: Listing
    items: dict[str, MediaItem]
    last_used: float = field(default_factory=time.time)


class Sessions:
    """Listed profiles, kept server-side so the browser only ever sees item ids."""

    def __init__(self) -> None:
        self._data: dict[str, Session] = {}
        self._lock = threading.Lock()

    def add(self, listing: Listing) -> Session:
        session = Session(secrets.token_urlsafe(16), listing, {i.id: i for i in listing.items})
        with self._lock:
            self._data[session.id] = session
        return session

    def get(self, sid: str) -> Session | None:
        with self._lock:
            session = self._data.get(sid)
        if session:
            session.last_used = time.time()
        return session

    def cleanup(self) -> None:
        cutoff = time.time() - config.TTL
        with self._lock:
            for sid in [s.id for s in self._data.values() if s.last_used < cutoff]:
                del self._data[sid]


sessions = Sessions()
jobs = JobManager()
blocklist = takedown.Blocklist(config.BLOCKLIST_FILE)
extract_slots = threading.BoundedSemaphore(config.MAX_ACTIVE_EXTRACTIONS)


def _janitor(stop: threading.Event) -> None:
    while not stop.wait(300):
        sessions.cleanup()
        jobs.cleanup()


@asynccontextmanager
async def lifespan(app: FastAPI):
    shutil.rmtree(config.JOBS_DIR, ignore_errors=True)  # leftovers from a previous run
    config.JOBS_DIR.mkdir(parents=True, exist_ok=True)
    config.COOKIES_DIR.mkdir(parents=True, exist_ok=True)
    stop = threading.Event()
    threading.Thread(target=_janitor, args=(stop,), daemon=True).start()
    app.state.http = httpx.AsyncClient(follow_redirects=True, timeout=20.0)
    yield
    stop.set()
    await app.state.http.aclose()


app = FastAPI(title="MediaVault", lifespan=lifespan)


class ExtractRequest(BaseModel):
    url: str = Field(min_length=4, max_length=2048)
    limit: int = Field(50, ge=1, le=100_000)


class SessionRequest(BaseModel):
    session_id: str = Field(max_length=64)


class DownloadRequest(SessionRequest):
    item_ids: list[str] = Field(min_length=1, max_length=config.MAX_ITEMS)
    zip: bool = True


def _session_or_410(sid: str) -> Session:
    session = sessions.get(sid)
    if not session:
        raise HTTPException(410, "This list has expired. Load the link again.")
    return session


def _check_takedown(listing: Listing) -> None:
    """451 if the account behind a listing is on the takedown list."""
    owners = {listing.profile, *(i.author for i in listing.items)}
    if blocklist.blocks_account(listing.platform.key, *owners):
        raise HTTPException(451, takedown.MESSAGE)


def _headers(session: Session) -> dict:
    return {"User-Agent": config.USER_AGENT, "Referer": session.listing.platform.root}


async def _proxy_image(session: Session, url: str) -> Response:
    try:
        resp = await app.state.http.get(url, headers=_headers(session))
    except httpx.HTTPError:
        raise HTTPException(502) from None
    ctype = resp.headers.get("content-type", "").split(";")[0].strip().lower()
    if resp.status_code != 200 or len(resp.content) > MAX_IMAGE_BYTES or \
            not (ctype.startswith("image/") or ctype == "application/octet-stream"):
        raise HTTPException(502)
    return Response(resp.content, media_type=ctype if ctype.startswith("image/") else "image/jpeg",
                    headers={"Cache-Control": "private, max-age=3600"})


# --------------------------------------------------------------------------- #


@app.get("/api/site")
def site() -> dict:
    """Details for the Terms & copyright page."""
    return {"contact_email": config.CONTACT_EMAIL, "keep_hours": round(config.TTL / 3600, 1)}


@app.get("/api/platforms")
def platforms() -> dict:
    return {
        "max_items": config.MAX_ITEMS,
        "platforms": [
            {"key": p.key, "name": p.name, "login_needed": p.login_needed,
             "logged_in": config.has_login(p), "without_login": p.without_login,
             "hint": p.hint, "hosts": p.hosts.pattern}
            for p in config.PLATFORMS
        ],
    }


@app.post("/api/extract")
def extract(req: ExtractRequest) -> dict:
    # sync endpoint: FastAPI runs it in a worker thread, so blocking here is fine
    if blocklist.blocks_url(req.url):
        raise HTTPException(451, takedown.MESSAGE)
    with extract_slots:
        try:
            listing = list_profile(req.url, req.limit)
        except ExtractError as exc:
            raise HTTPException(exc.status, str(exc)) from None
    _check_takedown(listing)   # a link to one post only names its account once looked up
    session = sessions.add(listing)
    return {
        "session_id": session.id,
        "mode": listing.mode,
        "platform": {"key": listing.platform.key, "name": listing.platform.name},
        "profile": listing.profile,
        "source_url": listing.source_url,
        "has_avatar": bool(listing.avatar_url),
        "engine": listing.engine,
        "limit_reached": listing.mode == "profile" and len(listing.items) >= min(req.limit, config.MAX_ITEMS),
        "items": [i.public() for i in listing.items],
        "warnings": listing.warnings,
    }


@app.get("/api/thumb/{session_id}/{item_id}")
async def thumb(session_id: str, item_id: str) -> Response:
    session = sessions.get(session_id)
    item = session.items.get(item_id) if session else None
    if not item or not item.thumb_url:
        raise HTTPException(404)
    return await _proxy_image(session, item.thumb_url)


@app.get("/api/avatar/{session_id}")
async def avatar(session_id: str) -> Response:
    session = sessions.get(session_id)
    if not session or not session.listing.avatar_url:
        raise HTTPException(404)
    return await _proxy_image(session, session.listing.avatar_url)


async def _measure(client: httpx.AsyncClient, url: str, headers: dict) -> int | None:
    """File size from a HEAD request, or from a one-byte ranged GET."""
    try:
        resp = await client.head(url, headers=headers, timeout=10.0)
        if resp.status_code == 200 and resp.headers.get("content-length", "").isdigit():
            size = int(resp.headers["content-length"])
            if size > 0:
                return size
        async with client.stream("GET", url, headers={**headers, "Range": "bytes=0-0"}, timeout=10.0) as resp:
            if m := re.search(r"/(\d+)$", resp.headers.get("content-range", "")):
                return int(m.group(1))
    except httpx.HTTPError:
        pass
    return None


@app.post("/api/sizes")
async def sizes(req: SessionRequest) -> dict:
    """Measure the items whose direct file URL is known (for the size labels)."""
    session = _session_or_410(req.session_id)
    headers = _headers(session)
    todo = [i for i in session.items.values() if i.size is None and i.media_url]
    gate = asyncio.Semaphore(8)

    async def one(item: MediaItem) -> None:
        async with gate:
            item.size = await _measure(app.state.http, item.media_url, {**headers, **item.headers})

    await asyncio.gather(*(one(i) for i in todo))
    return {"sizes": {i.id: i.size for i in session.items.values() if i.size}}


@app.post("/api/download")
def start_download(req: DownloadRequest) -> dict:
    session = _session_or_410(req.session_id)
    # the list may have been loaded before its owner's takedown request came in
    if blocklist.blocks_url(session.listing.source_url):
        raise HTTPException(451, takedown.MESSAGE)
    _check_takedown(session.listing)
    items = [session.items[i] for i in dict.fromkeys(req.item_ids) if i in session.items]
    if not items:
        raise HTTPException(400, "Nothing selected.")
    job = jobs.start(session.listing.platform, session.listing.profile, items, zip=req.zip)
    return job.snapshot()


@app.get("/api/download/{job_id}")
def download_status(job_id: str) -> dict:
    job = jobs.get(job_id)
    if not job:
        raise HTTPException(404, "Download not found or expired.")
    return job.snapshot()


@app.get("/api/download/{job_id}/file")
def download_file(job_id: str) -> FileResponse:
    job = jobs.get(job_id)
    if not job or job.status != "done" or not job.result or not job.result.exists():
        raise HTTPException(404, "File not ready or expired.")
    return FileResponse(job.result, filename=job.result_name, media_type=media_type(job.result))


@app.get("/api/download/{job_id}/files/{index}")
def download_one(job_id: str, index: int) -> FileResponse:
    job = jobs.get(job_id)
    if not job or job.status != "done" or not 0 <= index < len(job.result_files):
        raise HTTPException(404, "File not ready or expired.")
    path = job.result_files[index]
    if not path.exists():
        raise HTTPException(404, "File expired.")
    return FileResponse(path, filename=path.name, media_type=media_type(path))


class SiteFiles(StaticFiles):
    """The page's own files. Browsers are told to check for a newer copy on every load
    (an unchanged file costs a tiny 304), so after an update nobody runs an old app.js
    against a new page."""

    async def get_response(self, path: str, scope) -> Response:
        response = await super().get_response(path, scope)
        response.headers.setdefault("Cache-Control", "no-cache")
        return response


# The page's own files are gzipped on the way out (the hero animation is ~475 KB of JSON,
# ~46 KB gzipped). Only this mount is wrapped, so media downloads above stream untouched.
app.mount("/", GZipMiddleware(SiteFiles(directory=config.STATIC_DIR, html=True), minimum_size=1024), name="static")
