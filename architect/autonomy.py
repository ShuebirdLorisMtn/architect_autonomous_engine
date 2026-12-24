from enum import IntEnum
import math


class TrustLevel(IntEnum):
    TRAINING = 0
    PROVEN = 1
    TRUSTED = 2


# These defaults are intentionally restrictive. A policy cannot grant capabilities
# unless the owner explicitly enables it and configures an action allowlist.
POLICIES = {
    "internal_research": TrustLevel.TRAINING,
    "draft_content": TrustLevel.TRAINING,
    "create_local_artifact": TrustLevel.TRAINING,
    "edit_project_files": TrustLevel.PROVEN,
    "publish_content": None,
    "send_message": None,
    "purchase": None,
    "create_account": None,
    "deploy": None,
    "change_billing": None,
    "process_customer_data": None,
}


def permitted(action: str, level: TrustLevel) -> bool:
    minimum = POLICIES.get(action)
    return minimum is not None and level >= minimum


def evaluate_policy_action(action_name, trust_level, payload, settings):
    """Pure deterministic gate for opt-in, low-risk, budget-bounded Trusted actions."""
    try:
        level = TrustLevel[str(trust_level)]
    except (KeyError, TypeError):
        return {"allowed": False, "reason": "unknown_trust_level"}
    if not getattr(settings, "policy_autonomy_enabled", False):
        return {"allowed": False, "reason": "policy_autonomy_disabled"}
    if level != TrustLevel.TRUSTED:
        return {"allowed": False, "reason": "trusted_tier_required"}
    allowed_actions = set(getattr(settings, "policy_allowed_actions", ()) or ())
    if action_name not in allowed_actions:
        return {"allowed": False, "reason": "action_not_allowlisted"}
    if not isinstance(payload, dict):
        return {"allowed": False, "reason": "invalid_payload"}
    if not isinstance(payload.get("idempotency_key"), str) or not payload["idempotency_key"].strip():
        return {"allowed": False, "reason": "stable_idempotency_key_required"}
    if payload.get("approved_cost_currency", "USD") != "USD":
        return {"allowed": False, "reason": "unsupported_policy_currency"}
    amount = payload.get("approved_cost_amount")
    if isinstance(amount, bool) or not isinstance(amount, (int, float)) or not math.isfinite(amount) or amount < 0:
        return {"allowed": False, "reason": "explicit_finite_cost_required"}
    max_single = float(getattr(settings, "policy_max_single_action_usd", 0))
    approval_threshold = float(getattr(settings, "policy_approval_required_above_usd", 0))
    if amount > max_single or amount > approval_threshold:
        return {"allowed": False, "reason": "owner_approval_threshold_exceeded"}
    if action_name in {"deploy_staging", "deploy_preview", "deploy_static_site", "deploy_container"} and payload.get("environment") != "staging":
        return {"allowed": False, "reason": "only_staging_deployments_are_policy_eligible"}
    if action_name in {"purchase", "supplier_purchase_order", "domain_purchase",
                       "payout_bank_link", "exit_transfer", "send_marketing_email",
                       "supplier_rfq", "supplier_purchase_order", "production_deploy",
                       "delete_dns_record", "configure_stripe_webhook", "change_billing",
                       "setup_payment_account"}:
        return {"allowed": False, "reason": "high_risk_action_requires_owner_approval"}
    return {
        "allowed": True,
        "reason": "trusted_allowlisted_reversible_action_within_policy_threshold",
        "policy_id": "trusted_bounded_operations",
        "policy_version": "1",
    }


def describe():
    return {
        "levels": [{"name": x.name, "value": int(x)} for x in TrustLevel],
        "policies": {k: (v.name if v is not None else "OWNER_APPROVAL_ALWAYS") for k, v in POLICIES.items()},
        "note": "External actions remain approval-gated unless the owner explicitly enables a versioned, allowlisted Trusted policy. High-risk actions always require owner approval."
    }
