"""Operating continuity and evidence-based profit allocation for created businesses."""
import hashlib
import json
import math
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path


def _now():
    return datetime.now(timezone.utc).isoformat()


def calculate_profit_allocation(*, net_profit, taxes_due, debt_obligations,
                                working_capital_need, maintenance_and_capex,
                                reserve_contribution, reinvestment_rate):
    """Calculate an allocation only from supplied, reconciled financial inputs."""
    values = {
        "net_profit": net_profit,
        "taxes_due": taxes_due,
        "debt_obligations": debt_obligations,
        "working_capital_need": working_capital_need,
        "maintenance_and_capex": maintenance_and_capex,
        "reserve_contribution": reserve_contribution,
    }
    normalized = {}
    for key, value in values.items():
        if (isinstance(value, bool) or not isinstance(value, (int, float)) or
                not math.isfinite(value) or value < 0):
            raise ValueError(f"{key} must be a finite non-negative numeric amount")
        normalized[key] = float(value)
    if (isinstance(reinvestment_rate, bool) or not isinstance(reinvestment_rate, (int, float)) or
            not math.isfinite(reinvestment_rate)):
        raise ValueError("Reinvestment rate must be finite and numeric")
    if not 0 <= reinvestment_rate <= 1:
        raise ValueError("Reinvestment rate must be between 0 and 1")

    prior_claims = sum(normalized[key] for key in (
        "taxes_due", "debt_obligations", "working_capital_need",
        "maintenance_and_capex", "reserve_contribution",
    ))
    shortfall = max(0.0, prior_claims - normalized["net_profit"])
    available = max(0.0, normalized["net_profit"] - prior_claims)
    reinvestment = round(available * float(reinvestment_rate), 2)
    creator_distribution = round(available - reinvestment, 2)
    return {
        "net_profit": normalized["net_profit"],
        "prior_claims_and_reserves": round(prior_claims, 2),
        "available_for_allocation": round(available, 2),
        "obligation_shortfall": round(shortfall, 2),
        "allocation_blocked": shortfall > 0,
        "reinvestment_rate": float(reinvestment_rate),
        "business_reinvestment": reinvestment,
        "creator_distribution": creator_distribution,
        "currency": "unspecified",
        "status": "blocked_obligations_exceed_profit" if shortfall > 0 else "calculated_from_supplied_inputs_not_audited",
        "warning": "This calculation is not accounting, tax, legal, or solvency approval. Confirm reconciled cash and legal distribution limits before payment.",
    }


class BusinessContinuityRepository:
    """Tracks operations separately from the business's sale-process status."""

    SALE_STATES = {"not_listed", "listed", "buyer_review", "due_diligence", "offer_received", "sold"}
    OPERATION_STATES = {"operating", "wind_down_approved", "transferred"}

    def __init__(self, database_path):
        self.path = Path(database_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS business_continuity (
                    business_id TEXT PRIMARY KEY,
                    operating_status TEXT NOT NULL,
                    sale_status TEXT NOT NULL,
                    reinvestment_rate REAL NOT NULL,
                    owner_approval_ref TEXT,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS business_financial_allocations (
                    id TEXT PRIMARY KEY,
                    business_id TEXT NOT NULL,
                    period TEXT NOT NULL,
                    inputs_json TEXT NOT NULL,
                    allocation_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE(business_id, period)
                );
                CREATE TABLE IF NOT EXISTS approvals (
                    id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL,
                    action TEXT NOT NULL,
                    details TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    decided_at TEXT
                );
                CREATE TRIGGER IF NOT EXISTS prevent_financial_allocation_update
                BEFORE UPDATE ON business_financial_allocations
                BEGIN
                    SELECT RAISE(ABORT, 'Financial allocation records are immutable');
                END;
                CREATE TRIGGER IF NOT EXISTS prevent_financial_allocation_delete
                BEFORE DELETE ON business_financial_allocations
                BEGIN
                    SELECT RAISE(ABORT, 'Financial allocation records are immutable');
                END;
                CREATE TABLE IF NOT EXISTS business_sale_stage_events (
                    id TEXT PRIMARY KEY,
                    business_id TEXT NOT NULL,
                    previous_status TEXT NOT NULL,
                    new_status TEXT NOT NULL,
                    evidence_ref TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
            """)

    def _db(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA foreign_keys=ON")
        db.row_factory = sqlite3.Row
        return _Connection(db)

    def register(self, business_id, reinvestment_rate):
        if not business_id:
            raise ValueError("Business ID is required")
        if (isinstance(reinvestment_rate, bool) or not isinstance(reinvestment_rate, (int, float)) or
                not math.isfinite(reinvestment_rate)):
            raise ValueError("Reinvestment rate must be finite and numeric")
        if not 0 <= reinvestment_rate <= 1:
            raise ValueError("Reinvestment rate must be between 0 and 1")
        with self._db() as db:
            db.execute(
                "INSERT INTO business_continuity VALUES(?,?,?,?,?,?)",
                (business_id, "pre_operational", "not_listed", float(reinvestment_rate), None, _now()),
            )
        return self.get(business_id)

    def get(self, business_id):
        with self._db() as db:
            row = db.execute("SELECT * FROM business_continuity WHERE business_id=?", (business_id,)).fetchone()
        return dict(row) if row else None

    def list(self):
        with self._db() as db:
            return [dict(row) for row in db.execute(
                "SELECT * FROM business_continuity ORDER BY updated_at DESC"
            )]

    def request_listing_approval(self, business_id, details):
        return self._request_transition_approval(
            business_id, "list_business_for_sale", details,
            required_sale_status="not_listed",
        )

    def update_sale_status(
        self, business_id, sale_status, evidence_ref=None, owner_approval_ref=None
    ):
        if sale_status not in self.SALE_STATES - {"sold"}:
            raise ValueError("Invalid sale-process status; use complete_sale for a completed transfer")
        with self._db() as db:
            row = db.execute(
                "SELECT operating_status,sale_status FROM business_continuity WHERE business_id=?",
                (business_id,),
            ).fetchone()
            if not row:
                raise ValueError("Business continuity profile not found")
            if row["operating_status"] != "operating":
                raise ValueError("Only an operating business can be marketed for sale")
            current_status = row["sale_status"]
            if sale_status == current_status:
                return dict(row) | self.get(business_id)
            evidence_ref = str(evidence_ref or "").strip()
            if not evidence_ref:
                raise ValueError("Every sale-stage transition requires a traceable evidence reference")
            progression = {
                "not_listed": "listed",
                "listed": "buyer_review",
                "buyer_review": "due_diligence",
                "due_diligence": "offer_received",
            }
            if progression.get(current_status) != sale_status:
                raise ValueError(
                    "Sale status must advance one evidenced stage at a time: "
                    "not_listed → listed → buyer_review → due_diligence → offer_received"
                )
            if sale_status == "listed":
                if not owner_approval_ref:
                    raise ValueError("Public sale listing requires a matching approved owner authorization")
                self._require_approved_transition(
                    db, business_id, owner_approval_ref, "list_business_for_sale"
                )
            db.execute(
                "UPDATE business_continuity SET sale_status=?,updated_at=? WHERE business_id=?",
                (sale_status, _now(), business_id),
            )
            db.execute(
                "INSERT INTO business_sale_stage_events VALUES(?,?,?,?,?,?)",
                (str(uuid.uuid4()), business_id, current_status, sale_status, evidence_ref, _now()),
            )
        return self.get(business_id)

    def sale_history(self, business_id):
        with self._db() as db:
            return [dict(row) for row in db.execute(
                "SELECT * FROM business_sale_stage_events WHERE business_id=? ORDER BY created_at,id",
                (business_id,),
            )]

    def update_reinvestment_rate(self, business_id, rate):
        if (isinstance(rate, bool) or not isinstance(rate, (int, float)) or
                not math.isfinite(rate) or not 0 <= rate <= 1):
            raise ValueError("Reinvestment rate must be between 0 and 1")
        with self._db() as db:
            cur = db.execute(
                "UPDATE business_continuity SET reinvestment_rate=?,updated_at=? WHERE business_id=?",
                (float(rate), _now(), business_id),
            )
            if cur.rowcount != 1:
                raise ValueError("Business continuity profile not found")
        return self.get(business_id)

    def request_activation_approval(self, business_id, details):
        return self._request_transition_approval(
            business_id, "activate_business", details, required_status="pre_operational"
        )

    def activate(self, business_id, owner_approval_ref, launch_evidence):
        if not owner_approval_ref or not launch_evidence:
            raise ValueError("Activation requires owner approval and launch evidence")
        with self._db() as db:
            self._require_approved_transition(db, business_id, owner_approval_ref, "activate_business")
            cur = db.execute(
                "UPDATE business_continuity SET operating_status='operating',updated_at=? "
                "WHERE business_id=? AND operating_status='pre_operational'",
                (_now(), business_id),
            )
            if cur.rowcount != 1:
                raise ValueError("Pre-operational business not found or already transitioned")
            db.execute(
                "UPDATE business_continuity SET owner_approval_ref=? WHERE business_id=?",
                (owner_approval_ref + "|" + launch_evidence, business_id),
            )
        return self.get(business_id)

    def request_sale_approval(self, business_id, details):
        return self._request_transition_approval(
            business_id, "complete_business_sale", details,
            required_sale_status="offer_received",
        )

    def request_wind_down_approval(self, business_id, details):
        return self._request_transition_approval(business_id, "business_wind_down", details)

    def _request_transition_approval(
        self, business_id, action, details, required_status="operating",
        required_sale_status=None,
    ):
        details = str(details or "").strip()
        if not details:
            raise ValueError("Approval details are required")
        with self._db() as db:
            row = db.execute(
                "SELECT operating_status,sale_status FROM business_continuity WHERE business_id=?",
                (business_id,),
            ).fetchone()
            if not row or row["operating_status"] != required_status:
                raise ValueError("Business is not in the state required for this transition")
            if required_sale_status and row["sale_status"] != required_sale_status:
                raise ValueError("Business is not in the sale-process state required for this approval")
            approval_id = str(uuid.uuid4())
            db.execute(
                "INSERT INTO approvals VALUES(?,?,?,?,?,?,?)",
                (approval_id, business_id, action, details, "pending", _now(), None),
            )
        return {"approval_id": approval_id, "status": "pending", "action": action}

    def _require_approved_transition(self, db, business_id, approval_id, action):
        row = db.execute(
            "SELECT project_id,action,status FROM approvals WHERE id=?", (approval_id,)
        ).fetchone()
        if (not row or row["project_id"] != business_id or
                row["action"] != action or row["status"] != "approved"):
            raise ValueError("A matching, explicitly approved owner authorization record is required")

    def complete_sale(self, business_id, owner_approval_ref, transfer_evidence):
        if not owner_approval_ref or not transfer_evidence:
            raise ValueError("Completed sale requires owner approval and transfer evidence")
        with self._db() as db:
            row = db.execute(
                "SELECT operating_status,sale_status FROM business_continuity WHERE business_id=?",
                (business_id,),
            ).fetchone()
            if not row:
                raise ValueError("Business continuity profile not found")
            if row["operating_status"] != "operating":
                raise ValueError("Business is not in an operating state")
            if row["sale_status"] != "offer_received":
                raise ValueError("A documented offer must be recorded before completing a sale")
            self._require_approved_transition(db, business_id, owner_approval_ref, "complete_business_sale")
            db.execute(
                "UPDATE business_continuity SET operating_status='transferred',sale_status='sold',"
                "owner_approval_ref=?,updated_at=? WHERE business_id=?",
                (owner_approval_ref + "|" + transfer_evidence, _now(), business_id),
            )
        return self.get(business_id)

    def approve_wind_down(self, business_id, owner_approval_ref, continuity_plan):
        if not owner_approval_ref or not continuity_plan:
            raise ValueError("Wind-down requires explicit owner approval and a continuity plan")
        with self._db() as db:
            self._require_approved_transition(db, business_id, owner_approval_ref, "business_wind_down")
            cur = db.execute(
                "UPDATE business_continuity SET operating_status='wind_down_approved',"
                "owner_approval_ref=?,updated_at=? WHERE business_id=? AND operating_status='operating'",
                (owner_approval_ref + "|" + continuity_plan, _now(), business_id),
            )
            if cur.rowcount != 1:
                raise ValueError("Operating business not found or already transitioned")
        return self.get(business_id)

    def period_allocations(self, business_id):
        """Return immutable allocation snapshots for one business, oldest first."""
        with self._db() as db:
            rows = db.execute(
                "SELECT * FROM business_financial_allocations WHERE business_id=? ORDER BY period",
                (business_id,),
            ).fetchall()
        records = []
        for row in rows:
            records.append({
                "id": row["id"],
                "business_id": row["business_id"],
                "period": row["period"],
                "inputs": json.loads(row["inputs_json"]),
                "allocation": json.loads(row["allocation_json"]),
                "created_at": row["created_at"],
            })
        return records

    def record_period_allocation(
        self, business_id, period, *, ledger_project_id=None,
        reconciliation_confirmed=False, evidence_ref=None,
        obligation_evidence_refs=None, **financial_inputs
    ):
        if not period:
            raise ValueError("Financial period is required")
        if reconciliation_confirmed is not True:
            raise ValueError("Financial inputs must be explicitly confirmed as reconciled before allocation")
        evidence_ref = str(evidence_ref or "").strip()
        if not evidence_ref:
            raise ValueError("A traceable financial reconciliation evidence reference is required")
        required_obligations = (
            "taxes_due", "debt_obligations", "working_capital_need",
            "maintenance_and_capex", "reserve_contribution",
        )
        refs = obligation_evidence_refs if isinstance(obligation_evidence_refs, dict) else {}
        missing_refs = [key for key in required_obligations if not str(refs.get(key, "")).strip()]
        if missing_refs:
            raise ValueError(
                "Traceable evidence references are required for every obligation/reserve input: "
                + ", ".join(missing_refs)
            )
        profile = self.get(business_id)
        if not profile:
            raise ValueError("Business continuity profile not found")
        if profile["operating_status"] != "operating":
            raise ValueError("Financial allocations require an operating business")
        if not ledger_project_id:
            raise ValueError("A linked operating-workspace project ID is required")
        if "net_profit" in financial_inputs:
            raise ValueError("Net profit must be derived from the verified ledger, not supplied")
        from .ledger import LedgerRepository
        ledger_period = LedgerRepository(self.path).period_summary(ledger_project_id, period)
        if ledger_period["status"] != "verified_ledger":
            raise ValueError("No verified ledger transactions exist for this business and period")
        if ledger_period["currency"] != "USD":
            raise ValueError("Allocation currently requires USD ledger evidence")
        financial_inputs["net_profit"] = ledger_period["net_profit"]
        ledger_snapshot_json = json.dumps(ledger_period, sort_keys=True, separators=(",", ":"))
        ledger_snapshot_sha256 = hashlib.sha256(ledger_snapshot_json.encode("utf-8")).hexdigest()
        allocation = calculate_profit_allocation(
            **financial_inputs, reinvestment_rate=profile["reinvestment_rate"]
        )
        record_id = str(uuid.uuid4())
        inputs_record = {
            **financial_inputs,
            "reconciliation_confirmed": True,
            "evidence_ref": evidence_ref,
            "obligation_evidence_refs": {key: str(refs[key]).strip() for key in required_obligations},
            "ledger_project_id": ledger_project_id,
            "ledger_period": ledger_period,
            "ledger_snapshot_sha256": ledger_snapshot_sha256,
        }
        with self._db() as db:
            existing = db.execute(
                "SELECT id FROM business_financial_allocations WHERE business_id=? AND period=?",
                (business_id, period),
            ).fetchone()
            if existing:
                raise ValueError("An allocation already exists for this business and period")
            db.execute(
                "INSERT INTO business_financial_allocations VALUES(?,?,?,?,?,?)",
                (record_id, business_id, period, json.dumps(inputs_record, sort_keys=True),
                 json.dumps(allocation, sort_keys=True), _now()),
            )
        return {
            "id": record_id, "business_id": business_id, "period": period,
            "evidence_ref": evidence_ref, "ledger_period": ledger_period,
            "ledger_snapshot_sha256": ledger_snapshot_sha256, **allocation,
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
