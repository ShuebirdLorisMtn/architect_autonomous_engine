import tempfile
import unittest
from pathlib import Path

from architect.deployment import DeploymentService, DeploymentRepository


class FakeGateway:
    def __init__(self):
        self.calls = []
        self.store = self
        self.stopped = False
        self.result = {"deployment_id": "sandbox-deploy-1", "status": "sandbox_accepted"}
        self.error = None
    def execute(self, project_id, action, approval_id, payload):
        self.calls.append((project_id, action, approval_id, dict(payload)))
        if self.error:
            raise self.error
        return dict(self.result)
    def set_emergency_stop(self, enabled, actor="owner"):
        self.stopped = enabled


class FakeVerifier:
    def __init__(self, status=200):
        self.status = status
        self.urls = []
    def verify_url(self, url):
        self.urls.append(url)
        return {"http_status": self.status, "content_sha256": "b" * 64}


class DeploymentTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.gateway = FakeGateway()
        self.service = DeploymentService(
            Path(self.tmp.name) / "db.sqlite", self.gateway,
            source_verifier=FakeVerifier(), tls_checker=lambda url: (True, "2030-01-01T00:00:00+00:00"),
            failure_threshold=2,
        )
    def tearDown(self):
        self.tmp.cleanup()

    def payload(self):
        return {
            "provider": "sandbox", "environment": "staging", "release_id": "git:abc123",
            "target_url": "https://example.org/", "rollback_target": "git:previous",
            "idempotency_key": "deploy-1", "approved_cost_amount": 0,
            "approved_cost_currency": "USD",
        }

    def test_deployment_is_dispatched_through_gateway_and_recorded_pending_health(self):
        result = self.service.deploy("project-1", "approval-1", self.payload())
        self.assertEqual(self.gateway.calls[0][1], "deploy_staging")
        self.assertEqual(result["deployment"]["status"], "pending_verification")
        self.assertEqual(result["deployment"]["release_id"], "git:abc123")

    def test_repeated_deploy_request_returns_original_record_without_second_provider_call(self):
        payload=self.payload()
        first=self.service.deploy("project-1","approval-1",payload)
        second=self.service.deploy("project-1","approval-2",payload)
        self.assertEqual(first["deployment"]["id"],second["deployment"]["id"])
        self.assertEqual(len(self.gateway.calls),1)
        with self.service.repository.db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM deployments").fetchone()[0],1)
            self.assertEqual(db.execute(
                "SELECT status FROM deployment_intents WHERE project_id=? AND idempotency_key=?",
                ("project-1","deploy-1"),
            ).fetchone()["status"],"accepted")

    def test_deployment_idempotency_key_cannot_be_reused_for_changed_payload(self):
        payload=self.payload()
        self.service.deploy("project-1","approval-1",payload)
        changed=dict(payload,target_url="https://different.example/")
        with self.assertRaisesRegex(ValueError,"different payload"):
            self.service.deploy("project-1","approval-2",changed)
        self.assertEqual(len(self.gateway.calls),1)

    def test_ambiguous_provider_failure_is_not_retried_automatically(self):
        self.gateway.error=TimeoutError("provider response timed out")
        payload=self.payload()
        with self.assertRaises(TimeoutError):
            self.service.deploy("project-1","approval-1",payload)
        self.gateway.error=None
        with self.assertRaisesRegex(RuntimeError,"unresolved dispatching state"):
            self.service.deploy("project-1","approval-2",payload)
        self.assertEqual(len(self.gateway.calls),1)
        with self.service.repository.db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM deployments").fetchone()[0],0)
            self.assertEqual(db.execute(
                "SELECT status FROM deployment_intents WHERE project_id=? AND idempotency_key=?",
                ("project-1","deploy-1"),
            ).fetchone()["status"],"dispatching")
        queue=self.service.repository.deployment_intents("project-1")
        self.assertEqual(len(queue),1)
        self.assertEqual(queue[0]["status"],"dispatching")
        self.assertEqual(queue[0]["idempotency_key"],"deploy-1")

    def test_deployment_requires_stable_idempotency_key(self):
        payload=self.payload()
        payload.pop("idempotency_key")
        with self.assertRaisesRegex(ValueError,"idempotency key"):
            self.service.deploy("project-1","approval-1",payload)
        self.assertEqual(self.gateway.calls,[])

    def test_invalid_deployment_metadata_is_rejected_before_gateway(self):
        payload = self.payload()
        payload["rollback_target"] = ""
        with self.assertRaises(ValueError):
            self.service.deploy("project-1", "approval-1", payload)
        self.assertEqual(self.gateway.calls, [])

    def test_preview_environment_cannot_fall_through_to_production_deploy(self):
        payload = self.payload()
        payload["environment"] = "preview"
        with self.assertRaisesRegex(ValueError, "staging or production"):
            self.service.deploy("project-1", "approval-1", payload)
        self.assertEqual(self.gateway.calls, [])

    def test_explicit_provider_failure_is_not_recorded_as_a_deployment(self):
        self.gateway.result = {"status": "failed", "message": "provider rejected release"}
        with self.assertRaisesRegex(RuntimeError, "did not accept"):
            self.service.deploy("project-1", "approval-1", self.payload())
        with self.service.repository.db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM deployments").fetchone()[0], 0)

    def test_provider_acceptance_without_deployment_id_is_rejected(self):
        self.gateway.result = {"status": "accepted"}
        with self.assertRaisesRegex(RuntimeError, "deployment identifier"):
            self.service.deploy("project-1", "approval-1", self.payload())
        with self.service.repository.db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM deployments").fetchone()[0], 0)

    def test_production_requires_persisted_smoke_test_and_monitor_uses_it(self):
        payload = self.payload()
        payload["environment"] = "production"
        with self.assertRaisesRegex(ValueError, "smoke-test URL"):
            self.service.deploy("project-1", "approval-1", payload)
        self.assertEqual(self.gateway.calls, [])

        payload["smoke_url"] = "https://example.org/health"
        deployed = self.service.deploy("project-1", "approval-1", payload)
        deployment = deployed["deployment"]
        self.assertEqual(deployment["smoke_url"], payload["smoke_url"])
        result = self.service.check_health(deployment["id"])
        self.assertEqual(result["smoke_status"], "passed")
        self.assertIn(payload["smoke_url"], self.service.verifier.urls)

    def test_production_smoke_test_must_match_deployed_hostname(self):
        payload = self.payload()
        payload["environment"] = "production"
        payload["smoke_url"] = "https://health.example.net/health"
        with self.assertRaisesRegex(ValueError, "deployed target hostname"):
            self.service.deploy("project-1", "approval-1", payload)
        self.assertEqual(self.gateway.calls, [])
        self.assertEqual(self.service.repository.deployment_intents("project-1"), [])

    def test_production_smoke_test_fails_when_its_tls_is_invalid(self):
        payload = self.payload()
        payload["environment"] = "production"
        payload["smoke_url"] = "https://example.org/health"
        self.service.tls_checker = lambda url: (
            url != payload["smoke_url"], "2030-01-01T00:00:00+00:00"
        )
        deployed = self.service.deploy("project-1", "approval-1", payload)
        result = self.service.check_health(deployed["deployment"]["id"])
        self.assertEqual(result["smoke_status"], "failed")
        self.assertFalse(result["smoke_tls_valid"])
        self.assertEqual(result["overall_status"], "failed")

    def test_consecutive_health_failures_activate_emergency_stop(self):
        self.service.verifier = FakeVerifier(status=503)
        deployment = self.service.repository.create(
            "project-1", "sandbox", "staging", "git:abc", "https://example.org/",
            rollback_target="git:previous",
        )
        self.service.check_health(deployment["id"])
        result = self.service.check_health(deployment["id"])
        self.assertEqual(result["consecutive_failures"], 2)
        self.assertEqual(result["rollback_status"], "emergency_stop_activated")
        self.assertTrue(self.gateway.stopped)

    def test_healthy_check_resets_consecutive_failure_count(self):
        deployment = self.service.repository.create(
            "project-1", "sandbox", "staging", "git:abc", "https://example.org/",
            rollback_target="git:previous",
        )
        self.service.verifier = FakeVerifier(status=503)
        self.service.check_health(deployment["id"])
        self.service.verifier = FakeVerifier(status=200)
        result = self.service.check_health(deployment["id"])
        self.assertEqual(result["consecutive_failures"], 0)
        self.assertEqual(result["overall_status"], "healthy")


if __name__ == "__main__":
    unittest.main()
