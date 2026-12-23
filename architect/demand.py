"""Direct demand experiments with conservative conversion verification."""
import hashlib
import hmac
import json
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
import uuid
from pathlib import Path
from urllib.parse import urlparse


def _now():
    return datetime.now(timezone.utc).isoformat()


class DemandRepository:
    def __init__(self, database_path, store, action_gateway=None):
        self.path = Path(database_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.store = store
        self.action_gateway = action_gateway
        with self.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS demand_experiments(
                    id TEXT PRIMARY KEY, project_id TEXT NOT NULL, opportunity_id TEXT,
                    experiment_type TEXT NOT NULL, landing_page_url TEXT NOT NULL,
                    target_price_minor INTEGER, currency TEXT NOT NULL,
                    approved_test_budget_minor INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL, created_at TEXT NOT NULL,
                    tracking_token_hash TEXT,
                    FOREIGN KEY(project_id) REFERENCES projects(id)
                );
                CREATE INDEX IF NOT EXISTS idx_demand_experiments_project
                    ON demand_experiments(project_id,status);
                CREATE TABLE IF NOT EXISTS demand_opportunity_workspaces(
                    opportunity_id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TRIGGER IF NOT EXISTS prevent_demand_workspace_update
                BEFORE UPDATE ON demand_opportunity_workspaces BEGIN
                    SELECT RAISE(ABORT,'Opportunity demand workspace binding is immutable');
                END;
                CREATE TRIGGER IF NOT EXISTS prevent_demand_workspace_delete
                BEFORE DELETE ON demand_opportunity_workspaces BEGIN
                    SELECT RAISE(ABORT,'Opportunity demand workspace binding is immutable');
                END;
                CREATE TABLE IF NOT EXISTS demand_events(
                    id TEXT PRIMARY KEY, project_id TEXT NOT NULL, experiment_id TEXT NOT NULL,
                    event_id TEXT NOT NULL, event_type TEXT NOT NULL, source TEXT NOT NULL,
                    utm_json TEXT NOT NULL, session_hash TEXT, customer_hash TEXT,
                    verified INTEGER NOT NULL CHECK(verified IN (0,1)),
                    verification_method TEXT, source_hash TEXT NOT NULL, created_at TEXT NOT NULL,
                    UNIQUE(project_id,event_id),
                    FOREIGN KEY(project_id) REFERENCES projects(id),
                    FOREIGN KEY(experiment_id) REFERENCES demand_experiments(id)
                );
                CREATE INDEX IF NOT EXISTS idx_demand_events_experiment
                    ON demand_events(experiment_id,event_type,verified);
                CREATE TRIGGER IF NOT EXISTS prevent_demand_event_update
                BEFORE UPDATE ON demand_events BEGIN SELECT RAISE(ABORT,'Demand event history is immutable'); END;
                CREATE TRIGGER IF NOT EXISTS prevent_demand_event_delete
                BEFORE DELETE ON demand_events BEGIN SELECT RAISE(ABORT,'Demand event history is immutable'); END;
                CREATE TABLE IF NOT EXISTS search_intent_snapshots(
                    id TEXT PRIMARY KEY, project_id TEXT NOT NULL, keyword TEXT NOT NULL,
                    monthly_searches INTEGER NOT NULL CHECK(monthly_searches>=0),
                    cpc_minor INTEGER NOT NULL CHECK(cpc_minor>=0), currency TEXT NOT NULL,
                    source_url TEXT NOT NULL, source_hash TEXT NOT NULL, fetched_at TEXT NOT NULL,
                    FOREIGN KEY(project_id) REFERENCES projects(id)
                );
                CREATE TRIGGER IF NOT EXISTS prevent_search_intent_update
                BEFORE UPDATE ON search_intent_snapshots BEGIN SELECT RAISE(ABORT,'Search intent snapshots are immutable'); END;
                CREATE TRIGGER IF NOT EXISTS prevent_search_intent_delete
                BEFORE DELETE ON search_intent_snapshots BEGIN SELECT RAISE(ABORT,'Search intent snapshots are immutable'); END;
            """)
            tables = {
                row["name"] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            if "opportunities" in tables:
                legacy = db.execute(
                    "SELECT opportunity_id,MIN(project_id) AS project_id,"
                    "COUNT(DISTINCT project_id) AS project_count "
                    "FROM demand_experiments WHERE opportunity_id IS NOT NULL "
                    "GROUP BY opportunity_id"
                ).fetchall()
                for row in legacy:
                    if row["project_count"] == 1:
                        db.execute(
                            "INSERT OR IGNORE INTO demand_opportunity_workspaces "
                            "(opportunity_id,project_id,created_at) VALUES(?,?,?)",
                            (row["opportunity_id"],row["project_id"],_now()),
                        )

    def db(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA foreign_keys=ON")
        db.row_factory = sqlite3.Row
        return _Connection(db)

    def create_experiment(self, project_id, experiment_type, landing_page_url,
                          opportunity_id=None, target_price_minor=None, currency="USD",
                          approved_test_budget_minor=0):
        if not self.store.project(project_id):
            raise ValueError("Project not found")
        if opportunity_id is not None:
            if not isinstance(opportunity_id, str) or not opportunity_id.strip():
                raise ValueError("Opportunity ID must be a non-empty string")
            with self.db() as db:
                tables = {
                    row["name"] for row in db.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    ).fetchall()
                }
                if "opportunities" not in tables or not db.execute(
                    "SELECT 1 FROM opportunities WHERE id=?", (opportunity_id,)
                ).fetchone():
                    raise ValueError("Demand experiment opportunity does not exist")
                workspace = db.execute(
                    "SELECT project_id FROM demand_opportunity_workspaces WHERE opportunity_id=?",
                    (opportunity_id,),
                ).fetchone()
                prior_projects = db.execute(
                    "SELECT DISTINCT project_id FROM demand_experiments WHERE opportunity_id=?",
                    (opportunity_id,),
                ).fetchall()
                if workspace and workspace["project_id"] != project_id:
                    raise PermissionError("Demand experiment project does not match the opportunity's research workspace")
                if not workspace and any(row["project_id"] != project_id for row in prior_projects):
                    raise PermissionError("Demand experiment project does not match the opportunity's existing research workspace")
                if "venture_businesses" in tables:
                    business = db.execute(
                        "SELECT project_id FROM venture_businesses WHERE opportunity_id=?",
                        (opportunity_id,),
                    ).fetchone()
                    if business and business["project_id"] and business["project_id"] != project_id:
                        raise PermissionError("Demand experiment project does not match the opportunity's operating workspace")
        if experiment_type not in ("waitlist", "pre_sale", "paid_micro_test", "cpc_intent"):
            raise ValueError("Unsupported demand experiment type")
        parsed = urlparse(str(landing_page_url or "").strip())
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.port not in (None,443):
            raise ValueError("Landing page must be a public HTTPS URL")
        if target_price_minor is not None and (
            isinstance(target_price_minor, bool) or not isinstance(target_price_minor, int) or target_price_minor <= 0
        ):
            raise ValueError("Target price must be positive integer minor units")
        if isinstance(approved_test_budget_minor, bool) or not isinstance(approved_test_budget_minor, int) or approved_test_budget_minor < 0:
            raise ValueError("Test budget must be non-negative integer minor units")
        currency = str(currency or "").upper()
        if len(currency) != 3 or not currency.isalpha():
            raise ValueError("Currency must be a three-letter code")
        experiment_id = str(uuid.uuid4())
        tracking_token=secrets.token_urlsafe(32)
        tracking_hash=hashlib.sha256(tracking_token.encode()).hexdigest()
        with self.db() as db:
            if opportunity_id is not None:
                db.execute(
                    "INSERT OR IGNORE INTO demand_opportunity_workspaces "
                    "(opportunity_id,project_id,created_at) VALUES(?,?,?)",
                    (opportunity_id,project_id,_now()),
                )
                bound = db.execute(
                    "SELECT project_id FROM demand_opportunity_workspaces WHERE opportunity_id=?",
                    (opportunity_id,),
                ).fetchone()
                if not bound or bound["project_id"] != project_id:
                    raise PermissionError("Demand experiment project does not match the opportunity's isolated research workspace")
            db.execute("INSERT INTO demand_experiments VALUES(?,?,?,?,?,?,?,?,?,?,?)", (
                experiment_id, project_id, opportunity_id, experiment_type,
                landing_page_url, target_price_minor, currency,
                approved_test_budget_minor, "draft", _now(),tracking_hash,
            ))
        return {**self.get_experiment(experiment_id),"tracking_token":tracking_token}

    def get_experiment(self, experiment_id):
        with self.db() as db:
            row = db.execute(
                "SELECT id,project_id,opportunity_id,experiment_type,landing_page_url,"
                "target_price_minor,currency,approved_test_budget_minor,status,created_at "
                "FROM demand_experiments WHERE id=?",(experiment_id,),
            ).fetchone()
        return dict(row) if row else None

    def list_experiments(self, project_id):
        with self.db() as db:
            rows = db.execute(
                "SELECT id,project_id,opportunity_id,experiment_type,landing_page_url,"
                "target_price_minor,currency,approved_test_budget_minor,status,created_at "
                "FROM demand_experiments WHERE project_id=? ORDER BY created_at DESC",
                (project_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def tracking_origin(self, experiment_id):
        experiment=self.get_experiment(experiment_id)
        if not experiment:
            raise ValueError("Demand experiment not found")
        parsed=urlparse(experiment["landing_page_url"])
        return parsed.scheme+"://"+parsed.netloc

    def rotate_tracking_token(self, experiment_id):
        token=secrets.token_urlsafe(32)
        digest=hashlib.sha256(token.encode()).hexdigest()
        with self.db() as db:
            cursor=db.execute(
                "UPDATE demand_experiments SET tracking_token_hash=? WHERE id=?",
                (digest,experiment_id),
            )
            if cursor.rowcount!=1:
                raise ValueError("Demand experiment not found")
        return token

    def record_public_event(self, experiment_id, tracking_token, event_id,
                            event_type, source, utm=None, session_id=None):
        if event_type not in ("page_view","waitlist_submitted","pre_sale_interest"):
            raise ValueError("Public tracking accepts only unverified page and interest events")
        if not event_id or len(str(event_id))>200:
            raise ValueError("A bounded client event ID is required")
        if not session_id or len(str(session_id))>200:
            raise ValueError("A bounded, random session ID is required for public tracking")
        with self.db() as db:
            experiment=db.execute(
                "SELECT project_id,tracking_token_hash FROM demand_experiments WHERE id=?",
                (experiment_id,),
            ).fetchone()
            supplied=hashlib.sha256(str(tracking_token or "").encode()).hexdigest()
            if not experiment or not experiment["tracking_token_hash"] or not hmac.compare_digest(
                supplied,experiment["tracking_token_hash"]
            ):
                raise PermissionError("Demand tracking token is invalid")
            clean_utm={}
            if isinstance(utm,dict):
                for key in ("source","medium","campaign","content","term"):
                    value=str(utm.get(key) or "").strip()
                    if value:
                        clean_utm[key]=value[:100]
            session_hash=hashlib.sha256(str(session_id).encode()).hexdigest()
            cutoff=(datetime.now(timezone.utc)-timedelta(minutes=1)).isoformat()
            recent=db.execute(
                "SELECT COUNT(*) FROM demand_events WHERE experiment_id=? AND session_hash=? AND created_at>=?",
                (experiment_id,session_hash,cutoff),
            ).fetchone()[0]
            if recent>=120:
                raise PermissionError("Public demand tracking session rate limit exceeded")
            experiment_recent=db.execute(
                "SELECT COUNT(*) FROM demand_events WHERE experiment_id=? AND created_at>=?",
                (experiment_id,cutoff),
            ).fetchone()[0]
            if experiment_recent>=1000:
                raise PermissionError("Public demand experiment rate limit exceeded")
            body={"experiment_id":experiment_id,"event_id":str(event_id),
                  "event_type":event_type,"source":str(source or "unknown")[:200],
                  "utm":clean_utm,"session_hash":session_hash}
            source_hash=hashlib.sha256(
                json.dumps(body,sort_keys=True,separators=(",",":")).encode()
            ).hexdigest()
            db.execute("INSERT INTO demand_events VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                str(uuid.uuid4()),experiment["project_id"],experiment_id,
                str(event_id),event_type,body["source"],json.dumps(clean_utm,sort_keys=True),
                session_hash,None,0,None,source_hash,_now(),
            ))
        return {"status":"unverified_event_recorded","event_id":str(event_id),
                "source_hash":source_hash,"verified":False}

    def record_event(self, experiment_id, event_id, event_type, source,
                     utm=None, session_hash=None, customer_hash=None):
        experiment = self.get_experiment(experiment_id)
        if not experiment:
            raise ValueError("Demand experiment not found")
        if event_type not in ("page_view", "waitlist_submitted"):
            raise ValueError("Public event endpoint accepts only page_view and waitlist_submitted")
        if not event_id or not source:
            raise ValueError("Event ID and source are required")
        if session_hash and len(str(session_hash)) != 64:
            raise ValueError("Session hash must be SHA-256")
        if customer_hash and len(str(customer_hash)) != 64:
            raise ValueError("Customer hash must be SHA-256")
        body = {"experiment_id":experiment_id,"event_id":event_id,"event_type":event_type,
                "source":source,"utm":utm or {},"session_hash":session_hash,
                "customer_hash":customer_hash}
        digest = hashlib.sha256(json.dumps(body,sort_keys=True,separators=(",",":")).encode()).hexdigest()
        with self.db() as db:
            db.execute("INSERT INTO demand_events VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                str(uuid.uuid4()), experiment["project_id"], experiment_id, event_id,
                event_type, str(source)[:200], json.dumps(utm or {},sort_keys=True),
                session_hash, customer_hash, 0, None, digest, _now(),
            ))
        return {"status":"recorded_unverified_event","source_hash":digest}

    def record_verified_conversion(self, experiment_id, event_id, event_type, source,
                                   customer_hash, source_hash, verification_method, utm=None):
        experiment = self.get_experiment(experiment_id)
        if not experiment:
            raise ValueError("Demand experiment not found")
        if event_type not in ("email_verified", "preorder_paid"):
            raise ValueError("Verified conversion type is invalid")
        if not all(str(value or "").strip() for value in (event_id,source,customer_hash,source_hash,verification_method)):
            raise ValueError("Verified conversion requires event, customer, source hash and verification provenance")
        if len(source_hash) != 64 or len(customer_hash) != 64:
            raise ValueError("Source and customer hashes must be SHA-256")
        evidence_ref=str(uuid.uuid4())
        with self.db() as db:
            db.execute("INSERT INTO demand_events VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                evidence_ref, experiment["project_id"], experiment_id, event_id,
                event_type, str(source)[:200], json.dumps(utm or {},sort_keys=True),
                None, customer_hash, 1, verification_method, source_hash, _now(),
            ))
        if self.store:
            self.store.record_learning(
                scope="project",project_id=experiment["project_id"],
                event_type="success",trigger="Verified demand conversion: "+event_type,
                action_taken="Recorded a customer conversion from "+str(source),
                observed_result="Verified conversion event "+event_id+" with SHA-256 "+source_hash,
                lesson="This conversion is verified demand evidence for this experiment; do not generalize it beyond the recorded cohort or source.",
                evidence_ref=evidence_ref,evidence_class="verified_fact",
            )
        return {"status":"verified_conversion_recorded","source_hash":source_hash,
                "evidence_ref":evidence_ref}

    def fetch_search_intent(self, project_id, approval_id, payload):
        if not self.store.project(project_id):
            raise ValueError("Project not found")
        if not self.action_gateway:
            raise RuntimeError("Search intent API calls require ActionGateway")
        if not isinstance(payload,dict) or not str(payload.get("keyword") or "").strip():
            raise ValueError("Search intent request requires a keyword")
        result = self.action_gateway.execute(
            project_id,"fetch_search_intent",approval_id,payload
        )
        if not isinstance(result,dict) or not isinstance(result.get("keywords"),list):
            raise ValueError("Search intent provider response must contain a keywords array")
        source_url = str(result.get("source_url") or "").strip()
        if not source_url.startswith("https://"):
            raise ValueError("Search intent provider must return a public HTTPS source URL")
        source_hash = hashlib.sha256(
            json.dumps(result,sort_keys=True,separators=(",",":"),default=str).encode()
        ).hexdigest()
        if not 1 <= len(result["keywords"]) <= 100:
            raise ValueError("Search intent provider returned an invalid keyword record count")
        records=[]
        for item in result["keywords"]:
            if not isinstance(item,dict):
                raise ValueError("Search intent keyword record must be an object")
            records.append(self.record_search_intent(
                project_id,item.get("keyword"),item.get("monthly_searches"),
                item.get("cpc_minor"),item.get("currency","USD"),
                source_url,source_hash,
            ))
        return {"status":"search_intent_snapshot_recorded",
                "source_url":source_url,"source_hash":source_hash,
                "record_count":len(records),"records":records,
                "warning":"Search volume and CPC are intent/pricing signals, not validated customer demand."}

    def record_search_intent(self, project_id, keyword, monthly_searches, cpc_minor,
                             currency, source_url, source_hash):
        if not self.store.project(project_id):
            raise ValueError("Project not found")
        if not str(keyword or "").strip() or not str(source_hash or "").strip() or len(source_hash) != 64:
            raise ValueError("Keyword and SHA-256 source hash are required")
        parsed = urlparse(str(source_url or "").strip())
        if parsed.scheme != "https" or not parsed.hostname:
            raise ValueError("Search intent source must be HTTPS")
        for value, name in ((monthly_searches,"monthly_searches"),(cpc_minor,"cpc_minor")):
            if isinstance(value,bool) or not isinstance(value,int) or value<0:
                raise ValueError(name+" must be a non-negative integer")
        currency = str(currency or "").upper()
        if len(currency)!=3 or not currency.isalpha():
            raise ValueError("Currency must be a three-letter code")
        record_id = str(uuid.uuid4())
        with self.db() as db:
            db.execute("INSERT INTO search_intent_snapshots VALUES(?,?,?,?,?,?,?,?,?)", (
                record_id,project_id,str(keyword).strip(),monthly_searches,cpc_minor,
                currency,source_url,source_hash,_now(),
            ))
        return {"id":record_id,"status":"recorded_as_search_intent_not_demand"}

    def launch_paid_test(self, experiment_id, approval_id, payload):
        experiment = self.get_experiment(experiment_id)
        if not experiment or experiment["experiment_type"] != "paid_micro_test":
            raise ValueError("A paid_micro_test experiment is required")
        if not self.action_gateway:
            raise RuntimeError("Paid micro-tests require ActionGateway")
        if not isinstance(payload,dict):
            raise ValueError("Campaign payload must be an object")
        approved_budget = experiment["approved_test_budget_minor"] / 100
        amount = payload.get("approved_cost_amount")
        if isinstance(amount,bool) or not isinstance(amount,(int,float)) or amount < 0:
            raise ValueError("Campaign cost must be a non-negative numeric amount")
        if amount > approved_budget:
            raise ValueError("Campaign cost exceeds the experiment's owner-approved test budget")
        payload = dict(payload)
        payload["experiment_id"] = experiment_id
        return self.action_gateway.execute(
            experiment["project_id"],"paid_micro_test",approval_id,payload
        )

    def summary(self, experiment_id):
        experiment = self.get_experiment(experiment_id)
        if not experiment:
            raise ValueError("Demand experiment not found")
        with self.db() as db:
            rows = db.execute(
                "SELECT event_type,verified,COUNT(*) AS count FROM demand_events "
                "WHERE experiment_id=? GROUP BY event_type,verified",(experiment_id,)
            ).fetchall()
        counts = {}
        for row in rows:
            counts[row["event_type"] + ("_verified" if row["verified"] else "_unverified")] = row["count"]
        views = counts.get("page_view_unverified",0)
        verified_leads = counts.get("email_verified_verified",0)
        paid_preorders = counts.get("preorder_paid_verified",0)
        verified_conversions = verified_leads + paid_preorders
        return {
            "experiment":experiment,"event_counts":counts,
            "page_views":views,
            "verified_leads":verified_leads,
            "paid_preorders":paid_preorders,
            "verified_conversions":verified_conversions,
            "verified_lead_rate_pct":round(verified_leads/views*100,2) if views else None,
            "paid_preorder_rate_pct":round(paid_preorders/views*100,2) if views else None,
            # Keep the legacy field, but make it mean the stricter paid outcome.
            "verified_conversion_rate_pct":round(paid_preorders/views*100,2) if views else None,
            "demand_status":(
                "paid_demand_evidence" if paid_preorders
                else "verified_lead_evidence_not_paid_demand" if verified_leads
                else "insufficient_direct_conversion_evidence"
            ),
            "warning":"Verified email ownership proves a reachable, interested lead—not willingness to pay. Only independently verified paid preorders count as paid-demand evidence. Page views, unverified waitlist submissions, search volume and CPC are not proof of demand.",
        }


    def opportunity_summary(self, opportunity_id):
        """Aggregate direct demand evidence for one opportunity without blending workspaces."""
        if not isinstance(opportunity_id, str) or not opportunity_id.strip():
            raise ValueError("Opportunity ID is required")
        with self.db() as db:
            tables = {
                row["name"] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            if "opportunities" not in tables or not db.execute(
                "SELECT 1 FROM opportunities WHERE id=?", (opportunity_id,)
            ).fetchone():
                raise ValueError("Opportunity not found")
            experiments = db.execute(
                "SELECT id,project_id,experiment_type,status,created_at,target_price_minor,currency "
                "FROM demand_experiments WHERE opportunity_id=? ORDER BY created_at",
                (opportunity_id,),
            ).fetchall()
            experiment_projects = {row["project_id"] for row in experiments}
            if len(experiment_projects) > 1:
                raise PermissionError(
                    "Demand evidence cannot combine legacy experiments from multiple isolated workspaces"
                )
            workspace = None
            if "demand_opportunity_workspaces" in tables:
                workspace = db.execute(
                    "SELECT project_id FROM demand_opportunity_workspaces WHERE opportunity_id=?",
                    (opportunity_id,),
                ).fetchone()
            business = None
            if "venture_businesses" in tables:
                business = db.execute(
                    "SELECT project_id,name,stage,scale_type FROM venture_businesses "
                    "WHERE opportunity_id=?", (opportunity_id,)
                ).fetchone()
            expected_project = business["project_id"] if business else (
                workspace["project_id"] if workspace else None
            )
            if expected_project:
                mismatched = [
                    row["id"] for row in experiments
                    if row["project_id"] != expected_project
                ]
                if mismatched:
                    raise PermissionError(
                        "Demand evidence includes experiments outside the opportunity's isolated workspace"
                    )
            experiment_summaries = []
            total_views = total_leads = total_paid = 0
            for experiment in experiments:
                rows = db.execute(
                    "SELECT event_type,verified,COUNT(*) AS count FROM demand_events "
                    "WHERE experiment_id=? GROUP BY event_type,verified",
                    (experiment["id"],),
                ).fetchall()
                counts = {
                    row["event_type"] + ("_verified" if row["verified"] else "_unverified"): row["count"]
                    for row in rows
                }
                views = counts.get("page_view_unverified", 0)
                leads = counts.get("email_verified_verified", 0)
                paid = counts.get("preorder_paid_verified", 0)
                total_views += views
                total_leads += leads
                total_paid += paid
                experiment_summaries.append({
                    "experiment_id": experiment["id"],
                    "project_id": experiment["project_id"],
                    "experiment_type": experiment["experiment_type"],
                    "status": experiment["status"],
                    "created_at": experiment["created_at"],
                    "target_price_minor": experiment["target_price_minor"],
                    "currency": experiment["currency"],
                    "page_views": views,
                    "verified_leads": leads,
                    "paid_preorders": paid,
                    "paid_preorder_rate_pct": round(paid / views * 100, 2) if views else None,
                    "demand_status": (
                        "paid_demand_evidence" if paid else
                        "verified_lead_evidence_not_paid_demand" if leads else
                        "insufficient_direct_conversion_evidence"
                    ),
                })
            paid_rows = db.execute(
                "SELECT e.id,e.event_id,e.source,e.source_hash,e.verification_method,e.created_at "
                "FROM demand_events e JOIN demand_experiments x ON x.id=e.experiment_id "
                "WHERE x.opportunity_id=? AND e.event_type='preorder_paid' AND e.verified=1 "
                "ORDER BY e.created_at DESC LIMIT 50", (opportunity_id,)
            ).fetchall()
        return {
            "opportunity_id": opportunity_id,
            "operating_business": dict(business) if business else None,
            "experiment_count": len(experiment_summaries),
            "page_views": total_views,
            "verified_leads": total_leads,
            "paid_preorders": total_paid,
            "verified_lead_rate_pct": round(total_leads / total_views * 100, 2) if total_views else None,
            "paid_preorder_rate_pct": round(total_paid / total_views * 100, 2) if total_views else None,
            "demand_status": (
                "paid_demand_evidence" if total_paid else
                "verified_lead_evidence_not_paid_demand" if total_leads else
                "insufficient_direct_conversion_evidence"
            ),
            "paid_demand_evidence": [
                {
                    "evidence_ref": row["id"],
                    "event_id": row["event_id"],
                    "source": row["source"],
                    "source_hash": row["source_hash"],
                    "verification_method": row["verification_method"],
                    "created_at": row["created_at"],
                } for row in paid_rows
            ],
            "experiments": experiment_summaries,
            "warning": (
                "This is an opportunity-scoped evidence summary, not proof of market-wide demand, "
                "profitability, repeat purchase, or sustainable unit economics. Paid evidence is "
                "limited to independently verified preorder events recorded for these experiments."
            ),
        }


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
