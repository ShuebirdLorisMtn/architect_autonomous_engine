import hashlib
import json

from .autonomy import TrustLevel


class ApprovalRequired(PermissionError):
    pass


class ActionGateway:
    """Single choke point for external effects with single-use approvals and audit hashes."""

    def __init__(self, store):
        self.store = store
        self.adapters = {}

    def register(self, action_name, adapter):
        if not action_name or not callable(getattr(adapter, "execute", None)):
            raise ValueError("Adapter must expose execute(payload)")
        self.adapters[action_name] = adapter

    def execute(self, project_id, action_name, approval_id, payload):
        adapter = self.adapters.get(action_name)
        if adapter is None:
            raise RuntimeError("No verified integration adapter is registered for this action")
        project = self.store.project(project_id)
        if not project:
            raise ValueError("Project not found")
        controls = self.store.agency_controls()
        if controls.get("emergency_stop", 1):
            raise ApprovalRequired("Agency emergency stop is active; all external actions are blocked")
        try:
            trust = TrustLevel[project["trust_level"]]
        except (KeyError, TypeError):
            raise ApprovalRequired("Unknown trust level; external action is blocked")
        if trust != TrustLevel.TRUSTED:
            raise ApprovalRequired(
                "External actions are disabled in Training and Proven; Trusted status and a matching owner approval are required"
            )
        serialized_payload = json.dumps(
            payload, sort_keys=True, separators=(",", ":"), default=str
        )
        payload_hash = hashlib.sha256(serialized_payload.encode()).hexdigest()
        cost_amount = payload.get("approved_cost_amount") if isinstance(payload, dict) else None
        cost_currency = payload.get("approved_cost_currency") if isinstance(payload, dict) else None
        approved_cost = cost_amount
        approved_currency = cost_currency
        idempotency_key = payload.get("idempotency_key") if isinstance(payload, dict) else None
        if not self.store.consume_action_approval(
            project_id, approval_id, action_name, payload_hash,
            cost_amount=cost_amount, cost_currency=cost_currency,
            idempotency_key=idempotency_key,
        ):
            raise ApprovalRequired(
                "A matching, approved, unused owner approval is required"
            )
        self.store.event(project_id, "external_action.started", action_name)
        try:
            result = adapter.execute(payload)
        except Exception:
            self.store.record_action_audit(
                project_id, approval_id, action_name, payload_hash, "failed",
                actor="owner_approved_gateway", trust_level=trust.name,
                cost_amount=approved_cost, cost_currency=approved_currency,
            )
            self.store.event(project_id, "external_action.failed", action_name)
            raise
        result_json = json.dumps(
            result, sort_keys=True, separators=(",", ":"), default=str
        )
        result_hash = hashlib.sha256(result_json.encode()).hexdigest()
        result_summary = json.dumps({
            "result_type": type(result).__name__,
            "result_keys": sorted(str(key) for key in result.keys()) if isinstance(result, dict) else [],
        }, sort_keys=True)
        self.store.record_action_audit(
            project_id, approval_id, action_name, payload_hash,
            "completed", result_hash, actor="owner_approved_gateway",
            trust_level=trust.name, result_summary=result_summary,
            cost_amount=approved_cost, cost_currency=approved_currency,
        )
        self.store.event(project_id, "external_action.completed", action_name)
        return result
