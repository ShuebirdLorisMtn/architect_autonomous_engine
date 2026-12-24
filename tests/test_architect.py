import json
import sqlite3
import tempfile
import threading
import unittest
import urllib.request
from unittest.mock import patch
from pathlib import Path

from architect.autonomy import TrustLevel, permitted
from architect.actions import ActionGateway, ApprovalRequired
from architect.integrations import IntegrationRegistry
from architect.orchestrator import AgencyManager
from architect.store import Store
from architect.server import ArchitectHTTPServer, make_handler
from architect.config import SETTINGS

class OfflineModel:
    connected = False
    base = ""
    def complete(self, system, prompt, timeout=90):
        return None

class LocalModel:
    connected = True
    base = "http://127.0.0.1:11434"
    def complete(self, system, prompt, timeout=90):
        return "Model-generated draft. No external source verification performed."

class ArchitectPlatformTests(unittest.TestCase):
    def setUp(self):
        self.original_owner_token = SETTINGS.owner_token
        object.__setattr__(SETTINGS, "owner_token", "test-owner-token-with-at-least-32-characters")
        self.tmp=tempfile.TemporaryDirectory()
        self.root=Path(self.tmp.name)
        self.store=Store(self.root/"test.db")
        self.manager=AgencyManager(self.store,OfflineModel(),self.root/"workspaces")

    def tearDown(self):
        self.tmp.cleanup()
        object.__setattr__(SETTINGS, "owner_token", self.original_owner_token)

    def test_learning_records_are_evidence_linked_append_only_and_workspace_scoped(self):
        one = self.store.create_project("Learning One", "first workspace")
        two = self.store.create_project("Learning Two", "second workspace")
        agency_id = self.store.record_learning(
            "agency", "success", "A repeated onboarding problem",
            "Tested a shorter setup flow", "More users completed setup",
            "Shorter setup reduced friction in this observed test",
            "test-run:agency-001", evidence_class="hypothesis",
        )
        project_id = self.store.record_learning(
            "project", "failure", "A project-specific offer test",
            "Tested a premium bundle", "No buyer accepted the quoted price",
            "Do not assume willingness to pay without direct buyer evidence",
            "experiment:project-001", evidence_class="hypothesis",
            project_id=one["id"],
        )
        one_lessons = self.store.learning_records(one["id"])
        two_lessons = self.store.learning_records(two["id"])
        self.assertEqual({item["id"] for item in one_lessons}, {agency_id, project_id})
        self.assertEqual({item["id"] for item in two_lessons}, {agency_id})
        with self.store.db() as db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("UPDATE learning_records SET lesson='tampered' WHERE id=?", (agency_id,))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("DELETE FROM learning_records WHERE id=?", (agency_id,))
        with self.assertRaises(ValueError):
            self.store.record_learning(
                "project", "success", "Trigger", "Action", "Result", "Lesson",
                "evidence:missing-project", project_id="not-a-real-project",
            )
        with self.assertRaises(ValueError):
            self.store.record_learning(
                "agency", "success", "Trigger", "Action", "Result", "Lesson",
                "evidence:missing-class", evidence_class="certain",
            )
        with self.assertRaisesRegex(ValueError, "immutable owner-verified claim"):
            self.store.record_learning(
                "agency", "success", "Trigger", "Action", "Result", "Lesson",
                "not-a-verified-source", evidence_class="verified_fact",
            )

    def test_emergency_stop_defaults_on_and_persistently_blocks_external_actions(self):
        controls = self.store.agency_controls()
        self.assertEqual(controls["emergency_stop"], 1)
        self.assertEqual(controls["updated_by"], "system_default")
        updated = self.store.set_emergency_stop(False, actor="owner")
        self.assertEqual(updated["emergency_stop"], 0)
        self.assertEqual(updated["updated_by"], "owner")
        self.store.set_emergency_stop(True, actor="owner")
        self.assertEqual(self.store.agency_controls()["emergency_stop"], 1)
        with self.assertRaises(ValueError):
            self.store.set_emergency_stop("false")

    def test_integration_config_rejects_nested_credentials_before_persistence(self):
        for config in (
            {"api_key": "must-not-be-stored"},
            {"oauth": {"refresh_token": "must-not-be-stored"}},
            {"headers": [{"Authorization": "Bearer must-not-be-stored"}]},
            {"private-key": "must-not-be-stored"},
        ):
            with self.subTest(config=config):
                with self.assertRaisesRegex(ValueError, "configure secrets via environment"):
                    self.store.add_integration("test", "provider", config=config)
        with self.store.db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM integrations").fetchone()[0], 0)

    def test_store_connection_enables_wal_and_foreign_keys(self):
        with self.store.db() as db:
            self.assertEqual(db.execute('PRAGMA journal_mode').fetchone()[0].lower(), 'wal')
            self.assertEqual(db.execute('PRAGMA foreign_keys').fetchone()[0], 1)

    def test_persisted_scheduler_lease_excludes_other_workers_and_recovers_after_expiry(self):
        self.assertTrue(self.store.acquire_scheduler_lease("agency-scheduler", "worker-a", 30))
        self.assertFalse(self.store.acquire_scheduler_lease("agency-scheduler", "worker-b", 30))
        self.assertFalse(self.store.heartbeat_scheduler_lease("agency-scheduler", "worker-b", 30))
        self.assertTrue(self.store.heartbeat_scheduler_lease("agency-scheduler", "worker-a", 30))
        with self.store.db() as db:
            db.execute(
                "UPDATE scheduler_leases SET lease_until=? WHERE name=?",
                ("2000-01-01T00:00:00+00:00", "agency-scheduler"),
            )
        self.assertTrue(self.store.acquire_scheduler_lease("agency-scheduler", "worker-b", 30))
        self.assertFalse(self.store.release_scheduler_lease("agency-scheduler", "worker-a"))
        self.assertTrue(self.store.release_scheduler_lease("agency-scheduler", "worker-b"))
        self.assertFalse(self.store.heartbeat_scheduler_lease("agency-scheduler", "worker-b", 30))

    def test_scheduler_lease_rejects_invalid_duration(self):
        with self.assertRaises(ValueError):
            self.store.acquire_scheduler_lease("agency-scheduler", "worker-a", 4)

    def test_project_workspaces_are_isolated(self):
        one = self.store.create_project("One", "idea one")
        two = self.store.create_project("Two", "idea two")
        one_id, two_id = one["id"], two["id"]
        self.store.remember(one_id, "project", "lesson", "private lesson", "test evidence", .9)
        self.store.add_task(one_id, "research", "Private task", "Only project one")
        self.store.add_artifact(one_id, "report", "Private artifact", self.root / "one.md")
        approval_id = self.store.request_approval(one_id, "publish_content", "Private approval")
        self.store.add_schedule(one_id, "Private schedule", 5)
        self.store.event(one_id, "private.event", "Only project one")

        self.assertEqual([m["content"] for m in self.store.memories(one_id)], ["private lesson"])
        self.assertEqual(self.store.memories(two_id), [])
        self.assertEqual([x["title"] for x in self.store.tasks(one_id)], ["Private task"])
        self.assertEqual(self.store.tasks(two_id), [])
        self.assertEqual([x["title"] for x in self.store.artifacts(one_id)], ["Private artifact"])
        self.assertEqual(self.store.artifacts(two_id), [])
        self.assertEqual([x["id"] for x in self.store.approvals(one_id)], [approval_id])
        self.assertEqual(self.store.approvals(two_id), [])
        self.assertEqual([x["name"] for x in self.store.schedules(one_id)], ["Private schedule"])
        self.assertEqual(self.store.schedules(two_id), [])
        one_events = [x["event"] for x in self.store.events(one_id)]
        two_events = [x["event"] for x in self.store.events(two_id)]
        self.assertIn("private.event", one_events)
        self.assertIn("schedule.created", one_events)
        self.assertIn("approval.requested", one_events)
        self.assertNotIn("private.event", two_events)
        self.assertEqual(two_events, ["project.created"])

    def test_agency_memory_is_shared_but_project_memory_is_not(self):
        one=self.store.create_project("One","idea one")
        two=self.store.create_project("Two","idea two")
        self.store.remember(None,"agency","principle","shared principle","evidence",.8)
        self.store.remember(one["id"],"project","lesson","private lesson","evidence",.8)
        self.assertEqual({m["content"] for m in self.store.memories(two["id"])},{"shared principle"})

    def test_full_offline_orchestration_builds_twelve_specialists(self):
        project=self.manager.create_project("Demo","A useful backyard bird feeder")
        self.assertEqual(len(project["tasks"]),13)  # Chief Architect plus 12 specialists
        self.assertEqual(len(project["artifacts"]),14) # charter, 12 specialist briefs, preview
        self.assertEqual(len(project["approvals"]),1)
        self.assertTrue((self.root/"workspaces").exists())

    def test_build_requires_separate_assessment_and_build_approvals_and_starts_pre_operational(self):
        opportunity = self.manager.venture.create_opportunity(
            "Regional maintenance service gap",
            "Operators document long service delays",
            "Regional equipment operators",
            "Southeastern United States",
        )
        evidence_ids = {}
        def add(key, domain, evidence_type, claim):
            evidence_ids[key] = self.manager.venture.add_evidence(
                opportunity["id"], domain,
                "https://" + domain + "/evidence",
                "2026-12-16T00:00:00Z", claim, evidence_type, 0.8,
            )
        add("buyer_one", "buyer-one.example", "observation",
            "A buyer interview confirmed recurring service delays.")
        add("buyer_two", "buyer-two.example", "observation",
            "A second buyer confirmed willingness to pay.")
        add("market", "market-data.example", "public_data",
            "Public market data supports reachable market sizing.")
        add("economics", "supplier-quote.example", "quote",
            "A documented quote supports input and delivery costs.")
        add("competition", "competition-data.example", "public_data",
            "Public competitor data supports differentiation analysis.")
        add("delivery", "operations-test.example", "operational_test",
            "A documented operations test confirms delivery feasibility.")
        add("compliance", "regulator.example", "official_source",
            "Official requirements were reviewed for this operating model.")
        add("risk", "risk-review.example", "counter_evidence",
            "A documented counterexample and failure mode was assessed.")
        add("scale", "scale-data.example", "estimate",
            "Evidence supports a proportionate initial operating scale.")
        add("transfer", "sop-record.example", "documentation",
            "Transferable operating procedures and asset records exist.")
        add("capital", "finance-record.example", "financial_record",
            "A documented cash and capital assessment supports the plan.")

        readiness = {
            "buyer_demand": {
                "status": "verified", "evidence_ids": [evidence_ids["buyer_one"], evidence_ids["buyer_two"]],
                "rationale": "Two independent buyer observations confirm a recurring problem and willingness to pay.",
            },
            "market_size_access": {
                "status": "verified", "evidence_ids": [evidence_ids["market"]],
                "rationale": "Public market data supports the reachable customer and geography estimate.",
            },
            "unit_economics": {
                "status": "verified", "evidence_ids": [evidence_ids["economics"]],
                "rationale": "A documented supplier quote supports the cost and margin model.",
            },
            "competitive_position": {
                "status": "verified", "evidence_ids": [evidence_ids["competition"]],
                "rationale": "Competitor evidence supports a defensible offer and positioning.",
            },
            "delivery_feasibility": {
                "status": "verified", "evidence_ids": [evidence_ids["delivery"]],
                "rationale": "An operational test supports reliable delivery at the proposed scale.",
            },
            "legal_compliance": {
                "status": "verified", "evidence_ids": [evidence_ids["compliance"]],
                "rationale": "Official regulatory requirements have been reviewed and addressed.",
            },
            "risk_and_failure_modes": {
                "status": "verified", "evidence_ids": [evidence_ids["risk"]],
                "rationale": "Counter-evidence and failure modes were reviewed with mitigations.",
            },
            "scale_fit": {
                "status": "verified", "evidence_ids": [evidence_ids["scale"]],
                "rationale": "Evidence supports the proposed right-sized initial operating model.",
            },
            "transferability": {
                "status": "verified", "evidence_ids": [evidence_ids["transfer"]],
                "rationale": "Documented procedures and assets support future transfer to a buyer.",
            },
            "capital_and_cash": {
                "status": "verified", "evidence_ids": [evidence_ids["capital"]],
                "rationale": "Documented cash requirements and working capital support launch planning.",
            },
        }
        class StubVerifier:
            def verify_url(self, url):
                return {
                    "requested_url": url, "final_url": url,
                    "domain": url.split("/")[2], "fetched_at": "2026-12-17T00:00:00Z",
                    "http_status": 200, "content_type": "text/html",
                    "content_sha256": "a" * 64, "status": "reachable_dataset",
                    "record_count": 2, "field_names": ["record", "claim"],
                    "page_title": "Public source report", "page_description": "Source summary",
                    "canonical_url": url, "excerpt": "Structured source records supporting the supplied evidence claim.", "error": None,
                }

        preliminary = self.manager.venture.assess(
            opportunity["id"], {"readiness": readiness}
        )
        with self.assertRaises(ValueError):
            self.manager.request_assessment_approval(opportunity["id"], preliminary["id"])
        for evidence_id in evidence_ids.values():
            self.manager.venture.verify_evidence_source(
                opportunity["id"], evidence_id, StubVerifier()
            )
            self.manager.venture.verify_evidence_claim(
                opportunity["id"], evidence_id,
                "Owner reviewed the structured source records and confirmed they support this specific evidence claim."
            )
        assessment = self.manager.venture.assess(
            opportunity["id"], {"readiness": readiness}
        )
        self.assertTrue(assessment["build_readiness"]["ready"])
        approval_id = self.manager.request_assessment_approval(
            opportunity["id"], assessment["id"]
        )
        with self.assertRaises(ValueError):
            self.manager.approve_opportunity_assessment(
                opportunity["id"], assessment["id"], approval_id
            )
        self.store.decide_approval(approval_id, "approved")
        self.manager.approve_opportunity_assessment(
            opportunity["id"], assessment["id"], approval_id
        )
        build_approval = self.manager.request_business_build_approval(
            opportunity["id"], "Regional Maintenance Services",
            {"market_reach": "regional", "growth_intent": "balanced"},
            0.25,
        )
        with self.assertRaises(ValueError):
            self.manager.build_approved_business(opportunity["id"], build_approval)
        self.store.decide_approval(build_approval, "approved")
        result = self.manager.build_approved_business(opportunity["id"], build_approval)
        self.assertEqual(result["business"]["stage"], "building")
        self.assertEqual(result["continuity"]["operating_status"], "pre_operational")
        self.assertEqual(result["continuity"]["reinvestment_rate"], 0.25)
        with self.assertRaises(ValueError):
            self.manager.business_continuity.update_sale_status(
                result["business"]["id"], "listed"
            )

    def test_auto_assessment_is_local_only_and_defers_without_required_evidence(self):
        opportunity = self.manager.venture.create_opportunity(
            "Research-only candidate", "An unverified market problem",
            "Potential buyer group", "United States",
        )
        dimensions = (
            "buyer_demand", "market_size_access", "unit_economics",
            "competitive_position", "delivery_feasibility", "legal_compliance",
            "risk_and_failure_modes", "scale_fit", "transferability", "capital_and_cash",
        )
        response = {
            "executive_summary": "Available evidence is insufficient to establish readiness.",
            "material_risks": ["No direct buyer evidence is available."],
            "readiness": {
                name: {
                    "status": "unknown", "evidence_ids": [],
                    "rationale": "Required source-backed evidence has not been collected.",
                }
                for name in dimensions
            },
        }
        class LocalModel:
            connected = True
            base = "http://127.0.0.1:11434"
            def complete(self, system, prompt):
                self.prompt = prompt
                return json.dumps(response)
        model = LocalModel()
        self.manager.model = model
        result = self.manager.run_opportunity_assessment(opportunity["id"])
        self.assertEqual(result["status"], "insufficient_evidence")
        self.assertFalse(result["build_readiness"]["ready"])
        self.assertFalse(result["business_created"])
        self.assertTrue(result["owner_approval_required"])
        self.assertIn("never a direct buyer observation", model.prompt)

    def test_auto_assessment_never_uses_remote_model_automatically(self):
        opportunity = self.manager.venture.create_opportunity(
            "Remote-only candidate", "An unverified problem",
            "Potential buyer group", "United States",
        )
        class RemoteModel:
            connected = True
            base = "https://paid-model.example/v1"
            def complete(self, system, prompt):
                raise AssertionError("remote model must not be called")
        self.manager.model = RemoteModel()
        result = self.manager.run_opportunity_assessment(opportunity["id"])
        self.assertEqual(result["status"], "paused")
        self.assertIn("remote model spend", result["reason"])

    def test_auto_assessment_rejects_unstructured_model_output(self):
        opportunity = self.manager.venture.create_opportunity(
            "Malformed assessment candidate", "An unverified problem",
            "Potential buyer group", "United States",
        )
        class LocalModel:
            connected = True
            base = "http://localhost:11434"
            def complete(self, system, prompt):
                return "This is not JSON."
        self.manager.model = LocalModel()
        result = self.manager.run_opportunity_assessment(opportunity["id"])
        self.assertEqual(result["status"], "failed")
        self.assertIn("valid JSON", result["reason"])

    def test_signal_investigation_creates_only_a_hypothesis_after_three_reachable_domains(self):
        self.manager.venture.record_market_signals([{
            "topic": "Regional equipment maintenance backlog",
            "source": "https://news.google.com/rss/articles/seed",
            "source_name": "Google News RSS",
            "signal_type": "industry_news",
            "query": "equipment maintenance backlog",
        }], "United States")
        related = [
            {"topic": "Maintenance backlog reported", "source": "https://publisher-one.example/a",
             "source_name": "Publisher One", "published_at": "2026-12-16"},
            {"topic": "Equipment service delays", "source": "https://publisher-two.example/b",
             "source_name": "Publisher Two", "published_at": "2026-12-16"},
            {"topic": "Industrial repair demand", "source": "https://publisher-three.example/c",
             "source_name": "Publisher Three", "published_at": "2026-12-16"},
            {"topic": "Duplicate publisher story", "source": "https://publisher-one.example/d",
             "source_name": "Publisher One", "published_at": "2026-12-16"},
            {"topic": "Syndicated story", "source": "https://news.yahoo.com/syndicated",
             "source_name": "Yahoo News", "published_at": "2026-12-16"},
        ]
        class FakeVerifier:
            def verify_url(self, url):
                domain = url.split("/")[2]
                return {
                    "requested_url": url, "final_url": url, "domain": domain,
                    "fetched_at": "2026-12-17T00:00:00Z",
                    "http_status": 200, "content_type": "text/html",
                    "content_sha256": "hash-" + domain,
                    "status": "reachable_metadata_only",
                    "page_title": "Publisher article", "page_description": "Article summary",
                    "canonical_url": url, "excerpt": "A short reported excerpt.",
                    "error": None,
                }
        primary = [
            {"topic": "Government data release", "source": "https://agency.gov/report",
             "source_name": "Government Agency", "published_at": "2026-12-16"},
            {"topic": "University research paper", "source": "https://university.edu/research",
             "source_name": "University Research", "published_at": "2026-12-16"},
        ]
        with patch("architect.orchestrator.GoogleNewsRSS") as news, patch(
            "architect.orchestrator.SourceVerifier", return_value=FakeVerifier()
        ), patch("architect.orchestrator.USASpendingAPI") as spending, patch(
            "architect.orchestrator.CensusCBPStateData"
        ) as census:
            census.return_value.failures = []
            census.return_value.last_response = None
            spending.return_value.search_awards.return_value = []
            spending.return_value.last_response = None
            spending.return_value.failures = []
            news.return_value.fetch_primary_topic.return_value = primary
            news.return_value.fetch_topic.return_value = related
            news.return_value.failures = []
            result = self.manager.investigate_next_signal()
        self.assertEqual(result["status"], "opportunity_created")
        self.assertTrue(result["opportunity_is_hypothesis_only"])
        self.assertEqual(result["customer_validation"], "not_performed")
        self.assertEqual(result["source_tier_candidate_counts"], {
            "government_domain_candidate": 1,
            "academic_domain_candidate": 1,
            "other_publisher": 3,
        })
        opportunity = self.manager.venture.get_opportunity(result["opportunity_id"])
        self.assertIn("Unknown", opportunity["customer"])
        self.assertEqual(len(opportunity["evidence"]), 5)
        self.assertFalse(any("yahoo.com" in e["source_url"] for e in opportunity["evidence"]))
        self.assertTrue(all(e["evidence_type"] == "hypothesis" for e in opportunity["evidence"]))
        self.assertTrue(all(e["confidence"] == 0.2 for e in opportunity["evidence"]))
        self.assertEqual(len(self.manager.business_continuity.list()), 0)
        self.assertEqual(result["work_packages_created"], 12)
        research_package = next(
            p for p in self.manager.work_packages.list()
            if p["project_id"] == "opportunity:" + result["opportunity_id"]
            and p["lead_agent"] == "research"
        )
        self.assertIn("explicit insufficiency", research_package["acceptance_criteria"][0])

    def test_signal_investigation_does_not_modify_an_opportunity_past_research_stage(self):
        existing = self.manager.venture.create_opportunity(
            "Already approved opportunity", "Previously assessed",
            "Known buyer group", "United States",
        )
        with self.manager.venture.db() as db:
            db.execute(
                "UPDATE opportunities SET stage='approved_to_build' WHERE id=?",
                (existing["id"],),
            )
        self.manager.venture.record_market_signals([{
            "topic": "Already approved opportunity",
            "source": "https://news.google.com/rss/articles/seed3",
            "signal_type": "industry_news", "query": "approved opportunity",
        }], "United States")
        related = [
            {"topic": "Report one", "source": "https://publisher-one.example/a", "source_name": "One"},
            {"topic": "Report two", "source": "https://publisher-two.example/b", "source_name": "Two"},
            {"topic": "Report three", "source": "https://publisher-three.example/c", "source_name": "Three"},
        ]
        class FakeVerifier:
            def verify_url(self, url):
                domain = url.split("/")[2]
                return {
                    "domain": domain, "fetched_at": "2026-12-17T00:00:00Z",
                    "status": "reachable_metadata_only", "http_status": 200,
                    "content_type": "text/html", "page_title": "Report",
                    "page_description": "Summary", "excerpt": "Excerpt",
                    "content_sha256": "hash", "final_url": url,
                }
        with patch("architect.orchestrator.GoogleNewsRSS") as news, patch(
            "architect.orchestrator.SourceVerifier", return_value=FakeVerifier()
        ), patch("architect.orchestrator.USASpendingAPI") as spending, patch(
            "architect.orchestrator.CensusCBPStateData"
        ) as census:
            census.return_value.failures = []
            census.return_value.last_response = None
            spending.return_value.search_awards.return_value = []
            spending.return_value.last_response = None
            spending.return_value.failures = []
            news.return_value.fetch_primary_topic.return_value = []
            news.return_value.fetch_topic.return_value = related
            news.return_value.failures = []
            result = self.manager.investigate_next_signal()
        self.assertEqual(result["status"], "deferred")
        self.assertEqual(result["existing_opportunity_id"], existing["id"])
        unchanged = self.manager.venture.get_opportunity(existing["id"])
        self.assertEqual(unchanged["stage"], "approved_to_build")
        self.assertEqual(unchanged["evidence"], [])

    def test_public_procurement_and_census_data_are_not_direct_buyer_observations(self):
        self.manager.venture.record_market_signals([{
            "topic": "Industrial equipment maintenance",
            "source": "https://news.google.com/rss/articles/procurement-seed",
            "signal_type": "industry_news", "query": "equipment maintenance",
        }], "United States")
        related = [
            {"topic": "Maintenance contract demand", "source": "https://publisher-one.example/a",
             "source_name": "Publisher One"},
            {"topic": "Equipment service procurement", "source": "https://publisher-two.example/b",
             "source_name": "Publisher Two"},
        ]
        class FakeVerifier:
            def verify_url(self, url):
                domain = url.split("/")[2]
                return {
                    "domain": domain, "fetched_at": "2026-12-17T00:00:00Z",
                    "status": "reachable_metadata_only", "http_status": 200,
                    "content_type": "text/html", "page_title": "Report",
                    "page_description": "Summary", "excerpt": "Excerpt",
                    "content_sha256": "hash", "final_url": url,
                }
        award = {
            "award_id": "CONT-123", "recipient_name": "Equipment Services LLC",
            "award_amount": 1250000.0, "awarding_agency": "Department of Example",
            "description": "Equipment maintenance contract", "naics": "811310",
            "start_date": "2025-01-01", "end_date": "2026-12-31",
        }
        procurement_response = {
            "fetched_at": "2026-12-17T00:01:00Z",
            "response_sha256": "procurement-hash",
            "request": {"filters": {"keywords": ["industrial equipment maintenance"]}},
            "page_metadata": {"page": 1, "hasNext": False},
            "messages": [],
        }
        census_rows = [
            {"state": "Florida", "naics": "811310", "establishments": 500,
             "employees": 4200, "annual_payroll_thousands": 350000,
             "noise_flags": {"employees": "G", "annual_payroll": "H"}},
            {"state": "Alabama", "naics": "811310", "establishments": 200,
             "employees": 1600, "annual_payroll_thousands": 120000,
             "noise_flags": {"employees": "G", "annual_payroll": "G"}},
        ]
        census_response = {
            "fetched_at": "2026-12-17T00:02:00Z",
            "content_sha256": "census-hash",
            "dataset_year": 2023,
            "naics_vintage": "2017",
            "data_file": "cbp23st.txt",
            "matched_naics_codes": ["811310"],
            "scope_limitations": ["Employer establishments only; nonemployers excluded."],
        }
        with patch("architect.orchestrator.GoogleNewsRSS") as news, patch(
            "architect.orchestrator.SourceVerifier", return_value=FakeVerifier()
        ), patch("architect.orchestrator.USASpendingAPI") as spending, patch(
            "architect.orchestrator.CensusCBPStateData"
        ) as census:
            census.return_value.failures = []
            census.return_value.last_response = census_response
            census.return_value.source_url = "https://www2.census.gov/programs-surveys/cbp/datasets/2023/cbp23st.zip"
            census.return_value.search_by_naics.return_value = census_rows
            news.return_value.fetch_primary_topic.return_value = []
            news.return_value.fetch_topic.return_value = related
            news.return_value.failures = []
            spending.return_value.search_awards.return_value = [award]
            spending.return_value.last_response = procurement_response
            spending.return_value.failures = []
            spending.return_value.endpoint = "https://api.usaspending.gov/api/v2/search/spending_by_award/"
            result = self.manager.investigate_next_signal()
        self.assertEqual(result["status"], "opportunity_created", result)
        self.assertEqual(result["federal_procurement_awards_found"], 1)
        self.assertEqual(result["market_participant_leads_created"], 1)
        self.assertEqual(result["census_cbp_state_rows_found"], 2)
        self.assertEqual(result["census_cbp_naics_codes"], ["811310"])
        self.assertEqual(result["source_tier_candidate_counts"], {
            "other_publisher": 2, "government_api": 1, "government_dataset": 1,
        })
        opportunity = self.manager.venture.get_opportunity(result["opportunity_id"])
        public_data = [e for e in opportunity["evidence"] if e["evidence_type"] == "public_data"]
        self.assertEqual(len(public_data), 2)
        claims = [item["claim"] for item in public_data]
        self.assertTrue(any("federal contract-award records" in claim for claim in claims))
        self.assertTrue(any("Census Bureau 2023 County Business Patterns" in claim for claim in claims))
        participants = self.manager.market_participants.list_for_opportunity(opportunity["id"])
        self.assertEqual(len(participants), 1)
        self.assertEqual(participants[0]["organization_name"], "Equipment Services LLC")
        self.assertEqual(participants[0]["participant_role"], "unclassified")
        self.assertEqual(participants[0]["status"], "unverified_market_participant_lead")
        self.assertEqual(participants[0]["naics_code_vintage"], "not_confirmed")
        with self.assertRaisesRegex(ValueError, "two direct observations"):
            self.manager.request_assessment_approval(
                opportunity["id"],
                self.manager.venture.assess(opportunity["id"], {"review": "procurement evidence only"})["id"],
            )
        self.assertEqual(len(self.manager.business_continuity.list()), 0)

    def test_signal_investigation_does_not_create_opportunity_without_three_domains(self):
        self.manager.venture.record_market_signals([{
            "topic": "Possible local service gap",
            "source": "https://news.google.com/rss/articles/seed2",
            "signal_type": "industry_news", "query": "local services demand",
        }], "United States")
        related = [
            {"topic": "First report", "source": "https://publisher-one.example/a",
             "source_name": "Publisher One"},
            {"topic": "Second report", "source": "https://publisher-two.example/b",
             "source_name": "Publisher Two"},
        ]
        class FakeVerifier:
            def verify_url(self, url):
                domain = url.split("/")[2]
                return {
                    "domain": domain, "fetched_at": "2026-12-17T00:00:00Z",
                    "status": "reachable_metadata_only", "http_status": 200,
                    "content_type": "text/html", "page_title": "Report",
                    "page_description": "Summary", "excerpt": "Excerpt",
                    "content_sha256": "hash", "final_url": url,
                }
        with patch("architect.orchestrator.GoogleNewsRSS") as news, patch(
            "architect.orchestrator.SourceVerifier", return_value=FakeVerifier()
        ), patch("architect.orchestrator.USASpendingAPI") as spending, patch(
            "architect.orchestrator.CensusCBPStateData"
        ) as census:
            census.return_value.failures = []
            census.return_value.last_response = None
            spending.return_value.search_awards.return_value = []
            spending.return_value.last_response = None
            spending.return_value.failures = []
            news.return_value.fetch_primary_topic.return_value = []
            news.return_value.fetch_topic.return_value = related
            news.return_value.failures = []
            result = self.manager.investigate_next_signal()
        self.assertEqual(result["status"], "insufficient_sources")
        self.assertEqual(self.manager.venture.opportunities(), [])
        self.assertEqual(len(self.manager.business_continuity.list()), 0)

    def test_assessment_approval_rejects_multiple_urls_from_one_domain(self):
        opportunity = self.manager.venture.create_opportunity(
            "Repeated publisher lead", "Unverified customer problem",
            "Buyer group unknown", "United States",
        )
        class StubVerifier:
            def verify_url(self, url):
                return {
                    "requested_url": url, "final_url": url,
                    "domain": "single-publisher.example",
                    "fetched_at": "2026-12-17T00:00:00Z",
                    "http_status": 200, "content_type": "text/html",
                    "content_sha256": "hash", "status": "reachable_metadata_only",
                    "page_title": "Publisher article", "page_description": "Summary",
                    "canonical_url": url, "excerpt": "Excerpt", "error": None,
                }
        for index in range(3):
            evidence_id = self.manager.venture.add_evidence(
                opportunity["id"], "Same publisher",
                "https://single-publisher.example/article-" + str(index),
                "2026-12-17T00:00:00Z", "Observation " + str(index),
                "observation", 0.5,
            )
            self.manager.venture.verify_evidence_source(
                opportunity["id"], evidence_id, StubVerifier()
            )
        assessment = self.manager.venture.assess(opportunity["id"], {"review": "needed"})
        with self.assertRaisesRegex(ValueError, "three distinct reachable source domains"):
            self.manager.request_assessment_approval(opportunity["id"], assessment["id"])

    def test_opportunity_plan_executes_one_role_owned_package_and_waits_for_review(self):
        opportunity = self.manager.venture.create_opportunity(
            "Regional maintenance service gap",
            "Operators document long service delays",
            "Regional equipment operators",
            "Southeastern United States",
        )
        self.manager.venture.add_evidence(
            opportunity["id"], "State industry report",
            "https://agency.example/report", "2026-12-16T00:00:00Z",
            "The report documents a service backlog", "observation", 0.8,
        )
        plan = self.manager.opportunity_planner.plan(opportunity["id"])
        research = next(item for item in plan["work_packages"] if item["lead_agent"] == "research")
        strategy = next(item for item in plan["work_packages"] if item["lead_agent"] == "strategy")
        with self.assertRaises(ValueError):
            self.manager.execute_work_package(strategy["id"])
        result = self.manager.execute_work_package(research["id"])
        self.assertEqual(result["status"], "submitted_for_independent_review")
        self.assertEqual(result["generation_mode"], "offline_template")
        self.assertTrue(Path(result["artifact_path"]).is_file())
        current = self.manager.work_packages.get(research["id"])
        self.assertEqual(current["status"], "in_review")
        self.assertNotEqual(current["status"], "accepted")
        self.assertEqual(
            [item["event_type"] for item in self.manager.work_packages.events(research["id"])],
            ["created", "started", "submitted_for_review"],
        )
        self.manager.work_packages.review(
            research["id"], "strategy", True, "Owner-reviewed evidence and acceptance criteria"
        )
        next_result = self.manager.execute_work_package(strategy["id"])
        self.assertEqual(next_result["status"], "submitted_for_independent_review")
        self.assertEqual(
            self.manager.work_packages.get(strategy["id"])["dependencies"],
            [research["id"]],
        )

    def test_specialist_receives_source_fetch_metadata_without_claim_verification(self):
        class CaptureModel:
            connected = True
            base = "http://127.0.0.1:11434"
            def __init__(self):
                self.prompts = []
            def complete(self, system, prompt, timeout=90):
                self.prompts.append(prompt)
                return "Research draft with explicit unknowns."

        opportunity = self.manager.venture.create_opportunity(
            "Sourced market lead", "A problem hypothesis from a public report",
            "Buyer segment unknown", "United States",
        )
        evidence_id = self.manager.venture.add_evidence(
            opportunity["id"], "Public publisher", "https://publisher.example/report",
            "2026-12-17T00:00:00Z", "The report describes an industry condition.",
            "hypothesis", 0.35,
        )
        class StubVerifier:
            def verify_url(self, url):
                return {
                    "requested_url": url, "final_url": url,
                    "domain": "publisher.example", "fetched_at": "2026-12-17T00:01:00Z",
                    "http_status": 200, "content_type": "text/html",
                    "content_sha256": "abc123", "status": "reachable_metadata_only",
                    "page_title": "Industry condition report",
                    "page_description": "Publisher summary",
                    "canonical_url": url, "excerpt": "A short publisher excerpt.",
                    "error": None,
                }
        self.manager.venture.verify_evidence_source(
            opportunity["id"], evidence_id, StubVerifier()
        )
        plan = self.manager.opportunity_planner.plan(opportunity["id"])
        research = next(p for p in plan["work_packages"] if p["lead_agent"] == "research")
        capture = CaptureModel()
        research_agent = next(a for a in self.manager.agents if a.key == "research")
        research_agent.model = capture
        result = self.manager.execute_work_package(research["id"])
        self.assertEqual(result["status"], "submitted_for_independent_review")
        self.assertIn("reachable_metadata_only", capture.prompts[0])
        self.assertIn("not the truth of the source claim", capture.prompts[0])
        artifact = Path(result["artifact_path"]).read_text(encoding="utf-8")
        self.assertIn("Industry condition report", artifact)
        self.assertIn("do not verify the underlying claims", artifact)

    def test_agency_manager_coaching_history_is_injected_into_next_assignment(self):
        class CaptureModel:
            connected = True
            base = "http://127.0.0.1:11434"
            def __init__(self):
                self.prompts = []
            def complete(self, system, prompt, timeout=90):
                self.prompts.append(prompt)
                return "A revised, evidence-conscious research draft."

        opportunity = self.manager.venture.create_opportunity(
            "Regional maintenance service gap",
            "Operators report long service delays",
            "Regional equipment operators",
            "Southeastern United States",
        )
        self.manager.venture.add_evidence(
            opportunity["id"], "Industry report", "https://agency.example/report",
            "2026-12-16T00:00:00Z", "Report documents a service backlog",
            "observation", 0.8,
        )
        plan = self.manager.opportunity_planner.plan(opportunity["id"])
        research = next(p for p in plan["work_packages"] if p["lead_agent"] == "research")
        for index, accepted in enumerate([True, False, False], start=1):
            self.manager.performance.record_work_outcome(
                "Market Research", "Business Strategy",
                "prior-review-" + str(index), accepted,
                3 if accepted else 1, 3, "Prior independent artifact review.",
            )
        capture = CaptureModel()
        research_agent = next(a for a in self.manager.agents if a.key == "research")
        research_agent.model = capture
        result = self.manager.execute_work_package(research["id"])
        self.assertEqual(result["status"], "submitted_for_independent_review")
        self.assertIn("MANAGER COACHING", capture.prompts[0])
        self.assertIn("prior independent artifact review", capture.prompts[0].lower())
        self.assertIn("external_permissions_changed", capture.prompts[0])
        self.assertIn("false", capture.prompts[0].lower())

    def test_accepted_creative_work_is_recognized_by_evidence_and_reviewer(self):
        class ReviewModel:
            connected = True
            base = "http://127.0.0.1:11434"
            def complete(self, system, prompt, timeout=90):
                criteria_text = prompt.split("Acceptance criteria: ", 1)[1].split("\nSubmitted artifact:", 1)[0]
                criteria = json.loads(criteria_text)
                return json.dumps({
                    "decision": "accept",
                    "criteria": [
                        {"criterion": item, "passed": True, "reason": "The artifact demonstrates this criterion."}
                        for item in criteria
                    ],
                    "blockers": [],
                    "summary": "All internal artifact criteria are demonstrated.",
                })

        opportunity = self.manager.venture.create_opportunity(
            "Creative distribution opportunity",
            "A narrow buyer segment is underserved",
            "A specific buyer segment",
            "United States",
        )
        self.manager.venture.add_evidence(
            opportunity["id"], "Industry report", "https://agency.example/report",
            "2026-12-16T00:00:00Z", "The report identifies a possible segment",
            "observation", 0.7,
        )
        package = self.manager.work_packages.create(
            project_id="opportunity:" + opportunity["id"],
            objective="Create differentiated creative concepts",
            deliverable="Original campaign concepts",
            acceptance_criteria=[
                "Original creative concepts are useful and audience-appropriate",
                "The specialist demonstrates initiative by identifying an overlooked angle",
            ],
            lead_agent="content",
            reviewer_agent="brand",
        )
        content_agent = next(a for a in self.manager.agents if a.key == "content")
        content_agent.model = OfflineModel()
        submitted = self.manager.execute_work_package(package["id"])
        self.assertEqual(submitted["status"], "submitted_for_independent_review")
        self.manager.model = ReviewModel()
        reviewed = self.manager.execute_work_package_review(package["id"])
        self.assertEqual(reviewed["status"], "accepted")
        profile = self.manager.performance.profile("Content & Creative")
        self.assertEqual(profile["accepted_work_packages"], 1)
        self.assertEqual(profile["recognition_count"], 3)
        categories = {item["category"] for item in self.manager.performance.recognitions("Content & Creative")}
        self.assertEqual(categories, {"quality", "creativity", "initiative"})
        self.assertEqual(profile["verified_outcomes"], 0)

    def test_autonomous_queue_runs_only_on_loopback_model(self):
        remote = OfflineModel()
        remote.connected = True
        remote.base = "https://api.example.com/v1"
        self.manager.model = remote
        self.assertFalse(self.manager.can_autorun_local_research)
        self.assertEqual(
            self.manager.execute_next_ready_work_package()["status"], "paused"
        )

        local_manager = AgencyManager(
            self.store, LocalModel(), self.root / "local-workspaces"
        )
        opportunity = local_manager.venture.create_opportunity(
            "Regional maintenance service gap",
            "Operators report long service delays",
            "Regional equipment operators",
            "Southeastern United States",
        )
        local_manager.venture.add_evidence(
            opportunity["id"], "Industry report",
            "https://agency.example/report", "2026-12-16T00:00:00Z",
            "Report documents a service backlog", "observation", 0.8,
        )
        local_manager.opportunity_planner.plan(opportunity["id"])
        result = local_manager.execute_next_ready_work_package()
        self.assertEqual(result["status"], "submitted_for_independent_review")
        self.assertEqual(result["generation_mode"], "model")
        self.assertFalse(local_manager.can_autorun_local_research is False)

    def test_business_financial_and_sale_audit_api_routes(self):
        profile = self.manager.business_continuity.register("api-business", 0.2)
        approval = self.manager.business_continuity.request_activation_approval(
            "api-business", "Verified launch readiness"
        )
        self.store.decide_approval(approval["approval_id"], "approved")
        self.manager.business_continuity.activate(
            "api-business", approval["approval_id"], "launch://verified"
        )

        from architect.config import SETTINGS
        original_token = SETTINGS.owner_token
        object.__setattr__(SETTINGS, "owner_token", "test-owner-token-with-at-least-32-characters")
        server = ArchitectHTTPServer(("127.0.0.1", 0), make_handler(self.manager))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = "http://127.0.0.1:" + str(server.server_address[1])

        def request(path, payload=None, token="test-owner-token-with-at-least-32-characters"):
            body = None if payload is None else json.dumps(payload).encode()
            headers = {"Authorization": "Bearer " + token} if token else {}
            if body is not None:
                headers["Content-Type"] = "application/json"
            req = urllib.request.Request(
                base + path, data=body, headers=headers,
                method="POST" if body is not None else "GET",
            )
            with urllib.request.urlopen(req, timeout=5) as response:
                return json.loads(response.read())

        try:
            for bad_token in ("", "incorrect-owner-token"):
                with self.assertRaises(urllib.error.HTTPError) as rejected:
                    request("/api/status", token=bad_token)
                self.assertEqual(rejected.exception.code, 401)
            listing = request(
                "/api/business-continuity/api-business/request-listing-approval",
                {"details": "Owner reviewed public sale listing and disclosures"},
            )
            request("/api/approvals/" + listing["approval_id"], {"decision": "approved"})
            request("/api/business-continuity/api-business/sale-status", {
                "sale_status": "listed",
                "evidence_ref": "listing://verified",
                "owner_approval_ref": listing["approval_id"],
            })
            history = request("/api/business-continuity/api-business/sale-history")
            self.assertEqual(history[0]["evidence_ref"], "listing://verified")

            with self.assertRaises(urllib.error.HTTPError) as unlinked:
                request("/api/business-continuity/api-business/financial-allocation", {
                    "period": "2026-Q4",
                    "reconciliation_confirmed": True,
                    "evidence_ref": "ledger://verified/2026-Q4",
                    "taxes_due": 100, "debt_obligations": 50,
                    "working_capital_need": 100, "maintenance_and_capex": 50,
                    "reserve_contribution": 100,
                })
            self.assertEqual(unlinked.exception.code, 404)
            records = request("/api/business-continuity/api-business/financial-allocations")
            self.assertEqual(records, [])
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
            object.__setattr__(SETTINGS, "owner_token", original_token)

    def test_assigned_reviewer_checks_every_criterion_and_cannot_verify_sources(self):
        class ReviewModel:
            connected = True
            base = "http://127.0.0.1:11434"
            def __init__(self, response):
                self.response = response
            def complete(self, system, prompt, timeout=90):
                return self.response

        criteria = ["Includes source references", "Labels unknowns"]
        package = self.manager.work_packages.create(
            "opportunity:review-test", "Review evidence discipline",
            "Evidence review", criteria, "research", reviewer_agent="strategy",
        )
        self.manager.work_packages.start(package["id"])
        artifact = self.manager.work_package_artifact_path(package["id"])
        artifact.parent.mkdir(parents=True, exist_ok=True)
        artifact.write_text(
            "Source references: https://source.example/report\nUnknowns: supplier costs remain unknown.",
            encoding="utf-8",
        )
        self.manager.work_packages.submit_for_review(
            package["id"], "work-package://" + package["id"]
        )
        valid = {
            "decision": "accept",
            "criteria": [
                {"criterion": criteria[0], "passed": True, "reason": "Reference is present."},
                {"criterion": criteria[1], "passed": True, "reason": "Unknowns are explicit."},
            ],
            "blockers": [],
            "summary": "The artifact meets the two stated documentation criteria.",
        }
        self.manager.model = ReviewModel(json.dumps(valid))
        result = self.manager.execute_work_package_review(package["id"])
        self.assertEqual(result["status"], "accepted")
        self.assertEqual(result["source_verification"], "not_performed")
        self.assertIn("External source verification: not performed.", result["review_notes"])
        self.assertIn("external source authenticity", result["warning"])

        second = self.manager.work_packages.create(
            "opportunity:review-test", "Reject incomplete review output",
            "Second evidence review", criteria, "research", reviewer_agent="strategy",
        )
        self.manager.work_packages.start(second["id"])
        second_artifact = self.manager.work_package_artifact_path(second["id"])
        second_artifact.write_text("Incomplete draft", encoding="utf-8")
        self.manager.work_packages.submit_for_review(
            second["id"], "work-package://" + second["id"]
        )
        self.manager.model = ReviewModel('{"decision":"accept","criteria":[]}')
        rejected = self.manager.execute_next_ready_work_package()
        self.assertEqual(rejected["status"], "revision_required")
        self.assertIn("omitted or duplicated", rejected["review_notes"])

    def test_independent_work_review_records_project_scoped_learning_without_claiming_market_truth(self):
        project = self.store.create_project("Learning workspace", "A real project")
        criteria = ["Documents a source", "States unknowns"]
        package = self.manager.work_packages.create(
            project["id"], "Review a research artifact", "Evidence discipline review",
            criteria, "research", reviewer_agent="strategy",
        )
        self.manager.work_packages.start(package["id"])
        artifact = self.manager.work_package_artifact_path(package["id"])
        artifact.parent.mkdir(parents=True, exist_ok=True)
        artifact.write_text(
            "Source: https://public.example/report\\nUnknown: buyer demand not validated.",
            encoding="utf-8",
        )
        self.manager.work_packages.submit_for_review(
            package["id"], "work-package://" + package["id"]
        )
        response = {
            "decision": "accept",
            "criteria": [
                {"criterion": criteria[0], "passed": True, "reason": "Source reference is present."},
                {"criterion": criteria[1], "passed": True, "reason": "Buyer demand is explicitly unknown."},
            ],
            "blockers": [], "summary": "Artifact met internal documentation criteria.",
        }
        class ReviewModel:
            connected = True
            base = "http://127.0.0.1:11434"
            def complete(self, system, prompt, timeout=90):
                return json.dumps(response)
        self.manager.model = ReviewModel()
        result = self.manager.execute_work_package_review(package["id"])
        self.assertEqual(result["status"], "accepted")
        lessons = self.store.learning_records(project["id"], include_agency=False)
        self.assertEqual(len(lessons), 1)
        self.assertEqual(lessons[0]["event_type"], "success")
        self.assertEqual(lessons[0]["evidence_class"], "hypothesis")
        self.assertIn("External source verification was not performed", lessons[0]["observed_result"])
        self.assertNotIn(lessons[0]["id"], {
            item["id"] for item in self.store.learning_records(
                project_id=None, include_agency=True
            )
        })

    def test_signal_investigation_queue_is_exposed_to_dashboard_api(self):
        self.manager.venture.record_market_signals([{
            "topic": "Public industrial backlog headline",
            "source": "https://publisher.example/backlog",
            "signal_type": "industry_news",
            "query": "industrial backlog",
        }], "United States")
        server = ArchitectHTTPServer(("127.0.0.1", 0), make_handler(self.manager))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = "http://127.0.0.1:" + str(server.server_address[1])
        try:
            req = urllib.request.Request(base + "/api/signal-investigations", headers={"Authorization": "Bearer " + "test-owner-token-with-at-least-32-characters"}, method="GET")
            with patch("architect.server.authorize", return_value=True):
                with urllib.request.urlopen(req, timeout=5) as response:
                    queue = json.loads(response.read())
            self.assertEqual(len(queue), 1)
            self.assertEqual(queue[0]["topic"], "Public industrial backlog headline")
            self.assertEqual(queue[0]["status"], "queued")
            claimed = self.manager.venture.claim_next_signal_investigation()
            self.manager.venture.record_signal_investigation_source(
                claimed["signal_id"],
                {"source": "https://publisher.example/related", "source_name": "Publisher",
                 "topic": "Related story"},
                {"status": "reachable_metadata_only", "domain": "publisher.example",
                 "fetched_at": "2026-12-17T00:00:00Z"},
            )
            self.manager.venture.complete_signal_investigation(
                claimed["signal_id"], "insufficient_sources", {"reason": "Not enough domains"}
            )
            for suffix, expected_key in (("/sources", "source_url"), ("/events", "event_type")):
                history_req = urllib.request.Request(
                    base + "/api/signal-investigations/" + claimed["signal_id"] + suffix,
                    headers={"Authorization": "Bearer " + "test-owner-token-with-at-least-32-characters"},
                    method="GET",
                )
                with patch("architect.server.authorize", return_value=True):
                    with urllib.request.urlopen(history_req, timeout=5) as response:
                        history = json.loads(response.read())
                self.assertTrue(history)
                self.assertIn(expected_key, history[0])
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    def test_source_verification_endpoint_uses_selected_opportunity_evidence(self):
        opportunity = self.manager.venture.create_opportunity(
            "Source verification route test", "A hypothesis, not a confirmed problem",
            "Unknown buyer group", "United States",
        )
        evidence_id = self.manager.venture.add_evidence(
            opportunity["id"], "Publisher", "https://publisher.example/report",
            "2026-12-17T00:00:00Z", "Publisher reports a possible market issue.",
            "hypothesis", 0.3,
        )
        calls = []
        self.manager.venture.verify_evidence_source = lambda oid, eid: (
            calls.append((oid, eid)) or {
                "id": "fetch-test", "opportunity_id": oid, "evidence_id": eid,
                "status": "reachable_metadata_only",
                "warning": "Reachability is not claim verification.",
            }
        )
        self.manager.venture.source_fetches = lambda oid, eid=None: [{
            "id": "fetch-test", "opportunity_id": oid, "evidence_id": eid,
            "status": "reachable_metadata_only",
        }]
        server = ArchitectHTTPServer(("127.0.0.1", 0), make_handler(self.manager))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = "http://127.0.0.1:" + str(server.server_address[1])
        try:
            req = urllib.request.Request(
                base + "/api/opportunities/" + opportunity["id"] +
                "/evidence/" + evidence_id + "/verify",
                data=b"{}",
                headers={"Content-Type": "application/json", "Authorization": "Bearer " + "test-owner-token-with-at-least-32-characters"},
                method="POST",
            )
            with patch("architect.server.authorize", return_value=True):
                with urllib.request.urlopen(req, timeout=5) as response:
                    result = json.loads(response.read())
            self.assertEqual(result["status"], "reachable_metadata_only")
            self.assertEqual(calls, [(opportunity["id"], evidence_id)])
            history_req = urllib.request.Request(
                base + "/api/opportunities/" + opportunity["id"] +
                "/evidence/" + evidence_id + "/fetches",
                headers={"Authorization": "Bearer " + "test-owner-token-with-at-least-32-characters"},
                method="GET",
            )
            with patch("architect.server.authorize", return_value=True):
                with urllib.request.urlopen(history_req, timeout=5) as response:
                    history = json.loads(response.read())
            self.assertEqual(history[0]["id"], "fetch-test")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    def test_approval_state_is_one_way(self):
        p=self.store.create_project("Demo","idea")
        aid=self.store.request_approval(p["id"],"publish","review")
        self.store.decide_approval(aid,"approved")
        self.assertEqual(self.store.approvals(p["id"])[0]["status"],"approved")
        with self.assertRaises(ValueError):
            self.store.decide_approval(aid,"approved")

    def test_trust_does_not_authorize_external_actions(self):
        self.assertTrue(permitted("draft_content",TrustLevel.TRAINING))
        self.assertFalse(permitted("publish_content",TrustLevel.TRUSTED))
        self.assertFalse(permitted("purchase",TrustLevel.TRUSTED))

    def test_schedule_is_persisted(self):
        p=self.store.create_project("Demo","idea")
        sid=self.store.add_schedule(p["id"],"weekly review",10080)
        self.assertEqual(self.store.schedules(p["id"])[0]["id"],sid)
        self.assertEqual(self.store.due_schedules(),[])

    def test_html_output_escapes_owner_text(self):
        p=self.manager.create_project("A <script>alert(1)</script>","Idea <img src=x>")
        preview=next(a for a in p["artifacts"] if a["kind"]=="website_preview")
        content=Path(preview["path"]).read_text()
        self.assertNotIn("<script>",content)
        self.assertIn("&lt;script&gt;",content)


    def test_external_action_gateway_requires_matching_approval_and_adapter(self):
        p=self.store.create_project("Demo","idea")
        gateway=ActionGateway(self.store)
        class Adapter:
            def execute(self,payload): return {"accepted":payload["value"]}
        gateway.register("publish",Adapter())
        publish_payload = {
            "value": "draft", "approved_cost_amount": 0,
            "approved_cost_currency": "USD", "idempotency_key": "publish-draft-001",
        }
        aid=self.store.request_action_approval(
            p["id"], "publish", publish_payload, "Publish the reviewed draft at zero cost"
        )
        self.store.decide_approval(aid,"approved")
        with self.assertRaises(ApprovalRequired):
            gateway.execute(p["id"],"publish",aid,publish_payload)
        self.store.set_trust(p["id"], "TRUSTED")
        with self.assertRaisesRegex(ApprovalRequired, "emergency stop"):
            gateway.execute(p["id"],"publish",aid,publish_payload)
        self.store.set_emergency_stop(False, actor="test_owner")
        self.store.configure_action_budget(p["id"], 0, 0, "USD")
        self.assertEqual(gateway.execute(p["id"],"publish",aid,publish_payload),{"accepted":"draft"})
        with self.assertRaises(ApprovalRequired):
            gateway.execute(p["id"],"publish",aid,publish_payload)
        with self.store.db() as db:
            rows = db.execute(
                "SELECT action_name,payload_hash,outcome,result_hash,actor,trust_level,result_summary,cost_amount,cost_currency FROM action_audit"
            ).fetchall()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["action_name"], "publish")
            self.assertEqual(rows[0]["outcome"], "completed")
            self.assertEqual(len(rows[0]["payload_hash"]), 64)
            self.assertEqual(len(rows[0]["result_hash"]), 64)
            self.assertEqual(rows[0]["actor"], "owner_approved_gateway")
            self.assertEqual(rows[0]["trust_level"], "TRUSTED")
            self.assertIn("result_keys", rows[0]["result_summary"])
            self.assertEqual(rows[0]["cost_amount"], 0)
            self.assertEqual(rows[0]["cost_currency"], "USD")
            with self.assertRaises(Exception):
                db.execute("UPDATE action_audit SET outcome='tampered'")


    def test_spending_actions_require_payload_bound_owner_approval_and_daily_budget(self):
        project = self.store.create_project("Spend guard", "budget test")
        gateway = ActionGateway(self.store)
        class PurchaseAdapter:
            def execute(self, payload):
                return {"purchased": payload["item"]}
        gateway.register("purchase", PurchaseAdapter())
        payload = {
            "item": "domain renewal",
            "approved_cost_amount": 40,
            "approved_cost_currency": "USD",
            "idempotency_key": "purchase-domain-renewal-001",
        }
        approval_id = self.store.request_action_approval(
            project["id"], "purchase", payload, "Renew the reviewed domain for $40"
        )
        self.store.decide_approval(approval_id, "approved")
        self.store.set_trust(project["id"], "TRUSTED")
        self.store.set_emergency_stop(False)
        with self.assertRaises(ApprovalRequired):
            gateway.execute(project["id"], "purchase", approval_id, payload)
        self.store.configure_action_budget(project["id"], 50, 45, "USD")
        with self.assertRaises(ValueError):
            self.store.configure_action_budget(project["id"], float("nan"), 1, "USD")
        with self.assertRaises(ValueError):
            self.store.configure_action_budget(project["id"], 10, float("inf"), "USD")
        altered = {**payload, "approved_cost_amount": 39}
        with self.assertRaises(ApprovalRequired):
            gateway.execute(project["id"], "purchase", approval_id, altered)
        self.assertEqual(
            gateway.execute(project["id"], "purchase", approval_id, payload),
            {"purchased": "domain renewal"},
        )
        second_payload = {
            "item": "email service", "approved_cost_amount": 20,
            "approved_cost_currency": "USD",
            "idempotency_key": "purchase-email-service-001",
        }
        second_approval = self.store.request_action_approval(
            project["id"], "purchase", second_payload, "Buy email service for $20"
        )
        self.store.decide_approval(second_approval, "approved")
        with self.assertRaises(ApprovalRequired):
            gateway.execute(project["id"], "purchase", second_approval, second_payload)
        with self.store.db() as db:
            reservations = db.execute(
                "SELECT amount,currency FROM action_budget_reservations WHERE project_id=?",
                (project["id"],),
            ).fetchall()
        self.assertEqual(len(reservations), 1)
        self.assertEqual(reservations[0]["amount"], 40)
        self.assertEqual(reservations[0]["currency"], "USD")
        duplicate_payload = {
            "item": "alternate vendor for same domain renewal",
            "approved_cost_amount": 1,
            "approved_cost_currency": "USD",
            "idempotency_key": "purchase-domain-renewal-001",
        }
        duplicate_approval = self.store.request_action_approval(
            project["id"], "purchase", duplicate_payload,
            "Attempt the same domain renewal again for $1"
        )
        self.store.decide_approval(duplicate_approval, "approved")
        with self.assertRaises(ApprovalRequired):
            gateway.execute(project["id"], "purchase", duplicate_approval, duplicate_payload)
        with self.store.db() as db:
            keys = db.execute(
                "SELECT idempotency_key,payload_hash FROM action_idempotency WHERE project_id=?",
                (project["id"],),
            ).fetchall()
        self.assertEqual(len(keys), 1)
        self.assertEqual(keys[0]["idempotency_key"], "purchase-domain-renewal-001")
        with self.store.db() as db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(
                    "DELETE FROM action_idempotency WHERE project_id=?",
                    (project["id"],),
                )
        with self.store.db() as db:
            audit = db.execute(
                "SELECT cost_amount,cost_currency FROM action_audit WHERE approval_id=?",
                (approval_id,),
            ).fetchone()
        self.assertEqual(audit["cost_amount"], 40)
        self.assertEqual(audit["cost_currency"], "USD")

    def test_action_approval_expires_and_has_bounded_lifetime(self):
        project = self.store.create_project("Expiry", "approval expiry test")
        with self.assertRaisesRegex(ValueError, "between 1 and 168"):
            self.store.request_approval(project["id"], "publish", "invalid", 0)
        approval_id = self.store.request_approval(
            project["id"], "publish", "short-lived", expires_in_hours=1
        )
        approval = next(
            item for item in self.store.approvals(project["id"])
            if item["id"] == approval_id
        )
        self.assertIsNotNone(approval["expires_at"])
        self.store.decide_approval(approval_id, "approved")
        with self.store.db() as db:
            db.execute(
                "UPDATE approval_expirations SET expires_at=? WHERE approval_id=?",
                ("2000-01-01T00:00:00+00:00", approval_id),
            )
        self.assertFalse(self.store.consume_action_approval(
            project["id"], approval_id, "publish", "a" * 64
        ))
        with self.assertRaises(ValueError):
            self.store.request_approval(
                project["id"], "publish", "too long", expires_in_hours=169
            )


    def test_unconfigured_provider_refuses_external_action(self):
        from architect.providers import SupplierProvider
        provider=SupplierProvider()
        self.assertEqual(provider.health()["status"],"not_configured")
        with self.assertRaisesRegex(PermissionError, "ActionGateway"):
            provider.execute({"quote":"request"})

    def test_integrations_are_honest_about_missing_credentials(self):
        rows=IntegrationRegistry().statuses()
        supplier=next(x for x in rows if x.name=="Supplier RFQ / quotes")
        self.assertEqual(supplier.status,"not_configured")


    def test_generated_artifact_routes_require_owner_authorization(self):
        package = self.manager.work_packages.create(
            "opportunity:private-artifact", "Private research artifact",
            "Research output", ["Contains private project research"],
            "research", reviewer_agent="strategy",
        )
        server = ArchitectHTTPServer(("127.0.0.1", 0), make_handler(self.manager))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = "http://127.0.0.1:" + str(server.server_address[1])
        try:
            with patch("architect.server.authorize", return_value=False):
                for path in (
                    "/work-package-artifact/" + package["id"],
                    "/artifact/nonexistent-private-artifact",
                ):
                    request = urllib.request.Request(base + path, method="GET")
                    with self.assertRaises(urllib.error.HTTPError) as raised:
                        urllib.request.urlopen(request, timeout=5)
                    self.assertEqual(raised.exception.code, 401)
                    payload = json.loads(raised.exception.read())
                    self.assertEqual(payload["error"], "Owner authorization required")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)


    def test_external_action_intent_queue_requires_owner_authorization(self):
        server=ArchitectHTTPServer(("127.0.0.1",0),make_handler(self.manager))
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        base="http://127.0.0.1:"+str(server.server_address[1])
        try:
            with patch("architect.server.authorize",return_value=False):
                request=urllib.request.Request(base+"/api/external-action-intents")
                with self.assertRaises(urllib.error.HTTPError) as raised:
                    urllib.request.urlopen(request,timeout=5)
                self.assertEqual(raised.exception.code,401)
            with patch("architect.server.authorize",return_value=True):
                request=urllib.request.Request(base+"/api/external-action-intents?unresolved_only=true")
                with urllib.request.urlopen(request,timeout=5) as response:
                    self.assertEqual(response.status,200)
                    self.assertEqual(json.loads(response.read()),[])
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)


    def test_dashboard_and_api_responses_include_browser_security_headers(self):
        server = ArchitectHTTPServer(("127.0.0.1", 0), make_handler(self.manager))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = "http://127.0.0.1:" + str(server.server_address[1])
        try:
            with urllib.request.urlopen(base + "/", timeout=5) as response:
                self.assertEqual(response.status, 200)
                self.assertIn("text/html", response.headers.get("Content-Type", ""))
                self.assertEqual(response.headers.get("X-Content-Type-Options"), "nosniff")
                self.assertEqual(response.headers.get("X-Frame-Options"), "DENY")
                self.assertEqual(response.headers.get("Referrer-Policy"), "no-referrer")
                self.assertEqual(
                    response.headers.get("Permissions-Policy"),
                    "camera=(), microphone=(), geolocation=()",
                )
                csp = response.headers.get("Content-Security-Policy", "")
                self.assertIn("default-src 'self'", csp)
                self.assertIn("frame-ancestors 'none'", csp)
                self.assertIn("object-src 'none'", csp)
            with patch("architect.server.authorize", return_value=True):
                request = urllib.request.Request(base + "/api/status")
                with urllib.request.urlopen(request, timeout=5) as response:
                    self.assertEqual(response.headers.get("X-Content-Type-Options"), "nosniff")
                    self.assertEqual(response.headers.get("X-Frame-Options"), "DENY")
                    self.assertIn("frame-ancestors 'none'", response.headers.get("Content-Security-Policy", ""))
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)



if __name__=="__main__":
    unittest.main()
