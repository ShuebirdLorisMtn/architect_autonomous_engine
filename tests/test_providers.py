import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
from urllib.parse import urlparse

from architect.actions import ActionGateway
from architect.providers import (DeploymentProvider, ProviderNotConfigured, ProviderTransportError,
                                 ProviderReconciliationUnsupported, PinnedProviderTransport, SandboxTransport)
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

    def test_provider_health_discloses_reconciliation_is_unsupported(self):
        health = self.provider.health()
        self.assertFalse(health["connectivity_verified"])
        self.assertFalse(health["reconciliation"]["supported"])
        self.assertEqual(health["reconciliation"]["status"], "unsupported")

    def test_generic_provider_refuses_to_infer_reconciliation(self):
        with self.assertRaisesRegex(ProviderReconciliationUnsupported, "remain unresolved"):
            self.provider.reconcile({
                "project_id": self.project["id"],
                "idempotency_key": "ambiguous-operation",
                "payload_hash": "a" * 64,
                "status": "dispatching",
            })
        self.assertEqual(self.transport.calls, [])


    def test_empty_success_response_is_not_treated_as_provider_acceptance(self):
        class Response:
            status = 204
            def read(self, limit):
                return b""

        class Connection:
            def __init__(self, *args, **kwargs):
                self.closed = False
            def request(self, *args, **kwargs):
                pass
            def getresponse(self):
                return Response()
            def close(self):
                self.closed = True

        transport=PinnedProviderTransport()
        with patch("architect.providers.SourceVerifier._validate_url",
                   return_value=("provider.example","/orders",urlparse("https://provider.example/orders"))), \
             patch("architect.providers.SourceVerifier._resolve_public_ip",
                   return_value="203.0.113.10"), \
             patch("architect.providers._PinnedHTTPSConnection",Connection):
            with self.assertRaisesRegex(ProviderTransportError,"empty success response"):
                transport.request("POST","https://provider.example/orders","token",{
                    "idempotency_key":"po-204",
                })

    def test_provider_response_must_be_a_json_object(self):
        class Response:
            status = 200
            def read(self, limit):
                return b'["accepted","resource-1"]'

        class Connection:
            def __init__(self, *args, **kwargs):
                pass
            def request(self, *args, **kwargs):
                pass
            def getresponse(self):
                return Response()
            def close(self):
                pass

        transport=PinnedProviderTransport()
        with patch("architect.providers.SourceVerifier._validate_url",
                   return_value=("provider.example","/orders",urlparse("https://provider.example/orders"))), \
             patch("architect.providers.SourceVerifier._resolve_public_ip",
                   return_value="203.0.113.10"), \
             patch("architect.providers._PinnedHTTPSConnection",Connection):
            with self.assertRaisesRegex(ProviderTransportError,"JSON object"):
                transport.request("POST","https://provider.example/orders","token",{
                    "idempotency_key":"po-array",
                })


if __name__ == "__main__":
    unittest.main()
