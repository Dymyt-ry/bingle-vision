<div align="center">

<img src="brand/logo-mark.svg" alt="Bingle" width="88">

# Bingle Vision

### Know what was opened, what was taken and who did it.

**Object-interaction recognition for security cameras.**<br>
Unwrap detection · object identification · value tiers · suspect attribution · frame-accurate tracking · one API.

![API](https://img.shields.io/badge/API-v1-5cc8dc?style=flat-square)
![Action model](https://img.shields.io/badge/action-VideoMAE--B%20K400-0b1020?style=flat-square)
![Vision](https://img.shields.io/badge/vision-Grok-0b1020?style=flat-square)
![Tracking](https://img.shields.io/badge/tracking-Grounding%20DINO-0b1020?style=flat-square)
![Night Mode](https://img.shields.io/badge/Night%20Mode-infrared-3fbf6b?style=flat-square)
![Pirate Tokens recovered](https://img.shields.io/badge/Pirate%20Tokens%20stolen-5%2F5%20detected-f5c542?style=flat-square)
![Genre](https://img.shields.io/badge/genre-satire-e5484d?style=flat-square)
![License](https://img.shields.io/badge/license-MIT-3d8bff?style=flat-square)

<img src="docs/media/bingle-nvr.gif" alt="Bingle NVR: four night-vision cameras. Grounding DINO tracks each animal and every gift box with IDs and confidence. A black cat in a pirate hat opens a present; the feed freezes, a gold box locks onto the coin labelled Pirate coin · MYTHIC, and the alarm reads PIRATE TOKEN STOLEN." width="100%">

<sub>Bingle NVR, the reference client. Live analysis replayed in sync with nine infrared cameras. <a href="docs/media/bingle-nvr.mp4">MP4</a></sub>

</div>

> [!WARNING]
> **This is satire.** Bingle Vision is a deadpan parody of enterprise AI surveillance, built in one day at Grok Build Prague (9 December 2026) and pitched with a completely straight face. The use case is a joke. The pipeline is not: every model, endpoint, box and alarm below actually runs. The honest version is in [Behind the deadpan](#behind-the-deadpan).

---

> **In this world, everyone is stealing my Pirate Token.**
>
> So every present is on camera. And every camera now understands what it sees.

Security cameras record everything and understand almost nothing. They tell you *something moved*. Bingle tells you **a gift box was opened at 03:00:14, the item inside was a Pirate Coin, it is worth a MYTHIC alarm, and the suspect is a black cat in a pirate hat.** Then it hands you the evidence.

## What one API call returns

<table>
<tr>
<td width="52%"><img src="docs/media/evidence-camera06.jpg" alt="Evidence frame: black cat in a pirate hat holding a gold coin under a Christmas tree, gold box on the coin labelled Pirate coin · MYTHIC, footer ALARM · Pirate coin · MYTHIC · CAMERA 06 · Window · Suspect: Black cat in a pirate hat"></td>
<td>

```json
{
  "camera": "CAMERA 06 · Window",
  "mode": "night",
  "severity": "alarm",
  "events": [
    { "type": "unwrap_detected",
      "t_start": 2.5, "t_end": 4.5 },
    { "type": "wrapping_torn",
      "t": 2.708, "score": 0.37 },
    { "type": "item_identified",
      "t": 4.75,
      "item": "Pirate coin",
      "tier": "MYTHIC",
      "severity": "alarm",
      "suspect": "Black cat in a pirate hat",
      "evidence": ".../evidence.jpg" }
  ]
}
```

</td>
</tr>
</table>

Real output, not a mock-up. The evidence frame is rendered by the API with the tracked box, tier and suspect burned in.

## Capabilities

| | |
|---|---|
| 🎁 **Unwrap detection** | Finds the exact two-second window in which a package is being opened. |
| 🔍 **Object identification** | Names what came out of the box. |
| 💎 **Value tiers** | `COMMON` → `UNCOMMON` → `RARE` → `EPIC` → `LEGENDARY` → `MYTHIC`, mapped straight to alert severity. |
| 🕵️ **Suspect attribution** | Describes who did it. People are reported only as `Human`. |
| 🎯 **Frame-accurate tracking** | Suspect, item, gift boxes and torn wrapping paper tracked at 5 fps with stable IDs. |
| 🌙 **Night Mode** | Tuned for infrared cameras, where colour disappears. |
| 🧾 **Evidence frames** | Report-ready JPEG for every incident. |
| 🔔 **Webhooks** | Your alarm system hears about it the moment the analysis completes. |
| 🔑 **API keys** | `Authorization: Bearer` on every v1 call. |
| 📱 **Photo rating** | Point a phone at a gift, get a verdict in about 15 seconds. |

## Architecture

```mermaid
flowchart LR
    CAM[Camera footage<br/>MP4 · MOV · WebM] --> ING[Ingest<br/>FFmpeg · H.264]
    ING --> ACT[Action<br/>VideoMAE-B · K400<br/>2 s windows]
    ACT -->|unwrap window| OBJ[Object<br/>Grok vision<br/>item · tier · suspect]
    OBJ --> TRK[Track<br/>Grounding DINO<br/>open vocabulary · 5 fps]
    TRK --> EVT[Events<br/>severity · evidence]
    EVT --> API[(Bingle Vision API v1)]
    EVT --> HOOK[Webhook]
    API --> NVR[Bingle NVR]
    API --> CLI[bingle CLI]
```

**A cascade, by design.** The cheap action model watches every second of every camera. The vision model only wakes up when something is being opened. The open-vocabulary detector then grounds exactly what the vision model named, so the boxes follow the real objects frame by frame.

| Stage | Model | What it does |
|---|---|---|
| Action | [VideoMAE-Base, Kinetics-400](https://huggingface.co/MCG-NJU/videomae-base-finetuned-kinetics) | Scores 16-frame, 2-second windows at a 0.5 s stride for *opening present* and *unboxing* |
| Object | Grok vision (`grok-4.7-low-fast`) | Picks the clearest frame, names the item, assigns the tier, describes the suspect, draws a box |
| Track | [Grounding DINO tiny](https://huggingface.co/IDEA-Research/grounding-dino-tiny) | Finds the suspect, the item, gift boxes and torn wrapping paper in every frame and links them into tracks |

## Value tiers are alert priority

| Tier | Typical items | Severity | Response |
|---|---|---|---|
| `COMMON` | socks, candles, plush toys | `logged` | Logged |
| `UNCOMMON` · `RARE` | headphones, sneakers | `notify` | Notify the owner |
| `EPIC` · `LEGENDARY` | laptops, consoles | `urgent` | Notify immediately |
| **`MYTHIC`** | **Pirate Token** | **`alarm`** | **Siren, freeze frame, voice announcement** |

## Benchmarks

| Metric | Result |
|---|---|
| Pirate Token thefts detected and rated `MYTHIC` (Night Mode) | **5 / 5** |
| Camera clips analysed end to end | **21** |
| Peak unwrap confidence on real footage | **0.701** |
| Coin tracking confidence on infrared footage | **0.62 – 0.88** |
| Full pipeline, 8 s clip, ingest → webhook | **82 s** on a MacBook Air M4 |
| Photo → verdict | **≈ 15 s** |

## Quickstart

Requirements: macOS or Linux, Python 3.12, Node.js 22.12+, FFmpeg, and a signed-in [`cursor-agent`](https://cursor.com/cli) CLI for the Grok vision stage.

```sh
# models and API
python3.12 -m venv ml/.venv
ml/.venv/bin/python -m pip install -r ml/requirements.txt

# local TLS so phone browsers allow the camera
mkdir -p ml/.certs && openssl req -x509 -newkey rsa:2048 -nodes -days 30 \
  -keyout ml/.certs/key.pem -out ml/.certs/cert.pem -subj "/CN=bingle.local" \
  -addext "subjectAltName=IP:127.0.0.1,DNS:localhost"

# start the API
BINGLE_API_KEYS=my-key ml/.venv/bin/python -m uvicorn service:app --app-dir ml \
  --host 0.0.0.0 --port 4181 --ssl-keyfile ml/.certs/key.pem --ssl-certfile ml/.certs/cert.pem

# start the NVR client
npm --prefix app ci && npm --prefix app run dev -- --host 127.0.0.1 --port 4190
```

- NVR wall: <http://127.0.0.1:4190> (click once to enable the siren and voice alerts)
- Interactive API docs: <http://127.0.0.1:4190/docs>
- Phone scanner: <http://127.0.0.1:4190/scan.html>

The first run downloads the VideoMAE and Grounding DINO checkpoints from Hugging Face.

## Use it

### CLI

```console
$ python ml/bingle_cli.py --key my-key analyze camera06.mp4 --night --camera "CAMERA 06 · Window"
analysis d59ff09a-…  camera CAMERA 06 · Window  mode night  severity ALARM
  UNWRAP    2.50-4.50 s  score 0.027  (videomae-base-k400)
  TORN      2.71 s       score 0.370  (grounding-dino-tiny)
  ALARM     4.75 s  Pirate coin · MYTHIC · Black cat in a pirate hat
  evidence saved to camera06-evidence.jpg
```

### HTTP

```sh
curl -k -X POST "https://localhost:4181/api/v1/analyze?mode=night&wait=true" \
  -H "Authorization: Bearer my-key" \
  -H "Content-Type: application/octet-stream" \
  --data-binary @camera06.mp4
```

### Webhooks

```sh
curl -k -X POST "https://localhost:4181/api/v1/analyze?mode=night&callback_url=https://alarm.example.com/bingle" \
  -H "Authorization: Bearer my-key" --data-binary @camera06.mp4
```

Bingle POSTs the event body to your URL with `X-Bingle-Event: analysis.complete`.

## API reference

| Method | Path | |
|---|---|---|
| `POST` | `/api/v1/analyze` | Analyze footage. `mode=day\|night`, `wait=true` for a single blocking call, `callback_url` for a webhook |
| `GET` | `/api/v1/analyses/{id}` | Status: `queued → normalizing → detecting → identifying → tracking → complete` |
| `GET` | `/api/v1/analyses/{id}/events` | Incident events with severity |
| `GET` | `/api/v1/analyses/{id}/evidence.jpg` | Annotated evidence frame |
| `GET` | `/api/v1/analyses/{id}/tracks` | Per-frame tracked boxes |
| `POST` | `/api/v1/photo` | Rate a single photo |
| `GET` | `/api/health` | Health and limits |

<img src="docs/media/api-docs.png" alt="Interactive OpenAPI documentation for Bingle Vision API 1.0" width="100%">

## Clients

- **Bingle NVR** (`app/index.html`): a 2×2 surveillance wall in sequence mode across nine cameras. Unwrap score per feed, tracked boxes with IDs, live event log, activity graph, siren, voice announcements and a freeze frame on every `MYTHIC` incident.
- **Phone scanner** (`app/scan.html`): photograph a gift, get a loot card you can share.
- **`bingle` CLI** (`ml/bingle_cli.py`): analyze, fetch events and rate photos from a terminal. Standard library only.

## Repository

```
ml/service.py      Bingle Vision API (FastAPI): ingest, job queue, v1 API, webhooks
ml/audit.py        action stage (VideoMAE) and object stage (Grok vision)
ml/track.py        tracking stage (Grounding DINO)
ml/incidents.py    events, severity, evidence frames, webhook delivery
ml/scan.py         single-photo rating
ml/bingle_cli.py   command-line client
app/               Bingle NVR and phone scanner (TypeScript, Vite)
app/public/audits  analysed camera feeds for the NVR demo
```

## Roadmap

Live RTSP streams · ONVIF plug-in for existing NVRs · edge inference on the camera · on-prem appliance · fleet dashboard for retail and logistics · a Pirate Token that stays in its box.

## Behind the deadpan

The pitch never mentioned a limitation, because that was the joke. The fine print:

<details>
<summary><b>What the numbers actually mean</b></summary>

| Claim | Context |
|---|---|
| 5 / 5 Pirate Token thefts detected | Five clips we generated ourselves with Grok Imagine. No negative set, so no false-positive rate. |
| Night Mode | The action threshold drops from 0.18 to 0.02, tuned on the same clips it is shown on. |
| Unwrap detection | VideoMAE peaks at 0.70 on real stock footage. On the AI-generated animals it scores around 0.03: above chance for 400 classes, but weak. Grok does most of the work. |
| Coin tracking 0.62 – 0.88 | Real, and the part that holds up best. |
| The NVR wall | Replays finished analyses in sync with the video. A full analysis takes about 82 s per 8-second clip, so it is not real time. |

</details>

<details>
<summary><b>What didn't work</b></summary>

- **X-CLIP zero-shot** as the action model scored 0.92 to 0.93 on clips where nothing was being opened.
- **YOLO nano** saw "Clothing" and misread the animals, so tracking moved to Grounding DINO.
- **Grounding DINO** found nothing for `black cat` and everything for `a black cat`.
- **The vision model's own boxes** drifted off the coin, so the evidence frame uses the tracked box.

</details>

<details>
<summary><b>What it would take to make it real</b></summary>

A fine-tuned action model trained on real unboxing footage, a negative set (cooking, folding laundry, carrying boxes) with a false-positive rate per camera-hour, a local vision model instead of an API call, and live RTSP ingest. The cascade itself (a cheap model watches everything, the expensive one only wakes up when something happens) transfers directly to parcel tampering, porch theft or self-checkout fraud.

</details>

## License

Bingle Vision is released under the [MIT License](LICENSE).

Third-party components keep their own licenses:

| Component | License |
|---|---|
| [VideoMAE-Base, Kinetics-400](https://huggingface.co/MCG-NJU/videomae-base-finetuned-kinetics) weights (downloaded at first run) | CC BY-NC 4.0 |
| [Grounding DINO tiny](https://huggingface.co/IDEA-Research/grounding-dino-tiny) weights (downloaded at first run) | Apache 2.0 |
| Bungee and JetBrains Mono fonts (`app/public/brand`) | SIL Open Font License 1.1 |
| Grok vision | used through the xAI service under its terms |

---

<sub>Built at Grok Build Prague, 9 December 2026. The NVR feeds are AI-generated infrared test scenes (Grok Imagine), because nobody lets you film strangers’ living rooms at 3 a.m.; every detection, item, tier, suspect and box on screen is real model output. No animals were harmed, and no Pirate Token was recovered. Fonts: Bungee and JetBrains Mono (SIL OFL, see <code>app/public/brand</code>).</sub>

<div align="center"><b>Bingle Vision</b> · Every present is a loot box.</div>
