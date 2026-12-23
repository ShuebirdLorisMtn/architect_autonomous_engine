"""Agency Manager's read-only coordination view for specialist work.

This module diagnoses workflow health; it never starts work or performs external actions.
"""
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone


def _parse_timestamp(value):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None


class AgencyManagerSupervisor:
    """Summarize dependencies, queues, stalled work, and role contention."""

    def __init__(self, work_packages, stalled_after_seconds=900):
        try:
            self.stalled_after_seconds = int(stalled_after_seconds)
        except (TypeError, ValueError) as exc:
            raise ValueError("Stalled-work threshold must be at least 30 seconds") from exc
        if self.stalled_after_seconds < 30:
            raise ValueError("Stalled-work threshold must be at least 30 seconds")
        self.work_packages = work_packages

    def board(self, now=None):
        now = now or datetime.now(timezone.utc)
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        now = now.astimezone(timezone.utc)
        packages = self.work_packages.list()
        by_id = {item["id"]: item for item in packages}
        ready, blocked, stalled, review, exhausted = [], [], [], [], []
        retryable_failed, revision_required = [], []
        workload = Counter()
        active_by_agent = defaultdict(list)
        conflicts = []

        for item in packages:
            status = item.get("status")
            lead = item.get("lead_agent") or "unassigned"
            if status in ("queued", "in_progress", "in_review", "revision_required"):
                workload[lead] += 1
            if status == "in_progress":
                active_by_agent[lead].append(item["id"])
                heartbeat = _parse_timestamp(
                    item.get("heartbeat_at") or item.get("started_at") or item.get("updated_at")
                )
                age = (now - heartbeat).total_seconds() if heartbeat else None
                if age is None or age >= self.stalled_after_seconds:
                    stalled.append({
                        "work_package_id": item["id"],
                        "lead_agent": lead,
                        "age_seconds": int(age) if age is not None else None,
                        "reason": "missing_heartbeat" if age is None else "heartbeat_overdue",
                        "recommended_action": "inspect_worker_then_recover_or_fail_with_evidence",
                    })
            elif status == "in_review":
                review.append(item["id"])
            elif status == "failed":
                if int(item.get("attempt_count") or 0) >= int(item.get("max_attempts") or 1):
                    exhausted.append(item["id"])
                else:
                    retryable_failed.append(item["id"])
            elif status == "revision_required":
                revision_required.append(item["id"])
            elif status == "queued":
                dependencies = item.get("dependencies") or []
                unresolved = [
                    dependency_id for dependency_id in dependencies
                    if (by_id.get(dependency_id) or {}).get("status") != "accepted"
                ]
                if unresolved:
                    blocked.append({
                        "work_package_id": item["id"],
                        "lead_agent": lead,
                        "blocked_by": unresolved,
                        "blocked_reasons": [
                            {
                                "work_package_id": dependency_id,
                                "status": (by_id.get(dependency_id) or {}).get("status", "missing"),
                            }
                            for dependency_id in unresolved
                        ],
                    })
                else:
                    ready.append(item["id"])

        for agent, ids in active_by_agent.items():
            if len(ids) > 1:
                conflicts.append({
                    "agent": agent,
                    "active_work_package_ids": ids,
                    "severity": "warning",
                    "recommended_action": "resolve_capacity_conflict_before_assigning_more_work",
                })

        # Review handoffs come first, then recoverable stalled work, then ready work.
        next_actions = []
        for package_id in review:
            next_actions.append({
                "priority": "high", "action": "independent_review",
                "work_package_id": package_id,
                "reason": "Submitted work is waiting for its assigned reviewer",
            })
        for item in stalled:
            next_actions.append({
                "priority": "high", "action": "inspect_stalled_work",
                "work_package_id": item["work_package_id"],
                "reason": item["reason"],
            })
        for package_id in revision_required:
            next_actions.append({
                "priority": "high", "action": "return_for_revision",
                "work_package_id": package_id,
                "reason": "Independent review identified changes required before acceptance",
            })
        for package_id in retryable_failed:
            next_actions.append({
                "priority": "normal", "action": "inspect_failed_work_before_retry",
                "work_package_id": package_id,
                "reason": "A retry remains within budget; inspect failure evidence before requeueing",
            })
        for package_id in exhausted:
            next_actions.append({
                "priority": "high", "action": "escalate_exhausted_work",
                "work_package_id": package_id,
                "reason": "Retry budget is exhausted; do not silently reset attempts",
            })
        for package_id in ready:
            next_actions.append({
                "priority": "normal", "action": "execute_ready_work",
                "work_package_id": package_id,
                "reason": "All dependencies are independently accepted",
            })

        counts = Counter(item.get("status", "unknown") for item in packages)
        return {
            "generated_at": now.isoformat(),
            "stalled_after_seconds": self.stalled_after_seconds,
            "summary": {
                "total": len(packages),
                "queued": counts["queued"],
                "in_progress": counts["in_progress"],
                "in_review": counts["in_review"],
                "accepted": counts["accepted"],
                "revision_required": counts["revision_required"],
                "failed": counts["failed"],
                "cancelled": counts["cancelled"],
                "ready": len(ready),
                "blocked": len(blocked),
                "stalled": len(stalled),
                "attempts_exhausted": len(exhausted),
                "retryable_failed": len(retryable_failed),
                "revision_required": len(revision_required),
                "capacity_conflicts": len(conflicts),
            },
            "ready_work_package_ids": ready,
            "blocked": blocked,
            "stalled": stalled,
            "awaiting_review": review,
            "attempts_exhausted": exhausted,
            "retryable_failed": retryable_failed,
            "revision_required": revision_required,
            "capacity_conflicts": conflicts,
            "agent_workload": [
                {"agent": agent, "active_or_queued_packages": count}
                for agent, count in sorted(workload.items())
            ],
            "next_actions": next_actions,
            "autonomy_boundary": (
                "Read-only diagnosis. No assignment, recovery, approval, spending, publishing, "
                "or other external action is performed by this supervisor."
            ),
        }
