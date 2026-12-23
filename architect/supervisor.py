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

    def __init__(self, work_packages, stalled_after_seconds=900, venture_repository=None):
        try:
            self.stalled_after_seconds = int(stalled_after_seconds)
        except (TypeError, ValueError) as exc:
            raise ValueError("Stalled-work threshold must be at least 30 seconds") from exc
        if self.stalled_after_seconds < 30:
            raise ValueError("Stalled-work threshold must be at least 30 seconds")
        self.work_packages = work_packages
        self.venture_repository = venture_repository

    def opportunity_board(self):
        """Read-only portfolio triage from persisted opportunity and evidence records."""
        if self.venture_repository is None:
            return {
                "status": "unavailable",
                "summary": {},
                "opportunities": [],
                "message": "Opportunity repository is not connected to this supervisor.",
            }
        opportunities = self.venture_repository.opportunities()
        rows = []
        counts = Counter()
        for opportunity in opportunities:
            evidence = opportunity.get("evidence") or []
            assessments = opportunity.get("assessments") or []
            latest = assessments[0] if assessments else {}
            readiness = latest.get("build_readiness") or {}
            verified = sum(
                1 for item in evidence
                if item.get("claim_verification_status") == "verified_fact"
            )
            reachable = sum(
                1 for item in evidence
                if item.get("latest_fetch_status") in (
                    "reachable_api_data", "reachable_dataset", "reachable_metadata_only",
                    "reachable_unsupported_content_type",
                )
            )
            unverified = [
                item["id"] for item in evidence
                if item.get("claim_verification_status") != "verified_fact"
            ]
            unfetched = [
                item["id"] for item in evidence
                if not item.get("latest_fetch_status")
            ]
            if opportunity.get("stage") == "approved_to_build":
                action = "request_separate_build_approval"
                reason = "Opportunity has passed assessment approval; business creation still requires separate owner authorization."
            elif not evidence:
                action = "collect_sourced_evidence"
                reason = "No evidence records are attached; do not plan a business from an unsupported lead."
            elif unfetched:
                action = "verify_source_reachability"
                reason = "Some evidence sources have not yet been checked."
            elif unverified:
                action = "review_unverified_claims"
                reason = "Reachability alone does not verify claims; structured provenance and owner review are required."
            elif readiness and readiness.get("ready"):
                action = "request_owner_assessment_review"
                reason = "Evidence gates appear complete; independent owner assessment approval is still required."
            elif assessments:
                action = "resolve_build_readiness_blockers"
                reason = "The latest assessment records unresolved evidence or operating-readiness blockers."
            else:
                action = "run_evidence_assessment"
                reason = "Sourced claims are verified; assess all build-readiness dimensions before planning a build."
            counts[opportunity.get("stage", "unknown")] += 1
            rows.append({
                "opportunity_id": opportunity["id"],
                "title": opportunity.get("title"),
                "stage": opportunity.get("stage"),
                "evidence_count": len(evidence),
                "reachable_source_count": reachable,
                "verified_claim_count": verified,
                "unverified_evidence_ids": unverified,
                "unfetched_evidence_ids": unfetched,
                "assessment_status": latest.get("status"),
                "build_readiness": readiness.get("status", "not_assessed"),
                "blocking_reasons": readiness.get("blocking_reasons", []),
                "next_action": action,
                "reason": reason,
            })
        return {
            "status": "ok",
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "summary": {
                "total": len(rows),
                "by_stage": dict(sorted(counts.items())),
                "without_evidence": sum(1 for row in rows if row["evidence_count"] == 0),
                "with_unverified_claims": sum(1 for row in rows if row["unverified_evidence_ids"]),
                "awaiting_owner_review": sum(
                    1 for row in rows if row["next_action"] == "request_owner_assessment_review"
                ),
                "approved_to_build": counts["approved_to_build"],
            },
            "opportunities": rows,
            "autonomy_boundary": (
                "Read-only portfolio triage. No evidence is created, verified, approved, "
                "rejected, built, funded, or externally published by this board."
            ),
        }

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
