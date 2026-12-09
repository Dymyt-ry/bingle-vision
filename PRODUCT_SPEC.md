# Bingle Vision · Product spec and feature lock

> **FEATURE LOCK · 9. 12. 2026 · všechno ✅ shipped a otestované ve 14:00.** Tohle je finální rozsah produktu pro pitch v 17:00. Co tu není, nepřibude. Všechny funkce v tomto souboru běží a jsou otestované přes curl, CLI a webhook. Pitch deck a video můžou počítat se vším v tomto souboru. NVR stěna (`app/index.html`) je vizuálně zmražená: vzhled, kamery, časování krádeží (≈14 s, 20 s, 28 s) a verdikty se už nemění.

## One line

**Bingle Vision is an object-interaction recognition API for security cameras.** Send footage, get back structured incidents: *something was opened, this is what it was, this is how valuable it is, this is who did it, and here is the evidence.*

## What the customer gets

| Capability | What it means | Status |
|---|---|---|
| Unwrap detection | Finds the moment a package or gift is being opened | ✅ shipped |
| Object identification | Names the item that came out | ✅ shipped |
| Value tier | COMMON → UNCOMMON → RARE → EPIC → LEGENDARY → MYTHIC | ✅ shipped |
| Suspect attribution | Describes who opened it (“Black cat in a pirate hat”, people only as “Human”) | ✅ shipped |
| Object tracking | Suspect, item and gift boxes tracked frame by frame with IDs and confidence | ✅ shipped |
| Night Mode | Tuned for infrared cameras (`mode=night`) | ✅ shipped |
| Photo rating | Rate a single photo of an opened gift from a phone | ✅ shipped |
| Live surveillance wall | 2×2 NVR client with overlays, siren and voice alarm | ✅ shipped |
| **Incident events API** | One normalized list of events per analysis, each with a severity | ✅ shipped |
| **One-call analyze** | Upload and get the full result in a single request (`wait=true`) | ✅ shipped |
| **Webhooks** | Bingle POSTs the incident to your URL when analysis finishes | ✅ shipped |
| **Annotated evidence frame** | JPEG with the box, item, tier and suspect burned in, ready for a report | ✅ shipped |
| **Wrap-state confirmation** | Second unwrap signal: Grounding DINO sees torn wrapping paper appear | ✅ shipped |
| **API keys** | `Authorization: Bearer <key>` when keys are configured | ✅ shipped |
| **CLI** | `bingle analyze clip.mp4 --night` prints the incidents | ✅ shipped |

## Architecture

```
            ┌──────────── Bingle Vision API (FastAPI, Python 3.12) ────────────┐
 camera     │                                                                   │
 footage ──►│ 1. Ingest     FFmpeg: validate, normalize to H.264, ≤1280 px      │
 (MP4/MOV/  │ 2. Action     VideoMAE-Base (Kinetics-400): score every 2 s        │
  WebM)     │               window for "opening present" + "unboxing"           │
            │ 3. Object     Grok vision: 5 frames after the strongest window →  │
            │               item, tier, suspect, bounding box, roast            │
            │ 4. Track      Grounding DINO (open vocabulary): suspect, item,    │
            │               gift boxes and torn wrapping paper in every frame   │
            │               (5 fps) → tracks with IDs                           │
            │ 5. Events     normalize into incidents with severity,             │
            │               render evidence frame, fire webhook                 │
            └──────────────┬───────────────────────────────┬──────────────────┘
                           │ JSON + evidence                │ webhook
                ┌──────────▼──────────┐          ┌──────────▼──────────┐
                │ Bingle NVR wall     │          │ customer system     │
                │ (TypeScript, Vite)  │          │ alarm, Slack, VMS   │
                │ phone scanner       │          └─────────────────────┘
                └─────────────────────┘
```

**Why a cascade:** the cheap action model watches every second of every camera. The expensive vision model only wakes up when something is being opened. The open-vocabulary detector then grounds exactly what the vision model named, so the boxes follow the real objects.

## Models

| Stage | Model | Role | Runs on |
|---|---|---|---|
| Action | **VideoMAE-Base**, fine-tuned on Kinetics-400 (`MCG-NJU/videomae-base-finetuned-kinetics`) | Scores 16-frame, 2-second windows at a 0.5 s stride for *opening present* + *unboxing* | Apple MPS / CPU, local |
| Object + value + suspect | **Grok vision** (`grok-4.7-low-fast`) | Picks the clearest frame, names the item, assigns the tier, describes the suspect, returns a box | xAI, via `cursor-agent` |
| Tracking + wrap state | **Grounding DINO tiny** (`IDEA-Research/grounding-dino-tiny`) | Open-vocabulary detection of the suspect, the item, gift boxes and torn wrapping paper, linked into tracks | Apple MPS / CPU, local |

**Night Mode** (`mode=night`): action threshold 0.02 instead of 0.18, five candidate frames spread to the end of the clip, and an infrared hint for the vision model (colour disappears, so it judges objects by shape and markings).

## Value tiers → severity

| Tier | Examples | Severity | Response |
|---|---|---|---|
| COMMON | socks, candles, plush toys, rubber ducks | `logged` | Logged |
| UNCOMMON / RARE | headphones, sneakers | `notify` | Notify owner |
| EPIC / LEGENDARY | laptops, consoles | `urgent` | Notify immediately |
| **MYTHIC** | **Pirate Token**, gold coin | **`alarm`** | **Siren, freeze frame, voice announcement** |

## API

Base: `https://<host>:4181`. Interactive docs: **`/docs`** (OpenAPI 3.1, “Bingle Vision API 1.0”).

| Method | Path | What it does | Status |
|---|---|---|---|
| POST | `/api/v1/analyze?mode=night&wait=true&callback_url=…` | Upload a clip (raw bytes). With `wait=true` returns the full result when done; otherwise returns a job id | ✅ |
| GET | `/api/v1/analyses/{id}` | Job status: queued → normalizing → detecting → identifying → tracking → complete | ✅ |
| GET | `/api/v1/analyses/{id}/events` | Normalized incident events with severity | ✅ |
| GET | `/api/v1/analyses/{id}/evidence.jpg` | Annotated evidence frame | ✅ |
| GET | `/api/v1/analyses/{id}/tracks` | Per-frame tracked boxes | ✅ |
| POST | `/api/v1/photo` | Rate a single photo | ✅ |
| GET | `/api/health` | Health and limits | ✅ |

The original endpoints (`/api/audits`, `/api/scans`, …) keep working.

**Auth:** if the server is started with `BINGLE_API_KEYS=key1,key2`, every `/api/v1` call needs `Authorization: Bearer <key>`. Without it (local demo) the API is open.

**Webhook:** with `callback_url`, Bingle POSTs the same body as `/events` to that URL when the analysis completes, with header `X-Bingle-Event: analysis.complete`.

### Event schema (what `/events` and the webhook return)

Real output, analysis `d59ff09a-50da-420d-b8c3-9e103fe47212` (camera 06, black cat, night mode):

```json
{
  "analysis_id": "d59ff09a-50da-420d-b8c3-9e103fe47212",
  "camera": "CAMERA 06 · Window",
  "mode": "night",
  "duration_s": 8.042,
  "severity": "alarm",
  "events": [
    { "type": "unwrap_detected", "t_start": 2.5, "t_end": 4.5, "score": 0.027, "model": "videomae-base-k400" },
    { "type": "wrapping_torn", "t": 2.708, "score": 0.37, "box": [0.4655, 0.7381, 0.085, 0.1102], "model": "grounding-dino-tiny" },
    { "type": "item_identified", "t": 4.75, "item": "Pirate coin", "tier": "MYTHIC", "severity": "alarm",
      "suspect": "Black cat in a pirate hat", "box": [0.4919, 0.6814, 0.0595, 0.1106],
      "evidence": "/api/v1/analyses/d59ff09a-50da-420d-b8c3-9e103fe47212/evidence.jpg", "model": "grok-4.7" }
  ]
}
```

The item box comes from the tracker at the reveal moment (frame-accurate), with the vision model's box as fallback. The evidence frame has that box, the tier and the suspect burned in.

### Using it

```sh
# one call, full result (export BINGLE_API_KEY first)
curl -k -X POST "https://localhost:4181/api/v1/analyze?mode=night&wait=true" \
  -H "Authorization: Bearer $BINGLE_API_KEY" \
  -H "Content-Type: application/octet-stream" --data-binary @camera06.mp4

# CLI (real output, 1 min 22 s)
python ml/bingle_cli.py --key bingle-demo-key analyze camera06.mp4 --night --camera "CAMERA 06 · Window"
# analysis d59ff09a-…  camera CAMERA 06 · Window  mode night  severity ALARM
#   UNWRAP    2.50-4.50 s  score 0.027  (videomae-base-k400)
#   TORN      2.71 s       score 0.370  (grounding-dino-tiny)
#   ALARM     4.75 s  Pirate coin · MYTHIC · Black cat in a pirate hat
#   evidence saved to camera06-evidence.jpg

# webhook: add --callback https://your.system/hook  → POST with X-Bingle-Event: analysis.complete
```

## Measured numbers (use these in the deck)

- **21** camera clips analysed end to end.
- **0.701** peak unwrap confidence on real footage (Mixkit 42070, Santa plush toy identified).
- **5 / 5** Pirate Token thefts detected and rated **MYTHIC** in Night Mode, each with a suspect and a box.
- Tracking: Grounding DINO finds the coin at **0.62–0.88** confidence on infrared footage.
- Full pipeline per 8 s clip (ingest → action → object → tracking → evidence → webhook): **82 s** on a MacBook Air M4, measured end to end through the API. Action stage alone: ≈ 13 s. Photo to verdict: **≈ 15 s**.
- **9** cameras on one wall, **1** laptop.

## Demo clients

- **Bingle NVR** (`app/index.html`, http://127.0.0.1:4190): 2×2 night-vision wall in sequence mode across 9 cameras. Overlays: unwrap score, tracked boxes with IDs, Grok verdict. Pirate Token theft → frame freezes, siren, Pirate Shop Access banner with sound, voice announcement, red flash. Click once for audio; reload right before showing it.
- **Phone scanner** (`app/scan.html`): photograph a gift, get a shareable loot card.

## Not in scope (do not promise)

Live RTSP streams, edge inference on cameras, ONVIF/VMS plug-ins, on-prem appliance, face recognition, fine-tuned models. These are roadmap (“Next”) only.

## Runbook (demo machine)

```sh
# backend (HTTPS, API key on)
BINGLE_API_KEYS=bingle-demo-key ml/.venv/bin/python -m uvicorn service:app --app-dir ml \
  --host 0.0.0.0 --port 4181 --ssl-keyfile ml/.certs/key.pem --ssl-certfile ml/.certs/cert.pem
# NVR wall + docs proxy
npm --prefix app run dev -- --host 127.0.0.1 --port 4190
```

- Wall: http://127.0.0.1:4190 (click once for audio, reload before showing)
- API docs: http://127.0.0.1:4190/docs (or https://localhost:4181/docs)

## Timeline

- 14:00 feature lock: every feature built and tested (curl, CLI, webhook, 401 without key)
- 15:45 code freeze: only bug fixes after this
- 16:00 final check of the wall and API
- 16:00–17:00 no code changes; pitch and video only
