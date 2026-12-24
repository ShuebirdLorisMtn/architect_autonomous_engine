"""Evidence-linked market participant leads; never assume a participant's role."""
import json
import math
import sqlite3
import uuid
from pathlib import Path
from datetime import datetime, timezone


def _now():
    return datetime.now(timezone.utc).isoformat()


class MarketParticipantRepository:
    """Stores unclassified market leads derived from documented public award records."""

    def __init__(self, database_path):
        self.path = Path(database_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS market_participants (
                    id TEXT PRIMARY KEY,
                    opportunity_id TEXT NOT NULL,
                    organization_name TEXT NOT NULL,
                    participant_role TEXT NOT NULL,
                    source_kind TEXT NOT NULL,
                    source_url TEXT NOT NULL,
                    source_evidence_id TEXT NOT NULL,
                    award_id TEXT NOT NULL,
                    naics_code TEXT,
                    naics_code_vintage TEXT,
                    award_amount REAL,
                    award_currency TEXT,
                    awarding_agency TEXT,
                    award_description TEXT,
                    award_start_date TEXT,
                    award_end_date TEXT,
                    recipient_uei TEXT,
                    place_state_code TEXT,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE(opportunity_id, source_kind, award_id)
                );
                CREATE INDEX IF NOT EXISTS idx_market_participants_opportunity
                    ON market_participants(opportunity_id, created_at);
                CREATE TRIGGER IF NOT EXISTS prevent_market_participant_update
                BEFORE UPDATE ON market_participants
                BEGIN
                    SELECT RAISE(ABORT, 'Market participant source records are immutable');
                END;
                CREATE TRIGGER IF NOT EXISTS prevent_market_participant_delete
                BEFORE DELETE ON market_participants
                BEGIN
                    SELECT RAISE(ABORT, 'Market participant source records are immutable');
                END;
            """)

    def _db(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA foreign_keys=ON")
        db.row_factory = sqlite3.Row
        return _Connection(db)

    def record_federal_award_recipients(self, opportunity_id, awards, source_evidence_id):
        if not opportunity_id or not source_evidence_id:
            raise ValueError("Opportunity and source evidence IDs are required")
        if not isinstance(awards, list):
            raise ValueError("Award records must be a list")
        with self._db() as db:
            evidence = db.execute(
                "SELECT id FROM opportunity_evidence WHERE id=? AND opportunity_id=?",
                (source_evidence_id, opportunity_id),
            ).fetchone()
            if not evidence:
                raise ValueError("Market participant leads must reference evidence from the same opportunity")
            created = 0
            skipped = 0
            for award in awards:
                if not isinstance(award, dict):
                    skipped += 1
                    continue
                name = str(award.get("recipient_name") or "").strip()
                award_id = str(award.get("award_id") or "").strip()
                if not name or not award_id:
                    skipped += 1
                    continue
                amount = award.get("award_amount")
                try:
                    amount = float(amount) if amount is not None else None
                    if amount is not None and (not math.isfinite(amount) or amount < 0):
                        amount = None
                except (TypeError, ValueError):
                    amount = None
                existing = db.execute(
                    "SELECT id FROM market_participants WHERE opportunity_id=? AND source_kind=? AND award_id=?",
                    (opportunity_id, "federal_contract_award_recipient", award_id),
                ).fetchone()
                if existing:
                    skipped += 1
                    continue
                db.execute(
                    """INSERT INTO market_participants VALUES(
                        ?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?
                    )""",
                    (
                        str(uuid.uuid4()), opportunity_id, name, "unclassified",
                        "federal_contract_award_recipient",
                        "https://api.usaspending.gov/api/v2/search/spending_by_award/",
                        source_evidence_id, award_id,
                        str(award.get("naics") or "").strip() or None,
                        "not_confirmed" if award.get("naics") else None,
                        amount, "USD" if amount is not None else None,
                        str(award.get("awarding_agency") or "").strip() or None,
                        str(award.get("description") or "").strip() or None,
                        str(award.get("start_date") or "").strip() or None,
                        str(award.get("end_date") or "").strip() or None,
                        str(award.get("recipient_uei") or "").strip() or None,
                        str(award.get("place_of_performance_state_code") or "").strip() or None,
                        "unverified_market_participant_lead", _now(),
                    ),
                )
                created += 1
        return {"created": created, "skipped": skipped, "status": "unverified_leads_only"}

    def list_for_opportunity(self, opportunity_id):
        with self._db() as db:
            rows = db.execute(
                "SELECT * FROM market_participants WHERE opportunity_id=? ORDER BY organization_name,award_id",
                (opportunity_id,),
            ).fetchall()
        return [dict(row) for row in rows]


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
