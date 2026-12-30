"""The hosted vision provider, tested without a network or a key.

The point of these tests is the part that can go wrong quietly: a model reply
with an unknown material, an absurd quantity, or a box outside the frame. Those
must become a clean detection list, never a wrong listing.
"""
import io
import json
import os
import unittest
import urllib.error
from unittest import mock

from app.ai import vlm


class TestParsing(unittest.TestCase):
    def test_known_material_becomes_a_detection(self):
        out = vlm._shape({
            "is_construction_site": True,
            "materials": [{
                "material": "Bricks", "quantity": 1200, "condition": "Good",
                "confidence": 0.82, "bbox": [0.1, 0.2, 0.6, 0.7], "note": "stack by gate",
            }],
        })
        det = out["dets"][0]
        self.assertEqual(det["material"], "Bricks")
        self.assertEqual(det["unit"], "pcs")
        self.assertEqual(det["bbox"], [0.1, 0.2, 0.6, 0.7])
        # Good pays 85% of the ₹6 base
        self.assertEqual(det["suggested_price_per_unit"], 5)
        self.assertEqual(out["verification"]["kept"], 1)
        self.assertTrue(out["is_site"])

    def test_unknown_material_is_dropped(self):
        out = vlm._shape({"is_construction_site": True,
                          "materials": [{"material": "Uranium", "quantity": 5}]})
        self.assertEqual(out["dets"], [])
        self.assertFalse(out["is_site"])

    def test_singular_word_is_mapped(self):
        out = vlm._shape({"is_construction_site": True,
                          "materials": [{"material": "timber", "quantity": 200}]})
        self.assertEqual(out["dets"][0]["material"], "Wood")

    def test_absurd_quantity_is_clamped_to_a_full_frame(self):
        out = vlm._shape({"is_construction_site": True,
                          "materials": [{"material": "Marble", "quantity": 90000}]})
        self.assertLessEqual(out["dets"][0]["quantity"], 400)

    def test_box_outside_the_frame_is_dropped(self):
        out = vlm._shape({"is_construction_site": True,
                          "materials": [{"material": "Metal", "quantity": 90,
                                         "bbox": [-0.2, 0.1, 1.4, 0.6]}]})
        self.assertIsNone(out["dets"][0]["bbox"])

    def test_inverted_box_is_dropped(self):
        self.assertIsNone(vlm._bbox([0.8, 0.8, 0.2, 0.2]))

    def test_household_answer_has_no_site(self):
        out = vlm._shape({
            "is_construction_site": False,
            "materials": [],
            "not_construction": [{"label": "bedsheet", "confidence": 0.9}],
        })
        self.assertEqual(out["dets"], [])
        self.assertFalse(out["is_site"])
        self.assertEqual(out["others"][0]["label"], "bedsheet")
        self.assertEqual(out["verification"]["rejected"], 1)

    def test_shares_add_to_one_hundred(self):
        out = vlm._shape({"is_construction_site": True, "materials": [
            {"material": "Wood", "quantity": 100, "confidence": 0.6},
            {"material": "Metal", "quantity": 50, "confidence": 0.3},
            {"material": "Glass", "quantity": 10, "confidence": 0.1},
        ]})
        self.assertEqual(sum(d["share"] for d in out["dets"]), 100)

    def test_same_material_twice_is_one_detection(self):
        out = vlm._shape({"is_construction_site": True, "materials": [
            {"material": "Wood", "quantity": 100, "confidence": 0.4},
            {"material": "Wood", "quantity": 300, "confidence": 0.8},
        ]})
        self.assertEqual(len(out["dets"]), 1)
        self.assertEqual(out["dets"][0]["confidence"], 0.8)


class TestReplyValidation(unittest.TestCase):
    def test_nan_quantity_is_dropped(self):
        # a "nan" string would pass <= 0 and min() and serialize as invalid JSON
        out = vlm._shape({"is_construction_site": True,
                          "materials": [{"material": "Wood", "quantity": "nan"}]})
        self.assertEqual(out["dets"], [])

    def test_infinite_quantity_is_dropped(self):
        out = vlm._shape({"is_construction_site": True,
                          "materials": [{"material": "Wood", "quantity": float("inf")}]})
        self.assertEqual(out["dets"], [])

    def test_nan_confidence_falls_back_to_default(self):
        out = vlm._shape({"is_construction_site": True, "materials": [
            {"material": "Bricks", "quantity": 10, "confidence": "nan"},
        ]})
        self.assertEqual(out["dets"][0]["confidence"], 0.5)

    def test_explicit_not_a_site_clears_named_materials(self):
        # a household frame must never leave a publishable detection behind
        out = vlm._shape({
            "is_construction_site": False,
            "materials": [{"material": "Wood", "quantity": 5, "confidence": 0.9}],
            "not_construction": [{"label": "bed", "confidence": 0.9}],
        })
        self.assertEqual(out["dets"], [])
        self.assertFalse(out["is_site"])
        self.assertEqual(out["verification"]["kept"], 0)
        self.assertEqual(out["verification"]["rejected"], 2)

    def test_missing_site_flag_with_a_material_is_still_a_site(self):
        out = vlm._shape({"materials": [{"material": "Wood", "quantity": 5}]})
        self.assertEqual(len(out["dets"]), 1)
        self.assertTrue(out["is_site"])

    def test_non_object_answer_is_an_empty_site(self):
        out = vlm._shape(["not", "a", "dict"])
        self.assertEqual(out["dets"], [])
        self.assertFalse(out["is_site"])


class _FakeResponse:
    def __init__(self, payload):
        self._data = json.dumps(payload).encode()

    def read(self):
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class TestRetries(unittest.TestCase):
    def _call(self, side_effect):
        with mock.patch.dict(os.environ, {"VLM_API_KEY": "k", "AI_PROVIDER": "auto"}):
            with mock.patch.object(vlm.urllib.request, "urlopen", side_effect=side_effect) as urlopen, \
                    mock.patch.object(vlm, "RETRY_BACKOFF_S", 0.0), \
                    mock.patch.object(vlm, "MAX_RETRIES", 1):
                result = vlm._ask("aGVsbG8=")
        return result, urlopen

    def test_transient_503_is_retried_once(self):
        err = urllib.error.HTTPError("https://x", 503, "Service Unavailable", {}, io.BytesIO(b""))
        result, urlopen = self._call([err, _FakeResponse({"candidates": []})])
        self.assertEqual(result, {"candidates": []})
        self.assertEqual(urlopen.call_count, 2)

    def test_permanent_400_is_not_retried(self):
        err = urllib.error.HTTPError("https://x", 400, "Bad Request", {}, io.BytesIO(b""))
        with mock.patch.dict(os.environ, {"VLM_API_KEY": "k", "AI_PROVIDER": "auto"}):
            with mock.patch.object(vlm.urllib.request, "urlopen", side_effect=err) as urlopen, \
                    mock.patch.object(vlm, "RETRY_BACKOFF_S", 0.0), \
                    mock.patch.object(vlm, "MAX_RETRIES", 1):
                with self.assertRaises(urllib.error.HTTPError):
                    vlm._ask("aGVsbG8=")
        self.assertEqual(urlopen.call_count, 1)

    def test_network_blip_is_retried(self):
        result, urlopen = self._call([
            urllib.error.URLError("temporary"),
            _FakeResponse({"candidates": []}),
        ])
        self.assertEqual(result, {"candidates": []})
        self.assertEqual(urlopen.call_count, 2)


class TestFailSoft(unittest.TestCase):
    def test_no_key_means_not_configured(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            for name in ("VLM_API_KEY", "GEMINI_API_KEY"):
                os.environ.pop(name, None)
            self.assertFalse(vlm.configured())
            self.assertIsNone(vlm.vlm_detect(b"\xff\xd8\xff"))

    def test_ai_provider_local_forces_the_local_path(self):
        with mock.patch.dict(os.environ, {"VLM_API_KEY": "k", "AI_PROVIDER": "local"}):
            self.assertFalse(vlm.configured())

    def test_a_broken_reply_returns_none(self):
        # a 500, a timeout, or prose instead of JSON: vision turns the None into
        # a 503, because returning "no materials" would read as a clean site
        with mock.patch.dict(os.environ, {"VLM_API_KEY": "k"}):
            with mock.patch.object(vlm, "_ask", side_effect=OSError("network down")):
                self.assertIsNone(vlm.vlm_detect(b"\xff\xd8"))

    def test_default_model_is_the_one_that_answers(self):
        # gemini-4-hydrogen 503s from Vercel's region and gemini-3.8-flash misses
        # the timeout, so the default is the model that actually replies.
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("VLM_MODEL", None)
            self.assertEqual(vlm.model_id(), "gemini-3.5-flash-lite")

    def test_vlm_model_env_overrides_the_default(self):
        with mock.patch.dict(os.environ, {"VLM_MODEL": "gemini-4-hydrogen"}):
            self.assertEqual(vlm.model_id(), "gemini-4-hydrogen")

    def test_a_failed_call_is_reported_not_swallowed(self):
        from app.ai import vision

        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "k"}):
            with mock.patch.object(vlm, "vlm_detect", return_value=None):
                vlm.last_error = "HTTP Error 503: Service Unavailable"
                with self.assertRaises(vision.AnalysisUnavailable) as err:
                    vision.detect_materials(b"\xff\xd8\xff")
        self.assertIn("503", str(err.exception))

    def test_no_key_means_unavailable_not_an_empty_site(self):
        from app.ai import vision

        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(vision.provider_name(), "none")
            with self.assertRaises(vision.AnalysisUnavailable):
                vision.detect_materials(b"\xff\xd8\xff")

    def test_the_local_passes_are_gone(self):
        # torch / ultralytics / transformers must not be reachable from vision:
        # the hosted model is the only engine, and the slim image has no weights.
        from app.ai import vision

        for missing in ("yolo_infer", "world_infer", "clip_check", "merge_hits",
                        "visual_estimate", "_load_yolo", "_load_world"):
            self.assertFalse(hasattr(vision, missing), missing)


if __name__ == "__main__":
    unittest.main()
