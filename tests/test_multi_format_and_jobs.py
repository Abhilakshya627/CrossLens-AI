import csv
import json
import tempfile
import time
import unittest
from pathlib import Path

import pymupdf

from crosslens.config import Settings
from crosslens.jobs import JobManager
from crosslens.service import CrossLensService
from processing.multi_format import (
    build_csv_document,
    build_text_document,
    handle_scanned_pdf_pages,
)


class DummyModel:
    def embed(self, texts):
        return [[0.1] * 16 for _ in texts]

    def generate_json(self, system_prompt, user_prompt, *, messages=None):
        return {
            "answer": "Test answer",
            "status": "ANSWERED",
            "citation_ids": []
        }


class TestMultiFormatAndJobs(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.settings = Settings(
            data_dir=self.root / "data",
            processed_dir=self.root / "processed",
            database_path=self.root / "data" / "test.sqlite3",
            ollama_url="http://localhost:11434",
            llm_model="test",
            embedding_model="test",
            max_upload_bytes=10 * 1024 * 1024
        )
        self.service = CrossLensService(self.settings, llm_client=DummyModel())

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_build_text_document(self):
        txt_path = self.root / "policy.txt"
        txt_path.write_text(
            "Section 1: General Coverage\n\n"
            "This policy indemnifies the insured against accidental physical damage up to $50,000.\n\n"
            "Section 2: Exclusions\n\n"
            "The insurer does not cover wear and tear or intentional damage.",
            encoding="utf-8"
        )
        out_dir = self.root / "processed" / "text_doc"
        doc = build_text_document(txt_path, out_dir, "text_doc", "policy.txt")
        self.assertEqual(doc["document_name"], "policy.txt")
        self.assertEqual(len(doc["pages"]), 1)
        self.assertIn("General Coverage", doc["pages"][0]["text"])

        # Ingest through service
        doc_result = self.service.ingest_document("policy.txt", txt_path.read_bytes())
        self.assertEqual(doc_result["status"], "ready")
        self.assertEqual(doc_result["filename"], "policy.txt")
        self.assertGreaterEqual(doc_result["metadata"]["chunk_count"], 1)

    def test_build_csv_document(self):
        csv_path = self.root / "invoice.csv"
        with open(csv_path, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(["LineItem", "Description", "Amount"])
            writer.writerow(["1", "Windshield Glass Replacement", "450.00"])
            writer.writerow(["2", "Labor Installation", "200.00"])
            writer.writerow(["3", "Recycling Fee", "25.00"])

        out_dir = self.root / "processed" / "csv_doc"
        doc = build_csv_document(csv_path, out_dir, "csv_doc", "invoice.csv")
        self.assertEqual(doc["metadata"]["format"], "csv")
        self.assertEqual(doc["metadata"]["row_count"], 3)
        self.assertEqual(len(doc["pages"][0]["tables"]), 1)
        self.assertEqual(doc["pages"][0]["tables"][0]["columns"], ["LineItem", "Description", "Amount"])

        # Ingest through service
        doc_result = self.service.ingest_document("invoice.csv", csv_path.read_bytes())
        self.assertEqual(doc_result["status"], "ready")
        self.assertEqual(doc_result["filename"], "invoice.csv")
        # Verify knowledge extracted from CSV
        knowledge = self.service.get_document_knowledge(doc_result["id"])
        self.assertGreaterEqual(len(knowledge["facts"]), 1)

    def test_scanned_pdf_handling(self):
        # Create a PDF with an empty page (simulating scanned raster page)
        pdf_path = self.root / "scanned.pdf"
        doc = pymupdf.open()
        page = doc.new_page()  # Blank page with 0 text
        # Insert a rectangle shape so page isn't completely empty byte-wise
        page.draw_rect(pymupdf.Rect(50, 50, 200, 200), color=(1, 0, 0), fill=(0, 1, 0))
        doc.save(str(pdf_path))
        doc.close()

        # Ingest through service
        doc_result = self.service.ingest_document("scanned.pdf", pdf_path.read_bytes())
        self.assertEqual(doc_result["status"], "ready")
        # The document was successfully ingested and marked ready without failing

    def test_job_manager_background_execution(self):
        mgr = JobManager(max_workers=2)

        def sample_work(progress_cb, x, y):
            progress_cb(30, "Computing addition")
            time.sleep(0.05)
            progress_cb(80, "Finalizing")
            return {"sum": x + y}

        job = mgr.submit("addition", sample_work, 15, 25)
        self.assertEqual(job.job_type, "addition")
        self.assertIn(job.status, ("pending", "processing", "completed"))

        # Wait for completion
        start_time = time.time()
        while time.time() - start_time < 3:
            curr = mgr.get_job(job.id)
            if curr.status in ("completed", "failed"):
                break
            time.sleep(0.05)

        finished_job = mgr.get_job(job.id)
        self.assertEqual(finished_job.status, "completed")
        self.assertEqual(finished_job.progress, 100)
        self.assertEqual(finished_job.result["sum"], 40)
        mgr.shutdown(wait=True)


if __name__ == "__main__":
    unittest.main()
