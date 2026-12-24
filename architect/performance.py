"""Evidence-based agent performance, recognition and advancement.

Performance recognition is deliberately separate from permissions. Nothing in this
module grants spending, publishing, contracting, deployment or other action authority.
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path

WEIGHTS = {
    "accuracy": 0.20,
    "work_quality": 0.20,
    "real_world_results": 0.20,
    "initiative": 0.15,
    "creativity": 0.10,
    "teamwork": 0.10,
    "resource_discipline": 0.05,
}
REQUIRED_SCORES = set(WEIGHTS) - {"real_world_results"}
RECOGNITION_CATEGORIES = {
    "truthfulness", "quality", "impact", "initiative", "creativity", "collaboration",
    "efficiency", "risk_prevention",
}
LEVELS = ("Apprentice", "Proven Specialist", "Senior Specialist", "Department Leader")

ROLE_REVIEW_GUIDES = {
    "Market Research": "Evidence provenance, source diversity, demand validation, competitor coverage, uncertainty disclosure.",
    "Business Strategy": "Decision quality, right-sized scale, strategic coherence, downside analysis, evidence-linked trade-offs.",
    "Product & Offer": "Requirement clarity, supplier verification, sample/quality diligence, feasibility, specification completeness.",
    "Brand & Positioning": "Audience relevance, distinctiveness, proof-safe claims, consistency, naming/IP diligence.",
    "Content & Creative": "Brief adherence, audience relevance, clarity, originality, usefulness, factual and brand accuracy.",
    "Organic Growth & Distribution": "Channel fit, community-rule compliance, distribution design, measurable experiments, non-spam practices.",
    "Sales & Customer Journey": "Journey completeness, transparent claims, objection coverage, customer consent, conversion friction analysis.",
    "Unit Economics & Finance": "Traceable inputs, calculation accuracy, sensitivity analysis, cash discipline, clear unknowns.",
    "Operations & Fulfillment": "SOP usability, process reliability, exception handling, service levels, capacity realism.",
    "Risk & Compliance": "Issue coverage, jurisdiction/source accuracy, severity calibration, escalation quality, clear non-legal-advice boundaries.",
    "Engineering & Automation": "Acceptance-test coverage, correctness, security, reliability, maintainability, honest deployment status.",
    "Analytics & Learning": "Metric definitions, data quality, attribution limits, experiment validity, outcome reconciliation."
}


def _now():
    return datetime.now(timezone.utc).isoformat()


def _required(value, label):
    value = str(value or "").strip()
    if not value:
        raise ValueError(f"{label} is required")
    return value


def _score(value, label):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 5:
        raise ValueError(f"{label} must be a number from 0 to 5")
    return float(value)


def calculate_score(scores):
    if not isinstance(scores, dict):
        raise ValueError("scores must be an object")
    missing = REQUIRED_SCORES - set(scores)
    if missing:
        raise ValueError("Missing required score dimensions: " + ", ".join(sorted(missing)))
    unknown = set(scores) - set(WEIGHTS)
    if unknown:
        raise ValueError("Unknown score dimensions: " + ", ".join(sorted(unknown)))
    checked = {key: _score(value, key) for key, value in scores.items()}
    active_weight = sum(WEIGHTS[key] for key in checked)
    total = sum(checked[key] * WEIGHTS[key] for key in checked) / active_weight
    return round(total, 3), checked


class AgentPerformanceRepository:
    """Persistent scorecards and recognition; no automatic permission changes."""

    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.db() as conn:
            conn.executescript("""
            CREATE TABLE IF NOT EXISTS agent_evaluations(
              id TEXT PRIMARY KEY, agent TEXT NOT NULL, reviewer TEXT NOT NULL,
              period TEXT NOT NULL, evidence_ref TEXT NOT NULL, notes TEXT NOT NULL,
              scores_json TEXT NOT NULL, total_score REAL NOT NULL,
              outcome_verified INTEGER NOT NULL, integrity_flag INTEGER NOT NULL,
              created_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS agent_recognitions(
              id TEXT PRIMARY KEY, agent TEXT NOT NULL, category TEXT NOT NULL,
              description TEXT NOT NULL, evidence_ref TEXT NOT NULL,
              awarded_by TEXT NOT NULL, created_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS agent_management_actions(
              id TEXT PRIMARY KEY, agent TEXT NOT NULL, action TEXT NOT NULL,
              reason TEXT NOT NULL, evidence_ref TEXT NOT NULL,
              decided_by TEXT NOT NULL, created_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS agent_work_outcomes(
              id TEXT PRIMARY KEY, work_package_id TEXT NOT NULL UNIQUE,
              agent TEXT NOT NULL, reviewer TEXT NOT NULL,
              accepted INTEGER NOT NULL CHECK(accepted IN (0,1)),
              passed_criteria INTEGER NOT NULL CHECK(passed_criteria >= 0),
              total_criteria INTEGER NOT NULL CHECK(total_criteria > 0 AND passed_criteria <= total_criteria),
              notes TEXT NOT NULL, created_at TEXT NOT NULL);
            CREATE TRIGGER IF NOT EXISTS prevent_agent_work_outcomes_update
            BEFORE UPDATE ON agent_work_outcomes BEGIN
              SELECT RAISE(ABORT, 'Agent work outcomes are immutable');
            END;
            CREATE TRIGGER IF NOT EXISTS prevent_agent_work_outcomes_delete
            BEFORE DELETE ON agent_work_outcomes BEGIN
              SELECT RAISE(ABORT, 'Agent work outcomes are immutable');
            END;
            CREATE TRIGGER IF NOT EXISTS prevent_agent_evaluations_update
            BEFORE UPDATE ON agent_evaluations BEGIN
              SELECT RAISE(ABORT, 'Agent evaluations are immutable');
            END;
            CREATE TRIGGER IF NOT EXISTS prevent_agent_evaluations_delete
            BEFORE DELETE ON agent_evaluations BEGIN
              SELECT RAISE(ABORT, 'Agent evaluations are immutable');
            END;
            CREATE TRIGGER IF NOT EXISTS prevent_agent_recognitions_update
            BEFORE UPDATE ON agent_recognitions BEGIN
              SELECT RAISE(ABORT, 'Agent recognitions are immutable');
            END;
            CREATE TRIGGER IF NOT EXISTS prevent_agent_recognitions_delete
            BEFORE DELETE ON agent_recognitions BEGIN
              SELECT RAISE(ABORT, 'Agent recognitions are immutable');
            END;
            CREATE TRIGGER IF NOT EXISTS prevent_agent_management_update
            BEFORE UPDATE ON agent_management_actions BEGIN
              SELECT RAISE(ABORT, 'Agent management actions are immutable');
            END;
            CREATE TRIGGER IF NOT EXISTS prevent_agent_management_delete
            BEFORE DELETE ON agent_management_actions BEGIN
              SELECT RAISE(ABORT, 'Agent management actions are immutable');
            END;
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_agent_eval ON agent_evaluations(agent,created_at)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_agent_recognition ON agent_recognitions(agent,created_at)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_agent_management ON agent_management_actions(agent,created_at)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_agent_work_outcomes ON agent_work_outcomes(agent,created_at)")

    def db(self):
        conn = sqlite3.connect(self.path, timeout=30)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.row_factory = sqlite3.Row
        return _Connection(conn)

    def record_evaluation(self, agent, reviewer, period, evidence_ref, notes, scores,
                          outcome_verified=False, integrity_flag=False):
        agent = _required(agent, "agent")
        reviewer = _required(reviewer, "reviewer")
        if reviewer.casefold() == agent.casefold():
            raise ValueError("An agent cannot review its own performance")
        period = _required(period, "period")
        evidence_ref = _required(evidence_ref, "evidence_ref")
        notes = _required(notes, "notes")
        if not isinstance(outcome_verified, bool) or not isinstance(integrity_flag, bool):
            raise ValueError("outcome_verified and integrity_flag must be booleans")
        if outcome_verified and "real_world_results" not in (scores or {}):
            raise ValueError("Verified outcomes require a real_world_results score")
        if not outcome_verified and "real_world_results" in (scores or {}):
            raise ValueError("Real-world results cannot be scored unless independently verified")
        total, checked = calculate_score(scores)
        evaluation_id = str(uuid.uuid4())
        with self.db() as conn:
            conn.execute(
                "INSERT INTO agent_evaluations VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (evaluation_id, agent, reviewer, period, evidence_ref, notes,
                 json.dumps(checked, sort_keys=True), total, int(outcome_verified),
                 int(integrity_flag), _now()),
            )
        return self.evaluation(evaluation_id)

    def evaluation(self, evaluation_id):
        with self.db() as conn:
            row = conn.execute("SELECT * FROM agent_evaluations WHERE id=?", (evaluation_id,)).fetchone()
        if not row:
            return None
        item = dict(row)
        item["scores"] = json.loads(item.pop("scores_json"))
        item["outcome_verified"] = bool(item["outcome_verified"])
        item["integrity_flag"] = bool(item["integrity_flag"])
        return item

    def evaluations(self, agent=None, limit=500):
        with self.db() as conn:
            if agent:
                rows = conn.execute(
                    "SELECT id FROM agent_evaluations WHERE agent=? ORDER BY created_at DESC LIMIT ?",
                    (agent, int(limit)))
            else:
                rows = conn.execute(
                    "SELECT id FROM agent_evaluations ORDER BY created_at DESC LIMIT ?", (int(limit),))
            ids = [row["id"] for row in rows]
        return [self.evaluation(item) for item in ids]

    def record_work_outcome(self, agent, reviewer, work_package_id, accepted,
                            passed_criteria, total_criteria, notes):
        """Persist a deterministic internal review result; never label it a real-world outcome."""
        agent = _required(agent, "agent")
        reviewer = _required(reviewer, "reviewer")
        work_package_id = _required(work_package_id, "work_package_id")
        if agent.casefold() == reviewer.casefold():
            raise ValueError("An agent cannot independently review its own work")
        if not isinstance(accepted, bool):
            raise ValueError("accepted must be a boolean")
        if (isinstance(passed_criteria, bool) or not isinstance(passed_criteria, int)
                or isinstance(total_criteria, bool) or not isinstance(total_criteria, int)
                or total_criteria < 1 or not 0 <= passed_criteria <= total_criteria):
            raise ValueError("Criterion counts must be valid integers with 0 <= passed <= total")
        notes = _required(notes, "notes")
        outcome_id = str(uuid.uuid4())
        with self.db() as conn:
            existing = conn.execute(
                "SELECT * FROM agent_work_outcomes WHERE work_package_id=?",
                (work_package_id,),
            ).fetchone()
            if existing:
                same = (
                    existing["agent"] == agent and existing["reviewer"] == reviewer
                    and bool(existing["accepted"]) == accepted
                    and existing["passed_criteria"] == passed_criteria
                    and existing["total_criteria"] == total_criteria
                    and existing["notes"] == notes
                )
                if not same:
                    raise ValueError("A work package outcome is immutable once recorded")
                return dict(existing)
            conn.execute(
                "INSERT INTO agent_work_outcomes VALUES(?,?,?,?,?,?,?,?,?)",
                (outcome_id, work_package_id, agent, reviewer, int(accepted),
                 passed_criteria, total_criteria, notes, _now()),
            )
            row = conn.execute(
                "SELECT * FROM agent_work_outcomes WHERE id=?", (outcome_id,)
            ).fetchone()
        item = dict(row)
        item["accepted"] = bool(item["accepted"])
        return item

    def work_outcomes(self, agent=None, limit=500):
        with self.db() as conn:
            if agent:
                rows = conn.execute(
                    "SELECT * FROM agent_work_outcomes WHERE agent=? ORDER BY created_at DESC LIMIT ?",
                    (agent, int(limit)),
                )
            else:
                rows = conn.execute(
                    "SELECT * FROM agent_work_outcomes ORDER BY created_at DESC LIMIT ?",
                    (int(limit),),
                )
            result = [dict(row) for row in rows]
        for item in result:
            item["accepted"] = bool(item["accepted"])
        return result

    def record_recognition(self, agent, category, description, evidence_ref, awarded_by):
        agent = _required(agent, "agent")
        if category not in RECOGNITION_CATEGORIES:
            raise ValueError("Unknown recognition category")
        description = _required(description, "description")
        evidence_ref = _required(evidence_ref, "evidence_ref")
        awarded_by = _required(awarded_by, "awarded_by")
        rid = str(uuid.uuid4())
        with self.db() as conn:
            existing = conn.execute(
                "SELECT id,description,awarded_by FROM agent_recognitions "
                "WHERE agent=? AND category=? AND evidence_ref=?",
                (agent, category, evidence_ref),
            ).fetchone()
            if existing:
                if existing["description"] != description or existing["awarded_by"] != awarded_by:
                    raise ValueError("Recognition evidence is already recorded with different details")
                return existing["id"]
            conn.execute("INSERT INTO agent_recognitions VALUES(?,?,?,?,?,?,?)",
                         (rid, agent, category, description, evidence_ref, awarded_by, _now()))
        return rid

    def record_shared_recognition(self, agents, category, description, evidence_ref, awarded_by):
        """Credit every named contributor for one shared, evidence-backed outcome."""
        if not isinstance(agents, list):
            raise ValueError("agents must be a list")
        names = [_required(name, "agent") for name in agents]
        if len(names) < 2:
            raise ValueError("Shared recognition requires at least two contributors")
        if len({name.casefold() for name in names}) != len(names):
            raise ValueError("Shared recognition cannot list an agent more than once")
        # Each contributor receives an individual record linked to the same event evidence.
        return [
            self.record_recognition(name, category, description, evidence_ref, awarded_by)
            for name in names
        ]

    def record_management_action(self, agent, action, reason, evidence_ref, decided_by):
        agent = _required(agent, "agent")
        allowed = {
            "coach", "reduce_responsibility", "restore_responsibility",
            "expand_responsibility", "reassign", "retire",
        }
        if action not in allowed:
            raise ValueError("Unknown management action")
        reason = _required(reason, "reason")
        evidence_ref = _required(evidence_ref, "evidence_ref")
        decided_by = _required(decided_by, "decided_by")
        action_id = str(uuid.uuid4())
        with self.db() as conn:
            existing = conn.execute(
                "SELECT * FROM agent_management_actions WHERE agent=? AND action=? AND evidence_ref=?",
                (agent, action, evidence_ref),
            ).fetchone()
            if existing:
                if existing["reason"] != reason or existing["decided_by"] != decided_by:
                    raise ValueError("Management evidence is already recorded with different details")
                return dict(existing)
            conn.execute(
                "INSERT INTO agent_management_actions VALUES(?,?,?,?,?,?,?)",
                (action_id, agent, action, reason, evidence_ref, decided_by, _now()),
            )
        return self.management_action(action_id)

    def management_action(self, action_id):
        with self.db() as conn:
            row = conn.execute(
                "SELECT * FROM agent_management_actions WHERE id=?", (action_id,)
            ).fetchone()
        return dict(row) if row else None

    def management_actions(self, agent=None, limit=500):
        with self.db() as conn:
            if agent:
                rows = conn.execute(
                    "SELECT * FROM agent_management_actions WHERE agent=? ORDER BY created_at DESC LIMIT ?",
                    (agent, int(limit)),
                )
            else:
                rows = conn.execute(
                    "SELECT * FROM agent_management_actions ORDER BY created_at DESC LIMIT ?",
                    (int(limit),),
                )
            return [dict(row) for row in rows]

    def profile(self, agent):
        agent = _required(agent, "agent")
        evaluations = self.evaluations(agent)
        recognitions = self.recognitions(agent)
        work_outcomes = self.work_outcomes(agent)
        management_history = self.management_actions(agent, limit=1)
        recent = evaluations[:10]
        reviewed_work = work_outcomes[:10]
        reviewed_count = len(work_outcomes)
        accepted_count = sum(1 for item in work_outcomes if item["accepted"])
        revision_count = reviewed_count - accepted_count
        work_acceptance_rate = (
            round(accepted_count / reviewed_count, 3) if reviewed_count else None
        )
        averages = {}
        for dimension in WEIGHTS:
            values = [row["scores"][dimension] for row in recent if dimension in row["scores"]]
            if values:
                averages[dimension] = round(sum(values) / len(values), 2)
        average = round(sum(row["total_score"] for row in recent) / len(recent), 2) if recent else None
        last_three = recent[:3]
        last_three_average = (
            round(sum(row["total_score"] for row in last_three) / len(last_three), 2)
            if last_three else None
        )
        integrity_issues = sum(1 for row in evaluations if row["integrity_flag"])
        verified_outcomes = sum(1 for row in evaluations if row["outcome_verified"])
        level = "Apprentice"
        if (len(evaluations) >= 5 and verified_outcomes >= 2 and average is not None
                and average >= 3.8 and integrity_issues == 0):
            level = "Proven Specialist"
        if (len(evaluations) >= 10 and verified_outcomes >= 5 and average is not None
                and average >= 4.2 and integrity_issues == 0):
            level = "Senior Specialist"
        if (len(evaluations) >= 20 and verified_outcomes >= 10 and average is not None
                and average >= 4.5 and integrity_issues == 0):
            level = "Department Leader"
        strengths = [key for key, value in averages.items() if value >= 4.2]
        development = [key for key, value in averages.items() if value < 3.0]
        if not evaluations:
            management_action = "establish_baseline"
            management_note = "Collect role-specific reviewed work before changing responsibility."
        elif len(last_three) == 3 and last_three_average < 3.0:
            management_action = "reduce_responsibility_and_coach"
            management_note = "Three recent reviews are below the role standard; narrow assignments and require a documented improvement plan."
        elif len(recent) >= 5 and average is not None and average >= 4.2 and integrity_issues == 0:
            management_action = "consider_expanded_responsibility"
            management_note = "Consistent high-quality work supports considering broader assignments; permissions remain separately governed."
        else:
            management_action = "maintain_current_scope"
            management_note = "Continue current assignments and review the next evidence-backed deliverable."
        recent_work_failures = sum(1 for item in reviewed_work[:3] if not item["accepted"])
        if len(reviewed_work[:3]) == 3 and recent_work_failures >= 2:
            management_action = "reduce_responsibility_and_coach"
            management_note = (
                "At least two of the three latest independent work-package reviews required revision. "
                "Narrow the next assignments and require a documented improvement plan. "
                "This reflects internal artifact quality only, not real-world business outcomes."
            )
        elif reviewed_count >= 5 and accepted_count >= 5 and integrity_issues == 0:
            management_action = "consider_expanded_responsibility"
            management_note = (
                "At least five independently reviewed work packages have been accepted. "
                "Consider broader internal assignments while keeping external-action permissions separate."
            )
        return {
            "agent": agent, "role_review_guide": ROLE_REVIEW_GUIDES.get(agent, "Evaluate only against this agent’s documented role charter."), "level": level, "evaluation_count": len(evaluations),
            "recent_average": average, "last_three_average": last_three_average,
            "dimension_averages": averages,
            "strengths": strengths, "development_areas": development,
            "verified_outcomes": verified_outcomes, "integrity_flags": integrity_issues,
            "recognition_count": len(recognitions),
            "work_package_review_count": reviewed_count,
            "accepted_work_packages": accepted_count,
            "revision_required_work_packages": revision_count,
            "work_package_acceptance_rate": work_acceptance_rate,
            "latest_work_package_outcome": reviewed_work[0] if reviewed_work else None,
            "management_action_count": len(self.management_actions(agent)),
            "latest_management_action": management_history[0] if management_history else None,
            "recommended_management_action": management_action,
            "management_note": management_note,
            "autonomy_permissions_changed": False,
            "permissions_note": "Recognition and advancement never grant action permissions or bypass owner approval.",
        }

    def profiles(self):
        names = sorted(
            set(ROLE_REVIEW_GUIDES)
            | {row["agent"] for row in self.evaluations()}
            | {row["agent"] for row in self.work_outcomes()}
            | {row["agent"] for row in self.management_actions()}
        )
        return [self.profile(name) for name in names]

    def recognitions(self, agent=None, limit=500):
        with self.db() as conn:
            if agent:
                rows = conn.execute(
                    "SELECT * FROM agent_recognitions WHERE agent=? ORDER BY created_at DESC LIMIT ?",
                    (agent, int(limit)))
            else:
                rows = conn.execute(
                    "SELECT * FROM agent_recognitions ORDER BY created_at DESC LIMIT ?", (int(limit),))
            return [dict(row) for row in rows]


class _Connection:
    def __init__(self, conn):
        self.conn = conn

    def __enter__(self):
        return self.conn

    def __exit__(self, kind, value, traceback):
        if kind:
            self.conn.rollback()
        else:
            self.conn.commit()
        self.conn.close()
