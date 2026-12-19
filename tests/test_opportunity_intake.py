import tempfile
import unittest
from pathlib import Path

from architect.venture import VentureRepository


class OpportunityIntakeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = VentureRepository(Path(self.tmp.name) / "venture.db")

    def tearDown(self):
        self.tmp.cleanup()

    def payload(self):
        return {
            "title": "Recurring equipment calibration service",
            "problem": "Small operators report long calibration turnaround and travel costs.",
            "customer": "Independent industrial maintenance firms",
            "geography": "United States",
            "sources": [{
                "source_name": "Industry association",
                "source_url": "https://example.org/research",
                "claim": "Published survey reports calibration delays.",
                "source_content": "A" * 100,
            }],
        }

    def test_intake_records_hash_and_keeps_claim_unverified(self):
        result = self.repo.intake_opportunity(self.payload())
        self.assertEqual(result["intake"]["status"], "accepted_unverified_research_lead")
        self.assertEqual(result["intake"]["source_count"], 1)
        opportunity = result["opportunity"]
        self.assertEqual(opportunity["stage"], "discovered")
        self.assertEqual(opportunity["evidence"][0]["evidence_type"], "hypothesis")
        self.assertEqual(opportunity["evidence"][0]["latest_fetch_status"], "submitted_content_hash_only")
        self.assertNotEqual(result["intake"]["payload_sha256"], "")

    def test_rejects_unsubstantiated_and_unsafe_intake(self):
        payload = self.payload()
        payload["sources"] = []
        with self.assertRaisesRegex(ValueError, "source records"):
            self.repo.intake_opportunity(payload)
        payload = self.payload()
        payload["sources"][0]["source_url"] = "http://127.0.0.1/private"
        with self.assertRaisesRegex(ValueError, "public HTTPS"):
            self.repo.intake_opportunity(payload)

    def test_rejects_too_short_source_content(self):
        payload = self.payload()
        payload["sources"][0]["source_content"] = "short"
        with self.assertRaisesRegex(ValueError, "between 50"):
            self.repo.intake_opportunity(payload)


if __name__ == "__main__":
    unittest.main()
