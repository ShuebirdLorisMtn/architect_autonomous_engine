import sqlite3
import tempfile
import unittest
from pathlib import Path

from architect.performance import AgentPerformanceRepository, calculate_score
from architect.agents import AGENT_TYPES, validate_agent_roster


class AgentPerformanceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.repo = AgentPerformanceRepository(Path(self.temp.name) / "performance.sqlite")

    def tearDown(self):
        self.temp.cleanup()

    def test_performance_connection_enables_wal_and_foreign_keys(self):
        with self.repo.db() as db:
            self.assertEqual(db.execute('PRAGMA journal_mode').fetchone()[0].lower(), 'wal')
            self.assertEqual(db.execute('PRAGMA foreign_keys').fetchone()[0], 1)

    def scores(self, outcome=4.5):
        return {
            "accuracy": 4.5, "work_quality": 4.5, "initiative": 4.0,
            "creativity": 4.0, "teamwork": 4.0, "resource_discipline": 4.5,
            "real_world_results": outcome,
        }

    def test_weighted_score_renormalizes_when_outcome_is_not_mature(self):
        score, checked = calculate_score({
            "accuracy": 4, "work_quality": 4, "initiative": 4,
            "creativity": 4, "teamwork": 4, "resource_discipline": 4,
        })
        self.assertEqual(score, 4.0)
        self.assertNotIn("real_world_results", checked)

    def test_rejects_self_review_and_unverified_outcome_claim(self):
        with self.assertRaises(ValueError):
            self.repo.record_evaluation("Market Research", "market research", "week 1",
                "audit:1", "Review", self.scores(), True)
        with self.assertRaises(ValueError):
            self.repo.record_evaluation("Market Research", "Chief Architect", "week 1",
                "audit:2", "Review", self.scores(), False)

    def test_advancement_requires_repeated_reviews_and_verified_outcomes(self):
        for i in range(4):
            self.repo.record_evaluation("Market Research", "Chief Architect", f"week {i}",
                f"audit:{i}", "Evidence-backed review", self.scores(), True)
        self.assertEqual(self.repo.profile("Market Research")["level"], "Apprentice")
        self.repo.record_evaluation("Market Research", "Agency Manager", "week 5",
            "audit:5", "Evidence-backed review", self.scores(), True)
        profile = self.repo.profile("Market Research")
        self.assertEqual(profile["level"], "Proven Specialist")
        self.assertFalse(profile["autonomy_permissions_changed"])

    def test_recent_quality_decline_demotes_performance_standing(self):
        strong = self.scores()
        weak = {key: 2.0 for key in strong}
        for i in range(10):
            self.repo.record_evaluation("Operations", "Chief Architect", f"strong-{i}",
                f"audit:strong-{i}", "Consistently strong verified delivery", strong, True)
        self.assertEqual(self.repo.profile("Operations")["level"], "Senior Specialist")
        for i in range(10):
            self.repo.record_evaluation("Operations", "Agency Manager", f"weak-{i}",
                f"audit:weak-{i}", "Recent work did not meet the role standard", weak, True)
        profile = self.repo.profile("Operations")
        self.assertEqual(profile["level"], "Apprentice")
        self.assertIn("accuracy", profile["development_areas"])
        self.assertEqual(profile["recommended_management_action"], "reduce_responsibility_and_coach")

    def test_management_decisions_are_evidence_linked_and_persistent(self):
        action = self.repo.record_management_action(
            "Operations", "reduce_responsibility",
            "Three consecutive reviews fell below role standard",
            "audit:performance-review-series-9", "Agency Manager")
        self.assertEqual(action["action"], "reduce_responsibility")
        self.assertEqual(self.repo.management_actions("Operations")[0]["id"], action["id"])
        with self.assertRaises(sqlite3.IntegrityError):
            with self.repo.db() as db:
                db.execute("UPDATE agent_management_actions SET reason='rewritten' WHERE id=?", (action["id"],))
        with self.assertRaises(sqlite3.IntegrityError):
            with self.repo.db() as db:
                db.execute("DELETE FROM agent_management_actions WHERE id=?", (action["id"],))
        with self.assertRaises(ValueError):
            self.repo.record_management_action(
                "Operations", "reduce_responsibility", "No evidence supplied", "", "Agency Manager")

    def test_creativity_is_a_supported_recognition_category(self):
        self.repo.record_recognition(
            "Product & Offer", "creativity",
            "Designed a distinct, feasible offer improvement",
            "review:creative-1", "Agency Manager")
        self.assertEqual(self.repo.profile("Product & Offer")["recognition_count"], 1)

    def test_integrity_flag_blocks_advancement(self):
        for i in range(5):
            self.repo.record_evaluation("Finance", "Chief Architect", f"week {i}",
                f"audit:{i}", "Review", self.scores(), True, integrity_flag=(i == 4))
        self.assertEqual(self.repo.profile("Finance")["level"], "Apprentice")
        self.assertEqual(self.repo.profile("Finance")["integrity_flags"], 1)

    def test_recognition_requires_evidence_and_does_not_change_permissions(self):
        with self.assertRaises(ValueError):
            self.repo.record_recognition("Analytics", "impact", "Prevented a bad decision", "", "Owner")
        self.repo.record_recognition("Analytics", "risk_prevention",
            "Identified an unsupported revenue assumption before commitment",
            "audit:event-27", "Owner")
        self.assertEqual(self.repo.profile("Analytics")["recognition_count"], 1)
        self.assertFalse(self.repo.profile("Analytics")["autonomy_permissions_changed"])

    def test_scores_are_bounded(self):
        bad = self.scores()
        bad["accuracy"] = 6
        with self.assertRaises(ValueError):
            calculate_score(bad)


    def test_all_specialists_have_a_baseline_profile_before_their_first_review(self):
        profiles = self.repo.profiles()
        self.assertEqual(len(profiles), len(AGENT_TYPES))
        self.assertTrue(all(item["evaluation_count"] == 0 for item in profiles))
        self.assertTrue(all(item["recommended_management_action"] == "establish_baseline" for item in profiles))

    def test_agent_reviews_are_role_specific_and_profiles_are_not_ranked(self):
        research = self.repo.profile("Market Research")
        finance = self.repo.profile("Unit Economics & Finance")
        self.assertIn("demand validation", research["role_review_guide"])
        self.assertIn("Traceable inputs", finance["role_review_guide"])
        self.assertNotIn("rank", research)
        self.assertNotIn("leaderboard", research)

    def test_specialist_roster_has_one_unique_owner_per_role(self):
        self.assertTrue(validate_agent_roster())
        duplicate_roster = AGENT_TYPES + [AGENT_TYPES[0]]
        with self.assertRaises(ValueError):
            validate_agent_roster(duplicate_roster)
        self.assertEqual(len({agent.key for agent in AGENT_TYPES}), len(AGENT_TYPES))


    def test_shared_achievement_credits_every_contributor_without_ranking(self):
        ids = self.repo.record_shared_recognition(
            ["Market Research", "Finance", "Analytics"], "impact",
            "Together identified and rejected an opportunity with unsupported economics",
            "audit:shared-42", "Chief Architect")
        self.assertEqual(len(ids), 3)
        for agent in ["Market Research", "Finance", "Analytics"]:
            self.assertEqual(self.repo.profile(agent)["recognition_count"], 1)
        with self.assertRaises(ValueError):
            self.repo.record_shared_recognition(
                ["Market Research", "Market Research"], "impact", "Duplicate credit",
                "audit:shared-43", "Chief Architect")


    def test_recognition_and_management_actions_are_idempotent_per_evidence(self):
        first = self.repo.record_recognition(
            "Market Research", "quality", "Accepted research artifact",
            "work-package:review-100", "Agency Manager",
        )
        repeated = self.repo.record_recognition(
            "Market Research", "quality", "Accepted research artifact",
            "work-package:review-100", "Agency Manager",
        )
        self.assertEqual(first, repeated)
        self.assertEqual(self.repo.profile("Market Research")["recognition_count"], 1)
        action = self.repo.record_management_action(
            "Market Research", "coach", "Improve source-backed reasoning",
            "work-package:review-100", "Agency Manager",
        )
        repeated_action = self.repo.record_management_action(
            "Market Research", "coach", "Improve source-backed reasoning",
            "work-package:review-100", "Agency Manager",
        )
        self.assertEqual(action["id"], repeated_action["id"])
        self.assertEqual(self.repo.profile("Market Research")["management_action_count"], 1)
        with self.assertRaises(ValueError):
            self.repo.record_recognition(
                "Market Research", "quality", "Different claim for same evidence",
                "work-package:review-100", "Agency Manager",
            )

    def test_internal_work_package_reviews_are_recorded_without_claiming_real_world_results(self):
        first = self.repo.record_work_outcome(
            "Market Research", "Business Strategy", "work-package-1",
            True, 3, 3, "All three internal acceptance criteria passed.",
        )
        repeated = self.repo.record_work_outcome(
            "Market Research", "Business Strategy", "work-package-1",
            True, 3, 3, "All three internal acceptance criteria passed.",
        )
        self.assertEqual(first["id"], repeated["id"])
        self.assertTrue(first["accepted"])
        profile = self.repo.profile("Market Research")
        self.assertEqual(profile["work_package_review_count"], 1)
        self.assertEqual(profile["accepted_work_packages"], 1)
        self.assertEqual(profile["revision_required_work_packages"], 0)
        self.assertEqual(profile["work_package_acceptance_rate"], 1.0)
        self.assertEqual(profile["verified_outcomes"], 0)
        self.assertEqual(profile["evaluation_count"], 0)

    def test_rejected_internal_review_is_visible_and_cannot_be_rewritten(self):
        item = self.repo.record_work_outcome(
            "Product & Offer", "Business Strategy", "work-package-2",
            False, 1, 4, "Three criteria were not demonstrated.",
        )
        profile = self.repo.profile("Product & Offer")
        self.assertEqual(profile["accepted_work_packages"], 0)
        self.assertEqual(profile["revision_required_work_packages"], 1)
        self.assertEqual(profile["work_package_acceptance_rate"], 0.0)
        with self.assertRaises(ValueError):
            self.repo.record_work_outcome(
                "Product & Offer", "Business Strategy", "work-package-2",
                True, 4, 4, "Attempt to overwrite the review.",
            )
        with self.repo.db() as db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(
                    "UPDATE agent_work_outcomes SET accepted=1 WHERE id=?",
                    (item["id"],),
                )
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(
                    "DELETE FROM agent_work_outcomes WHERE id=?",
                    (item["id"],),
                )

    def test_manager_guidance_reduces_scope_after_repeated_revision_required_reviews(self):
        for index, accepted in enumerate([True, False, False], start=1):
            self.repo.record_work_outcome(
                "Market Research", "Business Strategy", "poor-work-" + str(index),
                accepted, 3 if accepted else 1, 3,
                "Independent artifact review.",
            )
        profile = self.repo.profile("Market Research")
        self.assertEqual(
            profile["recommended_management_action"],
            "reduce_responsibility_and_coach",
        )
        self.assertIn("internal artifact quality only", profile["management_note"])
        self.assertFalse(profile["autonomy_permissions_changed"])

    def test_manager_guidance_considers_expanded_scope_after_consistent_acceptance(self):
        for index in range(5):
            self.repo.record_work_outcome(
                "Content & Creative", "Business Strategy", "strong-work-" + str(index),
                True, 3, 3, "Independent artifact review.",
            )
        profile = self.repo.profile("Content & Creative")
        self.assertEqual(
            profile["recommended_management_action"],
            "consider_expanded_responsibility",
        )
        self.assertFalse(profile["autonomy_permissions_changed"])

    def test_internal_work_outcome_validation_rejects_invalid_counts_and_self_review(self):
        with self.assertRaises(ValueError):
            self.repo.record_work_outcome(
                "Market Research", "market research", "work-package-3",
                True, 2, 2, "Self review.",
            )
        with self.assertRaises(ValueError):
            self.repo.record_work_outcome(
                "Market Research", "Business Strategy", "work-package-4",
                True, 3, 2, "Invalid criterion count.",
            )

if __name__ == "__main__":
    unittest.main()
