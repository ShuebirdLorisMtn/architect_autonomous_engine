import hashlib
import json
import math
import re
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from .config import SETTINGS



def _reject_secret_config(value, path="integration.config"):
    """Prevent credentials from being persisted in the plaintext integration table."""
    if isinstance(value, dict):
        for key, item in value.items():
            normalized = re.sub(r"[^a-z0-9]", "", str(key).lower())
            if any(marker in normalized for marker in (
                "apikey", "secret", "password", "passwd", "token",
                "credential", "privatekey", "authorization", "accesskey",
            )):
                raise ValueError(
                    f"{path}.{key} looks like credential material; configure secrets via environment"
                )
            _reject_secret_config(item, f"{path}.{key}")
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _reject_secret_config(item, f"{path}[{index}]")

def utcnow():
    return datetime.now(timezone.utc).isoformat()

class Store:
    def __init__(self, path=None):
        self.path = Path(path or SETTINGS.database)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.db() as c:
            c.executescript("""
            CREATE TABLE IF NOT EXISTS projects(id TEXT PRIMARY KEY,name TEXT NOT NULL,idea TEXT NOT NULL,status TEXT NOT NULL,trust_level TEXT NOT NULL DEFAULT 'TRAINING',created_at TEXT NOT NULL,updated_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY,project_id TEXT NOT NULL,agent TEXT NOT NULL,title TEXT NOT NULL,details TEXT NOT NULL,status TEXT NOT NULL,created_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS artifacts(id TEXT PRIMARY KEY,project_id TEXT NOT NULL,kind TEXT NOT NULL,title TEXT NOT NULL,path TEXT NOT NULL,created_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS approvals(id TEXT PRIMARY KEY,project_id TEXT NOT NULL,action TEXT NOT NULL,details TEXT NOT NULL,status TEXT NOT NULL,created_at TEXT NOT NULL,decided_at TEXT);
            CREATE TABLE IF NOT EXISTS memories(id TEXT PRIMARY KEY,project_id TEXT,scope TEXT NOT NULL,category TEXT NOT NULL,content TEXT NOT NULL,evidence TEXT NOT NULL,confidence REAL NOT NULL,created_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY AUTOINCREMENT,project_id TEXT,event TEXT NOT NULL,details TEXT NOT NULL,created_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS integrations(id TEXT PRIMARY KEY,name TEXT NOT NULL,kind TEXT NOT NULL,status TEXT NOT NULL,config_json TEXT NOT NULL,updated_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS action_approval_consumptions(
                approval_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, action_name TEXT NOT NULL,
                payload_hash TEXT NOT NULL, consumed_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS action_audit(
                id TEXT PRIMARY KEY, project_id TEXT NOT NULL, approval_id TEXT NOT NULL,
                action_name TEXT NOT NULL, payload_hash TEXT NOT NULL,
                outcome TEXT NOT NULL, result_hash TEXT, created_at TEXT NOT NULL
            );
            CREATE TRIGGER IF NOT EXISTS prevent_action_audit_update
            BEFORE UPDATE ON action_audit BEGIN
                SELECT RAISE(ABORT, 'Action audit records are immutable');
            END;
            CREATE TRIGGER IF NOT EXISTS prevent_action_audit_delete
            BEFORE DELETE ON action_audit BEGIN
                SELECT RAISE(ABORT, 'Action audit records are immutable');
            END;
            CREATE TABLE IF NOT EXISTS schedules(id TEXT PRIMARY KEY,project_id TEXT NOT NULL,name TEXT NOT NULL,interval_minutes INTEGER NOT NULL,enabled INTEGER NOT NULL,next_run TEXT,created_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS scheduler_leases(name TEXT PRIMARY KEY,owner TEXT NOT NULL,lease_until TEXT NOT NULL,heartbeat_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS action_policies(
                policy_id TEXT NOT NULL, version TEXT NOT NULL, enabled INTEGER NOT NULL CHECK(enabled IN (0,1)),
                rules_json TEXT NOT NULL, updated_at TEXT NOT NULL,
                PRIMARY KEY(policy_id,version)
            );
            CREATE TABLE IF NOT EXISTS policy_decisions(
                id TEXT PRIMARY KEY, project_id TEXT NOT NULL, action_name TEXT NOT NULL,
                policy_id TEXT NOT NULL, policy_version TEXT NOT NULL,
                payload_hash TEXT NOT NULL, allowed INTEGER NOT NULL CHECK(allowed IN (0,1)),
                reason TEXT NOT NULL, evidence_json TEXT NOT NULL, created_at TEXT NOT NULL,
                FOREIGN KEY(project_id) REFERENCES projects(id)
            );
            CREATE INDEX IF NOT EXISTS idx_policy_decisions_project
                ON policy_decisions(project_id,created_at);
            CREATE TRIGGER IF NOT EXISTS prevent_policy_decision_update
            BEFORE UPDATE ON policy_decisions BEGIN
                SELECT RAISE(ABORT,'Policy decisions are immutable');
            END;
            CREATE TRIGGER IF NOT EXISTS prevent_policy_decision_delete
            BEFORE DELETE ON policy_decisions BEGIN
                SELECT RAISE(ABORT,'Policy decisions are immutable');
            END;
            CREATE TABLE IF NOT EXISTS action_idempotency(
                project_id TEXT NOT NULL,
                idempotency_key TEXT NOT NULL,
                action_name TEXT NOT NULL,
                payload_hash TEXT NOT NULL,
                approval_id TEXT NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY(project_id,idempotency_key),
                FOREIGN KEY(project_id) REFERENCES projects(id),
                FOREIGN KEY(approval_id) REFERENCES approvals(id)
            );
            CREATE TRIGGER IF NOT EXISTS prevent_action_idempotency_update
            BEFORE UPDATE ON action_idempotency BEGIN
                SELECT RAISE(ABORT, 'Action idempotency records are immutable');
            END;
            CREATE TRIGGER IF NOT EXISTS prevent_action_idempotency_delete
            BEFORE DELETE ON action_idempotency BEGIN
                SELECT RAISE(ABORT, 'Action idempotency records are immutable');
            END;
            CREATE TABLE IF NOT EXISTS external_action_intents(
                project_id TEXT NOT NULL,
                idempotency_key TEXT NOT NULL,
                action_name TEXT NOT NULL,
                payload_hash TEXT NOT NULL,
                approval_id TEXT NOT NULL,
                status TEXT NOT NULL CHECK(status IN ('dispatching','response_received')),
                result_hash TEXT,
                provider_resource_ref TEXT,
                reconciliation_status TEXT NOT NULL DEFAULT 'unverified'
                    CHECK(reconciliation_status IN ('unverified','verified')),
                reconciliation_provider TEXT,
                reconciliation_evidence_hash TEXT,
                reconciled_at TEXT,
                reconciliation_context_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY(project_id,idempotency_key),
                FOREIGN KEY(project_id) REFERENCES projects(id),
                FOREIGN KEY(approval_id) REFERENCES approvals(id)
            );
            CREATE INDEX IF NOT EXISTS idx_external_action_intents_status
                ON external_action_intents(status,updated_at);
            DROP TRIGGER IF EXISTS constrain_external_action_intent_update;
            CREATE TRIGGER IF NOT EXISTS prevent_external_action_intent_delete
            BEFORE DELETE ON external_action_intents
            BEGIN SELECT RAISE(ABORT,'External action intents are immutable'); END;
            CREATE TABLE IF NOT EXISTS action_budgets(
                project_id TEXT PRIMARY KEY,
                daily_limit REAL NOT NULL CHECK(daily_limit>=0),
                max_single_action REAL NOT NULL CHECK(max_single_action>=0),
                currency TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY(project_id) REFERENCES projects(id)
            );
            CREATE TABLE IF NOT EXISTS action_budget_reservations(
                approval_id TEXT PRIMARY KEY,
                project_id TEXT NOT NULL,
                action_name TEXT NOT NULL,
                amount REAL NOT NULL CHECK(amount>=0),
                currency TEXT NOT NULL,
                budget_day TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY(project_id) REFERENCES projects(id)
            );
            CREATE INDEX IF NOT EXISTS idx_budget_reservations_day
                ON action_budget_reservations(project_id,budget_day);
            CREATE TRIGGER IF NOT EXISTS prevent_budget_reservation_update
            BEFORE UPDATE ON action_budget_reservations BEGIN
                SELECT RAISE(ABORT, 'Budget reservations are immutable');
            END;
            CREATE TRIGGER IF NOT EXISTS prevent_budget_reservation_delete
            BEFORE DELETE ON action_budget_reservations BEGIN
                SELECT RAISE(ABORT, 'Budget reservations are immutable');
            END;
            CREATE TABLE IF NOT EXISTS agency_controls(
                id INTEGER PRIMARY KEY CHECK(id=1),
                emergency_stop INTEGER NOT NULL DEFAULT 1 CHECK(emergency_stop IN (0,1)),
                updated_at TEXT NOT NULL,
                updated_by TEXT NOT NULL
            );
            INSERT OR IGNORE INTO agency_controls(id,emergency_stop,updated_at,updated_by)
            VALUES(1,1,'bootstrap','system_default');
            CREATE TABLE IF NOT EXISTS learning_records(
                id TEXT PRIMARY KEY,
                scope TEXT NOT NULL CHECK(scope IN ('agency','project')),
                project_id TEXT,
                event_type TEXT NOT NULL,
                trigger TEXT NOT NULL,
                action_taken TEXT NOT NULL,
                observed_result TEXT NOT NULL,
                lesson TEXT NOT NULL,
                evidence_ref TEXT NOT NULL,
                evidence_class TEXT NOT NULL CHECK(evidence_class IN ('verified_fact','estimate','hypothesis','unknown')),
                created_at TEXT NOT NULL,
                CHECK((scope='agency' AND project_id IS NULL) OR (scope='project' AND project_id IS NOT NULL))
            );
            CREATE INDEX IF NOT EXISTS idx_learning_scope ON learning_records(scope,project_id,created_at);
            CREATE TRIGGER IF NOT EXISTS prevent_learning_update
            BEFORE UPDATE ON learning_records BEGIN
                SELECT RAISE(ABORT, 'Learning records are append-only');
            END;
            CREATE TRIGGER IF NOT EXISTS prevent_learning_delete
            BEFORE DELETE ON learning_records BEGIN
                SELECT RAISE(ABORT, 'Learning records are append-only');
            END;
            CREATE INDEX IF NOT EXISTS idx_tasks_project ON tasks(project_id);
            CREATE INDEX IF NOT EXISTS idx_memories_scope ON memories(project_id,scope,category);
            """)
            c.execute("""
                CREATE TABLE IF NOT EXISTS approval_expirations(
                    approval_id TEXT PRIMARY KEY,
                    expires_at TEXT NOT NULL
                )
            """)
            c.execute("CREATE INDEX IF NOT EXISTS idx_approval_expiry ON approval_expirations(expires_at)")
            intent_columns={row["name"] for row in c.execute("PRAGMA table_info(external_action_intents)")}
            intent_migrations={
                "reconciliation_status":"TEXT NOT NULL DEFAULT 'unverified'",
                "reconciliation_provider":"TEXT",
                "reconciliation_evidence_hash":"TEXT",
                "reconciled_at":"TEXT",
                "reconciliation_context_json":"TEXT NOT NULL DEFAULT '{}'",
            }
            for name,definition in intent_migrations.items():
                if name not in intent_columns:
                    c.execute(f"ALTER TABLE external_action_intents ADD COLUMN {name} {definition}")
            c.execute("""
                CREATE TRIGGER constrain_external_action_intent_update
                BEFORE UPDATE ON external_action_intents
                WHEN NEW.project_id IS NOT OLD.project_id
                  OR NEW.idempotency_key IS NOT OLD.idempotency_key
                  OR NEW.action_name IS NOT OLD.action_name
                  OR NEW.payload_hash IS NOT OLD.payload_hash
                  OR NEW.approval_id IS NOT OLD.approval_id
                  OR NEW.reconciliation_context_json IS NOT OLD.reconciliation_context_json
                  OR NEW.created_at IS NOT OLD.created_at
                  OR NOT (
                      (
                          OLD.status='dispatching'
                          AND NEW.status='response_received'
                          AND OLD.result_hash IS NULL
                          AND NEW.result_hash IS NOT NULL
                          AND length(NEW.result_hash)=64
                          AND NEW.reconciliation_status IS OLD.reconciliation_status
                          AND (
                              OLD.provider_resource_ref IS NULL
                              OR NEW.provider_resource_ref IS OLD.provider_resource_ref
                          )
                          AND NEW.reconciliation_provider IS OLD.reconciliation_provider
                          AND NEW.reconciliation_evidence_hash IS OLD.reconciliation_evidence_hash
                          AND NEW.reconciled_at IS OLD.reconciled_at
                          AND NEW.updated_at IS NOT OLD.updated_at
                      )
                      OR
                      (
                          OLD.reconciliation_status='unverified'
                          AND NEW.reconciliation_status='verified'
                          AND NEW.status IS OLD.status
                          AND NEW.reconciliation_provider IS NOT NULL
                          AND length(trim(NEW.reconciliation_provider))>0
                          AND NEW.reconciliation_evidence_hash IS NOT NULL
                          AND length(NEW.reconciliation_evidence_hash)=64
                          AND NEW.reconciled_at IS NOT NULL
                          AND OLD.reconciliation_provider IS NULL
                          AND OLD.reconciliation_evidence_hash IS NULL
                          AND OLD.reconciled_at IS NULL
                          AND NEW.result_hash IS OLD.result_hash
                          AND NEW.provider_resource_ref IS NOT NULL
                          AND NEW.updated_at IS NOT OLD.updated_at
                          AND (
                              OLD.provider_resource_ref IS NULL
                              OR NEW.provider_resource_ref IS OLD.provider_resource_ref
                          )
                      )
                  )
                BEGIN SELECT RAISE(ABORT,'External action intent permits only one response or verified reconciliation transition'); END;
            """)
            action_columns = {row["name"] for row in c.execute("PRAGMA table_info(action_audit)")}
            action_migrations = {
                "actor": "TEXT NOT NULL DEFAULT 'system'",
                "trust_level": "TEXT NOT NULL DEFAULT 'UNKNOWN'",
                "result_summary": "TEXT NOT NULL DEFAULT ''",
                "cost_amount": "REAL",
                "cost_currency": "TEXT",
            }
            for name, definition in action_migrations.items():
                if name not in action_columns:
                    c.execute(f"ALTER TABLE action_audit ADD COLUMN {name} {definition}")
    @contextmanager
    def db(self):
        connection = sqlite3.connect(self.path, timeout=30)
        connection.execute("PRAGMA journal_mode=WAL")
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def event(self, project_id, event, details=""):
        with self.db() as c:
            c.execute("INSERT INTO events(project_id,event,details,created_at) VALUES(?,?,?,?)",
                      (project_id,event,details,utcnow()))

    def create_project(self, name, idea):
        pid = str(uuid.uuid4()); stamp = utcnow()
        with self.db() as c:
            c.execute("INSERT INTO projects VALUES(?,?,?,?,?,?,?)",
                      (pid,name.strip(),idea.strip(),"active","TRAINING",stamp,stamp))
        self.event(pid,"project.created",name)
        return self.project(pid)

    def project(self, pid):
        with self.db() as c:
            row = c.execute("SELECT * FROM projects WHERE id=?",(pid,)).fetchone()
            return dict(row) if row else None

    def projects(self):
        with self.db() as c:
            return [dict(x) for x in c.execute("SELECT * FROM projects ORDER BY created_at DESC")]

    def add_task(self, pid, agent, title, details, status="completed"):
        tid = str(uuid.uuid4())
        with self.db() as c:
            c.execute("INSERT INTO tasks VALUES(?,?,?,?,?,?,?)",
                      (tid,pid,agent,title,details,status,utcnow()))
        self.event(pid,"task."+status,agent+": "+title)
        return tid

    def tasks(self, pid):
        with self.db() as c:
            return [dict(x) for x in c.execute("SELECT * FROM tasks WHERE project_id=? ORDER BY created_at DESC",(pid,))]

    def add_artifact(self, pid, kind, title, path):
        aid = str(uuid.uuid4())
        with self.db() as c:
            c.execute("INSERT INTO artifacts VALUES(?,?,?,?,?,?)",(aid,pid,kind,title,str(path),utcnow()))
        return aid

    def artifacts(self, pid):
        with self.db() as c:
            return [dict(x) for x in c.execute("SELECT * FROM artifacts WHERE project_id=? ORDER BY created_at DESC",(pid,))]

    def request_approval(self, pid, action, details, expires_in_hours=24):
        """Create a single-use approval that expires after a bounded lifetime."""
        try:
            lifetime = float(expires_in_hours)
        except (TypeError, ValueError) as exc:
            raise ValueError("Approval lifetime must be between 1 and 168 hours") from exc
        if not 1 <= lifetime <= 168:
            raise ValueError("Approval lifetime must be between 1 and 168 hours")
        aid = str(uuid.uuid4())
        created_at = datetime.now(timezone.utc)
        expires_at = (created_at + timedelta(hours=lifetime)).isoformat()
        with self.db() as c:
            c.execute(
                "INSERT INTO approvals VALUES(?,?,?,?,?,?,?)",
                (aid,pid,action,details,"pending",created_at.isoformat(),None),
            )
            c.execute(
                "INSERT INTO approval_expirations VALUES(?,?)",
                (aid, expires_at),
            )
        self.event(pid,"approval.requested",action)
        return aid

    def decide_approval(self, aid, decision):
        if decision not in ("approved","rejected"):
            raise ValueError("Decision must be approved or rejected")
        with self.db() as c:
            cur = c.execute("UPDATE approvals SET status=?,decided_at=? WHERE id=? AND status='pending'",
                            (decision,utcnow(),aid))
            if cur.rowcount != 1:
                raise ValueError("Approval not found or already decided")
            row = c.execute("SELECT project_id,action FROM approvals WHERE id=?",(aid,)).fetchone()
        self.event(row["project_id"],"approval."+decision,row["action"])

    def approvals(self, pid=None):
        with self.db() as c:
            query = """
                SELECT a.*, e.expires_at
                FROM approvals a
                LEFT JOIN approval_expirations e ON e.approval_id=a.id
            """
            if pid:
                rows = c.execute(
                    query + " WHERE a.project_id=? ORDER BY a.created_at DESC",
                    (pid,),
                )
            else:
                rows = c.execute(query + " ORDER BY a.created_at DESC")
            return [dict(x) for x in rows]



    def agency_controls(self):
        with self.db() as c:
            row = c.execute("SELECT * FROM agency_controls WHERE id=1").fetchone()
            return dict(row)

    def set_emergency_stop(self, enabled, actor="owner"):
        if not isinstance(enabled, bool):
            raise ValueError("Emergency stop state must be a boolean")
        with self.db() as c:
            c.execute(
                "UPDATE agency_controls SET emergency_stop=?,updated_at=?,updated_by=? WHERE id=1",
                (1 if enabled else 0, utcnow(), str(actor)[:120]),
            )
        return self.agency_controls()

    def record_learning(self, scope, event_type, trigger, action_taken,
                        observed_result, lesson, evidence_ref,
                        evidence_class="hypothesis", project_id=None):
        """Append an evidence-linked lesson; never accept an AI-generated confidence score."""
        if scope not in ("agency", "project"):
            raise ValueError("Learning scope must be agency or project")
        if scope == "project" and not project_id:
            raise ValueError("Project-scoped learning requires a project ID")
        if scope == "agency" and project_id is not None:
            raise ValueError("Agency-scoped learning cannot reference a project ID")
        if event_type not in ("success", "failure", "experiment", "customer_feedback",
                              "operational_observation", "decision"):
            raise ValueError("Unsupported learning event type")
        if evidence_class not in ("verified_fact", "estimate", "hypothesis", "unknown"):
            raise ValueError("Invalid learning evidence class")
        values = [trigger, action_taken, observed_result, lesson, evidence_ref]
        if any(not isinstance(value, str) or not value.strip() for value in values):
            raise ValueError("Trigger, action, observed result, lesson, and evidence reference are required")
        record_id = str(uuid.uuid4())
        with self.db() as c:
            if evidence_class == "verified_fact":
                table_exists = c.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='evidence_claim_verifications'"
                ).fetchone()
                verified_ref = (
                    c.execute(
                        "SELECT 1 FROM evidence_claim_verifications WHERE id=? OR source_fetch_id=? LIMIT 1",
                        (evidence_ref, evidence_ref),
                    ).fetchone()
                    if table_exists else None
                )
                if not verified_ref:
                    ledger_exists = c.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='ledger_transactions'"
                    ).fetchone()
                    verified_ref = (
                        c.execute(
                            "SELECT 1 FROM ledger_transactions WHERE id=? AND project_id=? LIMIT 1",
                            (evidence_ref, project_id),
                        ).fetchone()
                        if ledger_exists and project_id else None
                    )
                if not verified_ref:
                    deployment_table = c.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='deployment_health_checks'"
                    ).fetchone()
                    verified_ref = (
                        c.execute(
                            "SELECT 1 FROM deployment_health_checks h JOIN deployments d ON d.id=h.deployment_id "
                            "WHERE h.id=? AND d.project_id=? LIMIT 1",
                            (evidence_ref,project_id),
                        ).fetchone()
                        if deployment_table and project_id else None
                    )
                if not verified_ref:
                    channel_table = c.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='channel_metric_snapshots'"
                    ).fetchone()
                    verified_ref = (
                        c.execute(
                            "SELECT 1 FROM channel_metric_snapshots WHERE id=? AND project_id=? LIMIT 1",
                            (evidence_ref,project_id),
                        ).fetchone()
                        if channel_table and project_id else None
                    )
                if not verified_ref:
                    commerce_table = c.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='commerce_events'"
                    ).fetchone()
                    verified_ref = (
                        c.execute(
                            "SELECT 1 FROM commerce_events WHERE project_id=? AND (id=? OR provider_event_id=?) "
                            "AND length(source_hash)=64 LIMIT 1",
                            (project_id,evidence_ref,evidence_ref),
                        ).fetchone()
                        if commerce_table and project_id else None
                    )
                if not verified_ref:
                    demand_table = c.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='demand_events'"
                    ).fetchone()
                    verified_ref = (
                        c.execute(
                            "SELECT 1 FROM demand_events WHERE project_id=? AND (id=? OR event_id=?) LIMIT 1",
                            (project_id,evidence_ref,evidence_ref),
                        ).fetchone()
                        if demand_table and project_id else None
                    )
                if not verified_ref:
                    raise ValueError(
                        "Verified-fact learning requires an immutable owner-verified claim, source-fetch, reconciled ledger, deployment health, channel-metric or verified demand reference"
                    )
            if scope == "project" and not c.execute(
                "SELECT 1 FROM projects WHERE id=?", (project_id,)
            ).fetchone():
                raise ValueError("Project not found")
            c.execute(
                "INSERT INTO learning_records VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (record_id, scope, project_id, event_type, trigger.strip(),
                 action_taken.strip(), observed_result.strip(), lesson.strip(),
                 evidence_ref.strip(), evidence_class, utcnow()),
            )
        if project_id:
            self.event(project_id, "learning.recorded", record_id)
        return record_id

    def learning_records(self, project_id=None, include_agency=True, limit=100):
        with self.db() as c:
            if project_id and include_agency:
                rows = c.execute(
                    "SELECT * FROM learning_records WHERE scope='agency' OR "
                    "(scope='project' AND project_id=?) ORDER BY created_at DESC LIMIT ?",
                    (project_id, int(limit)),
                )
            elif project_id:
                rows = c.execute(
                    "SELECT * FROM learning_records WHERE scope='project' AND project_id=? "
                    "ORDER BY created_at DESC LIMIT ?", (project_id, int(limit)),
                )
            else:
                rows = c.execute(
                    "SELECT * FROM learning_records WHERE scope='agency' "
                    "ORDER BY created_at DESC LIMIT ?", (int(limit),),
                )
            return [dict(row) for row in rows]

    def remember(self, project_id, scope, category, content, evidence="", confidence=0.5):
        if scope not in ("agency","project"):
            raise ValueError("Memory scope must be agency or project")
        if scope == "project" and not project_id:
            raise ValueError("Project memory requires a project")
        mid = str(uuid.uuid4())
        with self.db() as c:
            c.execute("INSERT INTO memories VALUES(?,?,?,?,?,?,?,?)",
                      (mid,project_id if scope=="project" else None,scope,category,content,evidence,max(0,min(1,float(confidence))),utcnow()))
        if project_id: self.event(project_id,"memory.saved",category)
        return mid

    def memories(self, project_id=None, include_agency=True):
        with self.db() as c:
            if project_id and include_agency:
                rows = c.execute("SELECT * FROM memories WHERE scope='agency' OR (scope='project' AND project_id=?) ORDER BY created_at DESC",(project_id,))
            elif project_id:
                rows = c.execute("SELECT * FROM memories WHERE scope='project' AND project_id=? ORDER BY created_at DESC",(project_id,))
            else:
                rows = c.execute("SELECT * FROM memories WHERE scope='agency' ORDER BY created_at DESC")
            return [dict(x) for x in rows]

    def set_trust(self, pid, level):
        if level not in ("TRAINING","PROVEN","TRUSTED"):
            raise ValueError("Unknown trust level")
        with self.db() as c:
            cur=c.execute("UPDATE projects SET trust_level=?,updated_at=? WHERE id=?",(level,utcnow(),pid))
            if cur.rowcount != 1: raise ValueError("Project not found")
        self.event(pid,"trust.changed",level)

    def events(self, pid=None, limit=200):
        with self.db() as c:
            if pid: rows=c.execute("SELECT * FROM events WHERE project_id=? ORDER BY id DESC LIMIT ?",(pid,limit))
            else: rows=c.execute("SELECT * FROM events ORDER BY id DESC LIMIT ?",(limit,))
            return [dict(x) for x in rows]


    def add_schedule(self,pid,name,interval_minutes):
        if not self.project(pid): raise ValueError("Project not found")
        if interval_minutes < 5: raise ValueError("Minimum schedule interval is 5 minutes")
        sid=str(uuid.uuid4())
        from datetime import timedelta
        next_run=(datetime.now(timezone.utc)+timedelta(minutes=interval_minutes)).isoformat()
        with self.db() as c:
            c.execute("INSERT INTO schedules VALUES(?,?,?,?,?,?,?)",
                      (sid,pid,name,interval_minutes,1,next_run,utcnow()))
        self.event(pid,"schedule.created",name)
        return sid

    def due_schedules(self):
        with self.db() as c:
            return [dict(x) for x in c.execute("SELECT * FROM schedules WHERE enabled=1 AND next_run<=?",(utcnow(),))]

    def mark_schedule_run(self,sid):
        from datetime import timedelta
        with self.db() as c:
            row=c.execute("SELECT interval_minutes FROM schedules WHERE id=? AND enabled=1",(sid,)).fetchone()
            if not row: return
            next_run=(datetime.now(timezone.utc)+timedelta(minutes=row["interval_minutes"])).isoformat()
            c.execute("UPDATE schedules SET next_run=? WHERE id=?",(next_run,sid))

    def schedules(self,pid=None):
        with self.db() as c:
            rows=c.execute("SELECT * FROM schedules WHERE project_id=? ORDER BY created_at DESC",(pid,)) if pid else c.execute("SELECT * FROM schedules ORDER BY created_at DESC")
            return [dict(x) for x in rows]

    def acquire_scheduler_lease(self, name, owner, lease_seconds=300):
        if not name or not owner or lease_seconds < 5:
            raise ValueError("Lease name, owner, and a duration of at least five seconds are required")
        from datetime import timedelta
        now = datetime.now(timezone.utc)
        stamp = now.isoformat()
        expires = (now + timedelta(seconds=lease_seconds)).isoformat()
        with self.db() as c:
            c.execute(
                "INSERT INTO scheduler_leases(name,owner,lease_until,heartbeat_at) "
                "VALUES(?,?,?,?) ON CONFLICT(name) DO UPDATE SET "
                "owner=excluded.owner,lease_until=excluded.lease_until,"
                "heartbeat_at=excluded.heartbeat_at "
                "WHERE scheduler_leases.lease_until<=? OR scheduler_leases.owner=?",
                (name, owner, expires, stamp, stamp, owner),
            )
            row = c.execute(
                "SELECT owner,lease_until FROM scheduler_leases WHERE name=?", (name,)
            ).fetchone()
            return bool(row and row["owner"] == owner and row["lease_until"] == expires)

    def heartbeat_scheduler_lease(self, name, owner, lease_seconds=300):
        from datetime import timedelta
        now = datetime.now(timezone.utc)
        stamp = now.isoformat()
        expires = (now + timedelta(seconds=lease_seconds)).isoformat()
        with self.db() as c:
            cur = c.execute(
                "UPDATE scheduler_leases SET lease_until=?,heartbeat_at=? "
                "WHERE name=? AND owner=? AND lease_until>?",
                (expires, stamp, name, owner, stamp),
            )
            return cur.rowcount == 1

    def release_scheduler_lease(self, name, owner):
        with self.db() as c:
            cur = c.execute(
                "DELETE FROM scheduler_leases WHERE name=? AND owner=?",
                (name, owner),
            )
            return cur.rowcount == 1

    def configure_action_budget(self, project_id, daily_limit, max_single_action, currency="USD"):
        for field, value in (("daily_limit", daily_limit), ("max_single_action", max_single_action)):
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
                raise ValueError(field + " must be a non-negative number")
        currency = str(currency or "").strip().upper()
        if len(currency) != 3 or not currency.isalpha():
            raise ValueError("Currency must be a three-letter code")
        if max_single_action > daily_limit:
            raise ValueError("Maximum single action cannot exceed the daily budget")
        with self.db() as c:
            if not c.execute("SELECT 1 FROM projects WHERE id=?", (project_id,)).fetchone():
                raise ValueError("Project not found")
            c.execute(
                """INSERT INTO action_budgets VALUES(?,?,?,?,?)
                   ON CONFLICT(project_id) DO UPDATE SET
                   daily_limit=excluded.daily_limit,
                   max_single_action=excluded.max_single_action,
                   currency=excluded.currency,updated_at=excluded.updated_at""",
                (project_id, float(daily_limit), float(max_single_action), currency, utcnow()),
            )
        return self.action_budget(project_id)

    def action_budget(self, project_id):
        with self.db() as c:
            row = c.execute("SELECT * FROM action_budgets WHERE project_id=?", (project_id,)).fetchone()
            return dict(row) if row else None

    def request_action_approval(self, project_id, action_name, payload,
                                review_summary, expires_in_hours=24):
        if not isinstance(payload, dict):
            raise ValueError("Action payload must be an object")
        _reject_secret_config(payload, "action.payload")
        summary = str(review_summary or "").strip()
        if not summary:
            raise ValueError("A human-readable action review summary is required")
        serialized = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
        payload_hash = hashlib.sha256(serialized.encode()).hexdigest()
        details = json.dumps({
            "payload_hash": payload_hash,
            "review_summary": summary,
            "payload": payload,
        }, sort_keys=True, default=str)
        return self.request_approval(
            project_id, action_name, details, expires_in_hours=expires_in_hours
        )

    def create_policy_action_approval(self, project_id, action_name, payload,
                                      policy_id, policy_version, reason, evidence=None):
        """Create a short-lived system approval only after the deterministic policy engine permits it."""
        if not isinstance(payload, dict):
            raise ValueError("Policy action payload must be an object")
        _reject_secret_config(payload, "policy_action.payload")
        if not all(str(value or "").strip() for value in (policy_id, policy_version, reason)):
            raise ValueError("Policy identity, version and reason are required")
        serialized = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
        payload_hash = hashlib.sha256(serialized.encode()).hexdigest()
        approval_id, decision_id = str(uuid.uuid4()), str(uuid.uuid4())
        created = datetime.now(timezone.utc)
        expires = (created + timedelta(minutes=5)).isoformat()
        details = json.dumps({
            "payload_hash": payload_hash, "review_summary": reason,
            "payload": payload, "policy_id": policy_id, "policy_version": policy_version,
        }, sort_keys=True, default=str)
        with self.db() as c:
            if not c.execute("SELECT 1 FROM projects WHERE id=?", (project_id,)).fetchone():
                raise ValueError("Project not found")
            c.execute(
                "INSERT INTO action_policies VALUES(?,?,?,?,?) "
                "ON CONFLICT(policy_id,version) DO UPDATE SET enabled=excluded.enabled,rules_json=excluded.rules_json,updated_at=excluded.updated_at",
                (policy_id, policy_version, 1, json.dumps({"allowed_action":action_name,"reason":reason},sort_keys=True), created.isoformat()),
            )
            c.execute("INSERT INTO approvals VALUES(?,?,?,?,?,?,?)", (
                approval_id, project_id, action_name, details, "approved",
                created.isoformat(), created.isoformat(),
            ))
            c.execute("INSERT INTO approval_expirations VALUES(?,?)", (approval_id, expires))
            c.execute("INSERT INTO policy_decisions VALUES(?,?,?,?,?,?,?,?,?,?)", (
                decision_id, project_id, action_name, policy_id, policy_version,
                payload_hash, 1, reason, json.dumps(evidence or {}, sort_keys=True), created.isoformat(),
            ))
        self.event(project_id, "policy_action.authorized", action_name + ":" + policy_id)
        return approval_id

    def record_policy_decision(self, project_id, action_name, payload,
                                policy_id, policy_version, allowed, reason, evidence=None):
        serialized = json.dumps(payload if isinstance(payload,dict) else {}, sort_keys=True,
                                separators=(",",":"), default=str)
        payload_hash = hashlib.sha256(serialized.encode()).hexdigest()
        with self.db() as c:
            c.execute("INSERT INTO policy_decisions VALUES(?,?,?,?,?,?,?,?,?,?)", (
                str(uuid.uuid4()), project_id, action_name, policy_id, policy_version,
                payload_hash, 1 if allowed else 0, str(reason),
                json.dumps(evidence or {},sort_keys=True), utcnow(),
            ))

    def approval_actor(self, approval_id):
        with self.db() as c:
            row = c.execute("SELECT details FROM approvals WHERE id=?", (approval_id,)).fetchone()
        if not row:
            return "unknown"
        try:
            details = json.loads(row["details"])
        except (TypeError, ValueError):
            return "unknown"
        return "policy:" + str(details["policy_id"]) if details.get("policy_id") else "owner_approved_gateway"

    def policy_decision_records(self, project_id=None, limit=200):
        with self.db() as c:
            if project_id:
                rows = c.execute(
                    "SELECT * FROM policy_decisions WHERE project_id=? ORDER BY created_at DESC LIMIT ?",
                    (project_id, int(limit)),
                ).fetchall()
            else:
                rows = c.execute(
                    "SELECT * FROM policy_decisions ORDER BY created_at DESC LIMIT ?", (int(limit),)
                ).fetchall()
        return [dict(row) for row in rows]

    def consume_action_approval(self, project_id, approval_id, action_name, payload_hash,
                                cost_amount=None, cost_currency=None, idempotency_key=None,
                                policy_daily_limit=None, reconciliation_context=None):
        with self.db() as c:
            approval = c.execute(
                """SELECT a.status,a.action,a.details,e.expires_at
                   FROM approvals a
                   LEFT JOIN approval_expirations e ON e.approval_id=a.id
                   WHERE a.id=? AND a.project_id=?""",
                (approval_id, project_id),
            ).fetchone()
            if (
                not approval
                or approval["status"] != "approved"
                or approval["action"] != action_name
                or not approval["expires_at"]
                or approval["expires_at"] <= utcnow()
            ):
                return False
            try:
                approval_details = json.loads(approval["details"])
            except (TypeError, ValueError):
                return False
            if approval_details.get("payload_hash") != payload_hash:
                return False

            if reconciliation_context is None:
                reconciliation_context={}
            if not isinstance(reconciliation_context,dict):
                return False
            _reject_secret_config(reconciliation_context,"action.reconciliation_context")
            reconciliation_context_json=json.dumps(
                reconciliation_context,sort_keys=True,separators=(",",":"),default=str
            )
            if len(reconciliation_context_json)>4000:
                return False

            # Every external action requires a stable idempotency key and a budget,
            # including supposedly free actions.
            if not isinstance(idempotency_key, str) or not idempotency_key.strip() or len(idempotency_key) > 256:
                return False
            if (isinstance(cost_amount, bool) or not isinstance(cost_amount, (int, float))
                    or not math.isfinite(cost_amount) or cost_amount < 0 or not cost_currency):
                return False
            budget = c.execute(
                "SELECT * FROM action_budgets WHERE project_id=?", (project_id,)
            ).fetchone()
            currency = str(cost_currency).strip().upper()
            if not budget or currency != budget["currency"]:
                return False
            if cost_amount > budget["max_single_action"]:
                return False
            day = datetime.now(timezone.utc).date().isoformat()
            spent = c.execute(
                "SELECT COALESCE(SUM(amount),0) AS total FROM action_budget_reservations "
                "WHERE project_id=? AND budget_day=? AND currency=?",
                (project_id, day, currency),
            ).fetchone()["total"]
            effective_daily_limit = budget["daily_limit"]
            if policy_daily_limit is not None:
                if (isinstance(policy_daily_limit, bool)
                        or not isinstance(policy_daily_limit, (int, float))
                        or not math.isfinite(policy_daily_limit) or policy_daily_limit < 0):
                    return False
                effective_daily_limit = min(effective_daily_limit, float(policy_daily_limit))
            if spent + cost_amount > effective_daily_limit:
                return False
            c.execute("SAVEPOINT action_authorization")
            try:
                c.execute(
                    "INSERT INTO action_idempotency VALUES(?,?,?,?,?,?)",
                    (project_id, idempotency_key.strip(), action_name,
                     payload_hash, approval_id, utcnow()),
                )
                c.execute(
                    "INSERT INTO action_approval_consumptions VALUES(?,?,?,?,?)",
                    (approval_id, project_id, action_name, payload_hash, utcnow()),
                )
                stamp=utcnow()
                c.execute(
                    "INSERT INTO external_action_intents("
                    "project_id,idempotency_key,action_name,payload_hash,approval_id,status,"
                    "result_hash,provider_resource_ref,reconciliation_status,reconciliation_provider,"
                    "reconciliation_evidence_hash,reconciled_at,reconciliation_context_json,created_at,updated_at"
                    ") VALUES(?,?,?,?,?,'dispatching',NULL,NULL,'unverified',NULL,NULL,NULL,?,?,?)",
                    (project_id,idempotency_key.strip(),action_name,payload_hash,approval_id,
                     reconciliation_context_json,stamp,stamp),
                )
                c.execute(
                    "INSERT INTO action_budget_reservations VALUES(?,?,?,?,?,?,?)",
                    (approval_id, project_id, action_name, float(cost_amount),
                     currency, day, utcnow()),
                )
            except sqlite3.IntegrityError:
                c.execute("ROLLBACK TO action_authorization")
                c.execute("RELEASE action_authorization")
                return False
            c.execute("RELEASE action_authorization")
            return True

    def action_audit_records(self, project_id=None, limit=200):
        with self.db() as c:
            if project_id:
                rows = c.execute(
                    "SELECT * FROM action_audit WHERE project_id=? ORDER BY created_at DESC LIMIT ?",
                    (project_id, int(limit)),
                )
            else:
                rows = c.execute(
                    "SELECT * FROM action_audit ORDER BY created_at DESC LIMIT ?",
                    (int(limit),),
                )
            return [dict(row) for row in rows]

    def action_idempotency_records(self, project_id=None, limit=200):
        with self.db() as c:
            if project_id:
                rows = c.execute(
                    "SELECT * FROM action_idempotency WHERE project_id=? ORDER BY created_at DESC LIMIT ?",
                    (project_id, int(limit)),
                )
            else:
                rows = c.execute(
                    "SELECT * FROM action_idempotency ORDER BY created_at DESC LIMIT ?",
                    (int(limit),),
                )
            return [dict(row) for row in rows]

    def get_external_action_intent(self, project_id, idempotency_key):
        with self.db() as c:
            row=c.execute(
                "SELECT * FROM external_action_intents WHERE project_id=? AND idempotency_key=?",
                (project_id,idempotency_key),
            ).fetchone()
        if not row:
            return None
        result=dict(row)
        try:
            result["reconciliation_context"]=json.loads(result.pop("reconciliation_context_json") or "{}")
        except (TypeError,ValueError):
            raise RuntimeError("Stored external action reconciliation context is invalid")
        return result

    def record_external_action_reconciliation(self, project_id, idempotency_key,
                                               action_name, payload_hash, provider,
                                               evidence_hash, provider_resource_ref):
        provider=str(provider or "").strip()
        if not provider or len(provider)>120:
            raise ValueError("Reconciliation provider identity is invalid")
        if not isinstance(evidence_hash,str) or len(evidence_hash)!=64 or any(
            char not in "0123456789abcdef" for char in evidence_hash.lower()
        ):
            raise ValueError("Reconciliation evidence fingerprint must be a SHA-256 hex digest")
        provider_resource_ref=str(provider_resource_ref or "").strip()
        if not provider_resource_ref or len(provider_resource_ref)>512:
            raise ValueError("Verified provider resource reference is required")
        with self.db() as c:
            existing=c.execute(
                "SELECT action_name,payload_hash,reconciliation_status,reconciliation_provider,"
                "reconciliation_evidence_hash,provider_resource_ref FROM external_action_intents "
                "WHERE project_id=? AND idempotency_key=?",
                (project_id,idempotency_key),
            ).fetchone()
            if not existing or existing["action_name"]!=action_name or existing["payload_hash"]!=payload_hash:
                raise RuntimeError("External action intent could not be reconciled against the exact stored identity")
            if existing["provider_resource_ref"] and existing["provider_resource_ref"]!=provider_resource_ref:
                raise RuntimeError("Verified provider resource reference conflicts with the recorded response")
            if existing["reconciliation_status"]=="verified":
                if (
                    existing["reconciliation_provider"]==provider
                    and existing["reconciliation_evidence_hash"]==evidence_hash.lower()
                    and existing["provider_resource_ref"]==provider_resource_ref
                ):
                    return dict(existing)
                raise RuntimeError("External action intent already has different verified reconciliation evidence")
            cur=c.execute(
                "UPDATE external_action_intents SET reconciliation_status='verified',"
                "reconciliation_provider=?,reconciliation_evidence_hash=?,reconciled_at=?,"
                "provider_resource_ref=COALESCE(provider_resource_ref,?),updated_at=? "
                "WHERE project_id=? AND idempotency_key=? AND action_name=? AND payload_hash=? "
                "AND reconciliation_status='unverified'",
                (provider,evidence_hash.lower(),utcnow(),provider_resource_ref,utcnow(),
                 project_id,idempotency_key,action_name,payload_hash),
            )
            if cur.rowcount!=1:
                row=c.execute(
                    "SELECT reconciliation_status,reconciliation_provider,reconciliation_evidence_hash,"
                    "provider_resource_ref FROM external_action_intents "
                    "WHERE project_id=? AND idempotency_key=? AND action_name=? AND payload_hash=?",
                    (project_id,idempotency_key,action_name,payload_hash),
                ).fetchone()
                if row and row["reconciliation_status"]=="verified" and (
                    row["reconciliation_provider"]==provider
                    and row["reconciliation_evidence_hash"]==evidence_hash.lower()
                    and row["provider_resource_ref"]==provider_resource_ref
                ):
                    return dict(row)
                raise RuntimeError("External action intent could not be reconciled against the exact stored identity")
        return self.external_action_intents(
            project_id,idempotency_key=idempotency_key,unresolved_only=False
        )[0]

    def record_external_action_response(self, project_id, idempotency_key, action_name,
                                        payload_hash, result_hash, provider_resource_ref=None):
        if not isinstance(result_hash,str) or len(result_hash)!=64 or any(
            char not in "0123456789abcdef" for char in result_hash.lower()
        ):
            raise ValueError("External action result fingerprint must be a SHA-256 hex digest")
        if provider_resource_ref is not None:
            provider_resource_ref=str(provider_resource_ref).strip()
            if not provider_resource_ref or len(provider_resource_ref)>512:
                raise ValueError("Provider resource reference is invalid")
        with self.db() as c:
            existing=c.execute(
                "SELECT status,action_name,payload_hash,provider_resource_ref FROM external_action_intents "
                "WHERE project_id=? AND idempotency_key=?",
                (project_id,idempotency_key),
            ).fetchone()
            if (
                not existing or existing["status"]!="dispatching"
                or existing["action_name"]!=action_name
                or existing["payload_hash"]!=payload_hash
            ):
                raise RuntimeError("Dispatching external action intent could not be advanced against its exact identity")
            if (
                existing["provider_resource_ref"] and provider_resource_ref
                and existing["provider_resource_ref"]!=provider_resource_ref
            ):
                raise RuntimeError("Provider response resource conflicts with independently reconciled resource")
            cur=c.execute(
                "UPDATE external_action_intents SET status='response_received',result_hash=?,"
                "provider_resource_ref=COALESCE(provider_resource_ref,?),updated_at=? "
                "WHERE project_id=? AND idempotency_key=? AND action_name=? AND payload_hash=? "
                "AND status='dispatching'",
                (result_hash.lower(),provider_resource_ref,utcnow(),project_id,
                 idempotency_key,action_name,payload_hash),
            )
            if cur.rowcount!=1:
                raise RuntimeError("Dispatching external action intent could not be advanced exactly once")
        return self.external_action_intents(project_id, idempotency_key=idempotency_key)[0]

    def external_action_intents(self, project_id=None, idempotency_key=None,
                                unresolved_only=False, limit=200):
        limit=max(1,min(int(limit),500))
        clauses=[]
        values=[]
        if project_id:
            clauses.append("project_id=?")
            values.append(project_id)
        if idempotency_key:
            clauses.append("idempotency_key=?")
            values.append(idempotency_key)
        if unresolved_only:
            clauses.append("reconciliation_status='unverified'")
        query=(
            "SELECT project_id,idempotency_key,action_name,payload_hash,approval_id,status,"
            "result_hash,provider_resource_ref,reconciliation_status,reconciliation_provider,"
            "reconciliation_evidence_hash,reconciled_at,created_at,updated_at FROM external_action_intents"
        )
        if clauses:
            query+=" WHERE "+" AND ".join(clauses)
        query+=" ORDER BY created_at DESC LIMIT ?"
        values.append(limit)
        with self.db() as c:
            return [dict(row) for row in c.execute(query,values)]

    def record_action_audit(self, project_id, approval_id, action_name,
                            payload_hash, outcome, result_hash=None, actor="owner",
                            trust_level="TRUSTED", result_summary="", cost_amount=None,
                            cost_currency=None):
        audit_id = str(uuid.uuid4())
        if cost_amount is not None and (
            isinstance(cost_amount, bool) or not isinstance(cost_amount, (int, float))
            or cost_amount < 0
        ):
            raise ValueError("Action cost must be a non-negative number")
        with self.db() as c:
            c.execute(
                """INSERT INTO action_audit(
                    id,project_id,approval_id,action_name,payload_hash,outcome,
                    result_hash,created_at,actor,trust_level,result_summary,cost_amount,cost_currency
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (audit_id, project_id, approval_id, action_name, payload_hash,
                 outcome, result_hash, utcnow(), actor, trust_level,
                 str(result_summary or ""), cost_amount, cost_currency),
            )
        return audit_id

    def add_integration(self,name,kind,status="not_configured",config=None):
        _reject_secret_config(config or {})
        iid=str(uuid.uuid4())
        with self.db() as c:
            c.execute("INSERT INTO integrations VALUES(?,?,?,?,?,?)",
                      (iid,name,kind,status,json.dumps(config or {}),utcnow()))
        return iid

    def integrations(self):
        with self.db() as c:
            return [dict(x) for x in c.execute("SELECT id,name,kind,status,updated_at FROM integrations ORDER BY name")]
