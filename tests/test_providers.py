import tempfile
import unittest
from pathlib import Path

from architect.actions import ActionGateway
from architect.providers import DeploymentProvider, ProviderNotConfigured, SandboxTransport
from architect.store import Store


class ProviderGatewayTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "db.sqlite")
        self.project = self.store.create_project("Provider test", "sandbox")
        self.store.set_trust(self.project["id"], "TRUSTED")
        self.store.configure_action_budget(self.project["id"], 10, 5, "USD")
        self.store.set_emergency_stop(False)
        self.gateway = ActionGateway(self.store)
        self.transport = SandboxTransport()
        self.provider = DeploymentProvider(transport=self.transport)
        self.gateway.register("deploy_staging", self.provider)

    def tearDown(self):
        self.tmp.cleanup()

    def test_provider_side_effect_requires_gateway_context(self):
        with self.assertRaisesRegex(PermissionError, "ActionGateway"):
            self.provider.execute({"idempotency_key": "direct"})

    def test_sandbox_provider_runs_only_through_gateway(self):
        payload = {
            "idempotency_key": "sandbox-deploy-1",
            "approved_cost_amount": 0,
            "approved_cost_currency": "USD",
            "environment": "staging",
        }
        approval = self.store.request_action_approval(
            self.project["id"], "deploy_staging", payload, "sandbox deployment test"
        )
        self.store.decide_approval(approval, "approved")
        result = self.gateway.execute(self.project["id"], "deploy_staging", approval, payload)
        self.assertEqual(result["status"], "sandbox_accepted")
        self.assertTrue(result["id"].startswith("sandbox-"))
        self.assertEqual(len(self.transport.calls), 1)

    def test_provider_health_discloses_sandbox_not_live(self):
        self.assertEqual(self.provider.health()["status"], "sandbox")
        self.assertFalse(self.provider.health()["network_enabled"])


if __name__ == "__main__":
    unittest.main()
