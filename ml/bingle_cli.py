"""Bingle Vision command-line client. Standard library only.

  python ml/bingle_cli.py analyze CLIP.mp4 [--night] [--camera "CAMERA 06 · Window"]
  python ml/bingle_cli.py photo GIFT.jpg
  python ml/bingle_cli.py events ANALYSIS_ID

Options: --server https://localhost:4181 (or BINGLE_SERVER), --key KEY (or BINGLE_API_KEY).
The local server uses a self-signed certificate, so TLS verification is off for localhost.
"""
import argparse
import json
import mimetypes
import os
import ssl
import sys
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import quote, urlencode, urlsplit

SEVERITY_STYLE = {"alarm": "\033[1;31m", "urgent": "\033[1;35m", "notify": "\033[1;33m", "logged": "\033[2m"}
RESET = "\033[0m"


def context_for(server: str):
    host = urlsplit(server).hostname or ""
    if host in ("localhost", "127.0.0.1") or host.startswith("192.168.") or host.startswith("10."):
        return ssl._create_unverified_context()
    return None


def call(args, method: str, path: str, body: bytes | None = None, content_type: str | None = None,
         headers: dict | None = None, raw: bool = False):
    request = urllib.request.Request(args.server.rstrip("/") + path, data=body, method=method)
    if content_type:
        request.add_header("Content-Type", content_type)
    if args.key:
        request.add_header("Authorization", f"Bearer {args.key}")
    for name, value in (headers or {}).items():
        request.add_header(name, value)
    try:
        with urllib.request.urlopen(request, timeout=330, context=context_for(args.server)) as response:
            data = response.read()
            return data if raw else json.loads(data)
    except urllib.error.HTTPError as exc:
        try:
            message = json.loads(exc.read()).get("error", exc.reason)
        except ValueError:
            message = exc.reason
        sys.exit(f"bingle: {exc.code} {message}")
    except urllib.error.URLError as exc:
        sys.exit(f"bingle: cannot reach {args.server}: {exc.reason}")


def print_events(result: dict):
    colour = sys.stdout.isatty()
    print(f"analysis {result['analysis_id']}  camera {result.get('camera') or '-'}  mode {result.get('mode')}"
          f"  severity {result['severity'].upper()}")
    if not result["events"]:
        print("  no incidents")
    for event in result["events"]:
        if event["type"] == "unwrap_detected":
            line = f"  UNWRAP   {event['t_start']:5.2f}-{event['t_end']:.2f} s  score {event['score']:.3f}  ({event['model']})"
        elif event["type"] == "wrapping_torn":
            line = f"  TORN     {event['t']:5.2f} s       score {event['score']:.3f}  ({event['model']})"
        else:
            sev = event["severity"]
            text = f"  {sev.upper():8s} {event['t']:5.2f} s  {event['item']} · {event['tier']}"
            if event.get("suspect"):
                text += f" · {event['suspect']}"
            line = f"{SEVERITY_STYLE.get(sev, '')}{text}{RESET}" if colour else text
        print(line)


def cmd_analyze(args):
    clip = Path(args.file)
    params = {"mode": "night" if args.night else "day", "wait": "true"}
    if args.callback:
        params["callback_url"] = args.callback
    headers = {"X-Bingle-Title": quote(args.camera or clip.stem)}
    print(f"uploading {clip.name} ({clip.stat().st_size / 1e6:.1f} MB), waiting for the analysis…", file=sys.stderr)
    result = call(args, "POST", f"/api/v1/analyze?{urlencode(params)}", clip.read_bytes(),
                  "application/octet-stream", headers)
    if "events" not in result:
        print(f"still {result.get('status')}; poll {result['links']['status']}")
        return
    print_events(result)
    evidence = next((e.get("evidence") for e in result["events"] if e.get("evidence")), None)
    if evidence:
        out = clip.with_name(f"{clip.stem}-evidence.jpg")
        out.write_bytes(call(args, "GET", evidence, raw=True))
        print(f"  evidence saved to {out}")


def cmd_events(args):
    print_events(call(args, "GET", f"/api/v1/analyses/{quote(args.analysis_id)}/events"))


def cmd_photo(args):
    photo = Path(args.file)
    content_type = mimetypes.guess_type(photo.name)[0] or "application/octet-stream"
    result = call(args, "POST", "/api/v1/photo", photo.read_bytes(), content_type)
    if not result.get("found"):
        print("no gift visible")
        return
    card = result["card"]
    print(f"{card['rarity']} · {card['item']}\n  “{card['roast']}”")


def main(argv=None):
    p = argparse.ArgumentParser(prog="bingle", description="Bingle Vision API client")
    p.add_argument("--server", default=os.environ.get("BINGLE_SERVER", "https://localhost:4181"))
    p.add_argument("--key", default=os.environ.get("BINGLE_API_KEY"))
    sub = p.add_subparsers(dest="command", required=True)
    a = sub.add_parser("analyze", help="analyze a camera clip and print the incidents")
    a.add_argument("file")
    a.add_argument("--night", action="store_true", help="infrared camera footage")
    a.add_argument("--camera", help="camera name shown in events")
    a.add_argument("--callback", help="webhook URL to notify when done")
    a.set_defaults(run=cmd_analyze)
    e = sub.add_parser("events", help="print the events of a finished analysis")
    e.add_argument("analysis_id")
    e.set_defaults(run=cmd_events)
    ph = sub.add_parser("photo", help="rate a photo of an opened gift")
    ph.add_argument("file")
    ph.set_defaults(run=cmd_photo)
    args = p.parse_args(argv)
    args.run(args)


if __name__ == "__main__":
    main()
