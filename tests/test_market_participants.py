import sqlite3
import tempfile
import unittest
from pathlib import Path

from architect.market_participants import MarketParticipantRepository
from architect.venture import VentureRepository


class MarketParticipantRepositoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        path = Path(self.tmp.name) / "market.db"
        self.venture = VentureRepository(path)
        self.repo = MarketParticipantRepository(path)
        self.opportunity = self.venture.create_opportunity(
            "Equipment maintenance candidate",
            "A documented maintenance issue",
            "Industrial operators",
            "United States",
        )
        self.evidence_id = self.venture.add_evidence(
            self.opportunity["id"],
            "USAspending.gov",
            "https://api.usaspending.gov/api/v2/search/spending_by_award/",
            "2026-12-17T00:00:00Z",
            "Federal award records were returned for this NAICS query.",
            "public_data",
            0.8,
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_records_unclassified_award_recipients_idempotently(self):
        awards = [
            {
                "award_id": "CONT-001", "recipient_name": "Regional Equipment Services",
                "award_amount": 1250000, "naics": "811310",
                "awarding_agency": "Department of Example",
                "description": "Equipment maintenance", "start_date": "2025-01-01",
                "end_date": "2026-12-31", "recipient_uei": "UEI-001",
                "place_of_performance_state_code": 12,
            },
            {
                "award_id": "CONT-002", "recipient_name": "Industrial Field Support",
                "award_amount": "750000", "naics": "811310",
            },
            {"award_id": "CONT-003", "recipient_name": ""},
        ]
        first = self.repo.record_federal_award_recipients(
            self.opportunity["id"], awards, self.evidence_id
        )
        self.assertEqual(first, {
            "created": 2, "skipped": 1, "status": "unverified_leads_only",
        })
        rows = self.repo.list_for_opportunity(self.opportunity["id"])
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["participant_role"], "unclassified")
        self.assertEqual(rows[0]["status"], "unverified_market_participant_lead")
        self.assertEqual(rows[0]["source_evidence_id"], self.evidence_id)
        regional = next(row for row in rows if row["award_id"] == "CONT-001")
        self.assertEqual(regional["award_amount"], 1250000)
        self.assertEqual(regional["award_currency"], "USD")
        self.assertEqual(regional["place_state_code"], "12")
        self.assertEqual(regional["naics_code_vintage"], "not_confirmed")
        second = self.repo.record_federal_award_recipients(
            self.opportunity["id"], awards, self.evidence_id
        )
        self.assertEqual(second["created"], 0)
        self.assertEqual(len(self.repo.list_for_opportunity(self.opportunity["id"])), 2)

    def test_market_participant_connection_enables_wal_and_foreign_keys(self):
        with self.repo._db() as db:
            self.assertEqual(db.execute('PRAGMA journal_mode').fetchone()[0].lower(), 'wal')
            self.assertEqual(db.execute('PRAGMA foreign_keys').fetchone()[0], 1)

    def test_evidence_must_belong_to_same_opportunity(self):
        other = self.venture.create_opportunity(
            "Other candidate", "Other problem", "Other buyers", "United States"
        )
        with self.assertRaisesRegex(ValueError, "same opportunity"):
            self.repo.record_federal_award_recipients(
                other["id"],
                [{"award_id": "CONT-001", "recipient_name": "Unrelated Contractor"}],
                self.evidence_id,
            )

    def test_market_participant_source_records_are_immutable(self):
        self.repo.record_federal_award_recipients(
            self.opportunity["id"],
            [{"award_id": "CONT-001", "recipient_name": "Regional Equipment Services"}],
            self.evidence_id,
        )
        with sqlite3.connect(self.repo.path) as db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(
                    "UPDATE market_participants SET participant_role='supplier' WHERE award_id='CONT-001'"
                )
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("DELETE FROM market_participants WHERE award_id='CONT-001'")


if __name__ == "__main__":
    unittest.main()
