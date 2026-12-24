"""Evidence-backed SOPs, transferable asset inventory and buyer data-room manifests."""
import hashlib
import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .ledger import LedgerRepository


def _now():
    return datetime.now(timezone.utc).isoformat()


class ExitReadinessRepository:
    REQUIRED_FUNCTIONS = ("sales", "fulfillment", "customer_support", "finance", "compliance", "infrastructure")

    def __init__(self, database_path):
        self.path = Path(database_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.ledger = LedgerRepository(database_path)
        self.crm_repository = None
        self.commerce_repository = None
        with self.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS operational_sops(
                    id TEXT PRIMARY KEY, business_id TEXT NOT NULL, title TEXT NOT NULL,
                    function_key TEXT NOT NULL, steps_json TEXT NOT NULL,
                    evidence_refs_json TEXT NOT NULL, content_hash TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS sop_verifications(
                    id TEXT PRIMARY KEY, sop_id TEXT NOT NULL, verifier TEXT NOT NULL,
                    verification_note TEXT NOT NULL, evidence_hash TEXT NOT NULL,
                    verified_at TEXT NOT NULL, FOREIGN KEY(sop_id) REFERENCES operational_sops(id)
                );
                CREATE TRIGGER IF NOT EXISTS prevent_sop_update
                BEFORE UPDATE ON operational_sops BEGIN SELECT RAISE(ABORT,'SOP versions are immutable'); END;
                CREATE TRIGGER IF NOT EXISTS prevent_sop_delete
                BEFORE DELETE ON operational_sops BEGIN SELECT RAISE(ABORT,'SOP versions are immutable'); END;
                CREATE TRIGGER IF NOT EXISTS prevent_sop_verification_update
                BEFORE UPDATE ON sop_verifications BEGIN SELECT RAISE(ABORT,'SOP verification is immutable'); END;
                CREATE TRIGGER IF NOT EXISTS prevent_sop_verification_delete
                BEFORE DELETE ON sop_verifications BEGIN SELECT RAISE(ABORT,'SOP verification is immutable'); END;
                CREATE TABLE IF NOT EXISTS business_assets(
                    id TEXT PRIMARY KEY, business_id TEXT NOT NULL, asset_type TEXT NOT NULL,
                    name TEXT NOT NULL, identifier TEXT NOT NULL, ownership_status TEXT NOT NULL,
                    transferability_status TEXT NOT NULL, evidence_ref TEXT NOT NULL,
                    secret_reference TEXT, created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS asset_verifications(
                    id TEXT PRIMARY KEY, asset_id TEXT NOT NULL, verifier TEXT NOT NULL,
                    verification_note TEXT NOT NULL, verified_at TEXT NOT NULL,
                    FOREIGN KEY(asset_id) REFERENCES business_assets(id)
                );
                CREATE TRIGGER IF NOT EXISTS prevent_business_asset_update
                BEFORE UPDATE ON business_assets BEGIN SELECT RAISE(ABORT,'Business asset inventory is append-only'); END;
                CREATE TRIGGER IF NOT EXISTS prevent_business_asset_delete
                BEFORE DELETE ON business_assets BEGIN SELECT RAISE(ABORT,'Business asset inventory is append-only'); END;
                CREATE TRIGGER IF NOT EXISTS prevent_asset_verification_update
                BEFORE UPDATE ON asset_verifications BEGIN SELECT RAISE(ABORT,'Asset verification is immutable'); END;
                CREATE TRIGGER IF NOT EXISTS prevent_asset_verification_delete
                BEFORE DELETE ON asset_verifications BEGIN SELECT RAISE(ABORT,'Asset verification is immutable'); END;
                CREATE TABLE IF NOT EXISTS exit_assessments(
                    id TEXT PRIMARY KEY, business_id TEXT NOT NULL, founder_dependency_score REAL NOT NULL,
                    verified_revenue REAL NOT NULL, verified_net_profit REAL NOT NULL,
                    verified_cash REAL NOT NULL, readiness_status TEXT NOT NULL,
                    blockers_json TEXT NOT NULL, ledger_hash TEXT NOT NULL, created_at TEXT NOT NULL
                );
                CREATE TRIGGER IF NOT EXISTS prevent_exit_assessment_update
                BEFORE UPDATE ON exit_assessments BEGIN SELECT RAISE(ABORT,'Exit assessments are immutable'); END;
                CREATE TRIGGER IF NOT EXISTS prevent_exit_assessment_delete
                BEFORE DELETE ON exit_assessments BEGIN SELECT RAISE(ABORT,'Exit assessments are immutable'); END;
                CREATE TABLE IF NOT EXISTS data_room_exports(
                    id TEXT PRIMARY KEY, business_id TEXT NOT NULL, manifest_json TEXT NOT NULL,
                    manifest_hash TEXT NOT NULL, ledger_hash TEXT NOT NULL, created_at TEXT NOT NULL
                );
                CREATE TRIGGER IF NOT EXISTS prevent_data_room_export_update
                BEFORE UPDATE ON data_room_exports BEGIN SELECT RAISE(ABORT,'Data-room exports are immutable'); END;
                CREATE TRIGGER IF NOT EXISTS prevent_data_room_export_delete
                BEFORE DELETE ON data_room_exports BEGIN SELECT RAISE(ABORT,'Data-room exports are immutable'); END;
            """)

    def db(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA foreign_keys=ON")
        db.row_factory = sqlite3.Row
        return _Connection(db)

    def _business(self, business_id):
        with self.db() as db:
            row = db.execute(
                "SELECT * FROM venture_businesses WHERE id=?", (business_id,)
            ).fetchone()
        if not row:
            raise ValueError("Business not found")
        item = dict(row)
        if not item.get("project_id"):
            raise ValueError("Business has no isolated operating workspace yet")
        return item

    def _verified_refs(self, business_id, refs):
        refs = list(dict.fromkeys(str(value) for value in (refs or []) if str(value).strip()))
        if not refs:
            return False
        project_id = self._business(business_id)["project_id"]
        with self.db() as db:
            for ref in refs:
                action = db.execute(
                    "SELECT 1 FROM action_audit WHERE id=? AND project_id=? AND outcome='completed'",
                    (ref, project_id),
                ).fetchone()
                ledger = db.execute(
                    "SELECT 1 FROM ledger_transactions WHERE id=? AND project_id=?",
                    (ref, project_id),
                ).fetchone()
                if not action and not ledger:
                    return False
        return True

    def create_sop(self, business_id, title, function_key, steps, evidence_refs):
        self._business(business_id)
        if function_key not in self.REQUIRED_FUNCTIONS:
            raise ValueError("SOP function must be one of the required operating functions")
        if not isinstance(steps, list) or not steps or any(not isinstance(step, str) or not step.strip() for step in steps):
            raise ValueError("SOP requires a non-empty ordered list of written steps")
        refs = list(dict.fromkeys(str(x) for x in (evidence_refs or []) if str(x).strip()))
        if not refs:
            raise ValueError("SOP must cite executed workflow or reconciled ledger evidence")
        body = {"business_id":business_id,"title":str(title).strip(),
                "function_key":function_key,"steps":[x.strip() for x in steps],
                "evidence_refs":refs}
        if not body["title"]:
            raise ValueError("SOP title is required")
        digest = hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        sop_id = str(uuid.uuid4())
        with self.db() as db:
            db.execute("INSERT INTO operational_sops VALUES(?,?,?,?,?,?,?,?)", (
                sop_id, business_id, body["title"], function_key, json.dumps(body["steps"]),
                json.dumps(refs), digest, _now(),
            ))
        return self.get_sop(sop_id)

    def generate_sop_from_action_history(self, business_id, function_key, title, action_ids):
        business = self._business(business_id)
        ids = list(dict.fromkeys(str(value) for value in (action_ids or []) if str(value).strip()))
        if not ids or len(ids) > 50:
            raise ValueError("SOP generation requires between one and fifty completed action IDs")
        placeholders = ",".join("?" for _ in ids)
        with self.db() as db:
            rows = db.execute(
                "SELECT id,action_name,actor,trust_level,result_summary,created_at "
                "FROM action_audit WHERE project_id=? AND outcome='completed' "
                "AND id IN ("+placeholders+") ORDER BY created_at,id",
                [business["project_id"],*ids],
            ).fetchall()
        if len(rows) != len(ids):
            raise ValueError("Every SOP source must resolve to a completed, audited action in this business workspace")
        steps = [
            "Completed action "+row["action_name"]+" by "+row["actor"]+
            " at "+row["created_at"]+". Recorded result: "+str(row["result_summary"] or "No result summary recorded")+
            ". Audit evidence ID: "+row["id"]+"."
            for row in rows
        ]
        draft = self.create_sop(business_id,title,function_key,steps,[row["id"] for row in rows])
        draft["generation_method"] = "completed_action_audit_history"
        draft["owner_verification_required"] = True
        return draft

    def verify_sop(self, sop_id, verification_note, verifier="owner"):
        if verifier != "owner" or not str(verification_note or "").strip():
            raise ValueError("SOP verification requires owner review and a written note")
        with self.db() as db:
            row = db.execute("SELECT * FROM operational_sops WHERE id=?", (sop_id,)).fetchone()
        if not row:
            raise ValueError("SOP not found")
        if not self._verified_refs(row["business_id"], json.loads(row["evidence_refs_json"])):
            raise ValueError("SOP evidence references do not resolve to completed actions or ledger transactions")
        with self.db() as db:
            prior = db.execute("SELECT 1 FROM sop_verifications WHERE sop_id=?", (sop_id,)).fetchone()
            if prior:
                raise ValueError("SOP is already verified")
            db.execute("INSERT INTO sop_verifications VALUES(?,?,?,?,?,?)", (
                str(uuid.uuid4()), sop_id, verifier, str(verification_note).strip(),
                row["content_hash"], _now(),
            ))
        return self.get_sop(sop_id)

    def get_sop(self, sop_id):
        with self.db() as db:
            row = db.execute("""
                SELECT s.*,CASE WHEN v.id IS NULL THEN 'draft' ELSE 'verified' END AS verification_status,
                       v.verification_note,v.verified_at
                FROM operational_sops s LEFT JOIN sop_verifications v ON v.sop_id=s.id
                WHERE s.id=? ORDER BY v.verified_at DESC LIMIT 1
            """, (sop_id,)).fetchone()
        if not row:
            return None
        item = dict(row)
        item["steps"] = json.loads(item.pop("steps_json"))
        item["evidence_refs"] = json.loads(item.pop("evidence_refs_json"))
        return item

    def add_asset(self, business_id, asset_type, name, identifier,
                  evidence_ref, ownership_status="unknown", secret_reference=None):
        self._business(business_id)
        fields = (asset_type, name, identifier, evidence_ref)
        if any(not str(value or "").strip() for value in fields):
            raise ValueError("Asset type, name, identifier and evidence reference are required")
        if secret_reference and any(word in str(secret_reference).lower() for word in ("token=", "password=", "secret=")):
            raise ValueError("Store only a vault reference, never credential material")
        asset_id = str(uuid.uuid4())
        with self.db() as db:
            db.execute("INSERT INTO business_assets VALUES(?,?,?,?,?,?,?,?,?,?)", (
                asset_id, business_id, str(asset_type), str(name), str(identifier),
                str(ownership_status), "unverified", str(evidence_ref),
                str(secret_reference) if secret_reference else None, _now(),
            ))
        return {"id":asset_id,"business_id":business_id,"status":"unverified"}

    def verify_asset(self, asset_id, verification_note, verifier="owner"):
        if verifier != "owner" or not str(verification_note or "").strip():
            raise ValueError("Asset verification requires owner review and a written note")
        with self.db() as db:
            row = db.execute("SELECT * FROM business_assets WHERE id=?", (asset_id,)).fetchone()
            if not row:
                raise ValueError("Asset not found")
            if db.execute("SELECT 1 FROM asset_verifications WHERE asset_id=?", (asset_id,)).fetchone():
                raise ValueError("Asset is already verified")
            project_id = self._business(row["business_id"])["project_id"]
            evidence = db.execute(
                "SELECT 1 FROM ledger_transactions WHERE id=? AND project_id=?",
                (row["evidence_ref"],project_id),
            ).fetchone()
            if not evidence:
                evidence = db.execute(
                    "SELECT 1 FROM action_audit WHERE id=? AND project_id=? AND outcome='completed'",
                    (row["evidence_ref"],project_id),
                ).fetchone()
            if not evidence:
                raise ValueError("Asset ownership evidence must resolve to a verified ledger receipt or completed action")
            db.execute("INSERT INTO asset_verifications VALUES(?,?,?,?,?)", (
                str(uuid.uuid4()), asset_id, verifier, str(verification_note).strip(), _now(),
            ))
        return {"id":asset_id,"status":"verified"}

    def assets(self, business_id, verified_only=False):
        with self.db() as db:
            query = """SELECT a.*,CASE WHEN v.id IS NULL THEN 'unverified' ELSE 'verified' END AS verification_status
                       FROM business_assets a LEFT JOIN asset_verifications v ON v.asset_id=a.id
                       WHERE a.business_id=?"""
            if verified_only:
                query += " AND v.id IS NOT NULL"
            rows = db.execute(query + " ORDER BY a.created_at", (business_id,)).fetchall()
        return [dict(row) for row in rows]

    def sops(self, business_id, verified_only=False):
        with self.db() as db:
            query = """SELECT s.*,CASE WHEN v.id IS NULL THEN 'draft' ELSE 'verified' END AS verification_status
                       FROM operational_sops s LEFT JOIN sop_verifications v ON v.sop_id=s.id
                       WHERE s.business_id=?"""
            if verified_only:
                query += " AND v.id IS NOT NULL"
            rows = db.execute(query + " ORDER BY s.created_at", (business_id,)).fetchall()
        return [dict(row) for row in rows]

    @staticmethod
    def financial_health(project_id, ledger):
        """Read-only financial evidence profile; never creates an assessment or ledger entry."""
        return {
            "profitability_status": (
                "positive_verified_net_profit" if ledger["net_profit"] > 0
                else "negative_verified_net_profit" if ledger["net_profit"] < 0
                else "break_even_or_no_verified_profit"
            ),
            "cash_status": "positive_verified_cash" if ledger["cash_balance"] > 0
                else "non_positive_verified_cash",
            "expense_evidence_status": "verified_expenses_present"
                if ledger["verified_expense_transaction_count"] else "no_verified_expense_history",
            "history_status": "history_window_observed"
                if (ledger["verified_history_days"] or 0) > 0 else "single_date_or_no_history_window",
            "verified_history_days": ledger["verified_history_days"],
            "verified_revenue_transaction_count": ledger["verified_revenue_transaction_count"],
            "verified_expense_transaction_count": ledger["verified_expense_transaction_count"],
            "warnings": [
                warning for condition,warning in (
                    (ledger["net_profit"] <= 0,"sustainable_positive_profit_not_yet_demonstrated"),
                    (ledger["cash_balance"] <= 0,"positive_cash_position_not_demonstrated"),
                    (not ledger["verified_expense_transaction_count"],"operating_cost_coverage_missing"),
                    ((ledger["verified_history_days"] or 0) < 90,"less_than_90_days_of_separated_transaction_history"),
                ) if condition
            ],
        }

    def assess(self, business_id):
        business = self._business(business_id)
        project_id = business["project_id"]
        ledger = self.ledger.summary(project_id)
        customer_performance = (
            self.crm_repository.customer_performance_summary(project_id)
            if self.crm_repository else {"status":"not_configured"}
        )
        campaign_performance = (
            self.crm_repository.campaign_performance_summary(project_id)
            if self.crm_repository else {"status":"not_configured","campaigns":[]}
        )
        commerce_operations = (
            self.commerce_repository.operating_summary(project_id)
            if self.commerce_repository else {"status":"not_configured"}
        )
        sops = self.sops(business_id, verified_only=True)
        assets = self.assets(business_id, verified_only=True)
        covered = {row["function_key"] for row in sops}
        founder_dependency = round(100 * (1 - len(covered) / len(self.REQUIRED_FUNCTIONS)), 2)
        financial_health = self.financial_health(project_id, ledger)
        blockers = []
        if ledger["verified_transaction_count"] < 3:
            blockers.append("insufficient_verified_transaction_history")
        if not ledger["gross_revenue"]:
            blockers.append("no_verified_revenue")
        if not ledger["verified_expense_transaction_count"]:
            blockers.append("operating_cost_coverage_missing")
        if len(covered) < len(self.REQUIRED_FUNCTIONS):
            blockers.append("verified_sops_missing_for_core_functions")
        if not assets:
            blockers.append("no_verified_transferable_assets")
        if founder_dependency > 20:
            blockers.append("founder_dependency_above_target")
        status = "insufficient_history" if ledger["verified_transaction_count"] < 3 else "developing"
        if not blockers:
            status = "buyer_review_ready_not_sale_certified"
        with self.db() as db:
            rows = db.execute(
                "SELECT source_hash FROM ledger_transactions WHERE project_id=? ORDER BY posted_at",
                (project_id,),
            ).fetchall()
        ledger_hash = hashlib.sha256("|".join(row["source_hash"] for row in rows).encode()).hexdigest()
        assessment_id = str(uuid.uuid4())
        with self.db() as db:
            db.execute("INSERT INTO exit_assessments VALUES(?,?,?,?,?,?,?,?,?,?)", (
                assessment_id, business_id, founder_dependency, ledger["gross_revenue"],
                ledger["net_profit"], ledger["cash_balance"], status,
                json.dumps(blockers), ledger_hash, _now(),
            ))
        return {
            "id":assessment_id,"business_id":business_id,
            "founder_dependency_score":founder_dependency,
            "readiness_status":status,"sale_ready":False,
            "blockers":blockers,"ledger":ledger,
            "financial_health":financial_health,
            "commerce_operations":commerce_operations,
            "customer_performance":customer_performance,
            "campaign_performance":campaign_performance,
            "verified_sop_count":len(sops),
            "verified_asset_count":len(assets),"ledger_hash":ledger_hash,
            "note":"This is a documented readiness assessment, not a valuation or assurance that a buyer will transact.",
        }

    def build_data_room(self, business_id):
        business = self._business(business_id)
        assessment = self.assess(business_id)
        with self.db() as db:
            opportunity = db.execute(
                "SELECT * FROM opportunities WHERE id=?", (business["opportunity_id"],)
            ).fetchone()
            transactions = [dict(row) for row in db.execute(
                "SELECT * FROM ledger_transactions WHERE project_id=? ORDER BY posted_at",
                (business["project_id"],),
            )]
            entries = [dict(row) for row in db.execute("""
                SELECT e.*,a.account_code,a.account_type
                FROM ledger_entries e JOIN ledger_accounts a ON a.id=e.account_id
                JOIN ledger_transactions t ON t.id=e.transaction_id
                WHERE t.project_id=? ORDER BY t.posted_at,e.id
            """, (business["project_id"],))]
        if not opportunity:
            raise ValueError("Opportunity provenance is missing for this business")
        ledger_hash = hashlib.sha256("|".join(row["source_hash"] for row in transactions).encode()).hexdigest()
        ledger_summary = self.ledger.summary(business["project_id"])
        manifest = {
            "business":business,"opportunity":dict(opportunity),
            "ledger_summary":ledger_summary,
            "financial_health":self.financial_health(business["project_id"],ledger_summary),
            "commerce_operations":(
                self.commerce_repository.operating_summary(business["project_id"])
                if self.commerce_repository else {"status":"not_configured"}
            ),
            "customer_performance":(
                self.crm_repository.customer_performance_summary(business["project_id"])
                if self.crm_repository else {"status":"not_configured"}
            ),
            "campaign_performance":(
                self.crm_repository.campaign_performance_summary(business["project_id"])
                if self.crm_repository else {"status":"not_configured","campaigns":[]}
            ),
            "ledger_transactions":transactions,"ledger_entries":entries,
            "verified_sops":self.sops(business_id, verified_only=True),
            "verified_assets":self.assets(business_id, verified_only=True),
            "ledger_hash":ledger_hash,"exit_readiness":assessment,"generated_at":_now(),
            "limitations":["No unverified claims are promoted to facts.",
                           "No credentials or secret values are included.",
                           "A data-room bundle is not a valuation or legal due-diligence opinion."],
        }
        manifest_json = json.dumps(manifest, sort_keys=True, separators=(",", ":"), default=str)
        manifest_hash = hashlib.sha256(manifest_json.encode()).hexdigest()
        export_id = str(uuid.uuid4())
        with self.db() as db:
            db.execute("INSERT INTO data_room_exports VALUES(?,?,?,?,?,?)", (
                export_id, business_id, manifest_json, manifest_hash, ledger_hash, _now(),
            ))
        return {"id":export_id,"business_id":business_id,"manifest":manifest,
                "manifest_hash":manifest_hash,"ledger_hash":ledger_hash}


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
