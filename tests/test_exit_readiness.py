import tempfile
import unittest
from pathlib import Path

from architect.commerce import CommerceRepository
from architect.crm import CRMRepository
from architect.exit_readiness import ExitReadinessRepository
from architect.ledger import LedgerRepository, VerifiedProviderEvent
from architect.store import Store
from architect.venture import VentureRepository


class ExitReadinessTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "exit.db"
        self.store = Store(self.path)
        self.project = self.store.create_project("Operating venture", "isolated workspace")
        self.venture = VentureRepository(self.path)
        opportunity = self.venture.create_opportunity(
            "Maintenance service", "Recurring equipment downtime",
            "Small industrial operators", "United States",
        )
        self.business_id = "business-test-1"
        with self.venture.db() as db:
            db.execute(
                "INSERT INTO venture_businesses(id,opportunity_id,name,scale_type,stage,created_at,project_id) "
                "VALUES(?,?,?,?,?,?,?)",
                (self.business_id, opportunity["id"], "Maintenance Co",
                 "micro", "operating", "2026-12-19T00:00:00+00:00", self.project["id"]),
            )
        self.ledger = LedgerRepository(self.path)
        self.transaction_ids = []
        for index in range(3):
            result = self.ledger.post_verified_event(VerifiedProviderEvent(
                event_id="payment-" + str(index), event_type="payment_succeeded",
                project_id=self.project["id"], order_id="order-" + str(index),
                amount_minor=10000, currency="USD", source_hash=(str(index) * 64),
                verification_method="test_hmac",
            ))
            self.transaction_ids.append(result["transaction_id"])
        self.exit = ExitReadinessRepository(self.path)

    def tearDown(self):
        self.tmp.cleanup()

    def test_exit_assessment_and_data_room_use_verified_ledger_and_sops(self):
        self.ledger.post_verified_event(VerifiedProviderEvent(
            event_id="verified-operating-cost",event_type="provider_receipt",
            project_id=self.project["id"],order_id="cost-setup",
            amount_minor=1000,currency="USD",source_hash="c"*64,
            verification_method="provider_receipt_hmac_sha256",
            expense_category="software",
        ))
        for function in self.exit.REQUIRED_FUNCTIONS:
            sop = self.exit.create_sop(
                self.business_id, function.title() + " SOP", function,
                ["Documented step one", "Documented step two"],
                [self.transaction_ids[0]],
            )
            verified = self.exit.verify_sop(sop["id"], "Reviewed against executed ledger evidence")
            self.assertEqual(verified["verification_status"], "verified")
        asset = self.exit.add_asset(
            self.business_id, "domain", "Business domain", "example-business.test",
            self.transaction_ids[0], ownership_status="business_owned",
            secret_reference="vault://business/domain-account",
        )
        self.assertEqual(self.exit.verify_asset(asset["id"], "Ownership checked")["status"], "verified")
        assessment = self.exit.assess(self.business_id)
        self.assertEqual(assessment["readiness_status"], "buyer_review_ready_not_sale_certified")
        self.assertEqual(assessment["financial_health"]["profitability_status"],"positive_verified_net_profit")
        self.assertEqual(assessment["financial_health"]["expense_evidence_status"],"verified_expenses_present")
        self.assertNotIn("operating_cost_coverage_missing",assessment["financial_health"]["warnings"])
        self.assertEqual(assessment["ledger"]["verified_revenue_transaction_count"],3)
        self.assertEqual(assessment["ledger"]["verified_expense_transaction_count"],1)
        self.assertFalse(assessment["sale_ready"])
        room = self.exit.build_data_room(self.business_id)
        self.assertEqual(room["manifest"]["ledger_summary"]["gross_revenue"], 300.0)
        self.assertEqual(room["manifest"]["financial_health"]["expense_evidence_status"],"verified_expenses_present")
        self.assertEqual(room["manifest"]["financial_health"]["profitability_status"],"positive_verified_net_profit")
        self.assertEqual(room["manifest"]["ledger_summary"]["monthly_performance_periods"],1)
        self.assertEqual(room["manifest"]["ledger_summary"]["monthly_performance"][0]["gross_revenue"],300.0)
        self.assertEqual(room["manifest"]["ledger_summary"]["monthly_performance"][0]["net_profit"],290.0)
        self.assertEqual(len(room["manifest"]["ledger_transactions"]), 4)
        self.assertTrue(room["manifest_hash"])
        self.assertEqual(room["ledger_hash"], assessment["ledger_hash"])

        self.exit.crm_repository=CRMRepository(self.path)
        self.exit.commerce_repository=CommerceRepository(self.path)
        customer_hash="f"*64
        for index in (0,1):
            self.exit.crm_repository.record_touchpoint(
                self.project["id"],customer_hash,"organic","search","campaign-exit",
                "reconciled_revenue",str(index)*64,
                order_id="order-"+str(index),
                ledger_transaction_id=self.transaction_ids[index],
                net_revenue_minor=10000,
            )
        enriched=self.exit.assess(self.business_id)
        self.assertEqual(enriched["customer_performance"]["repeat_purchasing_customers"],1)
        self.assertEqual(enriched["customer_performance"]["reconciled_paid_orders"],2)
        enriched_room=self.exit.build_data_room(self.business_id)
        self.assertEqual(
            enriched_room["manifest"]["customer_performance"]["reconciled_customer_net_revenue"],200.0
        )
        self.assertEqual(
            enriched_room["manifest"]["commerce_operations"]["status"],"no_orders"
        )

    def test_monthly_ledger_performance_nets_refunds_and_verified_expenses(self):
        self.ledger.post_verified_event(VerifiedProviderEvent(
            event_id="receipt-verified",event_type="provider_receipt",
            project_id=self.project["id"],order_id="expense-1",
            amount_minor=2000,currency="USD",source_hash="a"*64,
            verification_method="provider_receipt_hmac_sha256",
            expense_category="fulfillment",
        ))
        self.ledger.post_verified_event(VerifiedProviderEvent(
            event_id="refund-verified",event_type="refund_succeeded",
            project_id=self.project["id"],order_id="order-0",
            amount_minor=1000,currency="USD",source_hash="b"*64,
            verification_method="test_hmac",
        ))
        summary=self.ledger.summary(self.project["id"])
        month=summary["monthly_performance"][0]
        self.assertEqual(month["gross_revenue"],300.0)
        self.assertEqual(month["refunds"],10.0)
        self.assertEqual(month["net_revenue"],290.0)
        self.assertEqual(month["verified_expenses"],20.0)
        self.assertEqual(month["net_profit"],270.0)
        self.assertEqual(summary["cash_balance"],270.0)
        self.assertEqual(summary["verified_revenue_transaction_count"],3)
        self.assertEqual(summary["verified_expense_transaction_count"],1)

    def test_exit_readiness_requires_verified_operating_cost_coverage(self):
        assessment=self.exit.assess(self.business_id)
        self.assertIn("operating_cost_coverage_missing",assessment["blockers"])
        self.assertEqual(assessment["readiness_status"],"developing")
        self.assertIn("operating_cost_coverage_missing",assessment["financial_health"]["warnings"])

    def test_provider_fees_count_as_verified_operating_expense_evidence(self):
        self.ledger.post_verified_event(VerifiedProviderEvent(
            event_id="payment-with-provider-fee",event_type="payment_succeeded",
            project_id=self.project["id"],order_id="fee-order",
            amount_minor=10000,currency="USD",source_hash="d"*64,
            verification_method="stripe_hmac_sha256",fee_minor=250,
        ))
        summary=self.ledger.summary(self.project["id"])
        self.assertEqual(summary["verified_revenue_transaction_count"],4)
        self.assertEqual(summary["verified_expense_transaction_count"],1)
        self.assertEqual(summary["verified_expenses_and_fees"],2.5)

    def test_financial_health_is_read_only_and_flags_missing_cost_coverage(self):
        before=self.exit.financial_health(self.project["id"],self.ledger.summary(self.project["id"]))
        self.assertEqual(before["profitability_status"],"positive_verified_net_profit")
        self.assertEqual(before["expense_evidence_status"],"no_verified_expense_history")
        self.assertIn("operating_cost_coverage_missing",before["warnings"])
        with self.exit.db() as db:
            assessment_count_before=db.execute(
                "SELECT COUNT(*) FROM exit_assessments WHERE business_id=?",(self.business_id,)
            ).fetchone()[0]
        self.exit.financial_health(self.project["id"],self.ledger.summary(self.project["id"]))
        with self.exit.db() as db:
            assessment_count_after=db.execute(
                "SELECT COUNT(*) FROM exit_assessments WHERE business_id=?",(self.business_id,)
            ).fetchone()[0]
        self.assertEqual(assessment_count_before,assessment_count_after)

    def test_sop_verification_requires_real_action_or_ledger_evidence(self):
        sop = self.exit.create_sop(
            self.business_id, "Unsupported SOP", "finance",
            ["Pretend step"], ["made-up-reference"],
        )
        with self.assertRaisesRegex(ValueError, "do not resolve"):
            self.exit.verify_sop(sop["id"], "Looks fine")


    def test_sop_draft_is_generated_from_completed_action_history(self):
        action_id=self.store.record_action_audit(
            self.project["id"],"approval-audit-1","deploy_staging",
            "a"*64,"completed","b"*64,actor="owner",
            trust_level="TRUSTED",result_summary='{"status":"sandbox_accepted"}',
        )
        draft=self.exit.generate_sop_from_action_history(
            self.business_id,"infrastructure","Staging deployment SOP",[action_id]
        )
        self.assertEqual(draft["generation_method"],"completed_action_audit_history")
        self.assertIn(action_id,draft["steps"][0])
        verified=self.exit.verify_sop(draft["id"],"Reviewed deployment sequence and evidence")
        self.assertEqual(verified["verification_status"],"verified")

    def test_asset_inventory_rejects_secret_values(self):
        with self.assertRaisesRegex(ValueError, "vault reference"):
            self.exit.add_asset(
                self.business_id, "account", "Hosting account", "host-account",
                "evidence", secret_reference="password=not-a-vault-reference",
            )


if __name__ == "__main__":
    unittest.main()
