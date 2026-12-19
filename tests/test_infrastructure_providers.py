import tempfile
import unittest
from pathlib import Path

from architect.actions import ActionGateway
from architect.providers import (
    DNSProvider, GitHubRepositoryProvider, HostingProvider,
    StripeProvider, SandboxTransport,
)
from architect.store import Store


class InfrastructureProviderTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.store=Store(Path(self.tmp.name)/"providers.db")
        self.project=self.store.create_project("Infrastructure sandbox","provider adapters")
        self.store.set_trust(self.project["id"],"TRUSTED")
        self.store.configure_action_budget(self.project["id"],100,50,"USD")
        self.store.set_emergency_stop(False)
        self.gateway=ActionGateway(self.store)

    def tearDown(self):
        self.tmp.cleanup()

    def test_github_repository_creation_and_push_are_gateway_only(self):
        transport=SandboxTransport()
        provider=GitHubRepositoryProvider(transport=transport)
        self.gateway.register("create_repository",provider)
        self.gateway.register("push_repository",provider)
        payload={"operation":"create_repository","api_path":"user/repos",
                 "name":"venture-site","idempotency_key":"gh-create",
                 "approved_cost_amount":0,"approved_cost_currency":"USD"}
        approval=self.store.request_action_approval(
            self.project["id"],"create_repository",payload,"Create isolated repository"
        )
        self.store.decide_approval(approval,"approved")
        result=self.gateway.execute(self.project["id"],"create_repository",approval,payload)
        self.assertEqual(result["status"],"sandbox_accepted")
        self.assertEqual(transport.calls[0]["method"],"POST")
        self.assertNotIn("api_path",transport.calls[0])

    def test_dns_hosting_and_stripe_have_explicit_provider_clients(self):
        dns_transport=SandboxTransport()
        dns=DNSProvider(transport=dns_transport)
        self.gateway.register("provision_dns_record",dns)
        payload={"api_path":"zones/zone-id/dns_records","operation":"provision_dns_record",
                 "type":"A","name":"app.example.org","content":"203.0.113.10",
                 "idempotency_key":"dns-1","approved_cost_amount":0,
                 "approved_cost_currency":"USD"}
        approval=self.store.request_action_approval(
            self.project["id"],"provision_dns_record",payload,"Create DNS record"
        )
        self.store.decide_approval(approval,"approved")
        self.gateway.execute(self.project["id"],"provision_dns_record",approval,payload)
        self.assertEqual(dns_transport.calls[0]["method"],"POST")
        self.assertEqual(HostingProvider(transport=SandboxTransport()).health()["status"],"sandbox")
        self.assertEqual(dns.verify_credentials()["status"],"sandbox_verified")
        self.assertEqual(StripeProvider(transport=SandboxTransport()).content_type,
                         "application/x-www-form-urlencoded")

    def test_digital_fulfillment_rejects_direct_execution(self):
        class FakeCommerce:
            def issue_digital_fulfillment(self, *args):
                return {"status": "issued"}

        from architect.providers import DigitalFulfillmentProvider
        provider = DigitalFulfillmentProvider(FakeCommerce(), "x" * 32)
        with self.assertRaisesRegex(PermissionError, "ActionGateway"):
            provider.execute({"project_id": self.project["id"], "order_id": "order-1"})

    def test_provider_api_path_rejects_traversal(self):
        provider=GitHubRepositoryProvider(transport=SandboxTransport())
        self.gateway.register("create_repository",provider)
        payload={"api_path":"../admin","operation":"create_repository",
                 "idempotency_key":"gh-bad","approved_cost_amount":0,
                 "approved_cost_currency":"USD"}
        approval=self.store.request_action_approval(
            self.project["id"],"create_repository",payload,"Invalid path test"
        )
        self.store.decide_approval(approval,"approved")
        with self.assertRaisesRegex(ValueError,"traversal"):
            self.gateway.execute(self.project["id"],"create_repository",approval,payload)


if __name__=="__main__":
    unittest.main()
