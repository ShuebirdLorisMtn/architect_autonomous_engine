"""Persistent, evidence-auditable work allocation for the specialist team."""
import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .agents import AGENT_TYPES


def _now():
    return datetime.now(timezone.utc).isoformat()


class WorkPackageRepository:
    """One accountable lead per deliverable; collaboration is explicit and noncompetitive."""

    def __init__(self, database_path):
        self.path = Path(database_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS work_packages (
                    id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL,
                    objective TEXT NOT NULL,
                    deliverable TEXT NOT NULL,
                    acceptance_criteria TEXT NOT NULL,
                    lead_agent TEXT NOT NULL,
                    dependencies TEXT NOT NULL,
                    collaborators TEXT NOT NULL,
                    reviewer_agent TEXT,
                    status TEXT NOT NULL,
                    evidence TEXT NOT NULL DEFAULT '',
                    review_notes TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    attempt_count INTEGER NOT NULL DEFAULT 0,
                    max_attempts INTEGER NOT NULL DEFAULT 3,
                    started_at TEXT,
                    heartbeat_at TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_work_packages_project
                    ON work_packages(project_id, status);
                CREATE TABLE IF NOT EXISTS work_package_events (
                    id TEXT PRIMARY KEY,
                    work_package_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    actor TEXT NOT NULL,
                    details TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_work_package_events
                    ON work_package_events(work_package_id, created_at);
                CREATE TABLE IF NOT EXISTS work_package_reassignments (
                    idempotency_key TEXT PRIMARY KEY,
                    work_package_id TEXT NOT NULL,
                    previous_agent TEXT NOT NULL,
                    new_agent TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    evidence_ref TEXT NOT NULL,
                    actor TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
            """)
            columns = {row["name"] for row in db.execute("PRAGMA table_info(work_packages)")}
            migrations = {
                "attempt_count": "INTEGER NOT NULL DEFAULT 0",
                "max_attempts": "INTEGER NOT NULL DEFAULT 3",
                "started_at": "TEXT",
                "heartbeat_at": "TEXT",
            }
            for name, definition in migrations.items():
                if name not in columns:
                    db.execute(f"ALTER TABLE work_packages ADD COLUMN {name} {definition}")

    def _db(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.execute("PRAGMA journal_mode=WAL")
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return _Connection(db)

    @staticmethod
    def _event(db, package_id, event_type, actor, details=""):
        db.execute(
            "INSERT INTO work_package_events VALUES(?,?,?,?,?,?)",
            (str(uuid.uuid4()), package_id, event_type, actor, str(details), _now()),
        )

    def events(self, package_id):
        with self._db() as db:
            return [dict(row) for row in db.execute(
                "SELECT * FROM work_package_events WHERE work_package_id=? ORDER BY created_at",
                (package_id,),
            )]

    @staticmethod
    def _roles():
        return {agent.key for agent in AGENT_TYPES}

    def create(self, project_id, objective, deliverable, acceptance_criteria,
               lead_agent, dependencies=None, collaborators=None, reviewer_agent=None,
               max_attempts=3):
        objective = str(objective or "").strip()
        deliverable = str(deliverable or "").strip()
        criteria = [str(x).strip() for x in (acceptance_criteria or []) if str(x).strip()]
        dependencies = list(dict.fromkeys(dependencies or []))
        collaborators = list(dict.fromkeys(collaborators or []))
        try:
            max_attempts = int(max_attempts)
        except (TypeError, ValueError) as exc:
            raise ValueError("Maximum attempts must be between 1 and 10") from exc
        if not 1 <= max_attempts <= 10:
            raise ValueError("Maximum attempts must be between 1 and 10")
        roles = self._roles()
        if not project_id or not objective or not deliverable or not criteria:
            raise ValueError("Project, objective, deliverable, and acceptance criteria are required")
        if lead_agent not in roles:
            raise ValueError("Lead must be a registered specialist role")
        if reviewer_agent is not None and reviewer_agent not in roles:
            raise ValueError("Reviewer must be a registered specialist role")
        if reviewer_agent == lead_agent:
            raise ValueError("The accountable lead cannot independently review their own work")
        if any(role not in roles for role in collaborators):
            raise ValueError("Every collaborator must be a registered specialist role")
        if lead_agent in collaborators:
            raise ValueError("The accountable lead cannot also be listed as a collaborator")
        if reviewer_agent in collaborators:
            raise ValueError("The independent reviewer cannot also be a collaborator")
        if any(not isinstance(dep, str) or not dep for dep in dependencies):
            raise ValueError("Dependencies must be existing work-package IDs")

        with self._db() as db:
            if dependencies:
                placeholders = ",".join("?" for _ in dependencies)
                rows = db.execute(
                    f"SELECT id, project_id FROM work_packages WHERE id IN ({placeholders})",
                    dependencies,
                ).fetchall()
                if len(rows) != len(dependencies):
                    raise ValueError("Every dependency must reference an existing work package")
                if any(row["project_id"] != project_id for row in rows):
                    raise ValueError("Dependencies must belong to the same business workspace")
            duplicate = db.execute(
                "SELECT id FROM work_packages WHERE project_id=? AND lower(objective)=lower(?) "
                "AND lower(deliverable)=lower(?) AND status NOT IN ('rejected','cancelled')",
                (project_id, objective, deliverable),
            ).fetchone()
            if duplicate:
                raise ValueError("An active work package already owns this deliverable")
            package_id, stamp = str(uuid.uuid4()), _now()
            db.execute(
                """INSERT INTO work_packages(
                    id,project_id,objective,deliverable,acceptance_criteria,lead_agent,
                    dependencies,collaborators,reviewer_agent,status,evidence,review_notes,
                    created_at,updated_at,attempt_count,max_attempts,started_at,heartbeat_at
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (package_id, project_id, objective, deliverable,
                 json.dumps(criteria), lead_agent, json.dumps(dependencies),
                 json.dumps(collaborators), reviewer_agent, "queued", "", "",
                 stamp, stamp, 0, max_attempts, None, None),
            )
            self._event(db, package_id, "created", "chief_architect", "Accountable lead: " + lead_agent)
        return self.get(package_id)

    def get(self, package_id):
        with self._db() as db:
            row = db.execute("SELECT * FROM work_packages WHERE id=?", (package_id,)).fetchone()
        return self._decode(row) if row else None

    def list(self, project_id=None):
        with self._db() as db:
            if project_id:
                rows = db.execute(
                    "SELECT * FROM work_packages WHERE project_id=? ORDER BY created_at",
                    (project_id,),
                ).fetchall()
            else:
                rows = db.execute("SELECT * FROM work_packages ORDER BY created_at").fetchall()
        return [self._decode(row) for row in rows]

    @staticmethod
    def _decode(row):
        item = dict(row)
        for key in ("acceptance_criteria", "dependencies", "collaborators"):
            item[key] = json.loads(item[key])
        return item

    def _dependencies_satisfied(self, db, package):
        for dependency_id in json.loads(package["dependencies"]):
            row = db.execute(
                "SELECT status FROM work_packages WHERE id=?", (dependency_id,)
            ).fetchone()
            if not row or row["status"] != "accepted":
                return False
        return True

    def start(self, package_id):
        with self._db() as db:
            row = db.execute("SELECT * FROM work_packages WHERE id=?", (package_id,)).fetchone()
            if not row:
                raise ValueError("Work package not found")
            if row["status"] != "queued":
                raise ValueError("Only queued work packages can be started")
            if not self._dependencies_satisfied(db, row):
                raise ValueError("All dependencies must be independently accepted first")
            stamp = _now()
            db.execute(
                """UPDATE work_packages
                   SET status='in_progress',attempt_count=attempt_count+1,
                       started_at=?,heartbeat_at=?,updated_at=? WHERE id=?""",
                (stamp, stamp, stamp, package_id),
            )
            self._event(db, package_id, "started", row["lead_agent"])
        return self.get(package_id)

    def fail(self, package_id, actor, reason):
        reason = str(reason or "").strip()
        if not reason:
            raise ValueError("A failure reason is required")
        with self._db() as db:
            row = db.execute("SELECT status FROM work_packages WHERE id=?", (package_id,)).fetchone()
            if not row:
                raise ValueError("Work package not found")
            if row["status"] != "in_progress":
                raise ValueError("Only in-progress work can be marked failed")
            db.execute(
                "UPDATE work_packages SET status='failed',review_notes=?,updated_at=? WHERE id=?",
                (reason, _now(), package_id),
            )
            self._event(db, package_id, "failed", actor, reason)
        return self.get(package_id)

    def heartbeat(self, package_id, actor="worker"):
        stamp = _now()
        with self._db() as db:
            cur = db.execute(
                "UPDATE work_packages SET heartbeat_at=?,updated_at=? "
                "WHERE id=? AND status='in_progress'",
                (stamp, stamp, package_id),
            )
            if cur.rowcount != 1:
                return False
            self._event(db, package_id, "heartbeat", actor, stamp)
        return True

    def recover_interrupted(self, stale_after_seconds=900, actor="scheduler"):
        """Requeue failed or abandoned work only while retry budget remains."""
        try:
            age = float(stale_after_seconds)
        except (TypeError, ValueError) as exc:
            raise ValueError("Stale timeout must be at least 30 seconds") from exc
        if age < 30:
            raise ValueError("Stale timeout must be at least 30 seconds")
        from datetime import timedelta
        cutoff = (datetime.now(timezone.utc) - timedelta(seconds=age)).isoformat()
        recovered = []
        with self._db() as db:
            rows = db.execute(
                "SELECT * FROM work_packages WHERE status='failed' ORDER BY created_at"
            ).fetchall()
            for row in rows:
                if row["attempt_count"] >= row["max_attempts"]:
                    if row["status"] == "in_progress":
                        db.execute(
                            "UPDATE work_packages SET status='failed',review_notes=?,updated_at=? WHERE id=?",
                            ("Maximum attempts exhausted after interrupted execution", _now(), row["id"]),
                        )
                        self._event(db, row["id"], "attempts_exhausted", actor, "Maximum attempts reached")
                    continue
                db.execute(
                    """UPDATE work_packages SET status='queued',review_notes='',started_at=NULL,
                       heartbeat_at=NULL,updated_at=? WHERE id=?""",
                    (_now(), row["id"]),
                )
                self._event(db, row["id"], "recovered", actor,
                            "Requeued after failure or stale worker; attempt "
                            + str(row["attempt_count"]) + " of " + str(row["max_attempts"]))
                recovered.append(row["id"])
        return recovered

    def resolve_stalled(self, package_id, reason, evidence_ref,
                        stale_after_seconds=900, actor="agency_manager"):
        """Mark stale work failed only after an explicit evidence-backed manager inspection.

        This does not requeue or restart the worker. A later retry remains a separate action.
        """
        reason = str(reason or "").strip()
        evidence_ref = str(evidence_ref or "").strip()
        actor = str(actor or "").strip()
        try:
            age_limit = float(stale_after_seconds)
        except (TypeError, ValueError) as exc:
            raise ValueError("Stale timeout must be at least 30 seconds") from exc
        if age_limit < 30:
            raise ValueError("Stale timeout must be at least 30 seconds")
        if not reason or not evidence_ref or not actor:
            raise ValueError("Inspection reason, evidence reference, and actor are required")
        with self._db() as db:
            row = db.execute(
                "SELECT status,heartbeat_at,started_at,updated_at FROM work_packages WHERE id=?",
                (package_id,),
            ).fetchone()
            if not row:
                raise ValueError("Work package not found")
            if row["status"] != "in_progress":
                raise ValueError("Only in-progress work can be resolved as stalled")
            heartbeat = row["heartbeat_at"] or row["started_at"] or row["updated_at"]
            try:
                stamp = datetime.fromisoformat(str(heartbeat).replace("Z", "+00:00"))
                if stamp.tzinfo is None:
                    stamp = stamp.replace(tzinfo=timezone.utc)
            except (TypeError, ValueError) as exc:
                raise ValueError("A valid worker heartbeat or start timestamp is required") from exc
            elapsed = (datetime.now(timezone.utc) - stamp.astimezone(timezone.utc)).total_seconds()
            if elapsed < age_limit:
                raise ValueError("Work is not stale; do not interrupt an active worker")
            details = json.dumps({
                "reason": reason,
                "evidence_ref": evidence_ref,
                "stale_seconds": int(elapsed),
                "retry_is_separate_action": True,
            }, sort_keys=True)
            db.execute(
                "UPDATE work_packages SET status='failed',review_notes=?,updated_at=? WHERE id=?",
                (reason, _now(), package_id),
            )
            self._event(db, package_id, "stalled_work_resolved_as_failed", actor, details)
        return self.get(package_id)

    def reassign(self, package_id, new_lead_agent, reason, evidence_ref, idempotency_key,
                 actor="agency_manager"):
        """Explicitly reassign safe, non-running work with an immutable idempotency record."""
        reason = str(reason or "").strip()
        evidence_ref = str(evidence_ref or "").strip()
        idempotency_key = str(idempotency_key or "").strip()
        actor = str(actor or "").strip()
        if not reason or not evidence_ref or not idempotency_key or not actor:
            raise ValueError("Reason, evidence reference, idempotency key, and actor are required")
        if new_lead_agent not in self._roles():
            raise ValueError("New lead must be a registered specialist role")
        with self._db() as db:
            prior = db.execute(
                "SELECT * FROM work_package_reassignments WHERE idempotency_key=?",
                (idempotency_key,),
            ).fetchone()
            if prior:
                same = (
                    prior["work_package_id"] == package_id
                    and prior["new_agent"] == new_lead_agent
                    and prior["reason"] == reason
                    and prior["evidence_ref"] == evidence_ref
                    and prior["actor"] == actor
                )
                if not same:
                    raise ValueError("Idempotency key was already used for a different reassignment")
                row = db.execute("SELECT * FROM work_packages WHERE id=?", (package_id,)).fetchone()
                return self._decode(row) if row else None

            row = db.execute("SELECT * FROM work_packages WHERE id=?", (package_id,)).fetchone()
            if not row:
                raise ValueError("Work package not found")
            if row["status"] not in ("queued", "failed", "revision_required"):
                raise ValueError("Only queued, failed, or revision-required work can be reassigned; running and terminal work are protected")
            if row["status"] == "failed" and row["attempt_count"] >= row["max_attempts"]:
                raise ValueError("Maximum work-package attempts exhausted; reassignment cannot reset the retry budget")
            previous = row["lead_agent"]
            if previous == new_lead_agent:
                raise ValueError("New lead must differ from the current lead")
            if row["reviewer_agent"] == new_lead_agent:
                raise ValueError("The independent reviewer cannot become the accountable lead")
            collaborators = json.loads(row["collaborators"])
            if new_lead_agent in collaborators:
                raise ValueError("Remove the new lead from collaborators before reassignment")
            if db.execute(
                "SELECT 1 FROM work_packages WHERE lead_agent=? AND status='in_progress' LIMIT 1",
                (new_lead_agent,),
            ).fetchone():
                raise ValueError("New lead already owns active work; inspect capacity before reassignment")
            if not self._dependencies_satisfied(db, row):
                raise ValueError("Blocked work cannot be reassigned until dependencies are accepted")
            stamp = _now()
            db.execute(
                "INSERT INTO work_package_reassignments VALUES(?,?,?,?,?,?,?,?)",
                (idempotency_key, package_id, previous, new_lead_agent, reason,
                 evidence_ref, actor, stamp),
            )
            db.execute(
                "UPDATE work_packages SET lead_agent=?,status='queued',started_at=NULL,"
                "heartbeat_at=NULL,updated_at=? WHERE id=?",
                (new_lead_agent, stamp, package_id),
            )
            self._event(
                db, package_id, "lead_reassigned", actor,
                json.dumps({
                    "previous_agent": previous, "new_agent": new_lead_agent,
                    "reason": reason, "evidence_ref": evidence_ref,
                    "idempotency_key": idempotency_key,
                }, sort_keys=True),
            )
        return self.get(package_id)

    def retry(self, package_id, actor="chief_architect"):
        with self._db() as db:
            row = db.execute(
                "SELECT status,attempt_count,max_attempts FROM work_packages WHERE id=?",
                (package_id,),
            ).fetchone()
            if not row:
                raise ValueError("Work package not found")
            if row["status"] != "failed":
                raise ValueError("Only failed work packages can be retried")
            if row["attempt_count"] >= row["max_attempts"]:
                raise ValueError("Maximum work-package attempts exhausted")
            db.execute(
                "UPDATE work_packages SET status='queued',review_notes='',updated_at=? WHERE id=?",
                (_now(), package_id),
            )
            self._event(db, package_id, "requeued", actor, "Retry requested")
        return self.get(package_id)

    def submit_for_review(self, package_id, evidence):
        evidence = str(evidence or "").strip()
        if not evidence:
            raise ValueError("A deliverable evidence reference is required")
        with self._db() as db:
            row = db.execute("SELECT status FROM work_packages WHERE id=?", (package_id,)).fetchone()
            if not row:
                raise ValueError("Work package not found")
            if row["status"] != "in_progress":
                raise ValueError("Only in-progress work can be submitted for review")
            db.execute(
                "UPDATE work_packages SET status='in_review',evidence=?,updated_at=? WHERE id=?",
                (evidence, _now(), package_id),
            )
            self._event(db, package_id, "submitted_for_review", "lead_agent", evidence)
        return self.get(package_id)

    def revise(self, package_id, lead_agent, instructions):
        instructions = str(instructions or "").strip()
        with self._db() as db:
            row = db.execute(
                "SELECT lead_agent,status,review_notes FROM work_packages WHERE id=?",
                (package_id,),
            ).fetchone()
            if not row:
                raise ValueError("Work package not found")
            if row["lead_agent"] != lead_agent:
                raise ValueError("Only the accountable lead may revise this work")
            if row["status"] != "revision_required":
                raise ValueError("Only work returned for revision can be requeued")
            if not instructions:
                raise ValueError("Revision instructions are required")
            notes = (row["review_notes"] or "").strip()
            notes += ("\\n" if notes else "") + "Revision instructions: " + instructions
            db.execute(
                "UPDATE work_packages SET status='queued',evidence='',review_notes=?,updated_at=? WHERE id=?",
                (notes, _now(), package_id),
            )
            self._event(db, package_id, "revision_queued", lead_agent, instructions)
        return self.get(package_id)

    def review(self, package_id, reviewer_agent, accepted, notes):
        notes = str(notes or "").strip()
        with self._db() as db:
            row = db.execute("SELECT * FROM work_packages WHERE id=?", (package_id,)).fetchone()
            if not row:
                raise ValueError("Work package not found")
            if row["status"] != "in_review":
                raise ValueError("Only submitted work can be reviewed")
            if not row["reviewer_agent"] or reviewer_agent != row["reviewer_agent"]:
                raise ValueError("Only the assigned independent reviewer may review this work")
            if reviewer_agent == row["lead_agent"]:
                raise ValueError("The accountable lead cannot review their own work")
            if not notes:
                raise ValueError("Review notes are required")
            status = "accepted" if accepted is True else "revision_required"
            db.execute(
                "UPDATE work_packages SET status=?,review_notes=?,updated_at=? WHERE id=?",
                (status, notes, _now(), package_id),
            )
            self._event(db, package_id, "reviewed", reviewer_agent, status + ": " + notes)
        return self.get(package_id)


class _Connection:
    def __init__(self, connection):
        self.connection = connection

    def __enter__(self):
        return self.connection

    def __exit__(self, kind, value, traceback):
        if kind:
            self.connection.rollback()
        else:
            self.connection.commit()
        self.connection.close()


class OpportunityWorkPlanner:
    """Build a role-owned research plan from a sourced opportunity, never from a blank idea."""

    PLAN = (
        ("research", "Validate market and customer evidence", "Source-backed demand and competitor dossier",
         ["Primary-source evidence for the customer problem, or explicit insufficiency with a defer/reject recommendation",
          "Buyer segments and alternatives identified from evidence, or explicitly marked unknown",
          "Contradictory evidence and unknowns recorded"], [], "strategy"),
        ("strategy", "Determine business-model and scale fit", "Evidence-linked strategic options and scale recommendation",
         ["At least two viable models compared where evidence permits", "Scale choice tied to reachable demand and capacity",
          "Stop conditions and missing evidence stated"], ["research"], "finance"),
        ("product", "Verify offer and physical/digital delivery feasibility", "Offer specification and sourcing feasibility dossier",
         ["Required inputs, suppliers or build capabilities identified", "Quotes and specifications sourced or explicitly unavailable",
          "No unverified supplier or cost represented as fact"], ["strategy"], "operations"),
        ("brand", "Establish differentiated and defensible positioning", "Positioning and claims substantiation brief",
         ["Positioning tied to verified customer needs", "Competitor distinction evidenced", "Unsubstantiated claims excluded",
          "At least two distinctive positioning options are compared against buyer evidence"],
         ["strategy", "product"], "content"),
        ("content", "Design proof-safe content assets", "Content system and production briefs",
         ["Audience and message trace to approved research", "Every factual claim has a substantiation reference",
          "Production requirements and owners defined",
          "Original creative concepts are useful, audience-appropriate, feasible, and distinct from generic templates"],
         ["brand", "product"], "brand"),
        ("growth", "Evaluate organic and paid-independent distribution channels", "Channel opportunity and experiment plan",
         ["Channel fit supported by audience evidence", "Community and platform rules identified",
          "Experiments include costs, metrics, and stop criteria",
          "At least one useful, original low-cost experiment is proposed with a clear evidence-based rationale",
          "The specialist proactively identifies one overlooked distribution opportunity without expanding scope"],
         ["research", "brand", "content"], "analytics"),
        ("sales", "Validate customer journey and conversion mechanics", "Buyer journey and sales validation plan",
         ["Purchase barriers and alternatives documented", "Conversion assumptions labelled as hypotheses",
          "Customer contact requires consent and approval"], ["research", "product", "brand"], "strategy"),
        ("finance", "Establish traceable unit economics and capital needs", "Source-backed financial model inputs and scenarios",
         ["Every numeric input has a source or is marked unknown", "Working capital and cash timing considered",
          "No unsupported revenue or margin forecast"], ["research", "product", "sales"], "operations"),
        ("operations", "Design repeatable operating and fulfillment processes", "Operating model, SOP outline, and capacity requirements",
         ["Order/service delivery and exception paths mapped", "Staffing, facilities, equipment, and supplier needs identified",
          "Business continuity and sale-transfer considerations included"], ["product", "finance"], "compliance"),
        ("compliance", "Identify jurisdiction-specific legal and risk gates", "Sourced risk and compliance register",
         ["Jurisdictions and applicable obligations identified", "Primary legal/regulatory sources cited",
          "Qualified professional review requirements stated"], ["operations", "finance"], "engineering"),
        ("engineering", "Specify and validate required technical systems", "Technical architecture, controls, and implementation plan",
         ["Requirements trace to approved operating model", "Security, privacy, resilience, and rollback covered",
          "No integration represented as live unless tested"], ["product", "compliance"], "operations"),
        ("analytics", "Define measurement and evidence reconciliation", "Operating scorecard and learning system",
         ["Metric definitions and data sources specified", "Attribution limitations and review cadence stated",
          "Business proof and exit-readiness measures included"], ["growth", "sales", "finance", "operations"], "strategy"),
    )

    def __init__(self, venture_repository, work_package_repository):
        self.venture = venture_repository
        self.packages = work_package_repository

    def plan(self, opportunity_id):
        opportunity = self.venture.get_opportunity(opportunity_id)
        if not opportunity:
            raise ValueError("Opportunity not found")
        if not opportunity["evidence"]:
            raise ValueError("A research plan requires at least one sourced evidence record")
        project_id = "opportunity:" + opportunity_id
        existing = self.packages.list(project_id)
        if existing:
            return {"opportunity_id": opportunity_id, "status": "already_planned",
                    "work_packages": existing}
        created = {}
        for role, objective, deliverable, criteria, dependencies, reviewer in self.PLAN:
            dependency_ids = [created[key]["id"] for key in dependencies]
            created[role] = self.packages.create(
                project_id=project_id,
                objective=objective,
                deliverable=deliverable,
                acceptance_criteria=criteria,
                lead_agent=role,
                dependencies=dependency_ids,
                reviewer_agent=reviewer,
            )
        return {"opportunity_id": opportunity_id, "status": "planned",
                "work_packages": list(created.values())}
