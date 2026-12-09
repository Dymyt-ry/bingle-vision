"""Bingle audit service (FastAPI).

Run from the project root:  uvicorn service:app --app-dir ml

Pipeline per upload:  stream raw bytes to disk -> ffprobe validate -> ffmpeg normalize
-> audit_file (detect / identify) -> serve audit.json, clip.mp4, reveal.jpg.

Single-process queue: this service is meant to run as ONE worker process. Capacity and
inference serialization live in this process's memory:
  * `_active` counts jobs that are uploading, queued or running (limit MAX_ACTIVE).
  * `_executor` has exactly one thread, so normalization + inference run one job at a time
    and the rest wait in the executor's queue (status "queued").
Job state lives on disk (<job_dir>/<uuid>/status.json, written atomically), so finished
jobs survive restarts. Jobs that were pending at restart are marked as errors.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import shutil
import subprocess
import threading
import time
import unicodedata
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import unquote, urlsplit

from typing import Literal

from fastapi import APIRouter, Depends, FastAPI, Header, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.requests import ClientDisconnect

from audit import MAX_DURATION_S, AuditError, audit_file
from scan import identify, prepare_photo
from incidents import build_events, render_evidence, send_webhook, valid_callback

log = logging.getLogger("bingle.service")

# ---- configuration ---------------------------------------------------------------------

MAX_BYTES = 128 * 1024 * 1024
MAX_SECONDS = 120
MAX_ACTIVE = 4  # uploading + queued + running
UPLOAD_TIMEOUT = 180
FFPROBE_TIMEOUT = 30
FFMPEG_TIMEOUT = 600
MAX_SCALE = 1280
MEDIA_INPUT_OPTIONS = ("-protocol_whitelist", "file", "-format_whitelist",
                       "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm")

ML_DIR = Path(__file__).resolve().parent
JOB_DIR = Path(os.environ.get("BINGLE_JOB_DIR") or ML_DIR / ".bingle-jobs").resolve()
SCAN_DIR = Path(os.environ.get("BINGLE_SCAN_DIR") or ML_DIR / ".bingle-scans").resolve()
MAX_PHOTO_BYTES = 15 * 1024 * 1024
MAX_SCANS_AT_ONCE = 2
MSG_NO_PHOTO = "That file doesn't look like a photo. Try JPEG or PNG."
MSG_GROK_DOWN = "Santa's servers are busy. Reindeer are rebooting. Try again in a moment."
V1_ANALYSES = "/api/v1/analyses"
API_KEYS = {k.strip() for k in os.environ.get("BINGLE_API_KEYS", "").split(",") if k.strip()}
WAIT_TIMEOUT = 300
APP_DIST = Path(
    os.environ.get("BINGLE_APP_DIST") or Path(__file__).resolve().parents[1] / "app/dist"
).resolve()

# Only these files can be downloaded, and only for completed jobs.
FILE_ALLOWLIST = {
    "audit.json": "application/json",
    "clip.mp4": "video/mp4",
    "reveal.jpg": "image/jpeg",
    "tracks.json": "application/json",
    "evidence.jpg": "image/jpeg",
}
STAGES = {"detecting", "identifying", "tracking"}
NIGHT_MIN_SCORE = 0.02  # VideoMAE is trained on daylight human footage; IR cameras score lower.

# Generic, safe messages shown to clients. Details only go to the log.
MSG_INVALID_VIDEO = "That file doesn't look like a supported video (MP4, MOV or WebM). Please try another clip."
MSG_TOO_LONG = f"That video is longer than {MAX_SECONDS} seconds. Please trim it and try again."
MSG_FAILED = "We couldn't audit this clip. Please try again."
MSG_RESTART = "The server restarted while this clip was being processed. Please upload it again."
TITLE_MAX = 80
DEFAULT_TITLE = "Uploaded clip"


class ApiError(Exception):
    """Raised for client-facing 4xx/5xx responses."""

    def __init__(self, status: int, code: str, message: str):
        self.status, self.code, self.message = status, code, message


class JobError(Exception):
    """A job failure whose message is safe to show to the user."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


# ---- job storage -----------------------------------------------------------------------

_active = 0
_active_lock = threading.Lock()


def _reserve_slot() -> bool:
    global _active
    with _active_lock:
        if _active >= MAX_ACTIVE:
            return False
        _active += 1
        return True


def _release_slot() -> None:
    global _active
    with _active_lock:
        _active = max(0, _active - 1)


def job_path(job_id: str) -> Path:
    """Map an id from the URL to its directory. Only canonical UUIDs are accepted."""
    try:
        if str(uuid.UUID(job_id)) != job_id:
            raise ValueError
    except ValueError:
        raise ApiError(404, "not_found", "Audit not found.") from None
    return JOB_DIR / job_id


def write_status(job_id: str, status: str, error: str | None = None) -> None:
    """Atomically replace status.json (write temp file, then os.replace)."""
    data = {"id": job_id, "status": status}
    if error:
        data["error"] = error
    path = JOB_DIR / job_id / "status.json"
    tmp = path.with_name(f".status.{uuid.uuid4().hex}.tmp")
    tmp.write_text(json.dumps(data))
    os.replace(tmp, path)


def read_status(job_id: str) -> dict | None:
    try:
        data = json.loads((job_path(job_id) / "status.json").read_text())
        return data if isinstance(data, dict) and "status" in data else None
    except (OSError, ValueError):
        return None


def clean_title(raw: str | None) -> str:
    """Turn the X-Bingle-Title header (URI-encoded file name) into a short display title."""
    try:
        text = unquote(raw or "", errors="strict")
    except UnicodeDecodeError:
        return DEFAULT_TITLE
    text = "".join(ch for ch in text if unicodedata.category(ch)[0] != "C").strip()
    return text[:TITLE_MAX] or DEFAULT_TITLE


def read_meta(job_dir: Path) -> dict:
    try:
        data = json.loads((job_dir / "meta.json").read_text())
        if isinstance(data, dict):
            return data
    except (OSError, ValueError):
        pass
    return {}


def recover_jobs() -> None:
    """On startup: keep finished jobs, fail abandoned ones, delete debris."""
    JOB_DIR.mkdir(parents=True, exist_ok=True)
    for entry in JOB_DIR.iterdir():
        try:
            if not entry.is_dir() or str(uuid.UUID(entry.name)) != entry.name:
                continue
            status = read_status(entry.name)
            if status is None:  # upload never finished
                shutil.rmtree(entry, ignore_errors=True)
                continue
            if status["status"] not in ("complete", "error"):
                write_status(entry.name, "error", MSG_RESTART)
            for leftover in ("upload.bin", "normalized.mp4"):
                (entry / leftover).unlink(missing_ok=True)
            for stage in entry.glob(".audit-stage-*"):
                shutil.rmtree(stage, ignore_errors=True)
        except Exception:
            log.exception("could not recover job dir %s", entry.name)


# ---- ffmpeg / ffprobe ------------------------------------------------------------------


def _run(cmd: list[str], timeout: int) -> subprocess.CompletedProcess:
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        log.error("%s timed out after %ss", cmd[0], timeout)
        raise JobError(MSG_TOO_LONG if cmd[0] == "ffmpeg" else MSG_INVALID_VIDEO) from None
    except OSError:
        log.exception("could not start %s", cmd[0])
        raise JobError(MSG_FAILED) from None
    if proc.returncode != 0:
        log.error("%s failed (%s): %s", cmd[0], proc.returncode, proc.stderr[-2000:])
        raise JobError(MSG_INVALID_VIDEO)
    return proc


def _seconds(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def probe(path: Path, *, include_audio=False) -> float | None:
    """Validate an MP4/MOV/WebM file with a video stream; return its duration (None if unknown)."""
    proc = _run(
        ["ffprobe", "-v", "error", *MEDIA_INPUT_OPTIONS, "-print_format", "json",
         "-show_format", "-show_streams", str(path)],
        FFPROBE_TIMEOUT,
    )
    try:
        info = json.loads(proc.stdout)
    except ValueError:
        raise JobError(MSG_INVALID_VIDEO) from None

    formats = set(str(info.get("format", {}).get("format_name", "")).split(","))
    is_mp4_family = bool(formats & {"mov", "mp4"})
    is_webm = "webm" in formats  # "matroska,webm" demuxer; plain .mkv reports the same, which is fine
    if not (is_mp4_family or is_webm):
        raise JobError(MSG_INVALID_VIDEO)

    video = next((s for s in info.get("streams", []) if s.get("codec_type") == "video"), None)
    if video is None:
        raise JobError(MSG_INVALID_VIDEO)

    # Prefer the video stream's duration, fall back to the container's.
    video_duration = _seconds(video.get("duration"))
    movie_duration = _seconds(info["format"].get("duration"))
    duration = video_duration if video_duration is not None else movie_duration
    if include_audio and movie_duration is not None:
        duration = max(duration, movie_duration)
    if duration is not None and duration <= 0:
        raise JobError(MSG_INVALID_VIDEO)
    return duration


def normalize(src: Path, dst: Path) -> None:
    """Re-encode to MP4 H.264 yuv420p (+AAC audio if any), <=1280px, even dims, faststart."""
    scale = (
        f"scale='min({MAX_SCALE},iw)':'min({MAX_SCALE},ih)'"
        ":force_original_aspect_ratio=decrease:force_divisible_by=2,format=yuv420p"
    )
    _run(
        ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error",
         *MEDIA_INPUT_OPTIONS, "-i", str(src),
         # Hard cap so a missing/lying duration can't make us encode forever; the post-check
         # below rejects anything that hit the cap.
         "-t", str(MAX_SECONDS + 1),
         "-map", "0:v:0", "-map", "0:a:0?", "-sn", "-dn",
         "-vf", scale, "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-b:a", "128k", "-af", "apad", "-shortest",
         "-movflags", "+faststart", "-f", "mp4", "-y", str(dst)],
        FFMPEG_TIMEOUT,
    )


# ---- worker ----------------------------------------------------------------------------


_tracker = None
_tracker_lock = threading.Lock()


def tracker():
    """Load Grounding DINO once, on first use, on the worker thread."""
    global _tracker
    with _tracker_lock:
        if _tracker is None:
            import torch
            from transformers import AutoModelForZeroShotObjectDetection, AutoProcessor
            from track import MODEL_ID
            device = "mps" if torch.backends.mps.is_available() else "cpu"
            processor = AutoProcessor.from_pretrained(MODEL_ID)
            model = AutoModelForZeroShotObjectDetection.from_pretrained(MODEL_ID).to(device).eval()
            _tracker = (model, processor, device)
        return _tracker


def run_job(job_id: str, night: bool = False) -> None:
    """Runs on the single worker thread. Always ends in status complete or error."""
    job_dir = JOB_DIR / job_id
    source = job_dir / "upload.bin"
    normalized = job_dir / "normalized.mp4"

    def progress(stage: str) -> None:
        if stage in STAGES:
            write_status(job_id, stage)

    try:
        write_status(job_id, "normalizing")

        declared = probe(source)
        if declared is not None and declared > MAX_DURATION_S:
            raise JobError(MSG_TOO_LONG)
        normalize(source, normalized)
        source.unlink(missing_ok=True)

        # Re-check on the normalized file: the original duration may have been missing or wrong.
        actual = probe(normalized, include_audio=True)
        if actual is None or actual > MAX_DURATION_S:
            raise JobError(MSG_TOO_LONG if actual else MSG_INVALID_VIDEO)

        result = audit_file(normalized, job_dir, job_id, progress=progress, use_grok=True,
                            min_score=NIGHT_MIN_SCORE if night else 0.18, spread=night)
        if result.get("reveal"):
            progress("tracking")
            try:
                from track import track_clip
                model, processor, device = tracker()
                track_clip(job_dir, model, processor, device, fps=5.0, threshold=0.3)
            except Exception:
                # Tracking adds moving boxes; the audit stands without it.
                log.exception("job %s: tracking failed", job_id)
            try:
                render_evidence(job_dir, read_meta(job_dir).get("title"))
            except Exception:
                log.exception("job %s: evidence frame failed", job_id)

        if not (job_dir / "audit.json").is_file() or not (job_dir / "clip.mp4").is_file():
            log.error("job %s: audit_file returned without audit.json/clip.mp4", job_id)
            raise JobError(MSG_FAILED)
        write_status(job_id, "complete")
        deliver_webhook(job_id)
    except JobError as exc:
        _fail(job_id, exc.message)
    except AuditError:
        log.exception("job %s: audit failed", job_id)
        _fail(job_id, MSG_FAILED)
    except Exception:
        log.exception("job %s: unexpected failure", job_id)
        _fail(job_id, MSG_FAILED)
    finally:
        try:
            source.unlink(missing_ok=True)
            normalized.unlink(missing_ok=True)
        except OSError:
            log.exception("job %s: could not clean up intermediates", job_id)
        finally:
            _release_slot()


def deliver_webhook(job_id: str) -> None:
    job_dir = JOB_DIR / job_id
    meta = read_meta(job_dir)
    url = meta.get("callbackUrl")
    if not url:
        return
    body = build_events(job_dir, job_id, V1_ANALYSES)
    meta["webhook"] = send_webhook(url, body)
    (job_dir / "meta.json").write_text(json.dumps(meta))


def _fail(job_id: str, message: str) -> None:
    try:
        write_status(job_id, "error", message)
    except Exception:
        log.exception("job %s: could not record error status", job_id)


# ---- photo scans -----------------------------------------------------------------------

_scan_slots = threading.BoundedSemaphore(MAX_SCANS_AT_ONCE)


def scan_path(scan_id: str) -> Path:
    try:
        if str(uuid.UUID(scan_id)) != scan_id:
            raise ValueError
    except ValueError:
        raise ApiError(404, "not_found", "Scan not found.") from None
    return SCAN_DIR / scan_id


def read_card(scan_dir: Path) -> dict | None:
    try:
        card = json.loads((scan_dir / "card.json").read_text())
        return card if isinstance(card, dict) else None
    except (OSError, ValueError):
        return None


def process_scan(scan_id: str) -> dict | None:
    """Runs in a worker thread. Returns the saved card, or None when no gift is visible."""
    scan_dir = SCAN_DIR / scan_id
    raw = scan_dir / "upload.bin"
    photo = scan_dir / "photo.jpg"
    try:
        prepare_photo(raw, photo)
    except AuditError:
        raise ApiError(415, "not_a_photo", MSG_NO_PHOTO) from None
    finally:
        raw.unlink(missing_ok=True)
    try:
        answer = identify(photo)
    except AuditError:
        log.exception("scan %s: Grok failed", scan_id)
        raise ApiError(502, "grok_failed", MSG_GROK_DOWN) from None
    if answer is None:
        return None
    card = {"id": scan_id, "serial": scan_id[:4].upper(), "createdAt": time.time(), **answer}
    (scan_dir / "card.json").write_text(json.dumps(card))
    return card


# ---- app -------------------------------------------------------------------------------


@asynccontextmanager
async def lifespan(current_app: FastAPI):
    global _active
    recover_jobs()
    _active = 0
    executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="bingle-job")
    current_app.state.executor = executor
    try:
        yield
    finally:
        await asyncio.to_thread(executor.shutdown, cancel_futures=True)


API_DESCRIPTION = """
**Bingle Vision** recognises interactions with objects in security camera footage.

Send a clip and Bingle returns structured events:

1. **Action** · VideoMAE (Kinetics-400) scores every 2-second window for *opening present* and *unboxing*.
2. **Object** · Grok vision inspects the frames after the strongest window and returns the item, a value tier from COMMON to MYTHIC, the suspect and a bounding box.
3. **Tracking** · Grounding DINO finds the suspect, the item and the gift boxes in every frame and links them into tracks.

Use `mode=night` for infrared cameras. Value tiers map to alert priority: MYTHIC triggers a full alarm.
"""

TAGS = [
    {"name": "Bingle Vision API v1", "description": "The stable product API: analyze footage, read incident events, fetch evidence and tracks, rate photos. "
                                                    "Send `Authorization: Bearer <key>` when the server has API keys configured."},
    {"name": "Video analysis", "description": "Upload footage, poll the job, fetch the verdict, evidence frame and tracks."},
    {"name": "Photo analysis", "description": "Rate a single photo of an opened gift."},
    {"name": "System", "description": "Service health and limits."},
]
VIDEO_BODY = {"requestBody": {"required": True, "content": {
    "application/octet-stream": {"schema": {"type": "string", "format": "binary"}},
    "video/mp4": {"schema": {"type": "string", "format": "binary"}},
}}}
PHOTO_BODY = {"requestBody": {"required": True, "content": {
    "image/jpeg": {"schema": {"type": "string", "format": "binary"}},
    "image/png": {"schema": {"type": "string", "format": "binary"}},
}}}

app = FastAPI(title="Bingle Vision API", version="1.0.0", description=API_DESCRIPTION,
              openapi_tags=TAGS, lifespan=lifespan)


@app.exception_handler(ApiError)
async def api_error_handler(_request: Request, exc: ApiError):
    return JSONResponse({"error": exc.message, "code": exc.code}, status_code=exc.status)


@app.exception_handler(Exception)
async def unhandled_handler(_request: Request, exc: Exception):
    log.error("unhandled error", exc_info=exc)
    return JSONResponse({"error": "Something went wrong. Please try again.", "code": "server_error"}, status_code=500)


def check_origin(request: Request) -> None:
    """Block cross-site uploads, but allow the local Vite dev proxy (localhost origins)."""
    origin = request.headers.get("origin")
    if not origin:
        return
    parts = urlsplit(origin)
    if parts.netloc.casefold() == request.headers.get("host", "").casefold():
        return
    if parts.hostname in ("localhost", "127.0.0.1", "::1"):
        return
    raise ApiError(403, "wrong_origin", "Open Bingle directly to upload.")


@app.get("/api/health", tags=["System"], summary="Service health and upload limits")
async def health():
    return {"ok": True, "maxBytes": MAX_BYTES, "maxSeconds": MAX_SECONDS}


@app.post("/api/audits", status_code=202, tags=["Video analysis"], openapi_extra=VIDEO_BODY,
          summary="Analyse a camera clip",
          description="Upload an MP4, MOV or WebM clip (raw bytes, up to 128 MB and two minutes). "
                      "Returns a job id; poll `GET /api/audits/{job_id}` until `complete`. "
                      "Optional header `X-Bingle-Title` names the camera.")
async def create_audit(request: Request, mode: str = "day"):
    job_id = await ingest_video(request, mode == "night")
    return {"id": job_id, "status": "queued"}


async def ingest_video(request: Request, night: bool, callback_url: str | None = None) -> str:
    """Stream an uploaded clip to disk and queue it. Returns the job id."""
    # Cheap checks first, before taking a slot.
    check_origin(request)
    media_type = request.headers.get("content-type", "application/octet-stream").split(";", 1)[0].strip().lower()
    if not (media_type.startswith("video/") or media_type == "application/octet-stream"):
        raise ApiError(415, "wrong_media_type", MSG_INVALID_VIDEO)
    declared = request.headers.get("content-length")
    if declared is not None:
        try:
            declared_size = int(declared)
        except ValueError:
            raise ApiError(400, "bad_request", "Invalid Content-Length.") from None
        if declared_size > MAX_BYTES:
            raise ApiError(413, "too_large", "That video is larger than 128 MB.")
        if declared_size <= 0:
            raise ApiError(400, "empty_upload", "The upload was empty.")

    if not _reserve_slot():
        raise ApiError(503, "busy", "The server is busy right now. Please try again in a minute.")

    job_id = str(uuid.uuid4())
    job_dir = JOB_DIR / job_id
    submitted = False
    try:
        job_dir.mkdir(parents=True)
        total = 0
        async with asyncio.timeout(UPLOAD_TIMEOUT):
            with (job_dir / "upload.bin").open("wb") as out:
                async for chunk in request.stream():
                    total += len(chunk)
                    if total > MAX_BYTES:
                        raise ApiError(413, "too_large", "That video is larger than 128 MB.")
                    out.write(chunk)
        if total == 0:
            raise ApiError(400, "empty_upload", "The upload was empty.")

        (job_dir / "meta.json").write_text(json.dumps({
            "title": clean_title(request.headers.get("x-bingle-title")),
            "createdAt": time.time(),
            "mode": "night" if night else "day",
            "callbackUrl": callback_url,
        }))
        write_status(job_id, "queued")
        request.app.state.executor.submit(run_job, job_id, night)  # run_job releases the slot
        submitted = True
        return job_id
    except ClientDisconnect:
        log.info("upload %s: client disconnected", job_id)
        raise ApiError(400, "upload_aborted", "The upload was interrupted.") from None
    except TimeoutError:
        raise ApiError(408, "upload_timeout", "The upload timed out. Please try again.") from None
    finally:
        if not submitted:  # includes cancellation on disconnect
            shutil.rmtree(job_dir, ignore_errors=True)
            _release_slot()


@app.get("/api/audits", tags=["Video analysis"], summary="List completed analyses, newest first")
def list_audits():
    """Completed audits, newest first, with just enough of each result for the loot pool."""
    items = []
    for entry in JOB_DIR.iterdir() if JOB_DIR.is_dir() else ():
        try:
            if not entry.is_dir() or str(uuid.UUID(entry.name)) != entry.name:
                continue
            status = read_status(entry.name)
            if status is None or status["status"] != "complete":
                continue
            audit = json.loads((entry / "audit.json").read_text())
        except (OSError, ValueError):
            continue
        meta = read_meta(entry)
        reveal = audit.get("reveal") if isinstance(audit, dict) else None
        items.append({
            "id": entry.name,
            "title": meta.get("title") if isinstance(meta.get("title"), str) else DEFAULT_TITLE,
            "createdAt": _seconds(meta.get("createdAt")) or (entry / "status.json").stat().st_mtime,
            "duration": _seconds(audit.get("duration")),
            "reveal": {key: reveal.get(key) for key in ("time", "item", "rarity", "roast")}
            if isinstance(reveal, dict) else None,
        })
    items.sort(key=lambda item: item["createdAt"], reverse=True)
    return JSONResponse({"audits": items}, headers={"Cache-Control": "no-store"})


@app.get("/api/audits/{job_id}", tags=["Video analysis"],
         summary="Job status: queued, normalizing, detecting, identifying, tracking, complete or error")
async def get_audit(job_id: str):
    job_path(job_id)
    status = read_status(job_id)
    if status is None:
        raise ApiError(404, "not_found", "Audit not found.")
    body = {"id": job_id, "status": status["status"]}
    if status["status"] == "error":
        body["error"] = status.get("error") or MSG_FAILED
    return JSONResponse(body, headers={"Cache-Control": "no-store"})


@app.get("/api/audits/{job_id}/{filename}", tags=["Video analysis"],
         summary="Results: audit.json (verdict), tracks.json (per-frame boxes), reveal.jpg (evidence), clip.mp4")
async def get_audit_file(job_id: str, filename: str):
    directory = job_path(job_id)
    status = read_status(job_id)
    if filename not in FILE_ALLOWLIST or status is None or status["status"] != "complete":
        raise ApiError(404, "not_found", "File not found.")
    path = directory / filename
    if not path.is_file():
        raise ApiError(404, "not_found", "File not found.")
    # FileResponse handles Range requests.
    return FileResponse(path, media_type=FILE_ALLOWLIST[filename], headers={"Cache-Control": "private"})


@app.post("/api/scans", tags=["Photo analysis"], openapi_extra=PHOTO_BODY,
          summary="Rate a photo of an opened gift",
          description="Send one photo (raw bytes, up to 15 MB). Returns the item, value tier, roast and box.")
async def create_scan(request: Request):
    check_origin(request)
    media_type = request.headers.get("content-type", "application/octet-stream").split(";", 1)[0].strip().lower()
    if not (media_type.startswith("image/") or media_type == "application/octet-stream"):
        raise ApiError(415, "wrong_media_type", MSG_NO_PHOTO)
    if not _scan_slots.acquire(blocking=False):
        raise ApiError(503, "busy", "The scanner is busy. Try again in a few seconds.")
    scan_id = str(uuid.uuid4())
    scan_dir = SCAN_DIR / scan_id
    card = None
    try:
        scan_dir.mkdir(parents=True)
        total = 0
        async with asyncio.timeout(60):
            with (scan_dir / "upload.bin").open("wb") as out:
                async for chunk in request.stream():
                    total += len(chunk)
                    if total > MAX_PHOTO_BYTES:
                        raise ApiError(413, "too_large", "That photo is larger than 15 MB.")
                    out.write(chunk)
        if total == 0:
            raise ApiError(400, "empty_upload", "The upload was empty.")
        card = await asyncio.to_thread(process_scan, scan_id)
    except ClientDisconnect:
        raise ApiError(400, "upload_aborted", "The upload was interrupted.") from None
    except TimeoutError:
        raise ApiError(408, "upload_timeout", "The upload timed out. Please try again.") from None
    finally:
        _scan_slots.release()
        if card is None:
            shutil.rmtree(scan_dir, ignore_errors=True)
    return JSONResponse({"found": True, "card": card} if card else {"found": False})


@app.get("/api/scans", tags=["Photo analysis"], summary="List rated photos, newest first")
def list_scans():
    cards = []
    for entry in SCAN_DIR.iterdir() if SCAN_DIR.is_dir() else ():
        card = read_card(entry) if entry.is_dir() else None
        if card and card.get("id") == entry.name:
            cards.append(card)
    cards.sort(key=lambda card: card.get("createdAt") or 0, reverse=True)
    return JSONResponse({"cards": cards}, headers={"Cache-Control": "no-store"})


@app.get("/api/scans/{scan_id}/photo.jpg", tags=["Photo analysis"], summary="Evidence photo for a scan")
def get_scan_photo(scan_id: str):
    path = scan_path(scan_id) / "photo.jpg"
    if not path.is_file() or read_card(path.parent) is None:
        raise ApiError(404, "not_found", "Photo not found.")
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})


# ---- v1 product API ----------------------------------------------------------------------


def require_key(authorization: str | None = Header(default=None, description="Bearer <API key>")) -> None:
    if not API_KEYS:
        return
    token = authorization[7:].strip() if authorization and authorization.lower().startswith("bearer ") else None
    if token not in API_KEYS:
        raise ApiError(401, "unauthorized", "Missing or invalid API key.")


def links(analysis_id: str) -> dict:
    base = f"{V1_ANALYSES}/{analysis_id}"
    return {"status": base, "events": f"{base}/events", "evidence": f"{base}/evidence.jpg", "tracks": f"{base}/tracks"}


def completed_dir(analysis_id: str) -> Path:
    directory = job_path(analysis_id)
    status = read_status(analysis_id)
    if status is None:
        raise ApiError(404, "not_found", "Analysis not found.")
    if status["status"] == "error":
        raise ApiError(422, "analysis_failed", status.get("error") or MSG_FAILED)
    if status["status"] != "complete":
        raise ApiError(409, "not_ready", f"Analysis is still {status['status']}.")
    return directory


v1 = APIRouter(prefix="/api/v1", tags=["Bingle Vision API v1"], dependencies=[Depends(require_key)])


@v1.post("/analyze", openapi_extra=VIDEO_BODY, summary="Analyze camera footage",
         description="Upload a clip as raw bytes (MP4, MOV or WebM, up to 128 MB and two minutes). "
                     "`mode=night` tunes the pipeline for infrared cameras. With `wait=true` the call returns the "
                     "incident events when the analysis finishes (up to 5 minutes); otherwise it returns 202 with "
                     "links to poll. With `callback_url`, Bingle POSTs the events there when done.")
async def v1_analyze(request: Request, mode: Literal["day", "night"] = "day", wait: bool = False,
                     callback_url: str | None = None):
    try:
        callback = valid_callback(callback_url)
    except ValueError as exc:
        raise ApiError(400, "bad_callback", str(exc)) from None
    analysis_id = await ingest_video(request, mode == "night", callback)
    pending = {"id": analysis_id, "status": "queued", "links": links(analysis_id)}
    if not wait:
        return JSONResponse(pending, status_code=202)
    deadline = time.monotonic() + WAIT_TIMEOUT
    while time.monotonic() < deadline:
        status = read_status(analysis_id) or {}
        if status.get("status") == "complete":
            return build_events(JOB_DIR / analysis_id, analysis_id, V1_ANALYSES)
        if status.get("status") == "error":
            raise ApiError(422, "analysis_failed", status.get("error") or MSG_FAILED)
        await asyncio.sleep(1)
    return JSONResponse({**pending, "status": (read_status(analysis_id) or {}).get("status", "queued")}, status_code=202)


@v1.get("/analyses/{analysis_id}", summary="Analysis status and links")
async def v1_status(analysis_id: str):
    job_path(analysis_id)
    status = read_status(analysis_id)
    if status is None:
        raise ApiError(404, "not_found", "Analysis not found.")
    body = {"id": analysis_id, "status": status["status"], "links": links(analysis_id)}
    if status["status"] == "error":
        body["error"] = status.get("error") or MSG_FAILED
    return JSONResponse(body, headers={"Cache-Control": "no-store"})


@v1.get("/analyses/{analysis_id}/events", summary="Incident events with severity")
def v1_events(analysis_id: str):
    return build_events(completed_dir(analysis_id), analysis_id, V1_ANALYSES)


@v1.get("/analyses/{analysis_id}/evidence.jpg", summary="Annotated evidence frame",
        response_class=FileResponse)
def v1_evidence(analysis_id: str):
    path = completed_dir(analysis_id) / "evidence.jpg"
    if not path.is_file():
        raise ApiError(404, "no_evidence", "No item was identified, so there is no evidence frame.")
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private"})


@v1.get("/analyses/{analysis_id}/tracks", summary="Per-frame tracked boxes (suspect, item, gift boxes, wrapping paper)")
def v1_tracks(analysis_id: str):
    path = completed_dir(analysis_id) / "tracks.json"
    if not path.is_file():
        raise ApiError(404, "no_tracks", "No tracks for this analysis.")
    return FileResponse(path, media_type="application/json", headers={"Cache-Control": "private"})


@v1.post("/photo", openapi_extra=PHOTO_BODY, summary="Rate a photo of an opened gift")
async def v1_photo(request: Request):
    return await create_scan(request)


app.include_router(v1)


# Static app last so it never shadows /api routes. Skipped if the frontend isn't built.
if APP_DIST.is_dir():
    app.mount("/", StaticFiles(directory=APP_DIST, html=True), name="app")
