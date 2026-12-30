"""A hosted vision model, used instead of the four local passes when configured.

One request replaces YOLO-World, YOLOv8n, the colour pass and the CLIP gate. A
multimodal model names the materials, estimates how much of each is visible,
judges condition, and says whether the frame is a site at all — the counting and
condition questions the local passes cannot answer.

Set VLM_API_KEY (or GEMINI_API_KEY) to turn it on. Without a key, `configured()`
is False and `detect_materials` raises `AnalysisUnavailable`, which the route
turns into a 503. `AI_PROVIDER=local` disables the hosted path even when a key
exists; `VLM_MODEL` overrides the model id.

Everything here is stdlib plus Pillow: no new dependency for a provider that may
not be used. Failures return None and `last_error` explains why; the caller turns
that into a 503 rather than pretending the site is empty.
"""
import base64
import io
import json
import logging
import math
import os
import time
import urllib.error
import urllib.request

from PIL import Image, ImageOps

from app.core.catalog import CONDITION_PRICE, FULL_QTY, MATERIAL_META

# Default to the model that actually answers from this region. Gemini 4
# Hydrogen (gemini-4-hydrogen) returns 503 here, and gemini-3.8-flash needs more
# than the request timeout even at low thinking, so VLM_MODEL can opt into them
# but the out-of-the-box default stays on the fast Flash-Lite.
DEFAULT_MODEL = "gemini-3.5-flash-lite"
API_ROOT = "https://generativelanguage.googleapis.com/v1beta/models"

# A 1024px copy carries the material detail and keeps the request small.
MAX_SIDE = 1024

# Why the last call returned None. /api/analyze puts this in a 503 so the user
# sees "model unavailable" instead of an empty result that looks like a clean
# site. Reset by every call.
last_error = ""
TIMEOUT_S = float(os.getenv("VLM_TIMEOUT_S", "30"))
# One retry on a transient failure (429/5xx/network) is enough to ride out a
# blip without making a user wait twice as long: retries share TIMEOUT_S.
MAX_RETRIES = max(0, min(3, int(os.getenv("VLM_MAX_RETRIES", "1"))))
RETRY_BACKOFF_S = max(0.0, float(os.getenv("VLM_RETRY_BACKOFF_S", "0.5")))
RETRYABLE_STATUS = {429, 500, 502, 503, 504}
# Gemini 3.8 Flash thinks at "medium" by default, which blew past the request
# timeout on a single-photo classification. Low is enough to name materials and
# is quick; a model that rejects the field falls back on the retry below.
THINKING = (os.getenv("VLM_THINKING", "low") or "").strip().lower()

# A model that answers "brick" or "timber" still means one of the 16.
ALIASES = {
    "brick": "Bricks", "bricks": "Bricks", "clay brick": "Bricks",
    "timber": "Wood", "lumber": "Wood", "wood plank": "Wood", "plank": "Wood",
    "steel": "Metal", "iron": "Metal", "scrap": "Metal", "steel pipe": "Metal",
    "rebar": "Rebar", "reinforcement": "Rebar",
    "aluminum": "Aluminium", "aluminium": "Aluminium",
    "pvc pipe": "PVC Pipes", "pvc": "PVC Pipes", "plastic pipe": "PVC Pipes",
    "tile": "Tiles", "ceramic tile": "Tiles",
    "marble slab": "Marble", "granite": "Marble",
    "glass pane": "Glass", "window glass": "Glass",
    "gypsum board": "Gypsum", "drywall": "Gypsum",
    "rubble": "Concrete", "cement": "Concrete", "concrete block": "Concrete",
    "door": "Doors", "window": "Windows", "sand": "Sand", "gravel": "Sand",
}


def api_key():
    return (os.getenv("VLM_API_KEY") or os.getenv("GEMINI_API_KEY") or "").strip()


def model_id():
    return (os.getenv("VLM_MODEL") or DEFAULT_MODEL).strip()


def configured():
    # AI_PROVIDER=local is the escape hatch for an offline demo or a test run.
    return bool(api_key()) and os.getenv("AI_PROVIDER", "auto").strip().lower() != "local"


def _prompt():
    # The model is told the unit and scale for every material, so "about 40
    # bricks" comes back as a number in the same unit the catalog prices in.
    table = "\n".join(
        f"- {name}: priced per {m['unit']}, size read as {m['measure']}, "
        f"a full frame of it is roughly {FULL_QTY.get(name, 100)} {m['unit']}"
        for name, m in MATERIAL_META.items()
    )
    return f"""You are a demolition surveyor. Judge one site photo and list what is
worth salvaging. The only materials you may name:
{table}

Answer with JSON only, no prose and no markdown. List the materials first and
only then decide whether the frame is a site:
{{
  "materials": [
    {{
      "material": "<one name from the list above, spelled exactly>",
      "quantity": <number in that material's unit, estimated from what is visible>,
      "condition": "Excellent" | "Good" | "Fair" | "Poor",
      "confidence": <0 to 1>,
      "bbox": [x1, y1, x2, y2] or null,
      "note": "<at most 8 words>"
    }}
  ],
  "is_construction_site": true or false,
  "not_construction": [{{"label": "<thing you saw>", "confidence": <0 to 1>}}]
}}

Rules:
- bbox is normalised 0 to 1, [left, top, right, bottom], around the pile itself.
- Quantity is an estimate for what is visible. Do not invent a truckload.
- Judge the material, not the place. A slab on a ledge, a board on a balcony or
  a pile in a yard is still salvageable; where it sits does not disqualify it.
- One board, slab or panel that fills the frame is a valid entry. Name the object
  that fills the photo and price it in its own unit.
- Only say is_construction_site false for a bedroom, living room, person, pet or
  food with no building material in frame. When it is false, return an empty
  materials list.
- List at most 6 materials. Fewer, confident entries beat a long guess.
- Only list material you can actually see, never what a site usually contains."""


def _ask(image_b64):
    # One POST, key in a header rather than the query string so it cannot end
    # up in a proxy access log.
    body = {
        "contents": [{
            "parts": [
                {"text": _prompt()},
                {"inline_data": {"mime_type": "image/jpeg", "data": image_b64}},
            ]
        }],
        "generationConfig": {
            "temperature": 0,
            "responseMimeType": "application/json",
            "maxOutputTokens": 1024,
        },
    }
    if THINKING and THINKING != "default":
        body["generationConfig"]["thinkingConfig"] = {"thinkingLevel": THINKING}
    req = urllib.request.Request(
        f"{API_ROOT}/{model_id()}:generateContent",
        data=json.dumps(body).encode(),
        method="POST",
        headers={"Content-Type": "application/json", "x-goog-api-key": api_key()},
    )
    # One deadline for the whole call, retries included, so a retry cannot
    # double the time a user waits or a worker is occupied.
    deadline = time.monotonic() + TIMEOUT_S
    attempts = 1 + MAX_RETRIES
    last_exc = None
    for attempt in range(attempts):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        try:
            with urllib.request.urlopen(req, timeout=remaining) as resp:
                return json.loads(resp.read().decode())
        except urllib.error.HTTPError as e:
            last_exc = e
            if e.code not in RETRYABLE_STATUS or attempt == attempts - 1:
                raise
        except (json.JSONDecodeError, urllib.error.URLError, TimeoutError, OSError) as e:
            last_exc = e
            if attempt == attempts - 1:
                raise
        pause = min(RETRY_BACKOFF_S * (attempt + 1), max(0.0, deadline - time.monotonic()))
        if pause > 0:
            time.sleep(pause)
    raise last_exc or TimeoutError("vision request deadline reached")


def _answer_text(payload):
    for cand in payload.get("candidates") or []:
        for part in (cand.get("content") or {}).get("parts") or []:
            if isinstance(part.get("text"), str):
                return part["text"]
    return ""


def _material(raw):
    if not isinstance(raw, str):
        return None
    want = raw.strip().lower()
    for known in MATERIAL_META:
        if known.lower() == want:
            return known
    return ALIASES.get(want)


def _bbox(raw):
    # Anything that is not four numbers inside the frame is discarded: the
    # browser crops with these, and a bad box shows the wrong object.
    if not isinstance(raw, (list, tuple)) or len(raw) != 4:
        return None
    try:
        x1, y1, x2, y2 = (float(v) for v in raw)
    except (TypeError, ValueError):
        return None
    if not all(0.0 <= v <= 1.0 for v in (x1, y1, x2, y2)):
        return None
    if x2 - x1 < 0.01 or y2 - y1 < 0.01:
        return None
    return [round(x1, 4), round(y1, 4), round(x2, 4), round(y2, 4)]


def _quantity(name, raw):
    # Guesses are clamped to the same "whole frame" ceiling the local pipeline
    # uses, so a hallucinated 90,000 sq ft of marble cannot become a listing.
    try:
        q = float(raw)
    except (TypeError, ValueError):
        q = 0.0
    # "nan" would survive <= 0 and min() and serialize as invalid JSON
    if not math.isfinite(q) or q <= 0:
        return None
    ceiling = FULL_QTY.get(name, 100)
    q = min(q, ceiling)
    return int(round(q)) if MATERIAL_META[name]["measure"] in ("pieces", "weight") else round(q, 1)


def _confidence(raw, default=0.5):
    try:
        c = float(raw if raw is not None else default)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(c):
        return default
    return min(max(c, 0.05), 1.0)


def _shape(answer):
    """Turn the model's JSON into the list /api/analyze already returns."""
    if not isinstance(answer, dict):
        answer = {}
    raw_materials = answer.get("materials")
    best = {}
    for item in raw_materials or []:
        if not isinstance(item, dict):
            continue
        name = _material(item.get("material"))
        if name is None:
            continue
        qty = _quantity(name, item.get("quantity"))
        if qty is None:
            continue
        conf = _confidence(item.get("confidence"))
        condition = item.get("condition") if item.get("condition") in CONDITION_PRICE else "Good"
        note = item.get("note") if isinstance(item.get("note"), str) else ""
        candidate = {
            "material": name,
            "quantity": qty,
            "unit": MATERIAL_META[name]["unit"],
            "mode": MATERIAL_META[name]["measure"],
            "condition": condition,
            "confidence": round(conf, 2),
            "suggested_price_per_unit": round(
                MATERIAL_META[name]["price"] * CONDITION_PRICE[condition]
            ),
            "price_by_condition": {
                c: round(MATERIAL_META[name]["price"] * mult)
                for c, mult in CONDITION_PRICE.items()
            },
            "bbox": _bbox(item.get("bbox")),
            "source": f"vlm ({note[:40]})" if note else "vlm",
        }
        # one entry per material: the most confident box wins, and a boxed hit
        # beats an unboxed one at the same confidence
        current = best.get(name)
        if current is None or (conf, candidate["bbox"] is not None) > (
            current["confidence"], current["bbox"] is not None
        ):
            best[name] = candidate

    dets = sorted(best.values(), key=lambda d: -d["confidence"])
    if dets:
        total = sum(d["confidence"] for d in dets) or 1.0
        shares = [round(d["confidence"] / total * 100) for d in dets]
        shares[0] += 100 - sum(shares)
        for d, s in zip(dets, shares):
            d["share"] = s

    others = []
    for item in answer.get("not_construction") or []:
        if not isinstance(item, dict) or not isinstance(item.get("label"), str):
            continue
        others.append({"label": item["label"][:40],
                       "confidence": round(_confidence(item.get("confidence")), 2)})

    # A household frame must never leave publishable detections behind: if the
    # model says it is not a site, drop what it named instead of trusting the
    # UI to hide it.
    declared_site = answer.get("is_construction_site")
    dropped = 0
    if declared_site is False and dets:
        dropped = len(dets)
        dets = []

    # A frame with no material is not a site, whatever the field says.
    is_site = declared_site is not False and bool(dets)
    checked = len([m for m in raw_materials or [] if isinstance(m, dict)]) + len(others)
    return {
        "dets": dets,
        "others": others,
        "is_site": is_site,
        "verification": {
            "checked": checked,
            "rejected": len(others) + dropped,
            "kept": len(dets),
        },
        "model": f"vlm:{model_id()}",
    }


def vlm_detect(raw):
    """Photo bytes in, the same shape the local pipeline returned — or None.

    None means "no key, no answer, or a bad answer": `last_error` says which,
    and vision.py turns that into an AnalysisUnavailable (503).
    """
    global last_error
    last_error = ""
    if not configured():
        last_error = "No API key configured (VLM_API_KEY / GEMINI_API_KEY)."
        return None
    try:
        img = ImageOps.exif_transpose(Image.open(io.BytesIO(raw))).convert("RGB")
        if max(img.size) > MAX_SIDE:
            img.thumbnail((MAX_SIDE, MAX_SIDE), Image.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=88)
        payload = _ask(base64.b64encode(buf.getvalue()).decode())
        answer = json.loads(_answer_text(payload) or "{}")
        return _shape(answer)
    except Exception as e:
        # There is no local fallback any more, so this is the whole story: the
        # caller turns it into a 503 rather than pretending the site is empty.
        last_error = f"{type(e).__name__}: {e}"
        logging.getLogger(__name__).warning("VLM unavailable: %s", last_error)
        return None
