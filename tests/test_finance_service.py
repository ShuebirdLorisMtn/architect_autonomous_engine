import tempfile
import unittest
from pathlib import Path

from architect.finance import FinanceService
from architect.ledger import LedgerRepository, VerifiedProviderEvent
from architect.sourcing import SourcingRepository
from architect.store import Store


class FakeVerifier:
    def verify_url(self,url):
        return {"status":"reachable_metadata_only","domain":"supplier.example",
                "content_sha256":"a"*64,"http_status":200}


class FinanceServiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.path=Path(self.tmp.name)/"finance.db"
        self.store=Store(self.path)
        self.project=self.store.create_project("Finance evidence","deterministic finance")
        self.ledger=LedgerRepository(self.path)
        self.payment=self.ledger.post_verified_event(VerifiedProviderEvent(
            event_id="payment-1",event_type="payment_succeeded",
            project_id=self.project["id"],order_id="order-1",amount_minor=10000,
            currency="USD",source_hash="b"*64,verification_method="signed_payment",
        ))
        self.receipt=self.ledger.post_verified_event(VerifiedProviderEvent(
            event_id="receipt-1",event_type="provider_receipt",
            project_id=self.project["id"],order_id="receipt-1",amount_minor=1000,
            currency="USD",source_hash="c"*64,verification_method="signed_receipt",
            expense_category="hosting",
        ))
        self.sourcing=SourcingRepository(
            self.path,source_verifier=FakeVerifier(),action_gateway=None
        )
        self.quote=self.sourcing.ingest_quote(
            project_id=self.project["id"],supplier_name="Supplier One",
            supplier_domain="supplier.example",source_url="https://supplier.example/quote",
            quote_reference="Q-1",unit_cost="25.00",currency="USD",
            moq=10,lead_time_days=5,sla="Standard SLA",quote_document="Verified quote " * 10,
        )
        self.finance=FinanceService(self.path,self.store)

    def tearDown(self):
        self.tmp.cleanup()

    def test_calculation_requires_values_to_match_verified_payments_quotes_and_receipts(self):
        self.sourcing.verify_quote(self.quote["id"],"Owner checked attached supplier quote")
        result=self.finance.calculate_for_project(
            self.project["id"],selling_price="100",variable_cost="25",
            monthly_fixed_cost="10",
            evidence_refs={
                "selling_price":self.payment["transaction_id"],
                "variable_cost":self.quote["id"],
                "monthly_fixed_cost":[self.receipt["transaction_id"]],
            },
        )
        self.assertEqual(result["gross_margin_pct"],"75.00")
        self.assertEqual(result["break_even_units_per_month"],1)
        self.assertEqual(result["verification_status"],
                         "all_inputs_matched_to_project_scoped_verified_evidence")

    def test_unverified_supplier_quote_and_mismatched_price_are_rejected(self):
        with self.assertRaisesRegex(ValueError,"owner-verified"):
            self.finance.calculate_for_project(
                self.project["id"],selling_price=100,variable_cost=25,
                monthly_fixed_cost=10,
                evidence_refs={
                    "selling_price":self.payment["transaction_id"],
                    "variable_cost":self.quote["id"],
                    "monthly_fixed_cost":[self.receipt["transaction_id"]],
                },
            )
        self.sourcing.verify_quote(self.quote["id"],"Owner verified quote")
        with self.assertRaisesRegex(ValueError,"does not match"):
            self.finance.calculate_for_project(
                self.project["id"],selling_price=99,variable_cost=25,
                monthly_fixed_cost=10,
                evidence_refs={
                    "selling_price":self.payment["transaction_id"],
                    "variable_cost":self.quote["id"],
                    "monthly_fixed_cost":[self.receipt["transaction_id"]],
                },
            )

    def test_fixed_cost_must_match_reconciled_provider_receipt(self):
        self.sourcing.verify_quote(self.quote["id"],"Owner verified quote")
        with self.assertRaisesRegex(ValueError,"does not match"):
            self.finance.calculate_for_project(
                self.project["id"],selling_price=100,variable_cost=25,
                monthly_fixed_cost=11,
                evidence_refs={
                    "selling_price":self.payment["transaction_id"],
                    "variable_cost":self.quote["id"],
                    "monthly_fixed_cost":[self.receipt["transaction_id"]],
                },
            )


if __name__=="__main__":
    unittest.main()
