from enum import IntEnum

class TrustLevel(IntEnum):
    TRAINING = 0
    PROVEN = 1
    TRUSTED = 2

# Only low-risk internal work is automatic at every level. External actions
# remain approval-gated regardless of trust until a real adapter enforces scope.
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

def describe():
    return {
        "levels": [{"name": x.name, "value": int(x)} for x in TrustLevel],
        "policies": {k: (v.name if v is not None else "OWNER_APPROVAL_ALWAYS") for k, v in POLICIES.items()},
        "note": "Trust never silently authorizes purchases, publishing, messages, deployment, billing, account creation, or customer-data processing."
    }
