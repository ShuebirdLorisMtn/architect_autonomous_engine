import tempfile
import unittest
from pathlib import Path

from architect.actions import ActionGateway
from architect.demand import DemandRepository
from architect.providers import SandboxTransport, SocialProvider, SearchIntentProvider
from architect.store import Store
from architect.venture import VentureRepository


class DemandTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "demand.db"
        self.store = Store(self.path)
        self.project = self.store.create_project("Demand test", "waitlist validation")
        self.gateway = ActionGateway(self.store)
        self.transport = SandboxTransport()
        self.gateway.register("paid_micro_test", SocialProvider(transport=self.transport))
        self.store.set_trust(self.project["id"], "TRUSTED")
        self.store.configure_action_budget(self.project["id"], 100, 50, "USD")
        self.store.set_emergency_stop(False)
        self.repo = DemandRepository(self.path, self.store, self.gateway)

    def tearDown(self):
        self.tmp.cleanup()

    def test_experiment_rejects_unknown_opportunity_reference(self):
        self.venture = VentureRepository(self.path)
        with self.assertRaisesRegex(ValueError, "opportunity does not exist"):
            self.repo.create_experiment(
                self.project["id"], "waitlist", "https://example.org/waitlist",
                opportunity_id="missing-opportunity",
            )

    def test_experiment_cannot_cross_into_another_operating_workspace(self):
        self.venture = VentureRepository(self.path)
        opportunity = self.venture.create_opportunity(
            "Workspace binding", "Validate project isolation",
            "Test buyers", "United States",
        )
        other_project = self.store.create_project("Other workspace", "unrelated")
        with self.repo.db() as db:
            db.execute(
                "INSERT INTO venture_businesses "
                "(id,opportunity_id,name,scale_type,stage,created_at,project_id) "
                "VALUES(?,?,?,?,?,?,?)",
                ("business-1", opportunity["id"], "Bound business", "owner_operated",
                 "operating", "2026-12-23T00:00:00Z", other_project["id"]),
            )
        with self.assertRaisesRegex(PermissionError, "does not match"):
            self.repo.create_experiment(
                self.project["id"], "waitlist", "https://example.org/waitlist",
                opportunity_id=opportunity["id"],
            )
        accepted = self.repo.create_experiment(
            other_project["id"], "waitlist", "https://example.org/waitlist",
            opportunity_id=opportunity["id"],
        )
        self.assertEqual(accepted["opportunity_id"], opportunity["id"])

    def test_unverified_views_and_waitlist_do_not_count_as_validated_demand(self):
        exp = self.repo.create_experiment(
            self.project["id"], "waitlist", "https://example.org/waitlist"
        )
        self.repo.record_event(exp["id"], "view-1", "page_view", "organic")
        self.repo.record_event(exp["id"], "wait-1", "waitlist_submitted", "organic")
        summary = self.repo.summary(exp["id"])
        self.assertEqual(summary["verified_conversions"], 0)
        self.assertEqual(summary["demand_status"], "insufficient_direct_conversion_evidence")

    def test_verified_conversion_is_distinct_from_client_events(self):
        exp = self.repo.create_experiment(
            self.project["id"], "pre_sale", "https://example.org/preorder"
        )
        self.repo.record_event(exp["id"], "view-1", "page_view", "organic")
        self.repo.record_event(exp["id"], "view-2", "page_view", "organic")
        self.repo.record_verified_conversion(
            exp["id"], "verified-1", "email_verified", "organic",
            "a" * 64, "b" * 64, "email_verification_token_hmac",
        )
        summary = self.repo.summary(exp["id"])
        self.assertEqual(summary["verified_conversions"], 1)
        self.assertEqual(summary["verified_leads"], 1)
        self.assertEqual(summary["paid_preorders"], 0)
        self.assertEqual(summary["verified_lead_rate_pct"], 50.0)
        self.assertEqual(summary["paid_preorder_rate_pct"], 0.0)
        self.assertEqual(summary["verified_conversion_rate_pct"], 0.0)
        self.assertEqual(summary["demand_status"], "verified_lead_evidence_not_paid_demand")

    def test_paid_preorder_is_reported_separately_from_verified_email_leads(self):
        exp = self.repo.create_experiment(
            self.project["id"], "pre_sale", "https://example.org/preorder"
        )
        self.repo.record_event(exp["id"], "view-1", "page_view", "organic")
        self.repo.record_verified_conversion(
            exp["id"], "paid-1", "preorder_paid", "stripe_webhook",
            "d" * 64, "e" * 64, "verified_signed_payment_webhook",
        )
        summary = self.repo.summary(exp["id"])
        self.assertEqual(summary["verified_leads"], 0)
        self.assertEqual(summary["paid_preorders"], 1)
        self.assertEqual(summary["paid_preorder_rate_pct"], 100.0)
        self.assertEqual(summary["demand_status"], "paid_demand_evidence")

    def test_opportunity_summary_aggregates_only_verified_demand_outcomes(self):
        venture = VentureRepository(self.path)
        opportunity = venture.create_opportunity(
            "Opportunity demand", "Measure actual buyer behavior",
            "Small business owners", "United States",
        )
        first = self.repo.create_experiment(
            self.project["id"], "pre_sale", "https://example.org/first",
            opportunity_id=opportunity["id"],
        )
        second = self.repo.create_experiment(
            self.project["id"], "pre_sale", "https://example.org/second",
            opportunity_id=opportunity["id"],
        )
        for event_id in ("view-1", "view-2", "view-3", "view-4"):
            target = first if event_id in ("view-1", "view-2") else second
            self.repo.record_event(target["id"], event_id, "page_view", "organic")
        self.repo.record_verified_conversion(
            first["id"], "lead-1", "email_verified", "email",
            "a" * 64, "b" * 64, "verified_email_challenge",
        )
        self.repo.record_verified_conversion(
            first["id"], "paid-1", "preorder_paid", "payment_provider",
            "c" * 64, "d" * 64, "verified_signed_payment_webhook",
        )
        self.repo.record_verified_conversion(
            second["id"], "paid-2", "preorder_paid", "payment_provider",
            "e" * 64, "f" * 64, "verified_signed_payment_webhook",
        )
        summary = self.repo.opportunity_summary(opportunity["id"])
        self.assertEqual(summary["experiment_count"], 2)
        self.assertEqual(summary["page_views"], 4)
        self.assertEqual(summary["verified_leads"], 1)
        self.assertEqual(summary["paid_preorders"], 2)
        self.assertEqual(summary["verified_lead_rate_pct"], 25.0)
        self.assertEqual(summary["paid_preorder_rate_pct"], 50.0)
        self.assertEqual(summary["demand_status"], "paid_demand_evidence")
        self.assertEqual(len(summary["paid_demand_evidence"]), 2)
        self.assertEqual(len(summary["experiments"]), 2)
        self.assertIn("not proof", summary["warning"])

    def test_invalid_experiment_does_not_claim_an_opportunity_workspace(self):
        venture = VentureRepository(self.path)
        opportunity = venture.create_opportunity(
            "No premature binding", "Only valid experiments claim workspaces",
            "Customers", "United States",
        )
        with self.assertRaisesRegex(ValueError, "Unsupported demand experiment type"):
            self.repo.create_experiment(
                self.project["id"], "unsupported", "https://example.org/invalid",
                opportunity_id=opportunity["id"],
            )
        other_project = self.store.create_project("Valid research project", "valid")
        accepted = self.repo.create_experiment(
            other_project["id"], "waitlist", "https://example.org/valid",
            opportunity_id=opportunity["id"],
        )
        self.assertEqual(accepted["project_id"], other_project["id"])

    def test_opportunity_research_workspace_is_bound_by_first_experiment(self):
        venture = VentureRepository(self.path)
        opportunity = venture.create_opportunity(
            "Research isolation", "Keep customer evidence separate",
            "Customers", "United States",
        )
        first = self.repo.create_experiment(
            self.project["id"], "waitlist", "https://example.org/first",
            opportunity_id=opportunity["id"],
        )
        other_project = self.store.create_project("Unrelated project", "other opportunity")
        with self.assertRaisesRegex(PermissionError, "research workspace"):
            self.repo.create_experiment(
                other_project["id"], "waitlist", "https://example.org/other",
                opportunity_id=opportunity["id"],
            )
        self.assertEqual(
            self.repo.opportunity_summary(opportunity["id"])["experiment_count"], 1
        )
        self.assertEqual(first["project_id"], self.project["id"])

    def test_opportunity_summary_rejects_legacy_mixed_workspace_history(self):
        venture = VentureRepository(self.path)
        opportunity = venture.create_opportunity(
            "Legacy workspace conflict", "Do not blend historic research",
            "Customers", "United States",
        )
        first = self.repo.create_experiment(
            self.project["id"], "waitlist", "https://example.org/first",
            opportunity_id=opportunity["id"],
        )
        other_project = self.store.create_project("Legacy other project", "historic")
        with self.repo.db() as db:
            db.execute(
                "INSERT INTO demand_experiments "
                "(id,project_id,opportunity_id,experiment_type,landing_page_url,"
                "target_price_minor,currency,approved_test_budget_minor,status,created_at,tracking_token_hash) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                ("legacy-exp",other_project["id"],opportunity["id"],"waitlist",
                 "https://example.org/legacy",None,"USD",0,"draft",
                 "2026-12-23T00:00:00Z","f" * 64),
            )
        with self.assertRaisesRegex(PermissionError, "multiple isolated workspaces"):
            self.repo.opportunity_summary(opportunity["id"])

    def test_opportunity_summary_rejects_experiments_from_another_business_workspace(self):
        venture = VentureRepository(self.path)
        opportunity = venture.create_opportunity(
            "Isolated demand", "Protect business-specific demand",
            "Customers", "United States",
        )
        self.repo.create_experiment(
            self.project["id"], "waitlist", "https://example.org/waitlist",
            opportunity_id=opportunity["id"],
        )
        other_project = self.store.create_project("Different operating workspace", "isolated")
        with self.repo.db() as db:
            db.execute(
                "INSERT INTO venture_businesses "
                "(id,opportunity_id,name,scale_type,stage,created_at,project_id) "
                "VALUES(?,?,?,?,?,?,?)",
                ("business-isolated", opportunity["id"], "Isolated business",
                 "owner_operated", "operating", "2026-12-23T00:00:00Z", other_project["id"]),
            )
        with self.assertRaisesRegex(PermissionError, "outside the opportunity's isolated workspace"):
            self.repo.opportunity_summary(opportunity["id"])

    def test_search_cpc_snapshot_is_not_misrepresented_as_demand(self):
        result = self.repo.record_search_intent(
            self.project["id"], "industrial calibration service",
            1200, 350, "USD", "https://provider.example/keyword",
            "c" * 64,
        )
        self.assertEqual(result["status"], "recorded_as_search_intent_not_demand")

    def test_paid_micro_test_uses_owner_approval_and_gateway_budget(self):
        exp = self.repo.create_experiment(
            self.project["id"], "paid_micro_test", "https://example.org/test",
            approved_test_budget_minor=5000,
        )
        payload = {
            "experiment_id": exp["id"], "idempotency_key": "campaign-1",
            "approved_cost_amount": 10, "approved_cost_currency": "USD",
            "campaign": "bounded-sandbox-test",
        }
        approval = self.store.request_action_approval(
            self.project["id"], "paid_micro_test", payload, "Approve $10 sandbox micro-test"
        )
        self.store.decide_approval(approval, "approved")
        result = self.repo.launch_paid_test(exp["id"], approval, payload)
        self.assertEqual(result["status"], "sandbox_accepted")
        self.assertEqual(len(self.transport.calls), 1)


    def test_search_intent_cpc_feed_is_fetched_through_budgeted_gateway(self):
        class SearchTransport:
            def request(self,method,url,token,payload,content_type="application/json"):
                return {
                    "source_url":"https://keywords.example/results",
                    "keywords":[{"keyword":"industrial calibration","monthly_searches":1200,
                                 "cpc_minor":350,"currency":"USD"}],
                }
        provider=SearchIntentProvider(transport=SearchTransport())
        self.gateway.register("fetch_search_intent",provider)
        payload={
            "keyword":"industrial calibration","geo":"US",
            "idempotency_key":"keyword-query-1",
            "approved_cost_amount":0,"approved_cost_currency":"USD",
        }
        approval=self.store.request_action_approval(
            self.project["id"],"fetch_search_intent",payload,"Query keyword intent feed"
        )
        self.store.decide_approval(approval,"approved")
        result=self.repo.fetch_search_intent(self.project["id"],approval,payload)
        self.assertEqual(result["status"],"search_intent_snapshot_recorded")
        self.assertEqual(result["records"][0]["status"],"recorded_as_search_intent_not_demand")


    def test_public_landing_page_events_require_token_and_remain_unverified(self):
        experiment=self.repo.create_experiment(
            self.project["id"],"waitlist","https://example.org/waitlist"
        )
        token=experiment["tracking_token"]
        view=self.repo.record_public_event(
            experiment["id"],token,"public-view-1","page_view","search",
            {"source":"search","medium":"organic","campaign":"winter"}, "session-1",
        )
        wait=self.repo.record_public_event(
            experiment["id"],token,"public-wait-1","waitlist_submitted","search",
            {"source":"search","medium":"organic"},"session-1",
        )
        self.assertFalse(view["verified"])
        self.assertFalse(wait["verified"])
        summary=self.repo.summary(experiment["id"])
        self.assertEqual(summary["page_views"],1)
        self.assertEqual(summary["verified_conversions"],0)
        with self.assertRaisesRegex(PermissionError,"tracking token is invalid"):
            self.repo.record_public_event(
                experiment["id"],"wrong-token","public-view-2","page_view","direct",
                session_id="session-2"
            )

    def test_tracking_token_rotation_invalidates_previous_token(self):
        experiment=self.repo.create_experiment(
            self.project["id"],"waitlist","https://example.org/waitlist"
        )
        rotated=self.repo.rotate_tracking_token(experiment["id"])
        with self.assertRaises(PermissionError):
            self.repo.record_public_event(
                experiment["id"],experiment["tracking_token"],
                "old-token-event","page_view","direct",session_id="session-old"
            )
        result=self.repo.record_public_event(
            experiment["id"],rotated,"new-token-event","page_view","direct",
            session_id="session-new",
        )
        self.assertEqual(result["status"],"unverified_event_recorded")

    def test_paid_test_cannot_exceed_experiment_budget(self):
        exp = self.repo.create_experiment(
            self.project["id"], "paid_micro_test", "https://example.org/test",
            approved_test_budget_minor=500,
        )
        with self.assertRaisesRegex(ValueError, "exceeds"):
            self.repo.launch_paid_test(exp["id"], None, {
                "idempotency_key":"over-budget","approved_cost_amount":6,
                "approved_cost_currency":"USD",
            })


if __name__ == "__main__":
    unittest.main()
