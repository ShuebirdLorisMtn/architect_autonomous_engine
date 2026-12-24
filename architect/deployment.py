"""Deployment state, synthetic checks and fail-closed rollback handling."""
import json
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

from .source_verification import SourceVerifier


def _now():
    return datetime.now(timezone.utc).isoformat()


class DeploymentRepository:
    def __init__(self, database_path):
        self.path = Path(database_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS deployments(
                    id TEXT PRIMARY KEY, project_id TEXT NOT NULL, provider TEXT NOT NULL,
                    environment TEXT NOT NULL, release_id TEXT NOT NULL, target_url TEXT NOT NULL,
                    provider_deployment_id TEXT, status TEXT NOT NULL, rollback_target TEXT,
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                    next_check_at TEXT, health_interval_seconds INTEGER NOT NULL DEFAULT 300,
                    smoke_url TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_deployments_project
                    ON deployments(project_id,created_at);
                CREATE TABLE IF NOT EXISTS deployment_intents(
                    project_id TEXT NOT NULL,
                    idempotency_key TEXT NOT NULL,
                    payload_hash TEXT NOT NULL,
                    status TEXT NOT NULL CHECK(status IN ('dispatching','accepted','rejected')),
                    deployment_id TEXT,
                    result_json TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY(project_id,idempotency_key)
                );
                CREATE INDEX IF NOT EXISTS idx_deployment_intents_status
                    ON deployment_intents(status,updated_at);
                CREATE TRIGGER IF NOT EXISTS prevent_deployment_intent_delete
                BEFORE DELETE ON deployment_intents BEGIN
                    SELECT RAISE(ABORT,'Deployment intent history is immutable');
                END;
                CREATE TABLE IF NOT EXISTS deployment_health_checks(
                    id TEXT PRIMARY KEY, deployment_id TEXT NOT NULL, http_status INTEGER,
                    tls_valid INTEGER NOT NULL, tls_expires_at TEXT, smoke_status TEXT NOT NULL,
                    overall_status TEXT NOT NULL, consecutive_failures INTEGER NOT NULL,
                    result_json TEXT NOT NULL, checked_at TEXT NOT NULL,
                    FOREIGN KEY(deployment_id) REFERENCES deployments(id)
                );
                CREATE INDEX IF NOT EXISTS idx_deployment_health
                    ON deployment_health_checks(deployment_id,checked_at);
                CREATE TRIGGER IF NOT EXISTS prevent_deployment_health_update
                BEFORE UPDATE ON deployment_health_checks BEGIN
                    SELECT RAISE(ABORT,'Deployment health history is immutable');
                END;
                CREATE TRIGGER IF NOT EXISTS prevent_deployment_health_delete
                BEFORE DELETE ON deployment_health_checks BEGIN
                    SELECT RAISE(ABORT,'Deployment health history is immutable');
                END;
            """)
            columns = {row["name"] for row in db.execute("PRAGMA table_info(deployments)")}
            if "next_check_at" not in columns:
                db.execute("ALTER TABLE deployments ADD COLUMN next_check_at TEXT")
            if "health_interval_seconds" not in columns:
                db.execute("ALTER TABLE deployments ADD COLUMN health_interval_seconds INTEGER NOT NULL DEFAULT 300")
            if "smoke_url" not in columns:
                db.execute("ALTER TABLE deployments ADD COLUMN smoke_url TEXT")

    def db(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA foreign_keys=ON")
        db.row_factory = sqlite3.Row
        return _Connection(db)

    def create(self, project_id, provider, environment, release_id, target_url,
               provider_deployment_id=None, rollback_target=None, smoke_url=None):
        if environment not in ("staging", "production", "preview"):
            raise ValueError("Deployment environment is invalid")
        if not project_id or not provider or not release_id or not target_url:
            raise ValueError("Project, provider, release and target URL are required")
        deployment_id, stamp = str(uuid.uuid4()), _now()
        next_check = (datetime.now(timezone.utc) + timedelta(seconds=30)).isoformat()
        with self.db() as db:
            db.execute("""INSERT INTO deployments(
                id,project_id,provider,environment,release_id,target_url,
                provider_deployment_id,status,rollback_target,created_at,updated_at,
                next_check_at,health_interval_seconds,smoke_url
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (
                deployment_id, project_id, provider, environment, release_id,
                target_url, provider_deployment_id, "pending_verification",
                rollback_target, stamp, stamp, next_check, 300, smoke_url,
            ))
        return self.get(deployment_id)

    def begin_intent(self, project_id, idempotency_key, payload_hash):
        if not project_id or not isinstance(idempotency_key,str) or not idempotency_key.strip():
            raise ValueError("Project and stable deployment idempotency key are required")
        if len(idempotency_key)>256:
            raise ValueError("Deployment idempotency key is too long")
        stamp=_now()
        with self.db() as db:
            try:
                db.execute(
                    "INSERT INTO deployment_intents(project_id,idempotency_key,payload_hash,status,created_at,updated_at) "
                    "VALUES(?,?,?,'dispatching',?,?)",
                    (project_id,idempotency_key.strip(),payload_hash,stamp,stamp),
                )
                return {"status":"created"}
            except sqlite3.IntegrityError:
                row=db.execute(
                    "SELECT * FROM deployment_intents WHERE project_id=? AND idempotency_key=?",
                    (project_id,idempotency_key.strip()),
                ).fetchone()
                if not row:
                    raise
                intent=dict(row)
                if intent["payload_hash"]!=payload_hash:
                    raise ValueError("Deployment idempotency key was already used for a different payload")
                if intent["status"]=="accepted" and intent.get("result_json"):
                    return {"status":"accepted","result":json.loads(intent["result_json"])}
                raise RuntimeError(
                    "A deployment with this idempotency key is already in an unresolved "
                    + intent["status"] + " state; reconcile the provider before taking another action"
                )

    def complete_intent(self, project_id, idempotency_key, provider, environment,
                        release_id, target_url, provider_deployment_id,
                        rollback_target, smoke_url, provider_result):
        deployment_id,stamp=str(uuid.uuid4()),_now()
        with self.db() as db:
            row=db.execute(
                "SELECT status FROM deployment_intents WHERE project_id=? AND idempotency_key=?",
                (project_id,idempotency_key),
            ).fetchone()
            if not row or row["status"]!="dispatching":
                raise RuntimeError("Deployment intent is not awaiting provider acceptance")
            next_check=(datetime.now(timezone.utc)+timedelta(seconds=30)).isoformat()
            db.execute("""INSERT INTO deployments(
                id,project_id,provider,environment,release_id,target_url,
                provider_deployment_id,status,rollback_target,created_at,updated_at,
                next_check_at,health_interval_seconds,smoke_url
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",(
                deployment_id,project_id,provider,environment,release_id,target_url,
                provider_deployment_id,"pending_verification",rollback_target,
                stamp,stamp,next_check,300,smoke_url,
            ))
            deployment_row=db.execute("SELECT * FROM deployments WHERE id=?",(deployment_id,)).fetchone()
            response={"deployment":dict(deployment_row),"provider_result":provider_result}
            serialized=json.dumps(response,sort_keys=True,default=str)
            db.execute(
                "UPDATE deployment_intents SET status='accepted',deployment_id=?,result_json=?,updated_at=? "
                "WHERE project_id=? AND idempotency_key=?",
                (deployment_id,serialized,stamp,project_id,idempotency_key),
            )
        return response

    def mark_intent_rejected(self, project_id, idempotency_key):
        with self.db() as db:
            db.execute(
                "UPDATE deployment_intents SET status='rejected',updated_at=? "
                "WHERE project_id=? AND idempotency_key=? AND status='dispatching'",
                (_now(),project_id,idempotency_key),
            )

    def deployment_intents(self, project_id=None, limit=100):
        with self.db() as db:
            if project_id:
                rows=db.execute(
                    "SELECT project_id,idempotency_key,payload_hash,status,deployment_id,created_at,updated_at "
                    "FROM deployment_intents WHERE project_id=? ORDER BY updated_at DESC LIMIT ?",
                    (project_id,max(1,min(int(limit),500))),
                ).fetchall()
            else:
                rows=db.execute(
                    "SELECT project_id,idempotency_key,payload_hash,status,deployment_id,created_at,updated_at "
                    "FROM deployment_intents ORDER BY updated_at DESC LIMIT ?",
                    (max(1,min(int(limit),500)),),
                ).fetchall()
        return [dict(row) for row in rows]

    def get(self, deployment_id):
        with self.db() as db:
            row = db.execute("SELECT * FROM deployments WHERE id=?", (deployment_id,)).fetchone()
        return dict(row) if row else None

    def latest_health(self, deployment_id):
        with self.db() as db:
            row = db.execute(
                "SELECT * FROM deployment_health_checks WHERE deployment_id=? ORDER BY checked_at DESC LIMIT 1",
                (deployment_id,),
            ).fetchone()
        return dict(row) if row else None

    def due_health_checks(self, limit=10):
        with self.db() as db:
            rows = db.execute(
                "SELECT * FROM deployments WHERE next_check_at IS NOT NULL AND next_check_at<=? "
                "AND status IN ('pending_verification','healthy','degraded') ORDER BY next_check_at LIMIT ?",
                (_now(), max(1, min(int(limit), 50))),
            ).fetchall()
        return [dict(row) for row in rows]

    def record_health(self, deployment_id, result):
        if not self.get(deployment_id):
            raise ValueError("Deployment not found")
        previous = self.latest_health(deployment_id)
        failures = (previous["consecutive_failures"] if previous else 0) + 1 if result["overall_status"] != "healthy" else 0
        check_id, stamp = str(uuid.uuid4()), _now()
        with self.db() as db:
            db.execute("INSERT INTO deployment_health_checks VALUES(?,?,?,?,?,?,?,?,?,?)", (
                check_id, deployment_id, result.get("http_status"),
                1 if result.get("tls_valid") else 0, result.get("tls_expires_at"),
                result.get("smoke_status", "not_configured"), result["overall_status"],
                failures, json.dumps(result, sort_keys=True, default=str), stamp,
            ))
            deployment = db.execute(
                "SELECT health_interval_seconds FROM deployments WHERE id=?", (deployment_id,)
            ).fetchone()
            next_check = (datetime.now(timezone.utc) + timedelta(
                seconds=max(30, int(deployment["health_interval_seconds"]))
            )).isoformat()
            db.execute("UPDATE deployments SET status=?,updated_at=?,next_check_at=? WHERE id=?", (
                "healthy" if result["overall_status"] == "healthy" else "degraded",
                stamp, next_check, deployment_id,
            ))
        return {"id": check_id, "consecutive_failures": failures, **result}


class DeploymentService:
    def __init__(self, database_path, action_gateway, source_verifier=None,
                 tls_checker=None, failure_threshold=3):
        self.repository = DeploymentRepository(database_path)
        self.gateway = action_gateway
        self.verifier = source_verifier or SourceVerifier()
        self.tls_checker = tls_checker or self._check_tls
        self.failure_threshold = max(1, int(failure_threshold))

    @staticmethod
    def _check_tls(url):
        from .source_verification import _PinnedHTTPSConnection
        host, _, _ = SourceVerifier._validate_url(url)
        ip = SourceVerifier._resolve_public_ip(host)
        connection = _PinnedHTTPSConnection(host, ip, timeout=8)
        try:
            connection.connect()
            certificate = connection.sock.getpeercert()
            expiry = certificate.get("notAfter")
            if not expiry:
                return False, None
            import ssl
            expires_at = datetime.fromtimestamp(
                ssl.cert_time_to_seconds(expiry), timezone.utc
            ).isoformat()
            return datetime.fromisoformat(expires_at) > datetime.now(timezone.utc), expires_at
        finally:
            connection.close()

    INFRASTRUCTURE_ACTIONS = {
        "create_repository","push_repository","provision_dns_record","delete_dns_record",
        "deploy_static_site","deploy_container","create_checkout_session",
        "create_stripe_product","configure_stripe_webhook","setup_payment_account",
    }

    def infrastructure_action(self, project_id, action_name, approval_id, payload):
        if action_name not in self.INFRASTRUCTURE_ACTIONS:
            raise ValueError("Infrastructure action is not registered")
        if not isinstance(payload,dict):
            raise ValueError("Infrastructure action payload must be an object")
        payload = dict(payload)
        payload["operation"] = action_name
        return self.gateway.execute(project_id,action_name,approval_id,payload)

    def deploy(self, project_id, approval_id, payload):
        if not isinstance(payload, dict):
            raise ValueError("Deployment payload must be an object")
        environment = payload.get("environment")
        if environment not in ("staging", "production"):
            raise ValueError("Deployment environment must be explicitly staging or production")
        action = "deploy_staging" if environment == "staging" else "production_deploy"
        target_url = payload.get("target_url")
        smoke_url = payload.get("smoke_url")
        if environment == "production" and not smoke_url:
            raise ValueError("Production deployment requires a configured HTTPS smoke-test URL")
        if smoke_url:
            SourceVerifier._validate_url(smoke_url)
            if environment == "production":
                target_host = (urlparse(target_url).hostname or "").lower()
                smoke_host = (urlparse(smoke_url).hostname or "").lower()
                if not target_host or smoke_host != target_host:
                    raise ValueError("Production smoke-test URL must use the deployed target hostname")
        if not payload.get("provider") or not payload.get("release_id") or not payload.get("rollback_target"):
            raise ValueError("Provider, immutable release ID and rollback target are required before deployment")
        SourceVerifier._validate_url(target_url)
        idempotency_key=payload.get("idempotency_key")
        if not isinstance(idempotency_key,str) or not idempotency_key.strip():
            raise ValueError("A stable deployment idempotency key is required")
        canonical=json.dumps(payload,sort_keys=True,separators=(",",":"),default=str)
        import hashlib
        payload_hash=hashlib.sha256(canonical.encode()).hexdigest()
        intent=self.repository.begin_intent(project_id,idempotency_key,payload_hash)
        if intent["status"]=="accepted":
            return intent["result"]
        try:
            result = self.gateway.execute(project_id, action, approval_id, payload)
        except Exception:
            # The provider may have accepted the release before a transport/audit failure.
            # Keep the intent unresolved; a retry must reconcile, never blindly redeploy.
            raise
        if not isinstance(result, dict):
            self.repository.mark_intent_rejected(project_id,idempotency_key)
            raise RuntimeError("Deployment provider returned no structured acceptance result")
        provider_status = str(result.get("status", "")).strip().lower()
        if provider_status in ("error", "failed", "failure", "rejected", "not_configured", "cancelled"):
            self.repository.mark_intent_rejected(project_id,idempotency_key)
            raise RuntimeError("Deployment provider did not accept the release")
        provider_deployment_id = str(result.get("deployment_id") or result.get("id") or "").strip()
        if not provider_deployment_id:
            raise RuntimeError("Deployment provider acceptance must include a deployment identifier")
        return self.repository.complete_intent(
            project_id,idempotency_key,str(payload.get("provider") or "configured_provider"),
            environment,str(payload.get("release_id") or ""),target_url,
            provider_deployment_id,payload.get("rollback_target"),smoke_url,result,
        )

    def check_due_health(self, limit=10):
        results = []
        for deployment in self.repository.due_health_checks(limit):
            try:
                results.append(self.check_health(deployment["id"]))
            except Exception as exc:
                results.append({"deployment_id":deployment["id"],"overall_status":"check_error",
                                "error":str(exc)[:500]})
        return results

    def check_health(self, deployment_id, smoke_url=None, rollback_approval_id=None):
        deployment = self.repository.get(deployment_id)
        if not deployment:
            raise ValueError("Deployment not found")
        page = self.verifier.verify_url(deployment["target_url"])
        try:
            tls_valid, tls_expires = self.tls_checker(deployment["target_url"])
        except Exception:
            tls_valid, tls_expires = False, None
        smoke_url = smoke_url or deployment.get("smoke_url")
        smoke_status = "not_configured"
        smoke_tls_valid = None
        smoke_ok = deployment.get("environment") != "production"
        if smoke_url:
            SourceVerifier._validate_url(smoke_url)
            smoke = self.verifier.verify_url(smoke_url)
            try:
                smoke_tls_valid, _ = self.tls_checker(smoke_url)
            except Exception:
                smoke_tls_valid = False
            smoke_ok = smoke.get("http_status") == 200 and bool(smoke_tls_valid)
            smoke_status = "passed" if smoke_ok else "failed"
        healthy = page.get("http_status") == 200 and tls_valid and smoke_ok
        result = {
            "http_status": page.get("http_status"),
            "tls_valid": bool(tls_valid),
            "tls_expires_at": tls_expires,
            "smoke_status": smoke_status,
            "smoke_tls_valid": smoke_tls_valid,
            "overall_status": "healthy" if healthy else "failed",
            "source_hash": page.get("content_sha256"),
        }
        recorded = self.repository.record_health(deployment_id, result)
        learning_store = getattr(self.gateway,"store",None)
        if learning_store is not None and hasattr(learning_store,"record_learning"):
            learning_store.record_learning(
                scope="project",project_id=deployment["project_id"],
                event_type="success" if healthy else "failure",
                trigger="Scheduled synthetic deployment health check",
                action_taken="Checked HTTP response, TLS validity and configured smoke endpoint",
                observed_result=(
                    "HTTP "+str(result.get("http_status"))+
                    "; TLS valid="+str(bool(result.get("tls_valid")))+
                    "; smoke="+str(result.get("smoke_status"))+
                    "; consecutive failures="+str(recorded["consecutive_failures"])
                ),
                lesson=(
                    "Recorded synthetic health check passed; continue monitoring."
                    if healthy else
                    "Recorded synthetic health check failed; deployment is degraded and emergency-stop policy applies after the configured failure threshold."
                ),
                evidence_ref=recorded["id"],evidence_class="verified_fact",
            )
        if recorded["consecutive_failures"] >= self.failure_threshold:
            if rollback_approval_id and deployment.get("rollback_target"):
                rollback_payload = {
                    "deployment_id": deployment_id,
                    "rollback_target": deployment["rollback_target"],
                    "idempotency_key": "rollback:" + deployment_id + ":" + str(recorded["consecutive_failures"]),
                    "approved_cost_amount": 0,
                    "approved_cost_currency": "USD",
                }
                self.gateway.execute(
                    deployment["project_id"], "rollback_deployment",
                    rollback_approval_id, rollback_payload,
                )
                recorded["rollback_status"] = "rollback_requested"
            else:
                self.gateway.store.set_emergency_stop(True, actor="deployment_health_monitor")
                recorded["rollback_status"] = "emergency_stop_activated"
        return recorded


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
