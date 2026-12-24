import sqlite3
import tempfile
import unittest
from pathlib import Path

from architect.business_lifecycle import (
    BusinessContinuityRepository, calculate_profit_allocation,
)
from architect.store import Store
from architect.ledger import LedgerRepository, VerifiedProviderEvent


class BusinessContinuityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        path = Path(self.tmp.name) / "business.db"
        self.repo = BusinessContinuityRepository(path)
        self.store = Store(path)
        project = self.store.create_project("Business workspace", "Verified ledger allocation tests")
        self.project_id = project["id"]
        self.ledger = LedgerRepository(path)
        self.ledger.post_verified_event(VerifiedProviderEvent(
            event_id="payment-fixture-1", event_type="payment_succeeded",
            project_id=self.project_id, order_id="order-fixture-1",
            amount_minor=100000, currency="USD", source_hash="a" * 64,
            verification_method="signed_test_webhook",
        ))
        self.profile = self.repo.register("business-1", 0.30)

    def tearDown(self):
        self.tmp.cleanup()

    def test_business_lifecycle_connection_enables_wal_and_foreign_keys(self):
        with self.repo._db() as db:
            self.assertEqual(db.execute('PRAGMA journal_mode').fetchone()[0].lower(), 'wal')
            self.assertEqual(db.execute('PRAGMA foreign_keys').fetchone()[0], 1)

    def activate_business(self):
        approval = self.repo.request_activation_approval(
            "business-1", "Launch checklist, compliance clearance, live fulfillment test"
        )
        self.store.decide_approval(approval["approval_id"], "approved")
        return self.repo.activate("business-1", approval["approval_id"], "artifact://launch-proof")

    def list_business(self, evidence_ref="evidence://listing"):
        approval = self.repo.request_listing_approval(
            "business-1", "Owner reviewed public business sale listing"
        )
        self.store.decide_approval(approval["approval_id"], "approved")
        return self.repo.update_sale_status(
            "business-1", "listed", evidence_ref, approval["approval_id"]
        )

    def test_registration_is_pre_operational_until_approved_launch(self):
        self.assertEqual(self.profile["operating_status"], "pre_operational")
        with self.assertRaises(ValueError):
            self.list_business("evidence://listing")
        with self.assertRaises(ValueError):
            self.repo.activate("business-1", "invented-approval", "artifact://launch")
        approval = self.repo.request_activation_approval(
            "business-1", "Verified operational readiness"
        )
        with self.assertRaises(ValueError):
            self.repo.activate("business-1", approval["approval_id"], "artifact://launch")
        self.store.decide_approval(approval["approval_id"], "approved")
        item = self.repo.activate("business-1", approval["approval_id"], "artifact://launch")
        self.assertEqual(item["operating_status"], "operating")

    def test_listing_never_suspends_operations(self):
        self.activate_business()
        for state in ("listed", "buyer_review", "due_diligence", "offer_received"):
            item = (
                self.list_business(f"evidence://sale/{state}")
                if state == "listed"
                else self.repo.update_sale_status("business-1", state, f"evidence://sale/{state}")
            )
            self.assertEqual(item["operating_status"], "operating")
            self.assertEqual(item["sale_status"], state)

    def test_sale_process_cannot_skip_intermediate_stages(self):
        self.activate_business()
        with self.assertRaises(ValueError):
            self.repo.update_sale_status("business-1", "due_diligence", "evidence://invalid-skip")
        self.assertEqual(self.repo.get("business-1")["sale_status"], "not_listed")
        self.list_business("evidence://listing")
        with self.assertRaises(ValueError):
            self.repo.update_sale_status("business-1", "offer_received", "evidence://invalid-offer")
        self.assertEqual(self.repo.get("business-1")["operating_status"], "operating")

    def test_sale_stage_changes_require_and_preserve_evidence(self):
        self.activate_business()
        with self.assertRaises(ValueError):
            self.repo.update_sale_status("business-1", "listed")
        self.assertEqual(self.repo.sale_history("business-1"), [])
        with self.assertRaises(ValueError):
            self.repo.update_sale_status("business-1", "listed", "source://verified-listing")
        self.assertEqual(self.repo.sale_history("business-1"), [])
        self.list_business("source://verified-listing")
        self.repo.update_sale_status("business-1", "buyer_review", "artifact://buyer-interest")
        history = self.repo.sale_history("business-1")
        self.assertEqual(len(history), 2)
        self.assertEqual(history[0]["previous_status"], "not_listed")
        self.assertEqual(history[0]["new_status"], "listed")
        self.assertEqual(history[0]["evidence_ref"], "source://verified-listing")
        self.assertEqual(history[1]["evidence_ref"], "artifact://buyer-interest")

    def test_sale_requires_offer_and_recorded_approved_owner_authorization(self):
        self.activate_business()
        with self.assertRaises(ValueError):
            self.repo.complete_sale("business-1", "invented-approval", "transfer-doc")
        with self.assertRaises(ValueError):
            self.repo.request_sale_approval(
                "business-1", "Review purchase agreement before an offer exists"
            )
        with self.assertRaises(ValueError):
            self.repo.update_sale_status("business-1", "offer_received", "evidence://signed-offer")
        self.list_business("evidence://listing")
        with self.assertRaises(ValueError):
            self.repo.request_listing_approval(
                "business-1", "Attempt duplicate public sale listing"
            )
        self.repo.update_sale_status("business-1", "buyer_review", "evidence://buyer-review")
        self.repo.update_sale_status("business-1", "due_diligence", "evidence://due-diligence")
        self.repo.update_sale_status("business-1", "offer_received", "evidence://signed-offer")
        approval = self.repo.request_sale_approval(
            "business-1", "Review signed purchase agreement and transfer evidence"
        )
        with self.assertRaises(ValueError):
            self.repo.complete_sale("business-1", approval["approval_id"], "transfer-doc")
        self.store.decide_approval(approval["approval_id"], "approved")
        item = self.repo.complete_sale("business-1", approval["approval_id"], "transfer-doc")
        self.assertEqual(item["operating_status"], "transferred")
        self.assertEqual(item["sale_status"], "sold")

    def test_wind_down_requires_recorded_owner_approval_and_plan(self):
        self.activate_business()
        with self.assertRaises(ValueError):
            self.repo.approve_wind_down("business-1", "invented-approval", "customer transition")
        approval = self.repo.request_wind_down_approval(
            "business-1", "Customer transition, liabilities, and service continuity plan"
        )
        self.store.decide_approval(approval["approval_id"], "approved")
        item = self.repo.approve_wind_down(
            "business-1", approval["approval_id"], "customer transition"
        )
        self.assertEqual(item["operating_status"], "wind_down_approved")

    def test_profit_is_allocated_only_after_obligations_and_reserves(self):
        self.activate_business()
        result = calculate_profit_allocation(
            net_profit=10000, taxes_due=1500, debt_obligations=500,
            working_capital_need=1000, maintenance_and_capex=500,
            reserve_contribution=500, reinvestment_rate=0.30,
        )
        self.assertEqual(result["available_for_allocation"], 6000)
        self.assertEqual(result["business_reinvestment"], 1800)
        self.assertEqual(result["creator_distribution"], 4200)

    def test_reinvestment_rate_is_business_specific_and_bounded(self):
        self.activate_business()
        self.repo.update_reinvestment_rate("business-1", 0.65)
        result = self.repo.record_period_allocation(
            "business-1", "2026-Q4",
            ledger_project_id=self.project_id, reconciliation_confirmed=True,
            evidence_ref="ledger://reconciled/2026-Q4",
            obligation_evidence_refs={
                "taxes_due":"evidence://taxes",
                "debt_obligations":"evidence://debt",
                "working_capital_need":"evidence://working-capital",
                "maintenance_and_capex":"evidence://maintenance",
                "reserve_contribution":"evidence://reserves",
            },
            taxes_due=0, debt_obligations=0,
            working_capital_need=0, maintenance_and_capex=0,
            reserve_contribution=0,
        )
        self.assertEqual(result["business_reinvestment"], 650)
        self.assertEqual(result["creator_distribution"], 350)
        self.assertEqual(len(result["ledger_snapshot_sha256"]), 64)
        with self.assertRaises(ValueError):
            self.repo.update_reinvestment_rate("business-1", 1.1)

    def test_recorded_allocation_requires_reconciliation_and_evidence(self):
        self.activate_business()
        inputs = dict(
            taxes_due=0, debt_obligations=0,
            working_capital_need=0, maintenance_and_capex=0,
            reserve_contribution=0,
        )
        with self.assertRaises(ValueError):
            self.repo.record_period_allocation("business-1", "2026-Q4", **inputs)
        with self.assertRaises(ValueError):
            self.repo.record_period_allocation(
                "business-1", "2026-Q4", ledger_project_id=self.project_id,
                reconciliation_confirmed=True, **inputs
            )
        recorded = self.repo.record_period_allocation(
            "business-1", "2026-Q4", ledger_project_id=self.project_id,
            reconciliation_confirmed=True,
            evidence_ref="ledger://reconciled/2026-Q4", obligation_evidence_refs={
                "taxes_due":"evidence://taxes",
                "debt_obligations":"evidence://debt",
                "working_capital_need":"evidence://working-capital",
                "maintenance_and_capex":"evidence://maintenance",
                "reserve_contribution":"evidence://reserves",
            }, **inputs
        )
        self.assertEqual(recorded["evidence_ref"], "ledger://reconciled/2026-Q4")
        with self.assertRaises(ValueError):
            self.repo.record_period_allocation(
                "business-1", "2026-Q4", ledger_project_id=self.project_id,
                reconciliation_confirmed=True,
                evidence_ref="ledger://duplicate", obligation_evidence_refs={
                "taxes_due":"evidence://taxes",
                "debt_obligations":"evidence://debt",
                "working_capital_need":"evidence://working-capital",
                "maintenance_and_capex":"evidence://maintenance",
                "reserve_contribution":"evidence://reserves",
            }, **inputs
            )

    def test_recorded_financial_allocations_are_immutable_and_readable(self):
        self.activate_business()
        self.repo.record_period_allocation(
            "business-1", "2026-Q4", ledger_project_id=self.project_id,
            reconciliation_confirmed=True,
            evidence_ref="ledger://reconciled/2026-Q4",
            obligation_evidence_refs={
                "taxes_due":"evidence://taxes",
                "debt_obligations":"evidence://debt",
                "working_capital_need":"evidence://working-capital",
                "maintenance_and_capex":"evidence://maintenance",
                "reserve_contribution":"evidence://reserves",
            },
            taxes_due=100, debt_obligations=50,
            working_capital_need=100, maintenance_and_capex=50,
            reserve_contribution=100,
        )
        records = self.repo.period_allocations("business-1")
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["inputs"]["evidence_ref"], "ledger://reconciled/2026-Q4")
        self.assertEqual(records[0]["inputs"]["net_profit"], 1000)
        self.assertEqual(len(records[0]["inputs"]["ledger_snapshot_sha256"]), 64)
        self.assertEqual(records[0]["inputs"]["obligation_evidence_refs"]["taxes_due"], "evidence://taxes")
        with sqlite3.connect(self.repo.path) as db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(
                    "UPDATE business_financial_allocations SET inputs_json='{}' WHERE business_id=?",
                    ("business-1",),
                )
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(
                    "DELETE FROM business_financial_allocations WHERE business_id=?",
                    ("business-1",),
                )
        self.assertEqual(len(self.repo.period_allocations("business-1")), 1)

    def test_allocation_blocks_distribution_when_obligations_exceed_profit(self):
        result = calculate_profit_allocation(
            net_profit=1000, taxes_due=800, debt_obligations=500,
            working_capital_need=0, maintenance_and_capex=0,
            reserve_contribution=0, reinvestment_rate=0.25,
        )
        self.assertTrue(result["allocation_blocked"])
        self.assertEqual(result["obligation_shortfall"], 300)
        self.assertEqual(result["creator_distribution"], 0)
        self.assertEqual(result["business_reinvestment"], 0)

    def test_allocation_rejects_non_finite_inputs(self):
        with self.assertRaises(ValueError):
            calculate_profit_allocation(
                net_profit=float("nan"), taxes_due=0, debt_obligations=0,
                working_capital_need=0, maintenance_and_capex=0,
                reserve_contribution=0, reinvestment_rate=0.5,
            )

    def test_allocation_does_not_invent_profit(self):
        with self.assertRaises(ValueError):
            calculate_profit_allocation(
                net_profit=-100, taxes_due=0, debt_obligations=0,
                working_capital_need=0, maintenance_and_capex=0,
                reserve_contribution=0, reinvestment_rate=0.5,
            )


if __name__ == "__main__":
    unittest.main()
