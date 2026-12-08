"""Background download jobs: fetch the selected items, then bundle them into a ZIP."""

from __future__ import annotations

import http.cookiejar
import mimetypes
import secrets
import shutil
import subprocess
import threading
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from . import config
from .config import Platform
from .extract import MediaItem, _last_error_line, _text, run_tool, safe_name

CTYPE_EXT = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp", "image/gif": "gif",
             "image/avif": "avif", "image/heic": "heic", "video/mp4": "mp4", "video/webm": "webm",
             "video/quicktime": "mov"}


@dataclass
class Job:
    id: str
    platform: Platform
    profile: str
    items: list[MediaItem]
    workdir: Path
    zip: bool = True  # False: hand the files out one by one
    status: str = "queued"  # queued | running | zipping | done | error
    done: int = 0
    failed: list[dict] = field(default_factory=list)
    error: str | None = None
    result: Path | None = None
    result_name: str | None = None
    result_files: list[Path] = field(default_factory=list)
    created: float = field(default_factory=time.time)
    finished: float | None = None
    _files: list[tuple[int, Path]] = field(default_factory=list)
    _names: set[str] = field(default_factory=set)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    @property
    def files_dir(self) -> Path:
        return self.workdir / "files"

    def reserve(self, base: str, ext: str) -> Path:
        """A file name not yet used in this job."""
        ext = (ext or "bin").lower().lstrip(".")
        with self._lock:
            name, n = f"{base}.{ext}", 2
            while name.lower() in self._names:
                name, n = f"{base} ({n}).{ext}", n + 1
            self._names.add(name.lower())
        return self.files_dir / name

    def snapshot(self) -> dict:
        return {
            "id": self.id,
            "status": self.status,
            "total": len(self.items),
            "done": self.done,
            "failed": list(self.failed),
            "error": self.error,
            "filename": self.result_name,
            "size": self.result.stat().st_size if self.result and self.result.exists() else None,
            "files": [{"index": i, "name": p.name, "size": p.stat().st_size}
                      for i, p in enumerate(self.result_files) if p.exists()],
        }


def _cookie_jar(platform: Platform) -> http.cookiejar.CookieJar | None:
    path = config.cookie_file(platform)
    if not path:
        return None
    jar = http.cookiejar.MozillaCookieJar(str(path))
    try:
        jar.load(ignore_discard=True, ignore_expires=True)
    except (OSError, http.cookiejar.LoadError):
        return None
    return jar


# --------------------------------------------------------------------------- #
# the three ways to get a file


def _direct(job: Job, item: MediaItem, client: httpx.Client) -> list[Path]:
    headers = {"User-Agent": config.USER_AGENT, "Referer": job.platform.root, **item.headers}
    with client.stream("GET", item.media_url, headers=headers) as resp:
        if resp.status_code != 200:
            raise RuntimeError(f"HTTP {resp.status_code}")
        ctype = resp.headers.get("content-type", "").split(";")[0].strip().lower()
        if ctype.startswith("text/"):
            raise RuntimeError("the site returned a web page instead of the file")
        path = job.reserve(item.filename, item.ext or CTYPE_EXT.get(ctype, "bin"))
        tmp = path.with_name(path.name + ".part")
        with open(tmp, "wb") as fh:
            for chunk in resp.iter_bytes(1 << 16):
                fh.write(chunk)
    if tmp.stat().st_size == 0:
        tmp.unlink(missing_ok=True)
        raise RuntimeError("empty file")
    tmp.replace(path)
    return [path]


def _collect(job: Job, item: MediaItem, tmpdir: Path) -> list[Path]:
    """Move whatever a tool downloaded into tmpdir to properly named files."""
    found = sorted(p for p in tmpdir.rglob("*")
                   if p.is_file() and p.suffix.lower() not in (".part", ".ytdl", ".json", ".txt"))
    out = []
    for i, src in enumerate(found, 1):
        base = item.filename if len(found) == 1 else f"{item.filename}_{i}"
        dest = job.reserve(base, src.suffix)
        shutil.move(str(src), dest)
        out.append(dest)
    shutil.rmtree(tmpdir, ignore_errors=True)
    return out


def _yt_dlp(job: Job, item: MediaItem) -> list[Path]:
    tmpdir = job.workdir / "tmp" / f"y{item.id}"
    tmpdir.mkdir(parents=True, exist_ok=True)
    if config.FFMPEG:
        fmt = ["-f", "bv*[ext=mp4]+ba[ext=m4a]/bv*+ba/b", "--merge-output-format", "mp4"]
    else:
        fmt = ["-f", "b[ext=mp4]/b"]
    # one video out of a post that holds several (listed by yt-dlp): fetch just that one
    pick = ["--playlist-items", str(item.num)] if item.engine == "yt-dlp" and item.num else ["--no-playlist"]
    args = ["yt_dlp", "--ignore-config", "--ies", "default,-generic", *pick,
            "--no-progress", "--no-warnings", *fmt, "-P", str(tmpdir), "-o", "media.%(ext)s",
            *config.JS_RUNTIME_ARGS, *config.cookie_args(job.platform), "--", item.page_url]
    proc = run_tool(args, config.ITEM_TIMEOUT)
    files = _collect(job, item, tmpdir)
    if not files:
        raise RuntimeError(_last_error_line(_text(proc.stderr)) or "yt-dlp could not download it")
    return files


def _gallery_dl(job: Job, item: MediaItem) -> list[Path]:
    tmpdir = job.workdir / "tmp" / f"g{item.id}"
    tmpdir.mkdir(parents=True, exist_ok=True)
    args = ["gallery_dl", "--config-ignore", "-D", str(tmpdir), "--no-part",
            "-o", "extractor.tiktok.audio=false",
            *(["--range", str(item.num)] if item.num else []),
            *config.cookie_args(job.platform), "--", item.page_url]
    proc = run_tool(args, config.ITEM_TIMEOUT)
    files = _collect(job, item, tmpdir)
    if not files:
        raise RuntimeError(_last_error_line(_text(proc.stderr)) or "gallery-dl could not download it")
    return files


def _fetch(job: Job, item: MediaItem, client: httpx.Client) -> list[Path]:
    attempts = []
    if item.media_url:
        attempts.append(lambda: _direct(job, item, client))
    if item.page_url:
        if item.kind == "video":
            attempts.append(lambda: _yt_dlp(job, item))
        attempts.append(lambda: _gallery_dl(job, item))

    error = "nothing to download"
    for attempt in attempts:
        try:
            return attempt()
        except subprocess.TimeoutExpired:
            error = "took too long"
        except Exception as exc:  # noqa: BLE001 - report and try the next way
            error = str(exc) or exc.__class__.__name__
    raise RuntimeError(error)


# --------------------------------------------------------------------------- #


class JobManager:
    def __init__(self) -> None:
        self._jobs: dict[str, Job] = {}
        self._lock = threading.Lock()
        self._pool = ThreadPoolExecutor(config.MAX_ACTIVE_JOBS, thread_name_prefix="job")

    def start(self, platform: Platform, profile: str, items: list[MediaItem], zip: bool = True) -> Job:
        job_id = secrets.token_urlsafe(12)
        job = Job(job_id, platform, profile, items, config.JOBS_DIR / job_id, zip=zip)
        job.files_dir.mkdir(parents=True, exist_ok=True)
        with self._lock:
            self._jobs[job_id] = job
        self._pool.submit(self._run, job)
        return job

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(job_id)

    def cleanup(self) -> None:
        now = time.time()
        with self._lock:
            expired = [j for j in self._jobs.values() if j.finished and now - j.finished > config.TTL]
            for job in expired:
                del self._jobs[job.id]
        for job in expired:
            shutil.rmtree(job.workdir, ignore_errors=True)

    def _run(self, job: Job) -> None:
        job.status = "running"
        try:
            with httpx.Client(follow_redirects=True, cookies=_cookie_jar(job.platform),
                              timeout=httpx.Timeout(30.0, read=120.0)) as client, \
                    ThreadPoolExecutor(config.DOWNLOAD_WORKERS) as pool:
                futures = {pool.submit(_fetch, job, item, client): (idx, item)
                           for idx, item in enumerate(job.items)}
                for fut in as_completed(futures):
                    idx, item = futures[fut]
                    try:
                        paths = fut.result()
                        with job._lock:
                            job._files.extend((idx, p) for p in paths)
                    except Exception as exc:  # noqa: BLE001
                        job.failed.append({"id": item.id, "title": item.title or item.filename,
                                           "error": str(exc)[:300]})
                    job.done += 1

            files = [p for _, p in sorted(job._files, key=lambda t: (t[0], t[1].name))]
            if not files:
                raise RuntimeError("None of the selected items could be downloaded.")
            job.result_files = files
            if len(files) == 1:
                job.result, job.result_name = files[0], files[0].name
            elif not job.zip:
                job.result_name = f"{len(files)} files"
            else:
                job.status = "zipping"
                name = f"{safe_name(job.profile, 60)}_{job.platform.key}_{len(files)}_files.zip"
                zip_path = job.workdir / name
                # media is already compressed: storing is as small and much faster
                with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_STORED, allowZip64=True) as zf:
                    for f in files:
                        zf.write(f, arcname=f.name)
                shutil.rmtree(job.files_dir, ignore_errors=True)
                job.result, job.result_name, job.result_files = zip_path, name, []
            job.status = "done"
        except Exception as exc:  # noqa: BLE001
            job.status, job.error = "error", str(exc)
        finally:
            shutil.rmtree(job.workdir / "tmp", ignore_errors=True)
            job.finished = time.time()


def media_type(path: Path) -> str:
    return mimetypes.guess_type(path.name)[0] or "application/octet-stream"
