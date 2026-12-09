"""Turn a finished analysis into incident events, an evidence frame and a webhook (Bingle).

The event list is the product surface: the same body is returned by
GET /api/v1/analyses/{id}/events and POSTed to the customer's callback URL.
"""
from __future__ import annotations

import json
import logging
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

from PIL import Image, ImageDraw, ImageFont

log = logging.getLogger("bingle.incidents")

SEVERITY = {
    "COMMON": "logged",
    "UNCOMMON": "notify",
    "RARE": "notify",
    "EPIC": "urgent",
    "LEGENDARY": "urgent",
    "MYTHIC": "alarm",
}
SEVERITY_ORDER = ["none", "logged", "notify", "urgent", "alarm"]
TIER_RGB = {
    "COMMON": (215, 221, 227),
    "UNCOMMON": (63, 191, 107),
    "RARE": (61, 139, 255),
    "EPIC": (168, 85, 247),
    "LEGENDARY": (245, 158, 11),
    "MYTHIC": (245, 197, 66),
}
WRAP_MIN_SCORE = 0.35
FONT_PATH = Path(__file__).resolve().parents[1] / "app/public/brand/JetBrainsMono.ttf"


def _read_json(path: Path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def wrap_torn(tracks: dict | None, selection: dict | None):
    """First confident sighting of torn wrapping paper at or after the unwrap window starts."""
    if not tracks:
        return None
    start = (selection or {}).get("start", 0.0) - 1.0
    for frame in tracks.get("frames", []):
        if frame["t"] < start:
            continue
        for det in frame["dets"]:
            if det["role"] == "paper" and det["score"] >= WRAP_MIN_SCORE:
                return {"t": frame["t"], "score": round(det["score"], 3), "box": det["box"]}
    return None


def build_events(job_dir: Path, analysis_id: str, url_prefix: str) -> dict:
    audit = _read_json(job_dir / "audit.json") or {}
    tracks = _read_json(job_dir / "tracks.json")
    meta = _read_json(job_dir / "meta.json") or {}
    selection = audit.get("selection")
    reveal = audit.get("reveal")
    events = []
    if selection:
        peak = max((w["score"] for w in audit.get("timeline", [])), default=0.0)
        events.append({"type": "unwrap_detected", "t_start": selection["start"], "t_end": selection["end"],
                       "score": round(peak, 3), "model": "videomae-base-k400"})
    torn = wrap_torn(tracks, selection)
    if torn:
        events.append({"type": "wrapping_torn", **torn, "model": "grounding-dino-tiny"})
    if reveal and reveal.get("item"):
        rarity = reveal.get("rarity")
        box = item_box(job_dir, reveal)
        events.append({
            "type": "item_identified",
            "t": reveal["time"],
            "item": reveal["item"],
            "tier": rarity,
            "severity": SEVERITY.get(rarity, "logged"),
            "suspect": reveal.get("suspect"),
            "box": [box["x"], box["y"], box["width"], box["height"]] if box else None,
            "evidence": f"{url_prefix}/{analysis_id}/evidence.jpg" if (job_dir / "evidence.jpg").is_file() else None,
            "model": "grok-4.7",
        })
    severity = max((e.get("severity", "none") for e in events), key=SEVERITY_ORDER.index, default="none")
    return {
        "analysis_id": analysis_id,
        "camera": meta.get("title"),
        "mode": meta.get("mode", "day"),
        "duration_s": audit.get("duration"),
        "severity": severity,
        "events": events,
    }


def tracked_item_box(tracks: dict | None, time: float):
    """The Grounding DINO item box nearest the reveal time, as a {x, y, width, height} dict."""
    best = None
    for frame in (tracks or {}).get("frames", []):
        for det in frame["dets"]:
            if det["role"] == "item" and abs(frame["t"] - time) <= 0.6:
                if best is None or abs(frame["t"] - time) < best[0]:
                    best = (abs(frame["t"] - time), det["box"])
    if best is None:
        return None
    x, y, w, h = best[1]
    return {"x": x, "y": y, "width": w, "height": h}


def item_box(job_dir: Path, reveal: dict):
    """Prefer the tracked box (tight, frame-accurate); fall back to the vision model's box."""
    return tracked_item_box(_read_json(job_dir / "tracks.json"), reveal["time"]) or reveal.get("box")


def _font(size: int):
    try:
        return ImageFont.truetype(str(FONT_PATH), size)
    except OSError:
        return ImageFont.load_default()


def render_evidence(job_dir: Path, camera: str | None = None) -> bool:
    """Burn the box, item, tier and suspect into the reveal frame. Returns False when there is none."""
    audit = _read_json(job_dir / "audit.json") or {}
    reveal = audit.get("reveal")
    source = job_dir / "reveal.jpg"
    if not reveal or not reveal.get("item") or not source.is_file():
        return False
    rarity = reveal.get("rarity") or "COMMON"
    colour = TIER_RGB.get(rarity, TIER_RGB["COMMON"])
    with Image.open(source) as img:
        frame = img.convert("RGB")
    w, h = frame.size
    draw = ImageDraw.Draw(frame)
    small, big = _font(max(14, w // 60)), _font(max(18, w // 40))
    box = item_box(job_dir, reveal)
    if box:
        x1, y1 = box["x"] * w, box["y"] * h
        x2, y2 = x1 + box["width"] * w, y1 + box["height"] * h
        draw.rectangle([x1, y1, x2, y2], outline=colour, width=max(3, w // 300))
        label = f"{reveal['item']} · {rarity}"
        tw = draw.textlength(label, font=small)
        ty = max(0, y1 - small.size - 8)
        draw.rectangle([x1, ty, x1 + tw + 12, ty + small.size + 8], fill=colour)
        draw.text((x1 + 6, ty + 3), label, fill=(11, 12, 14), font=small)
    # Incident banner along the bottom, like a CCTV report still.
    band = big.size + small.size + 24
    draw.rectangle([0, h - band, w, h], fill=(11, 16, 20))
    title = f"{SEVERITY.get(rarity, 'logged').upper()} · {reveal['item']} · {rarity}"
    draw.text((12, h - band + 6), title, fill=colour, font=big)
    meta_line = " · ".join(x for x in [camera, f"Suspect: {reveal.get('suspect') or 'unknown'}",
                                       f"t = {reveal['time']:.2f} s", "Bingle Vision"] if x)
    draw.text((12, h - small.size - 10), meta_line, fill=(213, 222, 229), font=small)
    tmp = job_dir / ".evidence.tmp.jpg"
    frame.save(tmp, "JPEG", quality=90)
    tmp.replace(job_dir / "evidence.jpg")
    return True


def valid_callback(url: str | None) -> str | None:
    if not url:
        return None
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc or len(url) > 2000:
        raise ValueError("callback_url must be an http(s) URL")
    return url


def send_webhook(url: str, body: dict) -> dict:
    """POST the incident body; returns a delivery record for meta.json. Never raises."""
    request = urllib.request.Request(
        url, data=json.dumps(body).encode(), method="POST",
        headers={"Content-Type": "application/json", "User-Agent": "BingleVision/1.0",
                 "X-Bingle-Event": "analysis.complete"})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return {"url": url, "status": response.status}
    except urllib.error.HTTPError as exc:
        return {"url": url, "status": exc.code}
    except (urllib.error.URLError, OSError, ValueError) as exc:
        log.warning("webhook to %s failed: %s", url, exc)
        return {"url": url, "error": str(exc)[:200]}
