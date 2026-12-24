import tempfile
import unittest
from pathlib import Path

from architect.actions import ActionGateway, ApprovalRequired
from architect.store import Store


class _ReturningAdapter:
    def execute(self, payload):
        return {"status":"accepted","id":"provider-resource-123"}


class _TimeoutAdapter:
    def execute(self, payload):
        raise TimeoutError("provider response was lost")


class ExternalActionIntentTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.store=Store(Path(self.temp.name)/"architect.db")
        self.project=self.store.create_project("Intent test","Exercise outbound action recovery")
        self.project_id=self.project["id"]
        self.store.set_trust(self.project_id,"TRUSTED")
        self.store.configure_action_budget(self.project_id,100,50,"USD")
        self.store.set_emergency_stop(False)
        self.payload={
            "idempotency_key":"external-intent-test-key",
            "approved_cost_amount":0,
            "approved_cost_currency":"USD",
            "name":"test-resource",
        }

    def tearDown(self):
        self.temp.cleanup()

    def _approval(self):
        approval=self.store.request_action_approval(
            self.project_id,"test_external_action",self.payload,
            "Test durable external action intent lifecycle",
        )
        self.store.decide_approval(approval,"approved")
        return approval

    def test_success_records_response_without_claiming_reconciliation(self):
        gateway=ActionGateway(self.store)
        gateway.register("test_external_action",_ReturningAdapter())
        result=gateway.execute(
            self.project_id,"test_external_action",self._approval(),self.payload)
        self.assertEqual(result["id"],"provider-resource-123")
        intent=self.store.external_action_intents(
            self.project_id,idempotency_key=self.payload["idempotency_key"])[0]
        self.assertEqual(intent["status"],"response_received")
        self.assertEqual(intent["provider_resource_ref"],"provider-resource-123")
        self.assertEqual(len(intent["result_hash"]),64)
        self.assertEqual(intent["payload_hash"],self.store.action_idempotency_records(
            self.project_id)[0]["payload_hash"])
        self.assertNotIn("name",intent)

    def test_ambiguous_timeout_keeps_dispatching_intent_and_blocks_replay(self):
        gateway=ActionGateway(self.store)
        gateway.register("test_external_action",_TimeoutAdapter())
        with self.assertRaisesRegex(TimeoutError,"response was lost"):
            gateway.execute(
                self.project_id,"test_external_action",self._approval(),self.payload)
        intent=self.store.external_action_intents(
            self.project_id,idempotency_key=self.payload["idempotency_key"])[0]
        self.assertEqual(intent["status"],"dispatching")
        self.assertIsNone(intent["result_hash"])
        gateway.register("test_external_action",_ReturningAdapter())
        with self.assertRaises(ApprovalRequired):
            gateway.execute(
                self.project_id,"test_external_action",self._approval(),self.payload)
        self.assertEqual(len(self.store.external_action_intents(self.project_id)),1)

    def test_intent_identity_and_terminal_response_cannot_be_rewritten(self):
        gateway=ActionGateway(self.store)
        gateway.register("test_external_action",_ReturningAdapter())
        gateway.execute(
            self.project_id,"test_external_action",self._approval(),self.payload)
        with self.store.db() as db:
            with self.assertRaisesRegex(Exception,"identity is immutable"):
                db.execute(
                    "UPDATE external_action_intents SET payload_hash=? "
                    "WHERE project_id=? AND idempotency_key=?",
                    ("0"*64,self.project_id,self.payload["idempotency_key"]),
                )
            with self.assertRaisesRegex(Exception,"identity is immutable"):
                db.execute(
                    "UPDATE external_action_intents SET status='dispatching' "
                    "WHERE project_id=? AND idempotency_key=?",
                    (self.project_id,self.payload["idempotency_key"]),
                )
            with self.assertRaisesRegex(Exception,"immutable"):
                db.execute(
                    "DELETE FROM external_action_intents WHERE project_id=? AND idempotency_key=?",
                    (self.project_id,self.payload["idempotency_key"]),
                )


if __name__ == "__main__":
    unittest.main()
