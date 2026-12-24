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


class _ReconcilableAdapter(_ReturningAdapter):
    key="test-provider"

    def reconciliation_capability(self):
        return {"supported":True,"status":"exact_lookup"}

    def reconciliation_descriptor(self,payload):
        return {"resource_name":payload["name"]}

    def reconcile(self,intent):
        return {
            "project_id":intent["project_id"],
            "idempotency_key":intent["idempotency_key"],
            "payload_hash":intent["payload_hash"],
            "reconciled":True,
            "id":"provider-resource-123",
        }


class _LostResponseReconcilableAdapter(_ReconcilableAdapter):
    def execute(self,payload):
        raise TimeoutError("response lost after provider-side creation")


class _MismatchingAdapter(_ReconcilableAdapter):
    def reconcile(self,intent):
        evidence=super().reconcile(intent)
        evidence["payload_hash"]="f"*64
        return evidence


class _WrongResourceAdapter(_ReconcilableAdapter):
    def reconcile(self,intent):
        evidence=super().reconcile(intent)
        evidence["id"]="different-provider-resource"
        return evidence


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
        with self.assertRaisesRegex(RuntimeError,"no verified provider lookup contract"):
            gateway.reconcile(self.project_id,self.payload["idempotency_key"])
        gateway.register("test_external_action",_ReturningAdapter())
        with self.assertRaises(ApprovalRequired):
            gateway.execute(
                self.project_id,"test_external_action",self._approval(),self.payload)
        self.assertEqual(len(self.store.external_action_intents(self.project_id)),1)

    def test_adapter_reconciliation_requires_exact_identity_and_records_evidence(self):
        gateway=ActionGateway(self.store)
        gateway.register("test_external_action",_ReconcilableAdapter())
        gateway.execute(
            self.project_id,"test_external_action",self._approval(),self.payload)
        before=self.store.get_external_action_intent(
            self.project_id,self.payload["idempotency_key"])
        self.assertEqual(before["reconciliation_context"],{"resource_name":"test-resource"})
        reconciled=gateway.reconcile(self.project_id,self.payload["idempotency_key"])
        self.assertEqual(reconciled["status"],"reconciled")
        self.assertEqual(reconciled["provider"],"test-provider")
        self.assertEqual(reconciled["provider_resource_ref"],"provider-resource-123")
        stored=self.store.external_action_intents(
            self.project_id,idempotency_key=self.payload["idempotency_key"])[0]
        self.assertEqual(stored["reconciliation_status"],"verified")
        self.assertEqual(stored["reconciliation_provider"],"test-provider")
        self.assertEqual(len(stored["reconciliation_evidence_hash"]),64)
        events=self.store.events(self.project_id)
        self.assertTrue(any(item["event"]=="external_action.reconciled" for item in events))
        self.assertEqual(self.store.external_action_intents(
            self.project_id,unresolved_only=True),[])
        repeated=gateway.reconcile(self.project_id,self.payload["idempotency_key"])
        self.assertTrue(repeated["already_reconciled"])

    def test_provider_lookup_cannot_substitute_a_different_resource_reference(self):
        gateway=ActionGateway(self.store)
        gateway.register("test_external_action",_WrongResourceAdapter())
        gateway.execute(
            self.project_id,"test_external_action",self._approval(),self.payload)
        with self.assertRaisesRegex(RuntimeError,"conflicts with the recorded response"):
            gateway.reconcile(self.project_id,self.payload["idempotency_key"])
        intent=self.store.external_action_intents(
            self.project_id,idempotency_key=self.payload["idempotency_key"])[0]
        self.assertEqual(intent["reconciliation_status"],"unverified")
        self.assertEqual(intent["provider_resource_ref"],"provider-resource-123")

    def test_late_response_cannot_overwrite_verified_resource_identity(self):
        gateway=ActionGateway(self.store)
        gateway.register("test_external_action",_LostResponseReconcilableAdapter())
        with self.assertRaisesRegex(TimeoutError,"response lost"):
            gateway.execute(
                self.project_id,"test_external_action",self._approval(),self.payload)
        gateway.reconcile(self.project_id,self.payload["idempotency_key"])
        intent=self.store.get_external_action_intent(
            self.project_id,self.payload["idempotency_key"])
        with self.assertRaisesRegex(RuntimeError,"conflicts with independently reconciled resource"):
            self.store.record_external_action_response(
                self.project_id,self.payload["idempotency_key"],"test_external_action",
                intent["payload_hash"],"c"*64,"different-provider-resource")
        self.store.record_external_action_response(
            self.project_id,self.payload["idempotency_key"],"test_external_action",
            intent["payload_hash"],"c"*64,"provider-resource-123")
        updated=self.store.external_action_intents(
            self.project_id,idempotency_key=self.payload["idempotency_key"])[0]
        self.assertEqual(updated["provider_resource_ref"],"provider-resource-123")
        self.assertEqual(updated["reconciliation_status"],"verified")
        self.assertEqual(updated["status"],"response_received")

    def test_mismatched_provider_evidence_cannot_resolve_intent(self):
        gateway=ActionGateway(self.store)
        gateway.register("test_external_action",_MismatchingAdapter())
        gateway.execute(
            self.project_id,"test_external_action",self._approval(),self.payload)
        with self.assertRaisesRegex(RuntimeError,"does not match the exact persisted action identity"):
            gateway.reconcile(self.project_id,self.payload["idempotency_key"])
        stored=self.store.external_action_intents(
            self.project_id,idempotency_key=self.payload["idempotency_key"])[0]
        self.assertEqual(stored["reconciliation_status"],"unverified")

    def test_legacy_external_action_intents_gain_reconciliation_columns(self):
        import sqlite3
        legacy_path=Path(self.temp.name)/"legacy-intents.db"
        connection=sqlite3.connect(legacy_path)
        connection.executescript("""
            CREATE TABLE external_action_intents(
                project_id TEXT NOT NULL,idempotency_key TEXT NOT NULL,
                action_name TEXT NOT NULL,payload_hash TEXT NOT NULL,approval_id TEXT NOT NULL,
                status TEXT NOT NULL,result_hash TEXT,provider_resource_ref TEXT,
                created_at TEXT NOT NULL,updated_at TEXT NOT NULL,
                PRIMARY KEY(project_id,idempotency_key)
            );
            CREATE TRIGGER constrain_external_action_intent_update
            BEFORE UPDATE ON external_action_intents
            BEGIN SELECT RAISE(ABORT,'legacy trigger'); END;
            INSERT INTO external_action_intents VALUES(
                'legacy-project','legacy-key','legacy-action','aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa',
                'legacy-approval','dispatching',NULL,NULL,'2026-01-01T00:00:00+00:00','2026-01-01T00:00:00+00:00'
            );
        """)
        connection.close()
        migrated=Store(legacy_path)
        row=migrated.external_action_intents(
            "legacy-project",idempotency_key="legacy-key")[0]
        self.assertEqual(row["reconciliation_status"],"unverified")
        self.assertIsNone(row["reconciliation_evidence_hash"])
        with migrated.db() as db:
            columns={item["name"] for item in db.execute("PRAGMA table_info(external_action_intents)")}
            self.assertIn("reconciliation_context_json",columns)
            self.assertIn("reconciled_at",columns)

    def test_intent_identity_and_terminal_response_cannot_be_rewritten(self):
        gateway=ActionGateway(self.store)
        gateway.register("test_external_action",_ReturningAdapter())
        gateway.execute(
            self.project_id,"test_external_action",self._approval(),self.payload)
        with self.store.db() as db:
            with self.assertRaisesRegex(Exception,"permits only one response or verified reconciliation transition"):
                db.execute(
                    "UPDATE external_action_intents SET payload_hash=? "
                    "WHERE project_id=? AND idempotency_key=?",
                    ("0"*64,self.project_id,self.payload["idempotency_key"]),
                )
            with self.assertRaisesRegex(Exception,"permits only one response or verified reconciliation transition"):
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
