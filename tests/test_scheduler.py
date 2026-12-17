import unittest
from unittest.mock import Mock

from architect.scheduler import Scheduler


class FakeVenture:
    def discovery_due(self, interval):
        return False


class FakeStore:
    def due_schedules(self):
        return []


class FakeManager:
    def __init__(self, local_model=True, task_status="idle"):
        self.venture = FakeVenture()
        self.store = FakeStore()
        self.can_autorun_local_research = local_model
        self.execute_next_ready_work_package = Mock(return_value={"status": task_status})
        self.investigate_next_signal = Mock(return_value={"status": "opportunity_created"})
        self.scan_market_discovery = Mock()
        self.run_project = Mock()


class SchedulerCycleTests(unittest.TestCase):
    def test_ready_specialist_work_has_priority_over_signal_investigation(self):
        manager = FakeManager(local_model=True, task_status="submitted_for_independent_review")
        Scheduler(manager).run_once()
        manager.execute_next_ready_work_package.assert_called_once()
        manager.investigate_next_signal.assert_not_called()

    def test_signal_investigation_runs_when_no_specialist_task_is_ready(self):
        manager = FakeManager(local_model=True, task_status="idle")
        Scheduler(manager).run_once()
        manager.execute_next_ready_work_package.assert_called_once()
        manager.investigate_next_signal.assert_called_once()

    def test_signal_investigation_runs_without_a_local_model(self):
        manager = FakeManager(local_model=False)
        Scheduler(manager).run_once()
        manager.execute_next_ready_work_package.assert_not_called()
        manager.investigate_next_signal.assert_called_once()


if __name__ == "__main__":
    unittest.main()
