"""Photo in, materials out — one hosted multimodal model.

There used to be four local passes here: YOLOv8n for everyday objects, YOLOE /
YOLO-World for the material prompts, a colour estimate, and a CLIP gate. They
pulled in torch, ultralytics, transformers and about 600 MB of weights, which
made the production image 2.43 GB — enough to fill Vercel's 10 GB Functions and
Images storage with four deployments.

The hosted model answers all of it in one request: what the material is, how
much of it is visible, its condition, and whether the frame is a building site
at all. So the passes are gone, and so is every dependency they needed. What
stays is the public surface main.py and the tests use:

    detect_materials(bytes) -> (dets, model, others, is_site, verification)
    provider_name()         -> "vlm:<model>" or "none"
    _last_debug             -> filled by detect_materials, for ?debug=1

A photo the model cannot read raises AnalysisUnavailable. Returning an empty
list instead would tell the user "clean site", which is a lie.
"""
import copy

from app.ai import vlm
from app.ai.cache import AnalysisCache

# filled by detect_materials, returned by /api/analyze with debug=1
_last_debug = {}

# Repeated uploads of the same bytes should not pay the hosted model twice.
_cache = AnalysisCache()


class AnalysisUnavailable(RuntimeError):
    """No engine could read the photo. The route turns this into a 503."""


def provider_name():
    # Which engine the next analyze uses, before a photo arrives. /api/health
    # shows this, so the shell can say "hosted AI" without guessing.
    if not vlm.configured():
        return "none"
    return f"vlm:{vlm.model_id()}"


def detect_materials(image_bytes):
    if not vlm.configured():
        raise AnalysisUnavailable(
            "No vision model configured. Set VLM_API_KEY (or GEMINI_API_KEY)."
        )

    _last_debug.clear()
    key = _cache.key(vlm.model_id(), image_bytes)
    cached = _cache.get(key)
    if cached is None:
        hosted = vlm.vlm_detect(image_bytes)
        if not hosted:
            raise AnalysisUnavailable(
                vlm.last_error or "The vision model did not answer. Try the photo again."
            )
        # Four is what the UI lists; anything beyond that is the model padding.
        result = (hosted["dets"][:4], hosted["model"], hosted["others"],
                  hosted["is_site"], hosted["verification"])
        # Store a copy so a caller mutating its result cannot poison the cache.
        _cache.put(key, copy.deepcopy(result))
    else:
        result = copy.deepcopy(cached)

    _last_debug["provider"] = result[1]
    _last_debug["verification"] = result[4]
    _last_debug["is_construction_site"] = result[3]
    return result
