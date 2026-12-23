import tempfile
import unittest
from pathlib import Path

from architect.workflow import WorkPackageRepository


class WorkPackageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = WorkPackageRepository(Path(self.tmp.name) / "workflow.db")

    def tearDown(self):
        self.tmp.cleanup()

    def test_workflow_connection_enables_wal_and_foreign_keys(self):
        with self.repo._db() as db:
            self.assertEqual(db.execute('PRAGMA journal_mode').fetchone()[0].lower(), 'wal')
            self.assertEqual(db.execute('PRAGMA foreign_keys').fetchone()[0], 1)

    def make(self, **overrides):
        values = {
            "project_id": "business-1",
            "objective": "Validate reachable customer demand",
            "deliverable": "Source-backed demand report",
            "acceptance_criteria": ["At least three independent sources", "Unknowns stated"],
            "lead_agent": "research",
            "reviewer_agent": "strategy",
        }
        values.update(overrides)
        return self.repo.create(**values)

    def test_one_lead_and_duplicate_deliverable_are_enforced(self):
        first = self.make()
        self.assertEqual(first["lead_agent"], "research")
        with self.assertRaises(ValueError):
            self.make()

    def test_unknown_roles_and_self_review_are_rejected(self):
        with self.assertRaises(ValueError):
            self.make(lead_agent="invented-role")
        with self.assertRaises(ValueError):
            self.make(reviewer_agent="research")

    def test_collaboration_is_explicit_and_does_not_duplicate_ownership(self):
        package = self.make(collaborators=["finance", "compliance"])
        self.assertEqual(package["lead_agent"], "research")
        self.assertEqual(package["collaborators"], ["finance", "compliance"])

    def test_dependencies_must_exist_and_be_same_workspace(self):
        with self.assertRaises(ValueError):
            self.make(dependencies=["missing"])
        parent = self.make()
        with self.assertRaises(ValueError):
            self.make(
                project_id="business-2",
                objective="Different objective",
                deliverable="Different deliverable",
                dependencies=[parent["id"]],
            )

    def test_work_cannot_start_until_dependency_is_accepted(self):
        parent = self.make()
        child = self.make(
            objective="Build financial model",
            deliverable="Traceable unit economics",
            lead_agent="finance",
            reviewer_agent="operations",
            dependencies=[parent["id"]],
        )
        with self.assertRaises(ValueError):
            self.repo.start(child["id"])
        self.repo.start(parent["id"])
        self.repo.submit_for_review(parent["id"], "artifact://demand-report")
        self.repo.review(parent["id"], "strategy", True, "Criteria satisfied")
        self.assertEqual(self.repo.start(child["id"])["status"], "in_progress")

    def test_stale_work_requires_evidence_backed_manager_resolution_before_retry(self):
        package = self.make(max_attempts=2)
        self.repo.start(package["id"])
        with self.repo._db() as db:
            db.execute(
                "UPDATE work_packages SET heartbeat_at=?,started_at=? WHERE id=?",
                ("2000-01-01T00:00:00+00:00", "2000-01-01T00:00:00+00:00", package["id"]),
            )
        self.assertEqual(self.repo.recover_interrupted(), [])
        self.assertEqual(self.repo.get(package["id"])["status"], "in_progress")
        with self.assertRaisesRegex(ValueError, "Inspection reason, evidence reference"):
            self.repo.resolve_stalled(package["id"], "Worker process absent", "")
        with self.assertRaisesRegex(ValueError, "Stale timeout"):
            self.repo.resolve_stalled(
                package["id"], "Worker process absent", "inspection://worker-check",
                stale_after_seconds=float("nan"),
            )
        with self.assertRaisesRegex(ValueError, "not stale"):
            self.repo.resolve_stalled(
                package["id"], "Worker process absent", "inspection://worker-check",
                stale_after_seconds=999999999,
            )
        resolved = self.repo.resolve_stalled(
            package["id"], "Confirmed worker process absent after inspection",
            "inspection://worker-check", stale_after_seconds=30,
        )
        self.assertEqual(resolved["status"], "failed")
        self.assertEqual(self.repo.events(package["id"])[-1]["event_type"],
                         "stalled_work_resolved_as_failed")
        self.assertEqual(self.repo.recover_interrupted(), [package["id"]])
        self.assertEqual(self.repo.start(package["id"])["attempt_count"], 2)
        self.repo.fail(package["id"], "research", "Worker stopped")
        self.assertEqual(self.repo.recover_interrupted(), [])
        with self.assertRaisesRegex(ValueError, "Maximum work-package attempts exhausted"):
            self.repo.retry(package["id"])

    def test_heartbeat_keeps_active_work_from_being_reclaimed(self):
        package = self.make()
        self.repo.start(package["id"])
        self.assertTrue(self.repo.heartbeat(package["id"], "research"))
        self.assertEqual(self.repo.recover_interrupted(), [])
        self.assertFalse(self.repo.heartbeat("missing-package"))

    def test_terminal_work_states_are_never_reclaimed(self):
        package = self.make()
        self.repo.start(package["id"])
        self.repo.submit_for_review(package["id"], "artifact://evidence")
        self.repo.review(package["id"], "strategy", True, "Accepted")
        with self.repo._db() as db:
            db.execute(
                "UPDATE work_packages SET updated_at=?,heartbeat_at=? WHERE id=?",
                ("2000-01-01T00:00:00+00:00", "2000-01-01T00:00:00+00:00", package["id"]),
            )
        self.assertEqual(self.repo.recover_interrupted(), [])
        self.assertEqual(self.repo.get(package["id"])["status"], "accepted")

    def test_only_assigned_independent_reviewer_can_accept_work(self):
        package = self.make()
        self.repo.start(package["id"])
        with self.assertRaises(ValueError):
            self.repo.submit_for_review(package["id"], "")
        self.repo.submit_for_review(package["id"], "artifact://report-v1")
        with self.assertRaises(ValueError):
            self.repo.review(package["id"], "research", True, "Self-review")
        with self.assertRaises(ValueError):
            self.repo.review(package["id"], "finance", True, "Unassigned reviewer")
        reviewed = self.repo.review(package["id"], "strategy", True, "Evidence meets criteria")
        self.assertEqual(reviewed["status"], "accepted")

    def test_manager_reassignment_is_audited_idempotent_and_preserves_scope(self):
        package = self.make()
        reassigned = self.repo.reassign(
            package["id"], "finance", "Research capacity unavailable",
            "incident://worker-capacity-17", "reassign-001",
        )
        self.assertEqual(reassigned["lead_agent"], "finance")
        self.assertEqual(reassigned["status"], "queued")
        self.assertEqual(reassigned["acceptance_criteria"], package["acceptance_criteria"])
        self.assertEqual(reassigned["dependencies"], package["dependencies"])
        self.assertEqual(reassigned["reviewer_agent"], "strategy")
        replay = self.repo.reassign(
            package["id"], "finance", "Research capacity unavailable",
            "incident://worker-capacity-17", "reassign-001",
        )
        self.assertEqual(replay["lead_agent"], "finance")
        history = self.repo.events(package["id"])
        self.assertEqual(history[-1]["event_type"], "lead_reassigned")
        self.assertIn("incident://worker-capacity-17", history[-1]["details"])

    def test_reassignment_rejects_running_blocked_and_reviewer_conflicts(self):
        running = self.make()
        self.repo.start(running["id"])
        with self.assertRaisesRegex(ValueError, "running and terminal"):
            self.repo.reassign(running["id"], "finance", "Reason", "evidence://1", "key-1")

        parent = self.make(
            objective="Validate supplier capacity", deliverable="Supplier capacity evidence",
        )
        blocked = self.make(
            objective="Build delivery plan", deliverable="Delivery plan",
            lead_agent="product", reviewer_agent="operations",
            dependencies=[parent["id"]],
        )
        with self.assertRaisesRegex(ValueError, "Blocked work"):
            self.repo.reassign(blocked["id"], "finance", "Reason", "evidence://2", "key-2")

        reviewer_guard = self.make(
            objective="Prepare market entry options", deliverable="Market entry options",
            lead_agent="brand", reviewer_agent="operations",
        )
        with self.assertRaisesRegex(ValueError, "reviewer cannot become"):
            self.repo.reassign(reviewer_guard["id"], "operations", "Reason", "evidence://3", "key-3")

    def test_reassignment_idempotency_key_cannot_be_reused_for_different_action(self):
        package = self.make()
        self.repo.reassign(
            package["id"], "finance", "Reason A", "evidence://a", "same-key",
        )
        with self.assertRaisesRegex(ValueError, "different reassignment"):
            self.repo.reassign(
                package["id"], "operations", "Reason B", "evidence://b", "same-key",
            )

    def test_reassignment_cannot_reset_exhausted_retry_budget(self):
        package = self.make(max_attempts=1)
        self.repo.start(package["id"])
        self.repo.fail(package["id"], "research", "Execution failed")
        with self.assertRaisesRegex(ValueError, "cannot reset the retry budget"):
            self.repo.reassign(
                package["id"], "finance", "New specialist available",
                "incident://retry-exhausted", "retry-exhausted-key",
            )
        self.assertEqual(self.repo.get(package["id"])["status"], "failed")
        self.assertEqual(self.repo.get(package["id"])["attempt_count"], 1)

    def test_reassignment_rejects_agent_with_active_work_and_unknown_roles(self):
        active = self.make()
        self.repo.start(active["id"])
        target = self.make(
            objective="Prepare pricing analysis", deliverable="Pricing analysis",
            lead_agent="product", reviewer_agent="operations",
        )
        with self.assertRaisesRegex(ValueError, "already owns active work"):
            self.repo.reassign(target["id"], "research", "Reason", "evidence://capacity", "capacity-key")
        with self.assertRaisesRegex(ValueError, "registered specialist"):
            self.repo.reassign(target["id"], "not-a-role", "Reason", "evidence://bad-role", "bad-role-key")

    def test_failed_execution_can_be_retried_with_history_preserved(self):
        package = self.make()
        self.repo.start(package["id"])
        failed = self.repo.fail(package["id"], "research", "Provider timed out")
        self.assertEqual(failed["status"], "failed")
        retried = self.repo.retry(package["id"])
        self.assertEqual(retried["status"], "queued")
        history = self.repo.events(package["id"])
        self.assertEqual(
            [item["event_type"] for item in history],
            ["created", "started", "failed", "requeued"],
        )

    def test_failed_review_returns_work_for_revision_and_lead_can_resubmit(self):
        package = self.make()
        self.repo.start(package["id"])
        self.repo.submit_for_review(package["id"], "artifact://draft")
        revised = self.repo.review(package["id"], "strategy", False, "Missing source provenance")
        self.assertEqual(revised["status"], "revision_required")
        with self.assertRaises(ValueError):
            self.repo.revise(package["id"], "strategy", "artifact://revision")
        requeued = self.repo.revise(
            package["id"], "research", "Add missing source provenance and address reviewer feedback"
        )
        self.assertEqual(requeued["status"], "queued")
        self.assertEqual(requeued["evidence"], "")
        self.assertIn("Missing source provenance", requeued["review_notes"])
        self.repo.start(package["id"])
        resubmitted = self.repo.submit_for_review(package["id"], "artifact://revision-v2")
        self.assertEqual(resubmitted["status"], "in_review")
        self.assertEqual(resubmitted["evidence"], "artifact://revision-v2")


if __name__ == "__main__":
    unittest.main()
