import json
import unittest
from unittest.mock import Mock, patch

from crosslens.observations import PROMPT, PROMPT_VERSION, normalize_part, validate_observations
from models.llm_client import OllamaClient
from tests.bundle_test_case import BundleApiTestCase, observation


class ObservationValidatorTests(unittest.TestCase):
    def test_unseen_part_is_never_stored_as_undamaged(self):
        for damage in ("no", "yes", "unclear"):
            with self.subTest(damage=damage):
                reply = [observation("Hood", False, damage, "Looks fine", "Out of frame.")]
                row = validate_observations(json.dumps(reply))[0]
                self.assertEqual((row["visible"], row["damage"]), (0, "not_assessed"))
                self.assertIsNone(row["damage_description"])
                self.assertIn("Out of frame.", row["visibility_limit"])
                self.assertIn("could not see", row["visibility_limit"])

    def test_valid_reply(self):
        text = json.dumps([observation("Bumper, Front", True, "yes", "Dent")])
        expected = [{
            "part_raw": "Bumper, Front", "part_normalized": "front bumper", "visible": 1,
            "damage": "yes", "damage_description": "Dent", "visibility_limit": None
        }]
        self.assertEqual(validate_observations(text), expected)
        self.assertEqual(validate_observations(f"```json\n{text}\n```"), expected)

    def test_empty_reply_explains_why_nothing_was_seen(self):
        row = validate_observations("[]")[0]
        self.assertEqual((row["visible"], row["damage"]), (0, "not_assessed"))
        self.assertTrue(row["visibility_limit"])

    def test_malformed_replies_are_rejected(self):
        good = observation("hood")
        for reply, message in (
            ("The hood is dented.", "valid JSON"),
            (json.dumps({"parts": []}), "JSON list"),
            (json.dumps(["hood"]), "JSON object"),
            (json.dumps([{"part": "hood"}]), "missing: visible, damage"),
            (json.dumps([{**good, "part": " - "}]), "part must be"),
            (json.dumps([{**good, "visible": "yes"}]), "visible must be"),
            (json.dumps([{**good, "damage": "severe"}]), "damage must be one of"),
            (json.dumps([{**good, "damage": None}]), "damage must be one of"),
            (json.dumps([good, {**good, "damage_description": 3}]), "Observation 2: damage_description")
        ):
            with self.subTest(reply=reply):
                with self.assertRaisesRegex(ValueError, message):
                    validate_observations(reply)

    def test_normalize_part(self):
        for name in ("front bumper", " Front   BUMPER. ", "bumper-front", "Bumper (front)"):
            self.assertEqual(normalize_part(name), "front bumper")
        self.assertEqual(normalize_part("Left headlight"), "left headlight")

    def test_thinking_setting_is_sent_only_to_qwen_vision_models(self):
        response = Mock(status_code=200)
        response.json.return_value = {"message": {"content": "[]"}}
        for model, expected in (("qwen3.5:4b", False), ("llava", None)):
            with patch("models.llm_client.requests.post", return_value=response) as post:
                OllamaClient(model="qwen3.5:4b", vision_model=model, think=False).analyze_image(b"x")
            self.assertEqual(post.call_args.kwargs["json"].get("think"), expected)


class PhotoObservationTests(BundleApiTestCase):
    def setUp(self):
        super().setUp()
        self.bundle_id = self.add_bundle()

    def stored(self):
        status, result = self.send("GET", f"/api/bundles/{self.bundle_id}/observations")
        self.assertEqual(status, 200)
        return {photo["document_id"]: photo["observations"] for photo in result["photos"]}

    def test_every_photo_gets_a_row(self):
        photos = {self.add_photo(self.bundle_id, name) for name in ("a.png", "b.png")}
        self.add_file(self.bundle_id, "estimate", "estimate.csv", b"item\nhood\n")
        status, result = self.observe(
            self.bundle_id,
            [observation("hood", description="Dent"), observation("roof", False, "no")],
            []
        )
        self.assertEqual(status, 200, result)
        self.assertEqual([photo["observations"] for photo in result["photos"]], [2, 1])
        self.assertEqual([photo["error"] for photo in result["photos"]], [None, None])
        self.assertEqual(self.vision.call_count, 2)
        self.assertEqual(self.vision.call_args.kwargs["prompt"], PROMPT)

        stored = self.stored()
        self.assertEqual(set(stored), photos)
        hood, roof = stored[result["photos"][0]["document_id"]]
        self.assertEqual((hood["part_normalized"], hood["damage"], hood["image_id"]), ("hood", "yes", "IMG_1_1"))
        self.assertEqual((hood["model_name"], hood["prompt_version"]), ("fake-vision", PROMPT_VERSION))
        self.assertIn('"roof"', hood["raw_response"])
        self.assertEqual((roof["visible"], roof["damage"]), (0, "not_assessed"))
        self.assertTrue(stored[result["photos"][1]["document_id"]][0]["visibility_limit"])

    def test_failed_photo_does_not_stop_the_others(self):
        for name in ("a.png", "b.png", "c.png"):
            self.add_photo(self.bundle_id, name)
        status, result = self.observe(
            self.bundle_id, "not json", RuntimeError("Cannot connect"), [observation("hood")]
        )
        self.assertEqual(status, 200)
        self.assertEqual([photo["observations"] for photo in result["photos"]], [0, 0, 1])
        self.assertIn("valid JSON", result["photos"][0]["error"])
        self.assertEqual(result["photos"][1]["error"], "Cannot connect")
        stored = self.stored()
        self.assertEqual(
            [len(stored[photo["document_id"]]) for photo in result["photos"]], [0, 0, 1]
        )

    def test_rerun_replaces_rows_but_failure_keeps_them(self):
        photo = self.add_photo(self.bundle_id)
        self.observe(self.bundle_id, [observation("hood")])
        self.observe(self.bundle_id, [observation("roof")])
        self.assertEqual([row["part_raw"] for row in self.stored()[photo]], ["roof"])
        self.observe(self.bundle_id, "broken")
        self.assertEqual([row["part_raw"] for row in self.stored()[photo]], ["roof"])

    def test_uploaded_photo_is_served_by_its_listed_image_id(self):
        photo = self.add_photo(self.bundle_id)
        self.assertTrue(self.service.get_image_path(photo, "IMG_1_1").is_file())
        self.assertIsNone(self.service.get_image_path(photo, "IMG_1_2"))

    def test_errors_and_cascade(self):
        self.assertEqual(self.observe(self.bundle_id)[0], 400)
        self.assertEqual(self.observe("nope")[0], 404)
        self.assertEqual(self.send("GET", "/api/bundles/nope/observations")[0], 404)
        photo = self.add_photo(self.bundle_id)
        self.observe(self.bundle_id, [observation("hood")])
        self.service.delete_document(photo)
        self.assertEqual(self.service.store.list_observations(self.bundle_id), [])


if __name__ == "__main__":
    unittest.main()
