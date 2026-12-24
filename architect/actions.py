import hashlib
import json
from contextvars import ContextVar

from .autonomy import TrustLevel, evaluate_policy_action
from .config import SETTINGS

_GATEWAY_EXECUTION = ContextVar('architect_gateway_execution', default=False)


def gateway_execution_active():
    return _GATEWAY_EXECUTION.get()


class ApprovalRequired(PermissionError):
    pass


class ActionGateway:
    """Single choke point for outbound effects, policy approvals, budgets and audit hashes."""

    def __init__(self, store):
        self.store = store
        self.adapters = {}

    def register(self, action_name, adapter):
        if not action_name or not callable(getattr(adapter, "execute", None)):
            raise ValueError("Adapter must expose execute(payload)")
        self.adapters[action_name] = adapter

    def reconciliation_capability(self, action_name):
        adapter=self.adapters.get(action_name)
        if adapter is None:
            return {"supported":False,"status":"unsupported","reason":"No adapter is registered for this action."}
        capability=getattr(adapter,"reconciliation_capability",None)
        if not callable(capability):
            return {"supported":False,"status":"unsupported","reason":"Adapter exposes no reconciliation capability contract."}
        result=capability()
        if not isinstance(result,dict) or result.get("supported") is not True:
            return {"supported":False,"status":"unsupported","reason":"Adapter does not support verified resource lookup."}
        return result

    def reconcile(self, project_id, idempotency_key):
        """Resolve an outbound intent only from exact evidence returned by its registered adapter."""
        intent=self.store.get_external_action_intent(project_id,idempotency_key)
        if not intent:
            raise ValueError("External action intent not found in this project")
        if intent["reconciliation_status"]=="verified":
            return {
                "status":"reconciled",
                "action_name":intent["action_name"],
                "idempotency_key":intent["idempotency_key"],
                "provider":intent["reconciliation_provider"],
                "evidence_hash":intent["reconciliation_evidence_hash"],
                "provider_resource_ref":intent["provider_resource_ref"],
                "already_reconciled":True,
            }
        adapter=self.adapters.get(intent["action_name"])
        capability=self.reconciliation_capability(intent["action_name"])
        if adapter is None or capability.get("supported") is not True:
            raise RuntimeError("This action has no verified provider lookup contract; its intent remains unresolved")
        reconcile=getattr(adapter,"reconcile",None)
        if not callable(reconcile):
            raise RuntimeError("The adapter advertises reconciliation without implementing lookup")
        lookup_intent={
            **intent.get("reconciliation_context",{}),
            "status":intent["status"],
            "project_id":project_id,
            "action_name":intent["action_name"],
            "idempotency_key":intent["idempotency_key"],
            "payload_hash":intent["payload_hash"],
        }
        evidence=reconcile(lookup_intent)
        if evidence is None:
            return {
                "status":"unresolved",
                "reason":"The provider did not return an exact matching resource; no retry or new dispatch was attempted.",
            }
        if (
            not isinstance(evidence,dict)
            or evidence.get("project_id")!=project_id
            or evidence.get("idempotency_key")!=intent["idempotency_key"]
            or evidence.get("payload_hash")!=intent["payload_hash"]
            or evidence.get("reconciled") is not True
        ):
            raise RuntimeError("Provider reconciliation evidence does not match the exact persisted action identity")
        resource_ref=None
        for field in (
            "provider_resource_ref","resource_id","deployment_id","purchase_order_id",
            "fulfillment_id","session_id","checkout_session_id","record_id","id",
        ):
            candidate=evidence.get(field)
            if isinstance(candidate,(str,int)) and not isinstance(candidate,bool) and str(candidate).strip():
                resource_ref=str(candidate).strip()[:512]
                break
        if not resource_ref:
            raise RuntimeError("Provider reconciliation evidence lacks a stable resource reference")
        if intent.get("provider_resource_ref") and intent["provider_resource_ref"]!=resource_ref:
            raise RuntimeError("Provider reconciliation resource reference conflicts with the recorded response")
        evidence_json=json.dumps(evidence,sort_keys=True,separators=(",",":"),default=str)
        evidence_hash=hashlib.sha256(evidence_json.encode()).hexdigest()
        provider_name=str(getattr(adapter,"key",adapter.__class__.__name__))
        updated=self.store.record_external_action_reconciliation(
            project_id,intent["idempotency_key"],intent["action_name"],intent["payload_hash"],
            provider_name,evidence_hash,resource_ref,
        )
        self.store.event(
            project_id,"external_action.reconciled",
            intent["action_name"]+":"+provider_name+":"+resource_ref,
        )
        return {
            "status":"reconciled",
            "action_name":intent["action_name"],
            "idempotency_key":intent["idempotency_key"],
            "provider":provider_name,
            "evidence_hash":evidence_hash,
            "provider_resource_ref":resource_ref,
            "reconciliation_status":updated["reconciliation_status"],
        }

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
                "External actions are disabled in Training and Proven; Trusted status is required"
            )

        policy_daily_limit = None
        if approval_id is None:
            decision = evaluate_policy_action(action_name, trust.name, payload, SETTINGS)
            if not decision.get("allowed"):
                self.store.record_policy_decision(
                    project_id, action_name, payload,
                    decision.get("policy_id","trusted_bounded_operations"),
                    decision.get("policy_version","1"), False,
                    decision.get("reason","policy_denied"),
                    {"trust_level":trust.name},
                )
                raise ApprovalRequired(
                    "A matching owner approval is required: " + str(decision.get("reason"))
                )
            budget = self.store.action_budget(project_id)
            if not budget:
                raise ApprovalRequired("Owner-configured project action budget is required")
            policy_daily_limit = SETTINGS.policy_daily_action_budget_usd
            if policy_daily_limit <= 0:
                raise ApprovalRequired("A positive policy daily action ceiling must be configured")
            if budget["currency"] != "USD":
                raise ApprovalRequired("Policy-bounded actions currently require a USD project budget")
            approval_id = self.store.create_policy_action_approval(
                project_id, action_name, payload, decision["policy_id"],
                decision["policy_version"], decision["reason"],
                evidence={
                    "trust_level": trust.name,
                    "project_daily_budget": budget["daily_limit"],
                    "policy_daily_ceiling": policy_daily_limit,
                    "max_single_action": SETTINGS.policy_max_single_action_usd,
                },
            )

        serialized_payload = json.dumps(
            payload, sort_keys=True, separators=(",", ":"), default=str
        )
        payload_hash = hashlib.sha256(serialized_payload.encode()).hexdigest()
        cost_amount = payload.get("approved_cost_amount") if isinstance(payload, dict) else None
        cost_currency = payload.get("approved_cost_currency") if isinstance(payload, dict) else None
        reconciliation_context={}
        describe_reconciliation=getattr(adapter,"reconciliation_descriptor",None)
        if callable(describe_reconciliation):
            descriptor=describe_reconciliation(payload)
            if descriptor is not None:
                if not isinstance(descriptor,dict):
                    raise ValueError("Provider reconciliation descriptor must be an object")
                reconciliation_context=descriptor
        if not self.store.consume_action_approval(
            project_id, approval_id, action_name, payload_hash,
            cost_amount=cost_amount, cost_currency=cost_currency,
            idempotency_key=payload.get("idempotency_key") if isinstance(payload, dict) else None,
            policy_daily_limit=policy_daily_limit,
            reconciliation_context=reconciliation_context,
        ):
            raise ApprovalRequired(
                "A matching, approved, unused owner or policy approval and budget reservation are required"
            )
        actor = self.store.approval_actor(approval_id)
        self.store.event(project_id, "external_action.started", action_name)
        token = _GATEWAY_EXECUTION.set(True)
        try:
            result = adapter.execute(payload)
        except Exception:
            self.store.record_action_audit(
                project_id, approval_id, action_name, payload_hash, "failed",
                actor=actor, trust_level=trust.name,
                cost_amount=cost_amount, cost_currency=cost_currency,
            )
            self.store.event(project_id, "external_action.failed", action_name)
            raise
        finally:
            _GATEWAY_EXECUTION.reset(token)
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
            "completed", result_hash, actor=actor,
            trust_level=trust.name, result_summary=result_summary,
            cost_amount=cost_amount, cost_currency=cost_currency,
        )
        provider_resource_ref=None
        if isinstance(result,dict):
            for field in (
                "resource_id","deployment_id","purchase_order_id","fulfillment_id",
                "session_id","checkout_session_id","record_id","id",
            ):
                candidate=result.get(field)
                if isinstance(candidate,(str,int)) and not isinstance(candidate,bool) and str(candidate).strip():
                    provider_resource_ref=str(candidate).strip()[:512]
                    break
        self.store.record_external_action_response(
            project_id,
            str(payload.get("idempotency_key") or "").strip(),
            action_name,
            payload_hash,
            result_hash,
            provider_resource_ref,
        )
        self.store.event(project_id, "external_action.completed", action_name)
        return result
