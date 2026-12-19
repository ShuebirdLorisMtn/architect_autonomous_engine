import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from architect.config import SETTINGS
from architect.orchestrator import AgencyManager
from architect.server import ArchitectHTTPServer, make_handler
from architect.store import Store


class OfflineModel:
    connected = False
    base = ""

    def complete(self, system, prompt, timeout=90):
        return None


class AgentPerformanceAPITests(unittest.TestCase):
    def setUp(self):
        self.old_token = SETTINGS.owner_token
        object.__setattr__(SETTINGS, "owner_token", "test-owner-token-with-at-least-32-characters")
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.manager = AgencyManager(Store(root / "architect.db"), OfflineModel(), root / "workspaces")
        self.server = ArchitectHTTPServer(("127.0.0.1", 0), make_handler(self.manager))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = "http://127.0.0.1:" + str(self.server.server_address[1])

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.temp.cleanup()
        object.__setattr__(SETTINGS, "owner_token", self.old_token)

    def request(self, path, payload=None, token="test-owner-token-with-at-least-32-characters"):
        headers = {"Authorization": "Bearer " + token} if token else {}
        body = None if payload is None else json.dumps(payload).encode()
        if body is not None:
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(
            self.base + path, data=body, headers=headers,
            method="POST" if body is not None else "GET",
        )
        with urllib.request.urlopen(req, timeout=5) as response:
            return response.status, json.loads(response.read())

    def test_owner_can_record_review_and_recognition_and_read_profile(self):
        scores = {
            "accuracy": 4.5, "work_quality": 4.5, "initiative": 4.0,
            "creativity": 5.0, "teamwork": 4.0, "resource_discipline": 4.5,
        }
        status, evaluation = self.request("/api/agent-performance/evaluations", {
            "agent": "Content & Creative", "reviewer": "Agency Manager",
            "period": "2026-W51", "evidence_ref": "work-package:creative-17",
            "notes": "Original concept improved the brief and passed independent review.",
            "scores": scores,
        })
        self.assertEqual(status, 201)
        self.assertEqual(evaluation["scores"]["creativity"], 5.0)
        status, recognition = self.request("/api/agent-performance/recognitions", {
            "agent": "Content & Creative", "category": "initiative",
            "description": "Proposed a useful original concept backed by review evidence.",
            "evidence_ref": "work-package:creative-17", "awarded_by": "Agency Manager",
        })
        self.assertEqual(status, 201)
        self.assertEqual(recognition["status"], "recorded")
        status, shared = self.request("/api/agent-performance/shared-recognitions", {
            "agents": ["Content & Creative", "Brand & Positioning"],
            "category": "creativity",
            "description": "Jointly developed a distinctive, usable campaign concept.",
            "evidence_ref": "review-series:shared-creative-4",
            "awarded_by": "Agency Manager",
        })
        self.assertEqual(status, 201)
        self.assertEqual(len(shared["ids"]), 2)
        status, decision = self.request("/api/agent-performance/management-actions", {
            "agent": "Content & Creative", "action": "expand_responsibility",
            "reason": "Repeated high-quality creative delivery",
            "evidence_ref": "review-series:creative-17", "decided_by": "Agency Manager",
        })
        self.assertEqual(status, 201)
        self.assertEqual(decision["action"], "expand_responsibility")
        _, snapshot = self.request("/api/agent-performance")
        profile = next(x for x in snapshot["profiles"] if x["agent"] == "Content & Creative")
        self.assertEqual(profile["evaluation_count"], 1)
        self.assertEqual(profile["recognition_count"], 2)
        self.assertEqual(profile["management_action_count"], 1)
        self.assertEqual(snapshot["management_actions"][0]["id"], decision["id"])
        self.assertFalse(profile["autonomy_permissions_changed"])

    def test_review_endpoint_rejects_self_review_and_unverified_results(self):
        scores = {
            "accuracy": 4, "work_quality": 4, "initiative": 4,
            "creativity": 4, "teamwork": 4, "resource_discipline": 4,
            "real_world_results": 5,
        }
        payload = {
            "agent": "Market Research", "reviewer": "Market Research",
            "period": "2026-W51", "evidence_ref": "review:1",
            "notes": "Invalid self-review", "scores": scores,
        }
        with self.assertRaises(urllib.error.HTTPError) as error:
            self.request("/api/agent-performance/evaluations", payload)
        self.assertEqual(error.exception.code, 400)

    def test_performance_mutations_require_owner_authentication(self):
        with self.assertRaises(urllib.error.HTTPError) as error:
            self.request("/api/agent-performance/recognitions", {
                "agent": "Analytics", "category": "impact",
                "description": "Evidence-backed improvement", "evidence_ref": "audit:1",
                "awarded_by": "Agency Manager",
            }, token="")
        self.assertEqual(error.exception.code, 401)


if __name__ == "__main__":
    unittest.main()
