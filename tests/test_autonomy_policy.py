import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from architect.actions import ActionGateway, ApprovalRequired
from architect.store import Store


class EchoAdapter:
    def __init__(self):
        self.calls = []
    def execute(self, payload):
        self.calls.append(dict(payload))
        return {"status": "sandbox_accepted"}


class PolicyGatewayTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "architect.db")
        self.project = self.store.create_project("Policy sandbox", "bounded deployment test")
        self.store.set_trust(self.project["id"], "TRUSTED")
        self.store.configure_action_budget(self.project["id"], 10, 5, "USD")
        self.store.set_emergency_stop(False)
        self.gateway = ActionGateway(self.store)
        self.adapter = EchoAdapter()
        self.gateway.register("deploy_staging", self.adapter)
        self.settings = SimpleNamespace(
            policy_autonomy_enabled=True,
            policy_allowed_actions=("deploy_staging",),
            policy_max_single_action_usd=5,
            policy_daily_action_budget_usd=8,
            policy_approval_required_above_usd=5,
        )

    def tearDown(self):
        self.tmp.cleanup()

    def payload(self, key, amount):
        return {"idempotency_key": key, "approved_cost_amount": amount,
                "approved_cost_currency": "USD", "environment": "staging"}

    def test_trusted_policy_action_still_uses_budget_idempotency_and_audit(self):
        with patch("architect.actions.SETTINGS", self.settings):
            result = self.gateway.execute(self.project["id"], "deploy_staging", None,
                                           self.payload("deploy-1", 3))
        self.assertEqual(result["status"], "sandbox_accepted")
        self.assertEqual(len(self.adapter.calls), 1)
        audit = self.store.action_audit_records(self.project["id"])
        self.assertEqual(audit[0]["actor"], "policy:trusted_bounded_operations")
        self.assertEqual(len(self.store.action_idempotency_records(self.project["id"])), 1)
        self.assertEqual(len(self.store.policy_decision_records(self.project["id"])), 1)

    def test_policy_daily_ceiling_is_atomic_and_owner_budget_still_applies(self):
        with patch("architect.actions.SETTINGS", self.settings):
            self.gateway.execute(self.project["id"], "deploy_staging", None,
                                 self.payload("deploy-5", 5))
            with self.assertRaises(ApprovalRequired):
                self.gateway.execute(self.project["id"], "deploy_staging", None,
                                     self.payload("deploy-4", 4))
        self.assertEqual(len(self.adapter.calls), 1)

    def test_policy_disabled_or_nonstaging_action_fails_closed(self):
        disabled = SimpleNamespace(**{**self.settings.__dict__, "policy_autonomy_enabled": False})
        with patch("architect.actions.SETTINGS", disabled):
            with self.assertRaises(ApprovalRequired):
                self.gateway.execute(self.project["id"], "deploy_staging", None,
                                     self.payload("disabled", 1))
        with patch("architect.actions.SETTINGS", self.settings):
            payload = self.payload("production", 1)
            payload["environment"] = "production"
            with self.assertRaises(ApprovalRequired):
                self.gateway.execute(self.project["id"], "deploy_staging", None, payload)

    def test_emergency_stop_blocks_policy_actions(self):
        self.store.set_emergency_stop(True)
        with patch("architect.actions.SETTINGS", self.settings):
            with self.assertRaisesRegex(ApprovalRequired, "emergency stop"):
                self.gateway.execute(self.project["id"], "deploy_staging", None,
                                     self.payload("stopped", 1))
        self.assertEqual(self.adapter.calls, [])


if __name__ == "__main__":
    unittest.main()
