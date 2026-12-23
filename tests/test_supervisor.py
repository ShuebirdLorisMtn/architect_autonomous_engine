import unittest
from datetime import datetime, timezone

from architect.supervisor import AgencyManagerSupervisor


class FakeWorkPackages:
    def __init__(self, packages):
        self.packages = packages
        self.list_calls = 0

    def list(self):
        self.list_calls += 1
        return self.packages


class FakeOpportunities:
    def __init__(self, opportunities):
        self.items = opportunities

    def opportunities(self):
        return self.items


class AgencyManagerSupervisorTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)

    def test_board_identifies_ready_blocked_review_and_stalled_work(self):
        packages = [
            {
                "id": "root", "lead_agent": "research", "status": "accepted",
                "dependencies": [], "attempt_count": 1, "max_attempts": 3,
            },
            {
                "id": "ready", "lead_agent": "strategy", "status": "queued",
                "dependencies": ["root"], "attempt_count": 0, "max_attempts": 3,
            },
            {
                "id": "blocked", "lead_agent": "product", "status": "queued",
                "dependencies": ["missing"], "attempt_count": 0, "max_attempts": 3,
            },
            {
                "id": "review", "lead_agent": "brand", "status": "in_review",
                "dependencies": [], "attempt_count": 1, "max_attempts": 3,
            },
            {
                "id": "retryable", "lead_agent": "sales", "status": "failed",
                "dependencies": [], "attempt_count": 1, "max_attempts": 3,
            },
            {
                "id": "revise", "lead_agent": "analytics", "status": "revision_required",
                "dependencies": [], "attempt_count": 1, "max_attempts": 3,
            },
            {
                "id": "stalled", "lead_agent": "content", "status": "in_progress",
                "dependencies": [], "heartbeat_at": "2026-12-23T11:30:00+00:00",
                "started_at": "2026-12-23T11:20:00+00:00",
                "attempt_count": 1, "max_attempts": 3,
            },
        ]
        repository = FakeWorkPackages(packages)
        board = AgencyManagerSupervisor(repository, stalled_after_seconds=900).board(self.now)

        self.assertEqual(board["ready_work_package_ids"], ["ready"])
        self.assertEqual(board["blocked"][0]["work_package_id"], "blocked")
        self.assertEqual(board["awaiting_review"], ["review"])
        self.assertEqual(board["stalled"][0]["work_package_id"], "stalled")
        self.assertEqual(board["summary"]["ready"], 1)
        self.assertEqual(board["summary"]["blocked"], 1)
        self.assertEqual(board["summary"]["stalled"], 1)
        self.assertEqual(board["retryable_failed"], ["retryable"])
        self.assertEqual(board["revision_required"], ["revise"])
        self.assertEqual(board["summary"]["retryable_failed"], 1)
        self.assertEqual(board["summary"]["revision_required"], 1)
        self.assertEqual(board["next_actions"][0]["action"], "independent_review")
        self.assertEqual(board["next_actions"][1]["action"], "inspect_stalled_work")
        self.assertEqual(board["next_actions"][2]["action"], "return_for_revision")
        self.assertEqual(board["next_actions"][3]["action"], "inspect_failed_work_before_retry")
        self.assertEqual(board["next_actions"][4]["action"], "execute_ready_work")
        self.assertIn("Read-only", board["autonomy_boundary"])
        self.assertEqual(repository.list_calls, 1)

    def test_board_detects_agent_capacity_conflicts_and_exhausted_attempts(self):
        packages = [
            {
                "id": "a", "lead_agent": "research", "status": "in_progress",
                "dependencies": [], "heartbeat_at": "2026-12-23T11:59:00+00:00",
                "attempt_count": 1, "max_attempts": 3,
            },
            {
                "id": "b", "lead_agent": "research", "status": "in_progress",
                "dependencies": [], "heartbeat_at": "2026-12-23T11:59:00+00:00",
                "attempt_count": 1, "max_attempts": 3,
            },
            {
                "id": "c", "lead_agent": "growth", "status": "failed",
                "dependencies": [], "attempt_count": 3, "max_attempts": 3,
            },
        ]
        board = AgencyManagerSupervisor(FakeWorkPackages(packages)).board(self.now)
        self.assertEqual(board["summary"]["capacity_conflicts"], 1)
        self.assertEqual(board["capacity_conflicts"][0]["agent"], "research")
        self.assertEqual(board["attempts_exhausted"], ["c"])

    def test_opportunity_board_triages_research_without_taking_actions(self):
        opportunities = [
            {"id": "empty", "title": "No sources", "stage": "discovered",
             "evidence": [], "assessments": []},
            {"id": "unfetched", "title": "Source not checked", "stage": "researching",
             "evidence": [{"id": "e1", "latest_fetch_status": None,
                           "claim_verification_status": "unknown"}], "assessments": []},
            {"id": "claim", "title": "Reachable but unverified", "stage": "researching",
             "evidence": [{"id": "e2", "latest_fetch_status": "reachable_metadata_only",
                           "claim_verification_status": "unknown"}], "assessments": []},
            {"id": "ready", "title": "Ready for review", "stage": "assessed",
             "evidence": [{"id": "e3", "latest_fetch_status": "reachable_dataset",
                           "claim_verification_status": "verified_fact"}],
             "assessments": [{"status": "ready_for_owner_review",
                              "build_readiness": {"ready": True, "status": "ready_for_owner_review"}}]},
            {"id": "blocked", "title": "Needs more evidence", "stage": "assessed",
             "evidence": [{"id": "e4", "latest_fetch_status": "reachable_dataset",
                           "claim_verification_status": "verified_fact"}],
             "assessments": [{"status": "research_required",
                              "build_readiness": {"ready": False, "status": "research_required",
                                                  "blocking_reasons": ["buyer demand missing"]}}]},
            {"id": "approved", "title": "Approved", "stage": "approved_to_build",
             "evidence": [], "assessments": []},
        ]
        supervisor = AgencyManagerSupervisor(
            FakeWorkPackages([]), venture_repository=FakeOpportunities(opportunities)
        )
        board = supervisor.opportunity_board()
        actions = {item["opportunity_id"]: item["next_action"] for item in board["opportunities"]}
        self.assertEqual(actions["empty"], "collect_sourced_evidence")
        self.assertEqual(actions["unfetched"], "verify_source_reachability")
        self.assertEqual(actions["claim"], "review_unverified_claims")
        self.assertEqual(actions["ready"], "request_owner_assessment_review")
        self.assertEqual(actions["blocked"], "resolve_build_readiness_blockers")
        self.assertEqual(actions["approved"], "request_separate_build_approval")
        self.assertEqual(board["summary"]["total"], 6)
        self.assertEqual(board["summary"]["without_evidence"], 2)
        self.assertEqual(board["summary"]["with_unverified_claims"], 2)
        self.assertIn("Read-only", board["autonomy_boundary"])

    def test_invalid_stalled_threshold_is_rejected(self):
        with self.assertRaises(ValueError):
            AgencyManagerSupervisor(FakeWorkPackages([]), stalled_after_seconds=10)


if __name__ == "__main__":
    unittest.main()
