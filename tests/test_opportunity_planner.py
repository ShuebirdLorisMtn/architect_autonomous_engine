import tempfile
import unittest
from pathlib import Path

from architect.venture import VentureRepository
from architect.workflow import OpportunityWorkPlanner, WorkPackageRepository


class OpportunityPlannerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        path = Path(self.tmp.name) / "architect.db"
        self.venture = VentureRepository(path)
        self.packages = WorkPackageRepository(path)
        self.planner = OpportunityWorkPlanner(self.venture, self.packages)
        self.opportunity = self.venture.create_opportunity(
            "Regional equipment maintenance gap",
            "Documented service delays reported by regional operators",
            "Regional industrial operators",
            "Southeastern United States",
        )

    def tearDown(self):
        self.tmp.cleanup()

    def add_evidence(self):
        return self.venture.add_evidence(
            self.opportunity["id"], "Trade publication",
            "https://publisher.example/report", "2026-12-15",
            "Operators report extended maintenance lead times",
            "observation", 0.7,
        )

    def test_plan_requires_sourced_evidence(self):
        with self.assertRaises(ValueError):
            self.planner.plan(self.opportunity["id"])

    def test_plan_assigns_one_lead_and_distinct_reviewer_to_each_role(self):
        self.add_evidence()
        result = self.planner.plan(self.opportunity["id"])
        packages = result["work_packages"]
        self.assertEqual(result["status"], "planned")
        self.assertEqual(len(packages), 12)
        self.assertEqual(len({p["lead_agent"] for p in packages}), 12)
        for package in packages:
            self.assertNotEqual(package["lead_agent"], package["reviewer_agent"])
            self.assertTrue(package["acceptance_criteria"])
            self.assertEqual(package["status"], "queued")
            self.assertTrue(package["deliverable"])

    def test_creative_and_initiative_roles_have_explicit_reviewable_criteria(self):
        self.add_evidence()
        packages = self.planner.plan(self.opportunity["id"])["work_packages"]
        brand = next(p for p in packages if p["lead_agent"] == "brand")
        content = next(p for p in packages if p["lead_agent"] == "content")
        growth = next(p for p in packages if p["lead_agent"] == "growth")
        self.assertTrue(any("distinctive positioning" in item.lower() for item in brand["acceptance_criteria"]))
        self.assertTrue(any("original creative concepts" in item.lower() for item in content["acceptance_criteria"]))
        self.assertTrue(any("original low-cost experiment" in item.lower() for item in growth["acceptance_criteria"]))
        self.assertTrue(any("overlooked distribution opportunity" in item.lower() for item in growth["acceptance_criteria"]))

    def test_plan_dependencies_reference_prior_work_packages(self):
        self.add_evidence()
        packages = self.planner.plan(self.opportunity["id"])["work_packages"]
        ids = {p["id"] for p in packages}
        self.assertTrue(all(set(p["dependencies"]).issubset(ids) for p in packages))
        research = next(p for p in packages if p["lead_agent"] == "research")
        strategy = next(p for p in packages if p["lead_agent"] == "strategy")
        self.assertEqual(research["dependencies"], [])
        self.assertEqual(strategy["dependencies"], [research["id"]])

    def test_plan_is_idempotent(self):
        self.add_evidence()
        first = self.planner.plan(self.opportunity["id"])
        second = self.planner.plan(self.opportunity["id"])
        self.assertEqual(second["status"], "already_planned")
        self.assertEqual(
            {p["id"] for p in first["work_packages"]},
            {p["id"] for p in second["work_packages"]},
        )


if __name__ == "__main__":
    unittest.main()
