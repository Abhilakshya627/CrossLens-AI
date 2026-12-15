import threading
import time
import unittest
from unittest.mock import patch

from tests.bundle_test_case import BundleApiTestCase, observation


class BundleWorkflowTests(BundleApiTestCase):
    def setUp(self):
        super().setUp()
        self.bundle_id = self.add_bundle()
        self.path = f"/api/bundles/{self.bundle_id}"

    def observations(self):
        status, result = self.send("GET", f"{self.path}/observations")
        self.assertEqual(status, 200, result)
        return result

    def wait_until(self, condition):
        deadline = time.time() + 5
        while time.time() < deadline:
            result = self.observations()
            if condition(result):
                return result
            time.sleep(0.02)
        self.fail("Timed out waiting for the photo analysis.")

    def test_background_analysis_reports_progress_and_runs_once(self):
        for name in ("a.png", "b.png"):
            self.add_photo(self.bundle_id, name)
        release = threading.Semaphore(0)

        def analyze(*args, **kwargs):
            release.acquire(timeout=5)
            return {"model": "fake", "analysis": "[]"}

        with patch.object(self.service.llm, "analyze_image", create=True, side_effect=analyze) as vision:
            status, started = self.send("POST", f"{self.path}/observations?async=true")
            self.assertEqual(status, 202)
            again = self.send("POST", f"{self.path}/observations?async=true")[1]
            self.assertEqual(again["job"]["id"], started["job"]["id"])
            self.wait_until(lambda r: "1 of 2" in r["job"]["step"])
            release.release()
            halfway = self.wait_until(lambda r: "2 of 2" in r["job"]["step"])
            self.assertEqual(halfway["job"]["progress"], 50)
            self.assertEqual(sorted(len(p["observations"]) for p in halfway["photos"]), [0, 1])
            release.release()
            finished = self.wait_until(lambda r: r["job"] is None)
        self.assertEqual([len(p["observations"]) for p in finished["photos"]], [1, 1])
        self.assertEqual(vision.call_count, 2)

    def test_background_analysis_validates_first(self):
        self.assertEqual(self.send("POST", f"{self.path}/observations?async=true")[0], 400)
        self.assertEqual(self.send("POST", "/api/bundles/nope/observations?async=true")[0], 404)

    def test_errors_are_kept_until_the_photo_succeeds(self):
        self.add_photo(self.bundle_id)
        self.observe(self.bundle_id, "not json")
        error = self.observations()["photos"][0]["errors"][0]
        self.assertEqual(error["image_id"], "IMG_1_1")
        self.assertIn("valid JSON", error["error"])
        self.observe(self.bundle_id, [observation("hood")])
        self.assertEqual(self.observations()["photos"][0]["errors"], [])

    def test_detach_document(self):
        photo = self.add_photo(self.bundle_id)
        policy = self.add_document("policy")
        self.attach(self.bundle_id, policy)
        self.service.select_policy(self.bundle_id, {"selected_policy_document_id": policy})
        self.observe(self.bundle_id, [observation("hood")])

        status, result = self.send("DELETE", f"{self.path}/documents/{photo}")
        self.assertEqual((status, result["bundle"]["documents"]["photo"]), (200, []))
        self.assertEqual(result["bundle"]["selected_policy_document_id"], policy)
        self.assertEqual(self.service.store.list_observations(self.bundle_id), [])
        status, result = self.send("DELETE", f"{self.path}/documents/{policy}")
        self.assertEqual((status, result["bundle"]["selected_policy_document_id"]), (200, None))

        self.assertIsNotNone(self.service.get_document(photo))
        self.assertEqual(self.attach(self.add_bundle("Other"), photo)[0], 200)
        self.assertEqual(self.send("DELETE", f"{self.path}/documents/{photo}")[0], 404)
        self.assertEqual(self.send("DELETE", f"/api/bundles/nope/documents/{photo}")[0], 404)

    def test_photo_removed_during_analysis_stores_nothing(self):
        photo = self.add_photo(self.bundle_id)

        def analyze(*args, **kwargs):
            self.service.detach_document(self.bundle_id, photo)
            return {"model": "fake", "analysis": "[]"}

        with patch.object(self.service.llm, "analyze_image", create=True, side_effect=analyze):
            status, result = self.send("POST", f"{self.path}/observations")
        self.assertEqual(status, 200)
        self.assertIn("no longer in this bundle", result["photos"][0]["error"])
        self.assertEqual(self.service.store.list_observations(self.bundle_id), [])
        self.assertEqual(self.service.store.list_photo_errors(self.bundle_id), [])


if __name__ == "__main__":
    unittest.main()
