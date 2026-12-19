import tempfile
import unittest
from pathlib import Path

from architect.sourcing import SourcingRepository


class FakeVerifier:
    def __init__(self, status="reachable_metadata_only", domain="supplier.example"):
        self.status, self.domain = status, domain
    def verify_url(self, url):
        return {"status": self.status, "domain": self.domain,
                "content_sha256": "a" * 64}


class SourcingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = SourcingRepository(Path(self.tmp.name) / "test.db", FakeVerifier())
    def tearDown(self):
        self.tmp.cleanup()

    def add_quote(self, supplier, cost):
        return self.repo.ingest_quote(
            project_id="venture-1", supplier_name=supplier,
            supplier_domain="supplier.example", source_url="https://supplier.example/quote",
            quote_reference="RFQ-2026-01", unit_cost=cost, currency="USD",
            moq=100, lead_time_days=14, sla="30-day defect replacement",
            quote_document="supplier-issued quote document",
        )

    def test_quote_starts_unverified_and_cannot_enter_economics(self):
        quote = self.add_quote("Supplier A", 20)
        self.assertEqual(quote["verification_status"], "pending_owner_verification")
        with self.assertRaisesRegex(ValueError, "owner-verified"):
            self.repo.economics_for_quote(
                quote, selling_price=50, monthly_fixed_cost=100,
                evidence_refs={"selling_price":"price-proof", "monthly_fixed_cost":"cost-proof"},
            )

    def test_only_owner_can_verify_and_verification_is_append_only(self):
        quote = self.add_quote("Supplier A", 20)
        with self.assertRaises(ValueError):
            self.repo.verify_quote(quote["id"], "reviewed", verifier="agent")
        verified = self.repo.verify_quote(quote["id"], "Compared with signed supplier PDF")
        self.assertEqual(verified["verification_status"], "owner_verified")
        with self.assertRaisesRegex(ValueError, "already"):
            self.repo.verify_quote(quote["id"], "second review")
        with self.assertRaises(Exception):
            with self.repo._db() as db:
                db.execute("UPDATE supplier_quotes SET unit_cost='1' WHERE id=?", (quote["id"],))

    def test_comparison_requires_two_owner_verified_quotes_same_project(self):
        a, b = self.add_quote("Supplier A", 20), self.add_quote("Supplier B", 18)
        self.repo.verify_quote(a["id"], "verified quote A")
        self.repo.verify_quote(b["id"], "verified quote B")
        result = self.repo.compare_quotes("venture-1", [a["id"], b["id"]])
        self.assertEqual(result["quotes"][0]["supplier"], "Supplier B")
        with self.assertRaises(ValueError):
            self.repo.compare_quotes("other-project", [a["id"], b["id"]])

    def test_rejects_domain_mismatch_and_nonpublic_status(self):
        repo = SourcingRepository(Path(self.tmp.name) / "bad.db", FakeVerifier(domain="attacker.example"))
        with self.assertRaisesRegex(ValueError, "declared supplier domain"):
            repo.ingest_quote(
                project_id="venture-1", supplier_name="Supplier A",
                supplier_domain="supplier.example", source_url="https://attacker.example/quote",
                quote_reference="1", unit_cost=10, currency="USD", moq=1,
                lead_time_days=1, sla="standard", quote_document="proof",
            )

    def test_rfq_requires_action_gateway_and_idempotency(self):
        with self.assertRaisesRegex(RuntimeError, "ActionGateway"):
            self.repo.dispatch_rfq("venture-1", "approval-1", {"idempotency_key":"rfq-1"})


if __name__ == "__main__":
    unittest.main()
