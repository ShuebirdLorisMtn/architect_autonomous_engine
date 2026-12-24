import sqlite3
import tempfile
import unittest
from pathlib import Path

from architect.venture import (
    VentureRepository, classify_business_scale, evaluate_exit_readiness,
    score_bootstrap_fit, score_opportunity_fit, OPPORTUNITY_FIT_DIMENSIONS,
)


class VentureFoundationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = VentureRepository(Path(self.tmp.name) / "venture.db")

    def tearDown(self):
        self.tmp.cleanup()

    def test_bootstrap_fit_prioritizes_low_capital_recurring_software_without_excluding_physical_models(self):
        shared = {
            "monthly_burn": 20, "time_to_first_revenue_days": 21,
            "gross_margin_pct": 85, "organic_acquisition": True,
            "recurring_revenue": True,
        }
        verified = {"capital-source-1"}
        capital_evidence = {key: ["capital-source-1"] for key in (
            "startup_capital", "monthly_burn", "time_to_first_revenue_days",
            "gross_margin_pct", "organic_acquisition", "recurring_revenue", "business_model",
        )}
        saas = score_bootstrap_fit({
            **shared, "startup_capital": 50, "business_model": "micro_saas",
        }, capital_evidence, verified)
        physical = score_bootstrap_fit({
            **shared, "startup_capital": 12000, "business_model": "physical_product",
        }, capital_evidence, verified)
        self.assertGreater(saas["score"], physical["score"])
        self.assertEqual(saas["capital_strategy"], "bootstrap_first")
        self.assertTrue(physical["eligible"])
        self.assertEqual(physical["status"], "rankable")

    def test_bootstrap_fit_does_not_invent_missing_costs_or_economics(self):
        result = score_bootstrap_fit({"business_model": "saas"})
        self.assertEqual(result["status"], "insufficient_data")
        self.assertIsNone(result["score"])
        self.assertIn("startup_capital", result["missing_inputs"])
        complete = {
            "startup_capital": -1, "monthly_burn": 10,
            "time_to_first_revenue_days": 10, "gross_margin_pct": 90,
            "organic_acquisition": True, "recurring_revenue": True,
            "business_model": "saas",
        }
        evidence = {key: ["verified"] for key in complete}
        with self.assertRaises(ValueError):
            score_bootstrap_fit(complete, evidence, {"verified"})
        no_proof = score_bootstrap_fit({
            **{key: (0 if key in ("startup_capital", "monthly_burn", "time_to_first_revenue_days", "gross_margin_pct") else value)
               for key, value in complete.items()},
        }, evidence, set())
        self.assertEqual(no_proof["status"], "insufficient_data")
        self.assertIsNone(no_proof["score"])

    def test_opportunities_rank_by_verified_bootstrap_fit_not_unverified_model_guesses(self):
        capital_fields = (
            "startup_capital", "monthly_burn", "time_to_first_revenue_days",
            "gross_margin_pct", "organic_acquisition", "recurring_revenue", "business_model",
        )
        for title, capital, model in (
            ("High overhead physical candidate", 12000, "physical_product"),
            ("Low overhead software candidate", 50, "micro_saas"),
        ):
            opportunity = self.repo.create_opportunity(
                title, "Evidence-backed candidate", "Target buyers", "United States"
            )
            records, readiness = self.add_build_readiness_evidence(opportunity["id"])
            capital_evidence = {
                "startup_capital": [records["capital"]],
                "monthly_burn": [records["capital"]],
                "time_to_first_revenue_days": [records["delivery"]],
                "gross_margin_pct": [records["economics"]],
                "organic_acquisition": [records["buyer_one"]],
                "recurring_revenue": [records["buyer_two"]],
                "business_model": [records["scale"]],
            }
            self.repo.assess(opportunity["id"], {
                "readiness": readiness,
                "capital_profile": {
                    "startup_capital": capital, "monthly_burn": 20,
                    "time_to_first_revenue_days": 21, "gross_margin_pct": 85,
                    "organic_acquisition": True, "recurring_revenue": True,
                    "business_model": model,
                },
                "capital_evidence": capital_evidence,
            })
        ranked = self.repo.opportunities()
        self.assertEqual(ranked[0]["title"], "Low overhead software candidate")
        self.assertEqual(ranked[0]["portfolio_priority"], "bootstrap_candidate")
        self.assertEqual(ranked[1]["title"], "High overhead physical candidate")
        self.assertTrue(ranked[1]["bootstrap_fit"]["eligible"])

    def test_venture_connection_enables_wal_and_foreign_keys(self):
        with self.repo.db() as db:
            self.assertEqual(db.execute('PRAGMA journal_mode').fetchone()[0].lower(), 'wal')
            self.assertEqual(db.execute('PRAGMA foreign_keys').fetchone()[0], 1)

    def add_build_readiness_evidence(self, opportunity_id):
        records = {}
        definitions = [
            ("buyer_one", "buyer-one.example", "observation", "A buyer interview confirmed recurring service delays."),
            ("buyer_two", "buyer-two.example", "observation", "A second buyer confirmed willingness to pay."),
            ("market", "market-data.example", "public_data", "Official market data supports reachable market sizing."),
            ("economics", "supplier-quote.example", "quote", "A documented quote supports input and delivery costs."),
            ("competition", "competition-data.example", "public_data", "Public competitor data supports differentiation analysis."),
            ("delivery", "operations-test.example", "operational_test", "A documented operations test confirms delivery feasibility."),
            ("compliance", "regulator.example", "official_source", "Official requirements were reviewed for this operating model."),
            ("risk", "risk-review.example", "counter_evidence", "A documented counterexample and failure mode was assessed."),
            ("scale", "scale-data.example", "estimate", "Evidence supports a proportionate initial operating scale."),
            ("transfer", "sop-record.example", "documentation", "Transferable operating procedures and asset records exist."),
            ("capital", "finance-record.example", "financial_record", "A documented cash and capital assessment supports the plan."),
        ]
        for key, domain, evidence_type, claim in definitions:
            url = "https://" + domain + "/evidence"
            evidence_id = self.repo.add_evidence(
                opportunity_id, domain, url, "2026-12-17T00:00:00Z",
                claim, evidence_type, 0.8,
            )
            self.repo.record_source_fetch_result(
                opportunity_id, evidence_id,
                {
                    "requested_url": url, "final_url": url, "domain": domain,
                    "fetched_at": "2026-12-17T00:01:00Z",
                    "http_status": 200, "content_type": "text/html",
                    "content_sha256": (key.encode().hex() * 8)[:64],
                    "status": "reachable_dataset", "record_count": 3,
                    "field_names": ["record_id", "claim", "value"],
                    "excerpt": '[{"record_id":"1","claim":"source-backed","value":"observed"}]',
                },
            )
            self.repo.verify_evidence_claim(
                opportunity_id, evidence_id,
                "Owner reviewed the structured source records and confirmed they support this specific evidence claim.",
            )
            records[key] = evidence_id
        readiness = {
            "buyer_demand": {
                "status": "verified", "evidence_ids": [records["buyer_one"], records["buyer_two"]],
                "rationale": "Two independent buyer observations confirm a recurring problem and willingness to pay.",
            },
            "market_size_access": {
                "status": "verified", "evidence_ids": [records["market"]],
                "rationale": "Public market data supports the reachable customer and geography estimate.",
            },
            "unit_economics": {
                "status": "verified", "evidence_ids": [records["economics"]],
                "rationale": "A documented supplier quote supports the cost and margin model.",
            },
            "competitive_position": {
                "status": "verified", "evidence_ids": [records["competition"]],
                "rationale": "Competitor evidence supports a defensible offer and positioning.",
            },
            "delivery_feasibility": {
                "status": "verified", "evidence_ids": [records["delivery"]],
                "rationale": "An operational test supports reliable delivery at the proposed scale.",
            },
            "legal_compliance": {
                "status": "verified", "evidence_ids": [records["compliance"]],
                "rationale": "Official regulatory requirements have been reviewed and addressed.",
            },
            "risk_and_failure_modes": {
                "status": "verified", "evidence_ids": [records["risk"]],
                "rationale": "Counter-evidence and failure modes were reviewed with mitigations.",
            },
            "scale_fit": {
                "status": "verified", "evidence_ids": [records["scale"]],
                "rationale": "Evidence supports the proposed right-sized initial operating model.",
            },
            "transferability": {
                "status": "verified", "evidence_ids": [records["transfer"]],
                "rationale": "Documented procedures and assets support future transfer to a buyer.",
            },
            "capital_and_cash": {
                "status": "verified", "evidence_ids": [records["capital"]],
                "rationale": "Documented cash requirements and working capital support launch planning.",
            },
        }
        return records, readiness

    def test_claim_verification_requires_structured_provenance_and_expires_when_source_changes(self):
        from architect.venture import evaluate_build_readiness
        opportunity = self.repo.create_opportunity(
            "Claim verification", "Test source claim support", "Test buyers", "United States"
        )
        evidence_id = self.repo.add_evidence(
            opportunity["id"], "Public dataset", "https://data.example/records",
            "2026-12-18T00:00:00Z", "Dataset contains actual service demand records.",
            "public_data", 0.5,
        )
        with self.assertRaisesRegex(ValueError, "structured dataset"):
            self.repo.verify_evidence_claim(
                opportunity["id"], evidence_id,
                "Owner checked the source and says the claim is supported."
            )
        self.repo.record_source_fetch_result(opportunity["id"], evidence_id, {
            "requested_url": "https://data.example/records",
            "final_url": "https://data.example/records",
            "domain": "data.example", "fetched_at": "2026-12-18T00:01:00Z",
            "http_status": 200, "content_type": "application/json",
            "content_sha256": "a" * 64, "status": "reachable_dataset",
            "record_count": 12, "field_names": ["service", "region"],
            "excerpt": '[{"service":"repair","region":"AL"}]',
        })
        verified = self.repo.verify_evidence_claim(
            opportunity["id"], evidence_id,
            "Owner reviewed the extracted service and region records and confirmed the claim is supported."
        )
        self.assertEqual(verified["evidence_class"], "verified_fact")
        saved = self.repo.get_opportunity(opportunity["id"])["evidence"][0]
        self.assertEqual(saved["claim_verification_status"], "verified_fact")
        self.repo.record_source_fetch_result(opportunity["id"], evidence_id, {
            "requested_url": "https://data.example/records",
            "final_url": "https://data.example/records",
            "domain": "data.example", "fetched_at": "2026-12-18T00:02:00Z",
            "http_status": 200, "content_type": "text/html",
            "content_sha256": "b" * 64, "status": "reachable_metadata_only",
        })
        saved = self.repo.get_opportunity(opportunity["id"])["evidence"][0]
        self.assertEqual(saved["claim_verification_status"], "unknown")
        with self.repo.db() as db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(
                    "UPDATE evidence_claim_verifications SET verification_note='tampered' WHERE id=?",
                    (verified["id"],),
                )

    def test_metadata_only_source_reachability_cannot_satisfy_build_readiness(self):
        from architect.venture import evaluate_build_readiness
        evidence = [{
            "id": "e1", "evidence_type": "observation",
            "source_url": "https://buyer.example/interview",
            "latest_fetch_status": "reachable_metadata_only",
        }]
        readiness = {
            name: {"status": "verified", "evidence_ids": ["e1"],
                   "rationale": "This is a deliberately unsupported test assertion."}
            for name in (
                "buyer_demand", "market_size_access", "unit_economics",
                "competitive_position", "delivery_feasibility", "legal_compliance",
                "risk_and_failure_modes", "scale_fit", "transferability", "capital_and_cash",
            )
        }
        result = evaluate_build_readiness(readiness, evidence)
        self.assertFalse(result["ready"])
        self.assertTrue(any("source is not verified reachable" in item
                            for item in result["blocking_reasons"]))
        self.assertEqual(result["reachable_source_count"], 0)

    def test_new_database_starts_without_fake_opportunities_or_businesses(self):
        self.assertEqual(self.repo.opportunities(), [])

    def test_scale_classifier_does_not_equate_growth_with_success(self):
        facts = {
            "reachable_customers": 240, "owner_capacity": 1,
            "available_capital": 5000, "market_reach": "local",
            "operational_complexity": "low", "repeatable_delivery": True,
            "growth_intent": "lifestyle",
        }
        result = classify_business_scale(facts)
        self.assertEqual(result["recommended_scale"], "MICRO_LOCAL")
        self.assertTrue(result["provisional"])
        self.assertTrue(result["growth_is_not_automatic"])


    def test_scale_classifier_rejects_boolean_and_nonfinite_numeric_inputs(self):
        base = {
            "reachable_customers": 240, "owner_capacity": 1,
            "available_capital": 0, "market_reach": "local",
            "operational_complexity": "low", "repeatable_delivery": True,
        }
        for key, value in (
            ("reachable_customers", True), ("reachable_customers", float("nan")),
            ("owner_capacity", False), ("owner_capacity", float("inf")),
            ("available_capital", True), ("available_capital", float("-inf")),
        ):
            with self.subTest(key=key, value=value):
                facts = {**base, key: value}
                with self.assertRaises(ValueError):
                    classify_business_scale(facts)

    def test_scale_classifier_requires_repeatable_delivery_boolean(self):
        facts = {
            "reachable_customers": 240, "owner_capacity": 1,
            "available_capital": 0, "market_reach": "local",
            "operational_complexity": "low", "repeatable_delivery": "yes",
        }
        with self.assertRaisesRegex(ValueError, "explicit boolean"):
            classify_business_scale(facts)

    def test_bootstrap_fit_rejects_boolean_and_nonfinite_financial_inputs(self):
        from architect.venture import score_bootstrap_fit
        base = {
            "startup_capital": 0, "monthly_burn": 0,
            "time_to_first_revenue_days": 10, "gross_margin_pct": 80,
            "organic_acquisition": True, "recurring_revenue": True,
            "business_model": "service",
        }
        evidence = {key: ["verified-" + key] for key in base}
        verified = ["verified-" + key for key in base]
        for key, value in (
            ("startup_capital", True), ("monthly_burn", float("nan")),
            ("time_to_first_revenue_days", float("inf")),
            ("gross_margin_pct", float("-inf")),
        ):
            with self.subTest(key=key, value=value):
                with self.assertRaisesRegex(ValueError, "finite non-negative number"):
                    score_bootstrap_fit({**base, key: value}, evidence, verified)


    def test_opportunity_fit_is_persisted_and_exposed_in_portfolio(self):
        opportunity = self.repo.create_opportunity(
            "Portfolio fit candidate", "A sourced customer problem",
            "Target customers", "United States",
        )
        records, _ = self.add_build_readiness_evidence(opportunity["id"])
        profile = {key: 75 for key in OPPORTUNITY_FIT_DIMENSIONS}
        refs = {key: [records["buyer_one"]] for key in OPPORTUNITY_FIT_DIMENSIONS}
        assessment = self.repo.assess(opportunity["id"], {
            "opportunity_fit": profile,
            "opportunity_fit_evidence": refs,
        })
        self.assertEqual(assessment["opportunity_fit"]["status"], "rankable")
        self.assertEqual(assessment["opportunity_fit"]["score"], 75)
        portfolio_item = next(
            item for item in self.repo.opportunities()
            if item["id"] == opportunity["id"]
        )
        self.assertEqual(
            portfolio_item["assessments"][0]["opportunity_fit"]["score"], 75
        )

    def test_opportunity_fit_requires_verified_evidence_for_every_dimension(self):
        from architect.venture import score_opportunity_fit, OPPORTUNITY_FIT_DIMENSIONS
        profile = {key: 80 for key in OPPORTUNITY_FIT_DIMENSIONS}
        incomplete = score_opportunity_fit(profile, {}, {"verified-1"})
        self.assertEqual(incomplete["status"], "insufficient_data")
        self.assertIsNone(incomplete["score"])
        refs = {key: ["verified-1"] for key in OPPORTUNITY_FIT_DIMENSIONS}
        result = score_opportunity_fit(profile, refs, {"verified-1"})
        self.assertEqual(result["status"], "rankable")
        self.assertEqual(result["score"], 80)
        self.assertEqual(result["decision_authority"], "advisory_only")
        self.assertEqual(sum(result["weights"].values()), 100)

    def test_opportunity_fit_rejects_boolean_nonfinite_and_out_of_range_scores(self):
        from architect.venture import score_opportunity_fit, OPPORTUNITY_FIT_DIMENSIONS
        refs = {key: ["verified-1"] for key in OPPORTUNITY_FIT_DIMENSIONS}
        verified = {"verified-1"}
        base = {key: 80 for key in OPPORTUNITY_FIT_DIMENSIONS}
        for value in (True, float("nan"), float("inf"), -1, 101, "80"):
            with self.subTest(value=value):
                profile = {**base, "buyer_demand": value}
                with self.assertRaisesRegex(ValueError, "finite score from 0 to 100"):
                    score_opportunity_fit(profile, refs, verified)

    def test_scale_recommendation_discloses_missing_inputs(self):
        result = classify_business_scale({"growth_intent": "balanced"})
        self.assertEqual(result["confidence"], "low")
        self.assertGreater(len(result["missing_inputs"]), 0)

    def test_exit_readiness_never_claims_sale_ready_from_checklist_score(self):
        result = evaluate_exit_readiness({key: True for key in (
            "verified_financials", "repeatable_revenue", "documented_operations",
            "founder_independence", "transferable_assets", "customer_supplier_transfer",
            "compliance_clearance", "risk_register",
        )})
        self.assertEqual(result["documentation_completeness_pct"], 100)
        self.assertFalse(result["sale_ready"])

    def test_opportunity_requires_all_build_readiness_gates_before_business_creation(self):
        opp = self.repo.create_opportunity(
            "Evidence-backed candidate", "A documented customer problem",
            "Identified buyer group", "United States",
        )
        with self.assertRaises(ValueError):
            self.repo.create_business_from_opportunity(
                opp["id"], "Candidate Business",
                {"growth_intent": "balanced"}, True, True,
            )
        records, readiness = self.add_build_readiness_evidence(opp["id"])
        incomplete = self.repo.assess(opp["id"], {"readiness": {}})
        self.assertFalse(incomplete["build_readiness"]["ready"])
        with self.assertRaisesRegex(ValueError, "Build readiness is incomplete"):
            self.repo.approve_assessment(incomplete["id"], owner_reviewed=True)
        with self.assertRaises(ValueError):
            self.repo.create_business_from_opportunity(
                opp["id"], "Candidate Business",
                {"growth_intent": "balanced"}, True, True,
            )
        assessment = self.repo.assess(opp["id"], {"readiness": readiness})
        self.assertTrue(assessment["build_readiness"]["ready"])
        self.repo.approve_assessment(assessment["id"], owner_reviewed=True)
        built = self.repo.create_business_from_opportunity(
            opp["id"], "Candidate Business",
            {"growth_intent": "balanced"}, True, True,
        )
        self.assertEqual(built["stage"], "building")
        self.assertEqual(built["opportunity_id"], opp["id"])

    def test_evidence_rejects_nonfinite_or_out_of_range_confidence(self):
        opportunity = self.repo.create_opportunity(
            "Evidence validation", "Test evidence confidence bounds",
            "Test operators", "United States",
        )
        for value in (float("nan"), float("inf"), float("-inf"), -0.01, 1.01, True, "not-a-number"):
            with self.subTest(confidence=value):
                with self.assertRaisesRegex(ValueError, "confidence must be a finite number"):
                    self.repo.add_evidence(
                        opportunity["id"], "Publisher", "https://publisher.example/report",
                        "2026-12-20", "A sourced statement requiring review.",
                        "observation", value,
                    )

    def test_evidence_rejects_unsafe_or_malformed_source_urls(self):
        opportunity = self.repo.create_opportunity(
            "Evidence URL validation", "Test source URL restrictions",
            "Test operators", "United States",
        )
        for url in (
            "http://publisher.example/report",
            "https://user:password@publisher.example/report",
            "https://publisher.example:8443/report",
            "https://publisher.example/report#fragment",
            "https://publisher.example:bad/report",
        ):
            with self.subTest(url=url):
                with self.assertRaisesRegex(ValueError, "public HTTPS URLs"):
                    self.repo.add_evidence(
                        opportunity["id"], "Publisher", url, "2026-12-20",
                        "A sourced statement requiring review.",
                    )

    def test_claim_verification_rejects_mismatched_or_malformed_source_provenance(self):
        opportunity = self.repo.create_opportunity(
            "Source binding", "Ensure evidence claims bind to their own source",
            "Test operators", "United States",
        )
        evidence_id = self.repo.add_evidence(
            opportunity["id"], "Publisher", "https://publisher.example/report",
            "2026-12-20", "Publisher reports verified customer activity.",
        )
        self.repo.record_source_fetch_result(opportunity["id"], evidence_id, {
            "requested_url": "https://different.example/records",
            "final_url": "https://different.example/records",
            "content_sha256": "a" * 64, "status": "reachable_dataset",
            "record_count": 5, "field_names": ["customer_id"],
        })
        with self.assertRaisesRegex(ValueError, "does not match the evidence source URL"):
            self.repo.verify_evidence_claim(
                opportunity["id"], evidence_id,
                "Owner reviewed the records and confirmed this claim is supported.",
            )
        self.repo.record_source_fetch_result(opportunity["id"], evidence_id, {
            "requested_url": "https://publisher.example/report",
            "final_url": "https://publisher.example/report",
            "content_sha256": "not-a-sha256", "status": "reachable_dataset",
            "record_count": 5, "field_names": ["customer_id"],
        })
        with self.assertRaisesRegex(ValueError, "incomplete or malformed"):
            self.repo.verify_evidence_claim(
                opportunity["id"], evidence_id,
                "Owner reviewed the records and confirmed this claim is supported.",
            )

    def test_evidence_rejects_invalid_observation_timestamp(self):
        opportunity = self.repo.create_opportunity(
            "Evidence timestamp validation", "Test evidence timestamp parsing",
            "Test operators", "United States",
        )
        with self.assertRaisesRegex(ValueError, "ISO-8601"):
            self.repo.add_evidence(
                opportunity["id"], "Publisher", "https://publisher.example/report",
                "yesterday-ish", "A sourced statement requiring review.",
            )

    def test_source_reachability_is_persisted_without_upgrading_claim_confidence(self):
        opp = self.repo.create_opportunity(
            "Evidence-backed candidate", "Unverified problem hypothesis",
            "Buyer group to be identified", "United States",
        )
        evidence_id = self.repo.add_evidence(
            opp["id"], "Publisher", "https://publisher.example/report",
            "2026-12-17T00:00:00Z", "The publisher reports an industry issue.",
            "observation", 0.4,
        )
        class StubVerifier:
            def verify_url(self, url):
                return {
                    "requested_url": url, "final_url": url,
                    "domain": "publisher.example", "fetched_at": "2026-12-17T00:00:00Z",
                    "http_status": 200, "content_type": "text/html",
                    "content_sha256": "abc123", "status": "reachable_metadata_only",
                    "page_title": "Industry report", "page_description": "Publisher summary",
                    "canonical_url": url, "excerpt": "Short source excerpt.",
                    "error": None,
                }
        result = self.repo.verify_evidence_source(opp["id"], evidence_id, StubVerifier())
        self.assertEqual(result["status"], "reachable_metadata_only")
        self.assertIn("does not verify the evidence claim", result["warning"])
        history = self.repo.source_fetches(opp["id"], evidence_id)
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["page_title"], "Industry report")
        saved = self.repo.get_opportunity(opp["id"])["evidence"][0]
        self.assertEqual(saved["confidence"], 0.4)
        self.assertEqual(saved["evidence_type"], "observation")
        with sqlite3.connect(self.repo.path) as db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(
                    "UPDATE source_fetches SET status='verified' WHERE id=?",
                    (result["id"],),
                )
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("DELETE FROM source_fetches WHERE id=?", (result["id"],))
        self.assertEqual(len(self.repo.source_fetches(opp["id"], evidence_id)), 1)

    def test_market_signals_are_stored_as_signals_not_businesses(self):
        ids = self.repo.record_market_signals([
            {"topic": "Observed topic", "approx_traffic": "10K+", "source": "https://trends.google.com/trending/rss?geo=US"}
        ], "US")
        self.assertEqual(len(ids), 1)
        self.assertEqual(len(self.repo.market_signals()), 1)
        self.assertEqual(self.repo.opportunities(), [])

    def test_new_news_signal_enters_a_recoverable_investigation_queue(self):
        self.repo.record_market_signals([
            {"topic": "Search trend", "source": "https://trends.example/feed",
             "signal_type": "search_trend"},
            {"topic": "Industrial backlog headline", "source": "https://publisher.example/story",
             "source_name": "Publisher", "signal_type": "industry_news", "query": "backlog"},
            {"topic": "Second headline", "source": "https://publisher2.example/story",
             "source_name": "Publisher 2", "signal_type": "industry_news", "query": "shortage"},
        ], "US")
        queue = self.repo.signal_investigation_queue()
        self.assertEqual(len(queue), 1)
        self.assertEqual(queue[0]["topic"], "Industrial backlog headline")
        claimed = self.repo.claim_next_signal_investigation()
        self.assertEqual(claimed["status"], "in_progress")
        self.assertEqual(claimed["attempt_count"], 1)
        completed = self.repo.complete_signal_investigation(
            claimed["signal_id"], "insufficient_sources",
            {"reason": "Only one independent source was reachable"},
        )
        self.assertEqual(completed["status"], "insufficient_sources")
        self.assertIsNone(self.repo.claim_next_signal_investigation())

    def test_stale_signal_investigation_can_be_reclaimed(self):
        self.repo.record_market_signals([{
            "topic": "Supply chain signal", "source": "https://publisher.example/story",
            "signal_type": "industry_news", "query": "supplier shortage",
        }], "US")
        first = self.repo.claim_next_signal_investigation()
        self.repo.complete_signal_investigation(
            first["signal_id"], "failed", {"error": "temporary provider timeout"}
        )
        with self.repo.db() as db:
            db.execute(
                "UPDATE signal_investigations SET updated_at=? WHERE signal_id=?",
                ("2000-01-01T00:00:00+00:00", first["signal_id"]),
            )
        reclaimed = self.repo.claim_next_signal_investigation(stale_minutes=30)
        self.assertEqual(reclaimed["signal_id"], first["signal_id"])
        self.assertEqual(reclaimed["attempt_count"], 2)
        self.repo.complete_signal_investigation(
            first["signal_id"], "failed", {"error": "second temporary provider timeout"}
        )
        with self.repo.db() as db:
            db.execute(
                "UPDATE signal_investigations SET updated_at=? WHERE signal_id=?",
                ("2000-01-01T00:00:00+00:00", first["signal_id"]),
            )
        third = self.repo.claim_next_signal_investigation(stale_minutes=30)
        self.assertEqual(third["attempt_count"], 3)
        self.repo.complete_signal_investigation(
            first["signal_id"], "failed", {"error": "third provider timeout"}
        )
        with self.repo.db() as db:
            db.execute(
                "UPDATE signal_investigations SET updated_at=? WHERE signal_id=?",
                ("2000-01-01T00:00:00+00:00", first["signal_id"]),
            )
        self.assertIsNone(self.repo.claim_next_signal_investigation(stale_minutes=30))
        events = self.repo.signal_investigation_events(first["signal_id"])
        self.assertEqual(
            [event["event_type"] for event in events],
            ["queued", "claimed", "failed", "claimed", "failed", "claimed", "failed"],
        )

    def test_signal_investigation_source_and_event_history_is_append_only(self):
        self.repo.record_market_signals([{
            "topic": "Manufacturing capacity headline",
            "source": "https://publisher.example/story",
            "signal_type": "industry_news", "query": "manufacturing capacity",
        }], "US")
        claimed = self.repo.claim_next_signal_investigation()
        source = {
            "source": "https://publisher.example/related",
            "source_name": "Publisher", "topic": "Related industry report",
            "published_at": "2026-12-17T00:00:00Z",
        }
        fetch = {
            "status": "reachable_dataset", "domain": "publisher.example",
            "fetched_at": "2026-12-17T00:01:00Z", "page_title": "Related report",
        }
        source_id = self.repo.record_signal_investigation_source(
            claimed["signal_id"], source, fetch
        )
        with sqlite3.connect(self.repo.path) as db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(
                    "UPDATE signal_investigation_sources SET fetch_status='verified' WHERE id=?",
                    (source_id,),
                )
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("DELETE FROM signal_investigation_sources WHERE id=?", (source_id,))
            event_id = db.execute(
                "SELECT id FROM signal_investigation_events WHERE signal_id=? "
                "AND event_type='source_checked'",
                (claimed["signal_id"],),
            ).fetchone()[0]
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(
                    "UPDATE signal_investigation_events SET event_type='verified' WHERE id=?",
                    (event_id,),
                )
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("DELETE FROM signal_investigation_events WHERE id=?", (event_id,))
        self.assertEqual(len(self.repo.signal_investigation_sources(claimed["signal_id"])), 1)
        self.assertEqual(
            [e["event_type"] for e in self.repo.signal_investigation_events(claimed["signal_id"])],
            ["queued", "claimed", "source_checked"],
        )

    def test_duplicate_public_signals_are_not_reinserted(self):
        item = {
            "topic": "Order backlog",
            "approx_traffic": None,
            "source": "https://publisher.example/story",
        }
        first = self.repo.record_market_signals([item], "US")
        second = self.repo.record_market_signals([item], "US")
        self.assertEqual(len(first), 1)
        self.assertEqual(second, [])
        self.assertEqual(len(self.repo.market_signals()), 1)

    def test_discovery_schedule_is_persistent_and_interval_gated(self):
        self.assertTrue(self.repo.discovery_due(1440))
        self.repo.record_discovery_run({
            "status": "success", "retrieved_count": 4, "stored_count": 3,
        })
        self.assertFalse(self.repo.discovery_due(1440))
        self.assertEqual(len(self.repo.discovery_runs()), 1)
        with self.assertRaises(ValueError):
            self.repo.discovery_due(1)

    def test_assessment_with_no_evidence_defers(self):
        opp = self.repo.create_opportunity("Candidate", "Problem", "Buyers", "Local")
        result = self.repo.assess(opp["id"], {"market_size": "unknown"})
        self.assertEqual(result["decision"], "defer")
        self.assertEqual(result["status"], "insufficient_evidence")
        self.assertEqual(result["opportunity_fit"]["status"], "not_assessed")


if __name__ == "__main__":
    unittest.main()
