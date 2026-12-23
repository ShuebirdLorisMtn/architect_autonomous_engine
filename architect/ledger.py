"""Append-only double-entry ledger. Only Commerce-created VerifiedProviderEvent values may post."""
import hashlib
import json
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path


def _now():
    return datetime.now(timezone.utc).isoformat()


@dataclass(frozen=True)
class VerifiedProviderEvent:
    event_id: str
    event_type: str
    project_id: str
    order_id: str
    amount_minor: int
    currency: str
    source_hash: str
    verification_method: str
    fee_minor: int = 0
    expense_category: str = "operating_expense"
    attribution_campaign: str = ""


class LedgerRepository:
    def __init__(self, database_path):
        self.path = Path(database_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS ledger_accounts(
                    id TEXT PRIMARY KEY, project_id TEXT NOT NULL, account_code TEXT NOT NULL,
                    account_type TEXT NOT NULL, currency TEXT NOT NULL,
                    UNIQUE(project_id,account_code,currency)
                );
                CREATE TABLE IF NOT EXISTS ledger_transactions(
                    id TEXT PRIMARY KEY, project_id TEXT NOT NULL, provider_event_id TEXT NOT NULL,
                    order_id TEXT NOT NULL, event_type TEXT NOT NULL, currency TEXT NOT NULL,
                    source_hash TEXT NOT NULL, verification_method TEXT NOT NULL,
                    posted_at TEXT NOT NULL, UNIQUE(project_id,provider_event_id)
                );
                CREATE TABLE IF NOT EXISTS ledger_entries(
                    id TEXT PRIMARY KEY, transaction_id TEXT NOT NULL, account_id TEXT NOT NULL,
                    debit_minor INTEGER NOT NULL DEFAULT 0 CHECK(debit_minor>=0),
                    credit_minor INTEGER NOT NULL DEFAULT 0 CHECK(credit_minor>=0),
                    CHECK((debit_minor=0 AND credit_minor>0) OR (credit_minor=0 AND debit_minor>0)),
                    FOREIGN KEY(transaction_id) REFERENCES ledger_transactions(id),
                    FOREIGN KEY(account_id) REFERENCES ledger_accounts(id)
                );
                CREATE INDEX IF NOT EXISTS idx_ledger_transactions_project
                    ON ledger_transactions(project_id,posted_at);
                CREATE INDEX IF NOT EXISTS idx_ledger_entries_transaction
                    ON ledger_entries(transaction_id);
                CREATE TRIGGER IF NOT EXISTS prevent_ledger_account_update
                BEFORE UPDATE ON ledger_accounts BEGIN
                    SELECT RAISE(ABORT,'Ledger accounts are append-only');
                END;
                CREATE TRIGGER IF NOT EXISTS prevent_ledger_account_delete
                BEFORE DELETE ON ledger_accounts BEGIN
                    SELECT RAISE(ABORT,'Ledger accounts are append-only');
                END;
                CREATE TRIGGER IF NOT EXISTS validate_ledger_entry_scope
                BEFORE INSERT ON ledger_entries
                WHEN (SELECT project_id FROM ledger_transactions WHERE id=NEW.transaction_id)
                     != (SELECT project_id FROM ledger_accounts WHERE id=NEW.account_id)
                  OR (SELECT currency FROM ledger_transactions WHERE id=NEW.transaction_id)
                     != (SELECT currency FROM ledger_accounts WHERE id=NEW.account_id)
                BEGIN
                    SELECT RAISE(ABORT,'Ledger entry account scope or currency mismatch');
                END;
                CREATE TRIGGER IF NOT EXISTS prevent_ledger_transaction_update
                BEFORE UPDATE ON ledger_transactions BEGIN
                    SELECT RAISE(ABORT,'Ledger transactions are append-only');
                END;
                CREATE TRIGGER IF NOT EXISTS prevent_ledger_transaction_delete
                BEFORE DELETE ON ledger_transactions BEGIN
                    SELECT RAISE(ABORT,'Ledger transactions are append-only');
                END;
                CREATE TRIGGER IF NOT EXISTS prevent_ledger_entry_update
                BEFORE UPDATE ON ledger_entries BEGIN
                    SELECT RAISE(ABORT,'Ledger entries are append-only');
                END;
                CREATE TRIGGER IF NOT EXISTS prevent_ledger_entry_delete
                BEFORE DELETE ON ledger_entries BEGIN
                    SELECT RAISE(ABORT,'Ledger entries are append-only');
                END;
            """)

    def db(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA foreign_keys=ON")
        db.row_factory = sqlite3.Row
        return _Connection(db)

    @staticmethod
    def _account(db, project_id, code, account_type, currency):
        row = db.execute(
            "SELECT id FROM ledger_accounts WHERE project_id=? AND account_code=? AND currency=?",
            (project_id, code, currency),
        ).fetchone()
        if row:
            return row["id"]
        account_id = str(uuid.uuid4())
        db.execute("INSERT INTO ledger_accounts VALUES(?,?,?,?,?)", (
            account_id, project_id, code, account_type, currency,
        ))
        return account_id

    def post_verified_event(self, event):
        if not isinstance(event, VerifiedProviderEvent):
            raise TypeError("Ledger accepts only a VerifiedProviderEvent from the signed webhook pipeline")
        if not all(str(value or "").strip() for value in (
            event.event_id, event.event_type, event.project_id, event.order_id,
            event.source_hash, event.verification_method,
        )):
            raise ValueError("Verified event identity and provenance are required")
        if len(event.source_hash) != 64 or any(ch not in "0123456789abcdef" for ch in event.source_hash.lower()):
            raise ValueError("Verified event source hash must be a SHA-256 digest")
        if not isinstance(event.amount_minor, int) or isinstance(event.amount_minor, bool) or event.amount_minor <= 0:
            raise ValueError("Event amount must be positive integer minor units")
        if not isinstance(event.fee_minor, int) or isinstance(event.fee_minor, bool) or event.fee_minor < 0:
            raise ValueError("Provider fee must be non-negative integer minor units")
        currency = str(event.currency).upper()
        if len(currency) != 3 or not currency.isalpha():
            raise ValueError("Ledger currency must be a three-letter code")
        allowed = {"payment_succeeded", "refund_succeeded", "dispute_opened",
                   "dispute_won", "provider_receipt"}
        if event.event_type not in allowed:
            raise ValueError("Unsupported verified ledger event type")
        if event.event_type == "payment_succeeded" and event.fee_minor > event.amount_minor:
            raise ValueError("Provider fee cannot exceed the gross payment")
        if event.event_type == "provider_receipt" and not event.expense_category.strip():
            raise ValueError("Provider receipt expense category is required")
        transaction_id, stamp = str(uuid.uuid4()), _now()
        with self.db() as db:
            if db.execute(
                "SELECT 1 FROM ledger_transactions WHERE project_id=? AND provider_event_id=?",
                (event.project_id, event.event_id),
            ).fetchone():
                return {"status": "duplicate", "provider_event_id": event.event_id}
            if not db.execute("SELECT 1 FROM projects WHERE id=?", (event.project_id,)).fetchone():
                raise ValueError("Ledger project does not exist")
            db.execute("INSERT INTO ledger_transactions VALUES(?,?,?,?,?,?,?,?,?)", (
                transaction_id, event.project_id, event.event_id, event.order_id,
                event.event_type, currency, event.source_hash, event.verification_method, stamp,
            ))
            entries = []
            if event.event_type == "payment_succeeded":
                net_cash = event.amount_minor - event.fee_minor
                if net_cash:
                    entries.append(("cash", "asset", net_cash, 0))
                if event.fee_minor:
                    entries.append(("processing_fees", "expense", event.fee_minor, 0))
                entries.append(("revenue", "income", 0, event.amount_minor))
            elif event.event_type == "refund_succeeded":
                entries.extend([
                    ("refunds", "contra_income", event.amount_minor, 0),
                    ("cash", "asset", 0, event.amount_minor),
                ])
            elif event.event_type == "dispute_opened":
                entries.extend([
                    ("chargebacks", "expense", event.amount_minor, 0),
                    ("cash", "asset", 0, event.amount_minor),
                ])
            elif event.event_type == "dispute_won":
                entries.extend([
                    ("cash", "asset", event.amount_minor, 0),
                    ("chargebacks", "expense", 0, event.amount_minor),
                ])
            else:
                code = "expense:" + event.expense_category.strip().lower().replace(" ", "_")[:80]
                entries.extend([
                    (code, "expense", event.amount_minor, 0),
                    ("cash", "asset", 0, event.amount_minor),
                ])
            if sum(row[2] for row in entries) != sum(row[3] for row in entries):
                raise ValueError("Double-entry ledger transaction is not balanced")
            for code, account_type, debit, credit in entries:
                account_id = self._account(db, event.project_id, code, account_type, currency)
                db.execute("INSERT INTO ledger_entries VALUES(?,?,?,?,?)", (
                    str(uuid.uuid4()), transaction_id, account_id, debit, credit,
                ))
        return {"status": "posted", "transaction_id": transaction_id,
                "provider_event_id": event.event_id, "source_hash": event.source_hash}

    def refunded_amount_minor(self, project_id, order_id, currency="USD"):
        """Return refunds already posted for one project-scoped order."""
        with self.db() as db:
            row=db.execute("""
                SELECT COALESCE(SUM(e.debit_minor-e.credit_minor),0) AS refunded_minor
                FROM ledger_transactions t
                JOIN ledger_entries e ON e.transaction_id=t.id
                JOIN ledger_accounts a ON a.id=e.account_id
                WHERE t.project_id=? AND t.order_id=? AND t.currency=?
                  AND t.event_type='refund_succeeded'
                  AND a.account_code='refunds'
            """,(project_id,order_id,str(currency).upper())).fetchone()
        return int(row["refunded_minor"] or 0)

    def period_summary(self, project_id, period, currency="USD"):
        """Return period-bounded totals and transaction provenance from the immutable ledger."""
        period = str(period or "").strip()
        if len(period) == 7 and period[4] == "-" and period[:4].isdigit() and period[5:7].isdigit():
            year, month = int(period[:4]), int(period[5:7])
            if not 1 <= month <= 12:
                raise ValueError("Period must be YYYY-MM or YYYY-QN")
            start = f"{year:04d}-{month:02d}-01T00:00:00"
            if month == 12:
                end = f"{year + 1:04d}-01-01T00:00:00"
            else:
                end = f"{year:04d}-{month + 1:02d}-01T00:00:00"
        elif len(period) == 7 and period[:4].isdigit() and period[4:6] == "-Q" and period[6] in "1234":
            year, quarter = int(period[:4]), int(period[6])
            month = (quarter - 1) * 3 + 1
            start = f"{year:04d}-{month:02d}-01T00:00:00"
            end_month = month + 3
            end = (f"{year + 1:04d}-01-01T00:00:00" if end_month == 13
                   else f"{year:04d}-{end_month:02d}-01T00:00:00")
        else:
            raise ValueError("Period must use YYYY-MM or YYYY-QN format")
        currency = str(currency).upper()
        with self.db() as db:
            rows = db.execute("""
                SELECT a.account_type,
                       COALESCE(SUM(e.debit_minor),0) AS debits,
                       COALESCE(SUM(e.credit_minor),0) AS credits
                FROM ledger_transactions t
                JOIN ledger_entries e ON e.transaction_id=t.id
                JOIN ledger_accounts a ON a.id=e.account_id
                WHERE t.project_id=? AND t.currency=? AND t.posted_at>=? AND t.posted_at<?
                GROUP BY a.account_type
            """, (project_id, currency, start, end)).fetchall()
            transactions = db.execute("""
                SELECT t.id,t.provider_event_id,t.event_type,t.posted_at,
                       t.source_hash,t.verification_method
                FROM ledger_transactions t
                WHERE t.project_id=? AND t.currency=? AND t.posted_at>=? AND t.posted_at<?
                ORDER BY t.posted_at,t.id
            """, (project_id, currency, start, end)).fetchall()
        totals = {row["account_type"]: row for row in rows}
        def amount(account_type, side):
            row = totals.get(account_type)
            return int(row[side] or 0) / 100 if row else 0.0
        gross = amount("income", "credits") - amount("income", "debits")
        refunds = amount("contra_income", "debits") - amount("contra_income", "credits")
        expenses = amount("expense", "debits") - amount("expense", "credits")
        provenance = [{
            "transaction_id": row["id"], "provider_event_id": row["provider_event_id"],
            "event_type": row["event_type"], "posted_at": row["posted_at"],
            "source_hash": row["source_hash"], "verification_method": row["verification_method"],
        } for row in transactions]
        return {
            "project_id": project_id, "period": period, "currency": currency,
            "gross_revenue": round(gross, 2), "refunds": round(refunds, 2),
            "net_revenue": round(gross - refunds, 2),
            "verified_expenses": round(expenses, 2),
            "net_profit": round(gross - refunds - expenses, 2),
            "transaction_count": len(provenance), "transactions": provenance,
            "status": "verified_ledger" if provenance else "no_verified_transactions",
        }

    def summary(self, project_id, currency="USD"):
        currency = str(currency).upper()
        with self.db() as db:
            rows = db.execute("""
                SELECT a.account_code,a.account_type,
                       COALESCE(SUM(e.debit_minor),0) AS debits,
                       COALESCE(SUM(e.credit_minor),0) AS credits,
                       MAX(t.posted_at) AS last_posted
                FROM ledger_accounts a
                LEFT JOIN ledger_entries e ON e.account_id=a.id
                LEFT JOIN ledger_transactions t ON t.id=e.transaction_id
                WHERE a.project_id=? AND a.currency=?
                GROUP BY a.id
            """, (project_id, currency)).fetchall()
            tx_stats = db.execute("""
                SELECT COUNT(*) AS total_count,
                       SUM(CASE WHEN event_type='payment_succeeded' THEN 1 ELSE 0 END) AS revenue_count,
                       SUM(CASE WHEN EXISTS (
                           SELECT 1 FROM ledger_entries e
                           JOIN ledger_accounts a ON a.id=e.account_id
                           WHERE e.transaction_id=ledger_transactions.id
                             AND a.account_type='expense'
                       ) THEN 1 ELSE 0 END) AS expense_count,
                       MIN(posted_at) AS first_posted_at,
                       MAX(posted_at) AS last_posted_at
                FROM ledger_transactions WHERE project_id=? AND currency=?
            """, (project_id, currency)).fetchone()
            tx_count = int(tx_stats["total_count"] or 0)
        totals = {row["account_code"]: dict(row) for row in rows}
        def amount(code):
            row = totals.get(code, {})
            return (row.get("debits", 0) - row.get("credits", 0)) / 100
        revenue = sum((row["credits"] - row["debits"]) / 100 for row in rows if row["account_type"] == "income")
        contra = sum((row["debits"] - row["credits"]) / 100 for row in rows if row["account_type"] == "contra_income")
        expenses = sum((row["debits"] - row["credits"]) / 100 for row in rows if row["account_type"] == "expense")
        cash = amount("cash")
        cutoff = (datetime.now(timezone.utc) - timedelta(days=90)).isoformat()
        with self.db() as db:
            burn = db.execute("""
                SELECT COALESCE(SUM(e.debit_minor-e.credit_minor),0)
                FROM ledger_entries e JOIN ledger_accounts a ON a.id=e.account_id
                JOIN ledger_transactions t ON t.id=e.transaction_id
                WHERE t.project_id=? AND t.currency=? AND t.posted_at>=?
                  AND a.account_type='expense'
            """, (project_id, currency, cutoff)).fetchone()[0] / 100
        monthly_burn = burn / 3
        with self.db() as db:
            monthly_rows = db.execute("""
                SELECT substr(t.posted_at,1,7) AS period,
                       SUM(CASE WHEN a.account_type='income' THEN e.credit_minor-e.debit_minor ELSE 0 END) AS gross_minor,
                       SUM(CASE WHEN a.account_type='contra_income' THEN e.debit_minor-e.credit_minor ELSE 0 END) AS refunds_minor,
                       SUM(CASE WHEN a.account_type='expense' THEN e.debit_minor-e.credit_minor ELSE 0 END) AS expenses_minor,
                       COUNT(DISTINCT t.id) AS transaction_count
                FROM ledger_transactions t
                JOIN ledger_entries e ON e.transaction_id=t.id
                JOIN ledger_accounts a ON a.id=e.account_id
                WHERE t.project_id=? AND t.currency=?
                GROUP BY substr(t.posted_at,1,7)
                ORDER BY period DESC LIMIT 12
            """,(project_id,currency)).fetchall()
        monthly_performance=[]
        for row in reversed(monthly_rows):
            gross=int(row["gross_minor"] or 0)/100
            refunds=int(row["refunds_minor"] or 0)/100
            monthly_expenses=int(row["expenses_minor"] or 0)/100
            net_revenue=gross-refunds
            monthly_performance.append({
                "period":row["period"],
                "gross_revenue":round(gross,2),
                "refunds":round(refunds,2),
                "net_revenue":round(net_revenue,2),
                "verified_expenses":round(monthly_expenses,2),
                "net_profit":round(net_revenue-monthly_expenses,2),
                "verified_transaction_count":int(row["transaction_count"]),
            })
        history_days = None
        if tx_stats["first_posted_at"] and tx_stats["last_posted_at"]:
            first = datetime.fromisoformat(tx_stats["first_posted_at"])
            last = datetime.fromisoformat(tx_stats["last_posted_at"])
            history_days = max(0, (last - first).days)
        net_revenue = revenue - contra
        net_profit = net_revenue - expenses
        return {
            "project_id": project_id, "currency": currency, "verified_transaction_count": tx_count,
            "verified_revenue_transaction_count": int(tx_stats["revenue_count"] or 0),
            "verified_expense_transaction_count": int(tx_stats["expense_count"] or 0),
            "first_verified_transaction_at": tx_stats["first_posted_at"],
            "last_verified_transaction_at": tx_stats["last_posted_at"],
            "verified_history_days": history_days,
            "gross_revenue": round(revenue, 2), "refunds": round(contra, 2),
            "verified_expenses_and_fees": round(expenses, 2),
            "net_profit": round(net_profit, 2), "net_margin_pct": round((net_profit / net_revenue * 100), 2) if net_revenue else None,
            "cash_balance": round(cash, 2),
            "average_monthly_verified_expense_90d": round(monthly_burn, 2),
            "cash_runway_months": round(cash / monthly_burn, 2) if monthly_burn > 0 else None,
            "monthly_performance": monthly_performance,
            "monthly_performance_periods": len(monthly_performance),
            "status": "verified_ledger" if tx_count else "no_verified_transactions",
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
