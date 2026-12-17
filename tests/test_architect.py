import tempfile
import unittest
from pathlib import Path

from architect.autonomy import TrustLevel, permitted
from architect.actions import ActionGateway, ApprovalRequired
from architect.integrations import IntegrationRegistry
from architect.orchestrator import AgencyManager
from architect.store import Store

class OfflineModel:
    connected = False
    def complete(self, system, prompt, timeout=90):
        return None

class ArchitectPlatformTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.root=Path(self.tmp.name)
        self.store=Store(self.root/"test.db")
        self.manager=AgencyManager(self.store,OfflineModel(),self.root/"workspaces")

    def tearDown(self):
        self.tmp.cleanup()

    def test_project_workspaces_are_isolated(self):
        one=self.store.create_project("One","idea one")
        two=self.store.create_project("Two","idea two")
        self.store.remember(one["id"],"project","lesson","private lesson","test evidence",.9)
        self.assertEqual([m["content"] for m in self.store.memories(one["id"])],["private lesson"])
        self.assertEqual(self.store.memories(two["id"]),[])

    def test_agency_memory_is_shared_but_project_memory_is_not(self):
        one=self.store.create_project("One","idea one")
        two=self.store.create_project("Two","idea two")
        self.store.remember(None,"agency","principle","shared principle","evidence",.8)
        self.store.remember(one["id"],"project","lesson","private lesson","evidence",.8)
        self.assertEqual({m["content"] for m in self.store.memories(two["id"])},{"shared principle"})

    def test_full_offline_orchestration_builds_twelve_specialists(self):
        project=self.manager.create_project("Demo","A useful backyard bird feeder")
        self.assertEqual(len(project["tasks"]),13)  # Chief Architect plus 12 specialists
        self.assertEqual(len(project["artifacts"]),14) # charter, 12 specialist briefs, preview
        self.assertEqual(len(project["approvals"]),1)
        self.assertTrue((self.root/"workspaces").exists())

    def test_approval_state_is_one_way(self):
        p=self.store.create_project("Demo","idea")
        aid=self.store.request_approval(p["id"],"publish","review")
        self.store.decide_approval(aid,"approved")
        self.assertEqual(self.store.approvals(p["id"])[0]["status"],"approved")
        with self.assertRaises(ValueError):
            self.store.decide_approval(aid,"approved")

    def test_trust_does_not_authorize_external_actions(self):
        self.assertTrue(permitted("draft_content",TrustLevel.TRAINING))
        self.assertFalse(permitted("publish_content",TrustLevel.TRUSTED))
        self.assertFalse(permitted("purchase",TrustLevel.TRUSTED))

    def test_schedule_is_persisted(self):
        p=self.store.create_project("Demo","idea")
        sid=self.store.add_schedule(p["id"],"weekly review",10080)
        self.assertEqual(self.store.schedules(p["id"])[0]["id"],sid)
        self.assertEqual(self.store.due_schedules(),[])

    def test_html_output_escapes_owner_text(self):
        p=self.manager.create_project("A <script>alert(1)</script>","Idea <img src=x>")
        preview=next(a for a in p["artifacts"] if a["kind"]=="website_preview")
        content=Path(preview["path"]).read_text()
        self.assertNotIn("<script>",content)
        self.assertIn("&lt;script&gt;",content)


    def test_external_action_gateway_requires_matching_approval_and_adapter(self):
        p=self.store.create_project("Demo","idea")
        gateway=ActionGateway(self.store)
        class Adapter:
            def execute(self,payload): return {"accepted":payload["value"]}
        gateway.register("publish",Adapter())
        aid=self.store.request_approval(p["id"],"publish","owner reviewed")
        with self.assertRaises(ApprovalRequired):
            gateway.execute(p["id"],"publish",aid,{"value":"draft"})
        self.store.decide_approval(aid,"approved")
        self.assertEqual(gateway.execute(p["id"],"publish",aid,{"value":"draft"}),{"accepted":"draft"})

    def test_unconfigured_provider_refuses_external_action(self):
        from architect.providers import SupplierProvider, ProviderNotConfigured
        provider=SupplierProvider()
        self.assertEqual(provider.health()["status"],"not_configured")
        with self.assertRaises(ProviderNotConfigured):
            provider.execute({"quote":"request"})

    def test_integrations_are_honest_about_missing_credentials(self):
        rows=IntegrationRegistry().statuses()
        supplier=next(x for x in rows if x.name=="Supplier verification")
        self.assertEqual(supplier.status,"not_configured")

if __name__=="__main__":
    unittest.main()
