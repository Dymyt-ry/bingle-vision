"""Ground and track the objects named in an audit across the whole clip (Bingle).

Usage: python ml/track.py AUDIT_DIR [AUDIT_DIR ...] [--fps 5] [--threshold 0.3]

Reads AUDIT_DIR/audit.json and AUDIT_DIR/clip.mp4. Grok's verdict names the suspect and
the item; Grounding DINO (open-vocabulary detection) finds them, plus gift boxes, in every
sampled frame. Detections are linked into tracks by box overlap and written to
AUDIT_DIR/tracks.json for the surveillance wall to draw.
"""
import argparse
import json
import re
import sys
from pathlib import Path

import av
import torch
from transformers import AutoModelForZeroShotObjectDetection, AutoProcessor

MODEL_ID = "IDEA-Research/grounding-dino-tiny"
SCHEMA_VERSION = 1
MAX_PER_ROLE = {"subject": 3, "item": 1, "gift": 2, "paper": 1}
LINK_IOU = 0.2


def subject_phrase(suspect):
    """'Raccoon holding gift wrap' -> 'raccoon'; 'Black cat in a pirate hat' -> 'black cat'."""
    if not suspect or suspect.strip().lower() == "human":
        return "a person" if suspect else "an animal"
    head = re.split(r"\s+(?:on|in|playing|holding|with|riding|wearing)\s+", suspect.strip(), maxsplit=1)[0].lower()
    # Grounding DINO matches noun phrases best with an article.
    return head if head.startswith(("a ", "an ", "the ")) else f"a {head}"


def item_phrase(item):
    if not item:
        return None
    lowered = item.lower()
    return "a gold coin" if "coin" in lowered else lowered


def build_queries(audit):
    reveal = audit.get("reveal") or {}
    # "paper" is the wrap-state signal: torn wrapping paper appears when a gift is opened.
    queries = {"subject": subject_phrase(reveal.get("suspect")), "gift": "a gift box",
               "paper": "torn wrapping paper"}
    item = item_phrase(reveal.get("item"))
    if item:
        queries["item"] = item
    return queries


def iou(a, b):
    ax2, ay2, bx2, by2 = a[0] + a[2], a[1] + a[3], b[0] + b[2], b[1] + b[3]
    w = max(0.0, min(ax2, bx2) - max(a[0], b[0]))
    h = max(0.0, min(ay2, by2) - max(a[1], b[1]))
    inter = w * h
    union = a[2] * a[3] + b[2] * b[3] - inter
    return inter / union if union > 0 else 0.0


def role_of(label, queries):
    label = label.strip().lower()
    for role, phrase in queries.items():
        if label and (label in phrase or phrase in label):
            return role
    return None


def detect(model, processor, device, image, queries, threshold):
    text = ". ".join(queries.values()) + "."
    inputs = processor(images=image, text=text, return_tensors="pt").to(device)
    with torch.no_grad():
        outputs = model(**inputs)
    result = processor.post_process_grounded_object_detection(
        outputs, inputs.input_ids, threshold=threshold, text_threshold=0.25,
        target_sizes=[image.size[::-1]])[0]
    width, height = image.size
    found = []
    for label, score, box in zip(result["text_labels"], result["scores"], result["boxes"]):
        role = role_of(label, queries)
        if role is None:
            continue
        x1, y1, x2, y2 = (float(v) for v in box)
        found.append({
            "role": role,
            "label": label.strip(),
            "score": round(float(score), 3),
            "box": [round(x1 / width, 4), round(y1 / height, 4),
                    round((x2 - x1) / width, 4), round((y2 - y1) / height, 4)],
        })
    kept = []
    for role, limit in MAX_PER_ROLE.items():
        ranked = sorted((d for d in found if d["role"] == role), key=lambda d: -d["score"])
        for det in ranked:
            # Drop near-duplicates of a stronger box for the same role.
            if all(iou(det["box"], k["box"]) < 0.6 for k in kept if k["role"] == role):
                kept.append(det)
            if sum(k["role"] == role for k in kept) >= limit:
                break
    return kept


def link_tracks(frames):
    """Greedy IoU linking per role; each detection gets a stable track id."""
    next_id = 1
    last = {}  # track id -> (role, box, frame index)
    for index, frame in enumerate(frames):
        for det in sorted(frame["dets"], key=lambda d: -d["score"]):
            best, best_iou = None, LINK_IOU
            for track_id, (role, box, seen) in last.items():
                if role != det["role"] or index - seen > 5:
                    continue
                overlap = iou(box, det["box"])
                if overlap > best_iou and not any(d.get("id") == track_id for d in frame["dets"]):
                    best, best_iou = track_id, overlap
            if best is None:
                best, next_id = next_id, next_id + 1
            det["id"] = best
            last[best] = (det["role"], det["box"], index)


def track_clip(audit_dir, model, processor, device, fps, threshold):
    audit = json.loads((audit_dir / "audit.json").read_text())
    queries = build_queries(audit)
    frames = []
    step = 1.0 / fps
    next_t = 0.0
    with av.open(str(audit_dir / "clip.mp4")) as container:
        for frame in container.decode(video=0):
            if frame.time is None or frame.time + 1e-6 < next_t:
                continue
            next_t = frame.time + step
            frames.append({"t": round(float(frame.time), 3),
                           "dets": detect(model, processor, device, frame.to_image(), queries, threshold)})
    link_tracks(frames)
    result = {"schemaVersion": SCHEMA_VERSION, "model": MODEL_ID, "fps": fps,
              "queries": queries, "frames": frames}
    out = audit_dir / "tracks.json"
    tmp = out.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(result, separators=(",", ":")))
    tmp.replace(out)
    return result


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("audit_dirs", type=Path, nargs="+")
    p.add_argument("--fps", type=float, default=5.0)
    p.add_argument("--threshold", type=float, default=0.3)
    args = p.parse_args(argv)
    device = "mps" if torch.backends.mps.is_available() else "cpu"
    processor = AutoProcessor.from_pretrained(MODEL_ID)
    model = AutoModelForZeroShotObjectDetection.from_pretrained(MODEL_ID).to(device).eval()
    for audit_dir in args.audit_dirs:
        result = track_clip(audit_dir, model, processor, device, args.fps, args.threshold)
        roles = {}
        for frame in result["frames"]:
            for det in frame["dets"]:
                roles[det["role"]] = roles.get(det["role"], 0) + 1
        print(f"track: {audit_dir.name} {len(result['frames'])} frames {result['queries']} {roles}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
