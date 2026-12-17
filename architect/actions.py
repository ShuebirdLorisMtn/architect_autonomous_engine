class ApprovalRequired(PermissionError):
    pass

class ActionGateway:
    """Single choke point for future external side effects.

    No adapter is shipped as active by default. Integrations must be explicitly
    registered by application code and every execution must cite a matching
    owner-approved record.
    """
    def __init__(self, store):
        self.store=store
        self.adapters={}

    def register(self, action_name, adapter):
        if not action_name or not callable(getattr(adapter,"execute",None)):
            raise ValueError("Adapter must expose execute(payload)")
        self.adapters[action_name]=adapter

    def execute(self, project_id, action_name, approval_id, payload):
        approval=next((x for x in self.store.approvals(project_id) if x["id"]==approval_id),None)
        if not approval or approval["status"]!="approved" or approval["action"]!=action_name:
            raise ApprovalRequired("A matching owner-approved approval record is required")
        adapter=self.adapters.get(action_name)
        if adapter is None:
            raise RuntimeError("No verified integration adapter is registered for this action")
        self.store.event(project_id,"external_action.started",action_name)
        try:
            result=adapter.execute(payload)
        except Exception:
            self.store.event(project_id,"external_action.failed",action_name)
            raise
        self.store.event(project_id,"external_action.completed",action_name)
        return result
