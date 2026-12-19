"""Supplier RFQ and quote evidence lifecycle. All outreach is delegated to ActionGateway."""
import hashlib
import json
import math
import sqlite3
from decimal import Decimal, InvalidOperation
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .finance import calculate_unit_economics


def _now():
    return datetime.now(timezone.utc).isoformat()


class SourcingRepository:
    def __init__(self, database_path, source_verifier=None, action_gateway=None):
        self.path = Path(database_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.source_verifier = source_verifier
        self.action_gateway = action_gateway
        with self._db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS supplier_quotes(
                    id TEXT PRIMARY KEY, project_id TEXT NOT NULL, supplier_name TEXT NOT NULL,
                    supplier_domain TEXT NOT NULL, source_url TEXT NOT NULL,
                    source_status TEXT NOT NULL, source_hash TEXT NOT NULL,
                    quote_reference TEXT NOT NULL, unit_cost TEXT NOT NULL,
                    currency TEXT NOT NULL, moq INTEGER NOT NULL CHECK(moq>0),
                    lead_time_days INTEGER NOT NULL CHECK(lead_time_days>=0),
                    sla TEXT NOT NULL, quote_expires_at TEXT,
                    verification_status TEXT NOT NULL, verification_note TEXT,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_supplier_quotes_project
                    ON supplier_quotes(project_id,verification_status);
                CREATE TRIGGER IF NOT EXISTS prevent_supplier_quote_update
                BEFORE UPDATE ON supplier_quotes BEGIN
                    SELECT RAISE(ABORT,'Supplier quote evidence is immutable');
                END;
                CREATE TRIGGER IF NOT EXISTS prevent_supplier_quote_delete
                BEFORE DELETE ON supplier_quotes BEGIN
                    SELECT RAISE(ABORT,'Supplier quote evidence is immutable');
                END;
                CREATE TABLE IF NOT EXISTS supplier_quote_verifications(
                    id TEXT PRIMARY KEY, quote_id TEXT NOT NULL, verification_note TEXT NOT NULL,
                    verifier TEXT NOT NULL, created_at TEXT NOT NULL,
                    FOREIGN KEY(quote_id) REFERENCES supplier_quotes(id)
                );
                CREATE INDEX IF NOT EXISTS idx_supplier_quote_verifications ON supplier_quote_verifications(quote_id,created_at);
                CREATE TRIGGER IF NOT EXISTS prevent_supplier_quote_verification_update BEFORE UPDATE ON supplier_quote_verifications BEGIN SELECT RAISE(ABORT,'Supplier quote verification events are immutable'); END;
                CREATE TRIGGER IF NOT EXISTS prevent_supplier_quote_verification_delete BEFORE DELETE ON supplier_quote_verifications BEGIN SELECT RAISE(ABORT,'Supplier quote verification events are immutable'); END;
                CREATE TABLE IF NOT EXISTS supplier_comparisons(
                    id TEXT PRIMARY KEY, project_id TEXT NOT NULL, quote_ids_json TEXT NOT NULL,
                    result_json TEXT NOT NULL, result_hash TEXT NOT NULL, created_at TEXT NOT NULL
                );
                CREATE TRIGGER IF NOT EXISTS prevent_supplier_comparison_update
                BEFORE UPDATE ON supplier_comparisons BEGIN
                    SELECT RAISE(ABORT,'Supplier comparison snapshots are immutable');
                END;
                CREATE TRIGGER IF NOT EXISTS prevent_supplier_comparison_delete
                BEFORE DELETE ON supplier_comparisons BEGIN
                    SELECT RAISE(ABORT,'Supplier comparison snapshots are immutable');
                END;
            """)

    def _db(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA foreign_keys=ON")
        db.row_factory = sqlite3.Row
        return _Connection(db)

    def dispatch_rfq(self, project_id, approval_id, payload):
        if not self.action_gateway:
            raise RuntimeError("Supplier outreach requires a configured ActionGateway")
        if not isinstance(payload, dict) or not payload.get("idempotency_key"):
            raise ValueError("RFQ payload and stable idempotency_key are required")
        return self.action_gateway.execute(project_id, "supplier_rfq", approval_id, payload)

    def ingest_quote(self, *, project_id, supplier_name, supplier_domain, source_url,
                     quote_reference, unit_cost, currency, moq, lead_time_days, sla,
                     quote_document, quote_expires_at=None):
        required = (project_id, supplier_name, supplier_domain, source_url,
                    quote_reference, currency, sla, quote_document)
        if any(not str(value or "").strip() for value in required):
            raise ValueError("All supplier quote identity, source, commercial and document fields are required")
        try:
            moq, lead_time_days = int(moq), int(lead_time_days)
            cost = Decimal(str(unit_cost))
        except (TypeError, ValueError, InvalidOperation):
            raise ValueError("Unit cost, MOQ and lead time must be valid numbers")
        if moq < 1 or lead_time_days < 0 or not cost.is_finite() or cost < 0:
            raise ValueError("Unit cost must be finite and non-negative; MOQ positive; lead time non-negative")
        if len(str(currency)) != 3 or not str(currency).isalpha():
            raise ValueError("Currency must be a three-letter code")
        if not self.source_verifier:
            raise RuntimeError("Supplier domain verification is unavailable")
        verification = self.source_verifier.verify_url(source_url)
        domain = str(verification.get("domain") or "").lower()
        expected = str(supplier_domain).lower().strip().removeprefix("www.")
        actual = domain.removeprefix("www.")
        if verification.get("status") not in ("reachable_dataset", "reachable_metadata_only") or actual != expected:
            raise ValueError("Supplier source URL did not verify as a reachable page on the declared supplier domain")
        doc = quote_document.encode("utf-8") if isinstance(quote_document, str) else bytes(quote_document)
        if not doc or len(doc) > 2_000_000:
            raise ValueError("Quote document must be between 1 byte and 2 MB")
        digest = hashlib.sha256(doc).hexdigest()
        canonical = json.dumps({
            "project_id": project_id, "supplier_name": supplier_name.strip(),
            "supplier_domain": actual, "source_url": source_url,
            "quote_reference": quote_reference.strip(), "unit_cost": str(cost),
            "currency": currency.upper(), "moq": moq, "lead_time_days": lead_time_days,
            "sla": sla.strip(), "document_sha256": digest,
            "source_hash": verification.get("content_sha256"),
        }, sort_keys=True, separators=(",", ":"))
        quote_id = str(uuid.uuid4())
        with self._db() as db:
            db.execute("""INSERT INTO supplier_quotes VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (
                quote_id, project_id, supplier_name.strip(), actual, source_url,
                verification["status"], hashlib.sha256(canonical.encode()).hexdigest(),
                quote_reference.strip(), str(cost), currency.upper(), moq, lead_time_days,
                sla.strip(), quote_expires_at, "pending_owner_verification",
                "Domain reachability and quote-document hash captured; commercial terms not yet owner-verified.",
                _now(),
            ))
        return self.get_quote(quote_id)

    def verify_quote(self, quote_id, verification_note, verifier="owner"):
        if verifier != "owner" or not str(verification_note or "").strip():
            raise ValueError("Supplier quote verification requires an owner and a verification note")
        with self._db() as db:
            exists = db.execute("SELECT 1 FROM supplier_quotes WHERE id=?", (quote_id,)).fetchone()
            if not exists:
                raise ValueError("Quote not found")
            prior = db.execute("SELECT 1 FROM supplier_quote_verifications WHERE quote_id=? LIMIT 1", (quote_id,)).fetchone()
            if prior:
                raise ValueError("Quote is already owner-verified")
            db.execute("INSERT INTO supplier_quote_verifications VALUES(?,?,?,?,?)",
                       (str(uuid.uuid4()), quote_id, str(verification_note).strip(), verifier, _now()))
        return self.get_quote(quote_id)

    def get_quote(self, quote_id):
        with self._db() as db:
            row = db.execute("""SELECT q.*,CASE WHEN v.id IS NULL THEN 'pending_owner_verification'
                ELSE 'owner_verified' END AS current_verification_status,
                COALESCE(v.verification_note,q.verification_note) AS verification_note
                FROM supplier_quotes q LEFT JOIN supplier_quote_verifications v ON v.quote_id=q.id
                WHERE q.id=? ORDER BY v.created_at DESC LIMIT 1""", (quote_id,)).fetchone()
        if not row:
            return None
        item = dict(row)
        item["verification_status"] = item.pop("current_verification_status")
        return item

    def list_quotes(self, project_id):
        with self._db() as db:
            rows = db.execute("""SELECT q.*,CASE WHEN v.id IS NULL THEN 'pending_owner_verification'
                ELSE 'owner_verified' END AS verification_status,
                COALESCE(v.verification_note,q.verification_note) AS verification_note
                FROM supplier_quotes q LEFT JOIN supplier_quote_verifications v ON v.quote_id=q.id
                WHERE q.project_id=? ORDER BY q.created_at DESC""", (project_id,)).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["verification_status"] = item.pop("current_verification_status")
            result.append(item)
        return result

    def compare_quotes(self, project_id, quote_ids):
        ids = list(dict.fromkeys(str(x) for x in (quote_ids or [])))
        if len(ids) < 2:
            raise ValueError("At least two supplier quotes are required for comparison")
        with self._db() as db:
            rows = db.execute("""SELECT q.*,v.verification_note,'owner_verified' AS current_verification_status
                FROM supplier_quotes q JOIN supplier_quote_verifications v ON v.quote_id=q.id
                WHERE q.project_id=?""", (project_id,)).fetchall()
        by_id = {row["id"]: {**dict(row), "verification_status": row["current_verification_status"]} for row in rows}
        if any(item not in by_id for item in ids):
            raise ValueError("Every compared quote must be owner-verified and belong to this project")
        selected = [by_id[item] for item in ids]
        currencies = {row["currency"] for row in selected}
        if len(currencies) != 1:
            raise ValueError("Quotes in different currencies cannot be compared without verified FX evidence")
        result = sorted([{
            "quote_id": row["id"], "supplier": row["supplier_name"],
            "unit_cost": row["unit_cost"], "currency": row["currency"],
            "moq": row["moq"], "lead_time_days": row["lead_time_days"],
            "sla": row["sla"], "source_hash": row["source_hash"],
        } for row in selected], key=lambda item: (Decimal(item["unit_cost"]), item["moq"], item["lead_time_days"]))
        digest = hashlib.sha256(json.dumps(result, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        comparison_id = str(uuid.uuid4())
        with self._db() as db:
            db.execute("INSERT INTO supplier_comparisons VALUES(?,?,?,?,?,?)", (
                comparison_id, project_id, json.dumps(ids), json.dumps(result, sort_keys=True),
                digest, _now(),
            ))
        return {"id": comparison_id, "project_id": project_id, "quotes": result, "result_hash": digest}

    @staticmethod
    def economics_for_quote(quote, *, selling_price, monthly_fixed_cost,
                            customer_acquisition_cost=0, evidence_refs=None):
        if not quote or quote.get("verification_status") != "owner_verified":
            raise ValueError("Only owner-verified supplier quotes may enter cost of goods")
        refs = dict(evidence_refs or {})
        refs["variable_cost"] = quote["source_hash"]
        return calculate_unit_economics(
            selling_price=selling_price, variable_cost=quote["unit_cost"],
            monthly_fixed_cost=monthly_fixed_cost,
            customer_acquisition_cost=customer_acquisition_cost,
            evidence_refs=refs,
        )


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
