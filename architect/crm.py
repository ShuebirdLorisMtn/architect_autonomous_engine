"""Consent-aware CRM, suppression, rate limiting and verified channel attribution."""
import hashlib
import json
import secrets
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .commerce import verify_hmac_signature
from .config import SETTINGS


def _now():
    return datetime.now(timezone.utc).isoformat()


class CRMRepository:
    def __init__(self, database_path):
        self.path = Path(database_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS crm_contacts(
                    id TEXT PRIMARY KEY, project_id TEXT NOT NULL, provider_contact_id TEXT NOT NULL,
                    email_hash TEXT NOT NULL, consent_status TEXT NOT NULL,
                    consent_source TEXT NOT NULL, consent_at TEXT NOT NULL, created_at TEXT NOT NULL,
                    UNIQUE(project_id,provider_contact_id), UNIQUE(project_id,email_hash)
                );
                CREATE TABLE IF NOT EXISTS crm_suppressions(
                    id TEXT PRIMARY KEY, project_id TEXT NOT NULL, email_hash TEXT NOT NULL,
                    reason TEXT NOT NULL, source_event_id TEXT NOT NULL, created_at TEXT NOT NULL,
                    UNIQUE(project_id,email_hash)
                );
                CREATE TABLE IF NOT EXISTS crm_unsubscribe_tokens(
                    id TEXT PRIMARY KEY, project_id TEXT NOT NULL, contact_id TEXT NOT NULL,
                    token_hash TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL,
                    FOREIGN KEY(contact_id) REFERENCES crm_contacts(id)
                );
                CREATE TABLE IF NOT EXISTS crm_email_verification_tokens(
                    id TEXT PRIMARY KEY, project_id TEXT NOT NULL, contact_id TEXT NOT NULL,
                    experiment_id TEXT NOT NULL, token_hash TEXT NOT NULL UNIQUE,
                    created_at TEXT NOT NULL, FOREIGN KEY(contact_id) REFERENCES crm_contacts(id)
                );
                CREATE TABLE IF NOT EXISTS crm_email_verification_events(
                    id TEXT PRIMARY KEY, project_id TEXT NOT NULL, contact_id TEXT NOT NULL,
                    experiment_id TEXT NOT NULL, token_hash TEXT NOT NULL UNIQUE,
                    source_hash TEXT NOT NULL, verified_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS crm_events(
                    id TEXT PRIMARY KEY, project_id TEXT NOT NULL, provider_event_id TEXT NOT NULL,
                    contact_id TEXT, event_type TEXT NOT NULL, source_hash TEXT NOT NULL,
                    created_at TEXT NOT NULL, UNIQUE(project_id,provider_event_id)
                );
                CREATE TABLE IF NOT EXISTS crm_messages(
                    id TEXT PRIMARY KEY, project_id TEXT NOT NULL, contact_id TEXT NOT NULL,
                    message_type TEXT NOT NULL, idempotency_key TEXT NOT NULL,
                    template_id TEXT NOT NULL, created_at TEXT NOT NULL,
                    UNIQUE(project_id,idempotency_key)
                );
                CREATE TABLE IF NOT EXISTS crm_message_events(
                    id TEXT PRIMARY KEY, message_id TEXT NOT NULL, status TEXT NOT NULL,
                    provider_message_id TEXT, result_hash TEXT, created_at TEXT NOT NULL,
                    FOREIGN KEY(message_id) REFERENCES crm_messages(id)
                );
                CREATE TABLE IF NOT EXISTS channel_metric_snapshots(
                    id TEXT PRIMARY KEY, project_id TEXT NOT NULL, campaign TEXT NOT NULL,
                    metrics_json TEXT NOT NULL, evidence_refs_json TEXT NOT NULL,
                    evidence_hash TEXT NOT NULL, created_at TEXT NOT NULL,
                    UNIQUE(project_id,campaign,evidence_hash)
                );
                CREATE TABLE IF NOT EXISTS attribution_touchpoints(
                    id TEXT PRIMARY KEY, project_id TEXT NOT NULL, customer_hash TEXT NOT NULL,
                    source TEXT NOT NULL, medium TEXT NOT NULL, campaign TEXT NOT NULL,
                    event_type TEXT NOT NULL, order_id TEXT, ledger_transaction_id TEXT,
                    net_revenue_minor INTEGER NOT NULL DEFAULT 0,
                    cost_minor INTEGER NOT NULL DEFAULT 0, source_hash TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_crm_contacts_project
                    ON crm_contacts(project_id,email_hash);
                CREATE INDEX IF NOT EXISTS idx_crm_messages_rate
                    ON crm_messages(project_id,contact_id,created_at);
                CREATE INDEX IF NOT EXISTS idx_attribution_campaign
                    ON attribution_touchpoints(project_id,campaign,event_type);
                CREATE TRIGGER IF NOT EXISTS prevent_crm_suppression_update
                BEFORE UPDATE ON crm_suppressions BEGIN SELECT RAISE(ABORT,'CRM suppressions are immutable'); END;
                CREATE TRIGGER IF NOT EXISTS prevent_crm_suppression_delete
                BEFORE DELETE ON crm_suppressions BEGIN SELECT RAISE(ABORT,'CRM suppressions are immutable'); END;
                CREATE TRIGGER IF NOT EXISTS prevent_unsubscribe_token_update
                BEFORE UPDATE ON crm_unsubscribe_tokens BEGIN SELECT RAISE(ABORT,'Unsubscribe tokens are immutable'); END;
                CREATE TRIGGER IF NOT EXISTS prevent_unsubscribe_token_delete
                BEFORE DELETE ON crm_unsubscribe_tokens BEGIN SELECT RAISE(ABORT,'Unsubscribe tokens are immutable'); END;
                CREATE TRIGGER IF NOT EXISTS prevent_crm_message_event_update
                BEFORE UPDATE ON crm_message_events BEGIN SELECT RAISE(ABORT,'CRM message events are immutable'); END;
                CREATE TRIGGER IF NOT EXISTS prevent_crm_message_event_delete
                BEFORE DELETE ON crm_message_events BEGIN SELECT RAISE(ABORT,'CRM message events are immutable'); END;
                CREATE TRIGGER IF NOT EXISTS prevent_email_verification_token_update
                BEFORE UPDATE ON crm_email_verification_tokens BEGIN SELECT RAISE(ABORT,'Email verification tokens are immutable'); END;
                CREATE TRIGGER IF NOT EXISTS prevent_email_verification_token_delete
                BEFORE DELETE ON crm_email_verification_tokens BEGIN SELECT RAISE(ABORT,'Email verification tokens are immutable'); END;
                CREATE TRIGGER IF NOT EXISTS prevent_email_verification_event_update
                BEFORE UPDATE ON crm_email_verification_events BEGIN SELECT RAISE(ABORT,'Email verification events are immutable'); END;
                CREATE TRIGGER IF NOT EXISTS prevent_email_verification_event_delete
                BEFORE DELETE ON crm_email_verification_events BEGIN SELECT RAISE(ABORT,'Email verification events are immutable'); END;
                CREATE TRIGGER IF NOT EXISTS prevent_crm_event_update
                BEFORE UPDATE ON crm_events BEGIN SELECT RAISE(ABORT,'CRM events are immutable'); END;
                CREATE TRIGGER IF NOT EXISTS prevent_crm_event_delete
                BEFORE DELETE ON crm_events BEGIN SELECT RAISE(ABORT,'CRM events are immutable'); END;
                CREATE TRIGGER IF NOT EXISTS prevent_channel_metric_update
                BEFORE UPDATE ON channel_metric_snapshots BEGIN SELECT RAISE(ABORT,'Channel metric snapshots are immutable'); END;
                CREATE TRIGGER IF NOT EXISTS prevent_channel_metric_delete
                BEFORE DELETE ON channel_metric_snapshots BEGIN SELECT RAISE(ABORT,'Channel metric snapshots are immutable'); END;
                CREATE TRIGGER IF NOT EXISTS prevent_attribution_update
                BEFORE UPDATE ON attribution_touchpoints BEGIN SELECT RAISE(ABORT,'Attribution records are immutable'); END;
                CREATE TRIGGER IF NOT EXISTS prevent_attribution_delete
                BEFORE DELETE ON attribution_touchpoints BEGIN SELECT RAISE(ABORT,'Attribution records are immutable'); END;
                CREATE TRIGGER IF NOT EXISTS prevent_crm_message_update
                BEFORE UPDATE ON crm_messages BEGIN SELECT RAISE(ABORT,'CRM message requests are immutable'); END;
                CREATE TRIGGER IF NOT EXISTS prevent_crm_message_delete
                BEFORE DELETE ON crm_messages BEGIN SELECT RAISE(ABORT,'CRM message requests are immutable'); END;
            """)

    def db(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA foreign_keys=ON")
        db.row_factory = sqlite3.Row
        return _Connection(db)

    @staticmethod
    def email_hash(email):
        normalized = str(email or "").strip().casefold()
        if "@" not in normalized or len(normalized) > 320:
            raise ValueError("A valid email address is required")
        return hashlib.sha256(normalized.encode("utf-8")).hexdigest()

    def register_contact(self, project_id, provider_contact_id, email, consent_status,
                         consent_source):
        if consent_status not in ("granted","transactional_only"):
            raise ValueError("Consent status must be granted or transactional_only")
        if not str(provider_contact_id or "").strip() or not str(consent_source or "").strip():
            raise ValueError("Provider contact ID and consent source are required")
        digest = self.email_hash(email)
        contact_id = str(uuid.uuid4())
        with self.db() as db:
            db.execute("INSERT INTO crm_contacts VALUES(?,?,?,?,?,?,?,?)", (
                contact_id, project_id, str(provider_contact_id), digest,
                consent_status, str(consent_source), _now(), _now(),
            ))
        return {"id":contact_id,"project_id":project_id,
                "provider_contact_id":str(provider_contact_id),
                "email_hash":digest,"consent_status":consent_status}

    def contact(self, contact_id):
        with self.db() as db:
            row = db.execute("SELECT * FROM crm_contacts WHERE id=?", (contact_id,)).fetchone()
        return dict(row) if row else None

    def contact_for_provider_contact_id(self, project_id, provider_contact_id):
        with self.db() as db:
            row=db.execute(
                "SELECT * FROM crm_contacts WHERE project_id=? AND provider_contact_id=?",
                (project_id,provider_contact_id),
            ).fetchone()
        return dict(row) if row else None

    def customer_hash_for_provider_contact(self, project_id, provider_contact_id):
        with self.db() as db:
            row = db.execute(
                "SELECT email_hash FROM crm_contacts WHERE project_id=? AND provider_contact_id=?",
                (project_id,provider_contact_id),
            ).fetchone()
        return row["email_hash"] if row else None

    def is_suppressed(self, project_id, email_hash):
        with self.db() as db:
            return bool(db.execute(
                "SELECT 1 FROM crm_suppressions WHERE project_id=? AND email_hash=?",
                (project_id,email_hash),
            ).fetchone())

    def create_email_verification_token(self, contact_id, experiment_id):
        contact = self.contact(contact_id)
        if not contact:
            raise ValueError("CRM contact not found")
        with self.db() as db:
            experiment = db.execute(
                "SELECT project_id FROM demand_experiments WHERE id=?",
                (experiment_id,),
            ).fetchone()
            if not experiment or experiment["project_id"] != contact["project_id"]:
                raise ValueError("Demand experiment does not belong to this contact's project")
        token = secrets.token_urlsafe(32)
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        with self.db() as db:
            db.execute("INSERT INTO crm_email_verification_tokens VALUES(?,?,?,?,?,?)", (
                str(uuid.uuid4()),contact["project_id"],contact_id,
                experiment_id,token_hash,_now(),
            ))
        return token

    def verify_email_token(self, token):
        if not token or len(token)>256:
            raise ValueError("Email verification token is invalid")
        token_hash=hashlib.sha256(token.encode()).hexdigest()
        with self.db() as db:
            row=db.execute("""
                SELECT t.project_id,t.contact_id,t.experiment_id,c.email_hash
                FROM crm_email_verification_tokens t JOIN crm_contacts c ON c.id=t.contact_id
                WHERE t.token_hash=?
            """,(token_hash,)).fetchone()
            if not row:
                raise ValueError("Email verification token is invalid")
            existing=db.execute(
                "SELECT id FROM crm_email_verification_events WHERE token_hash=?",
                (token_hash,),
            ).fetchone()
            if existing:
                return {"status":"already_verified","experiment_id":row["experiment_id"]}
            if db.execute(
                "SELECT 1 FROM crm_suppressions WHERE project_id=? AND email_hash=?",
                (row["project_id"],row["email_hash"]),
            ).fetchone():
                raise PermissionError("Suppressed contacts cannot be counted as verified demand")
            source_hash=hashlib.sha256(("email-verification:"+token_hash).encode()).hexdigest()
            event_id="email-verify:"+token_hash
            db.execute("INSERT INTO demand_events VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                str(uuid.uuid4()),row["project_id"],row["experiment_id"],event_id,
                "email_verified","verified_waitlist","{}",None,row["email_hash"],
                1,"one_time_email_token",source_hash,_now(),
            ))
            db.execute("INSERT INTO crm_email_verification_events VALUES(?,?,?,?,?,?,?)", (
                str(uuid.uuid4()),row["project_id"],row["contact_id"],
                row["experiment_id"],token_hash,source_hash,_now(),
            ))
        return {"status":"email_verified","experiment_id":row["experiment_id"],
                "event_id":event_id,"project_id":row["project_id"],"source_hash":source_hash}

    def create_unsubscribe_token(self, contact_id):
        contact = self.contact(contact_id)
        if not contact:
            raise ValueError("CRM contact not found")
        token = secrets.token_urlsafe(32)
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        with self.db() as db:
            db.execute("INSERT INTO crm_unsubscribe_tokens VALUES(?,?,?,?,?)", (
                str(uuid.uuid4()),contact["project_id"],contact_id,token_hash,_now(),
            ))
        return token

    def verify_unsubscribe_token(self, contact_id, token):
        if not token:
            return False
        digest = hashlib.sha256(token.encode()).hexdigest()
        with self.db() as db:
            return bool(db.execute(
                "SELECT 1 FROM crm_unsubscribe_tokens WHERE contact_id=? AND token_hash=?",
                (contact_id,digest),
            ).fetchone())

    def unsubscribe(self, token):
        if not token or len(token) > 256:
            raise ValueError("Invalid unsubscribe token")
        digest = hashlib.sha256(token.encode()).hexdigest()
        with self.db() as db:
            row = db.execute("""
                SELECT t.project_id,t.contact_id,c.email_hash
                FROM crm_unsubscribe_tokens t JOIN crm_contacts c ON c.id=t.contact_id
                WHERE t.token_hash=?
            """,(digest,)).fetchone()
            if not row:
                raise ValueError("Unsubscribe token is invalid")
            existing = db.execute(
                "SELECT id FROM crm_suppressions WHERE project_id=? AND email_hash=?",
                (row["project_id"],row["email_hash"]),
            ).fetchone()
            if not existing:
                db.execute("INSERT INTO crm_suppressions VALUES(?,?,?,?,?,?)", (
                    str(uuid.uuid4()),row["project_id"],row["email_hash"],
                    "one_click_unsubscribe","unsubscribe:"+digest,_now(),
                ))
        return {"status":"unsubscribed","contact_id":row["contact_id"]}

    def suppress(self, project_id, contact_id, reason, source_event_id):
        contact = self.contact(contact_id)
        if not contact or contact["project_id"] != project_id:
            raise ValueError("CRM contact not found in this project")
        with self.db() as db:
            db.execute("INSERT OR IGNORE INTO crm_suppressions VALUES(?,?,?,?,?,?)", (
                str(uuid.uuid4()),project_id,contact["email_hash"],reason,
                source_event_id,_now(),
            ))
        return {"status":"suppressed","contact_id":contact_id,"reason":reason}

    def record_provider_event(self, project_id, provider_event_id, contact_id,
                              event_type, source_hash):
        with self.db() as db:
            existing = db.execute(
                "SELECT id,contact_id,event_type,source_hash FROM crm_events WHERE project_id=? AND provider_event_id=?",
                (project_id,provider_event_id),
            ).fetchone()
            if existing:
                if (existing["contact_id"] != contact_id or existing["event_type"] != event_type
                        or existing["source_hash"] != source_hash):
                    raise ValueError("CRM provider event ID was replayed with conflicting content")
                return {"status":"duplicate"}
            contact = db.execute(
                "SELECT email_hash FROM crm_contacts WHERE id=? AND project_id=?",
                (contact_id,project_id),
            ).fetchone()
            if not contact:
                raise ValueError("CRM contact not found")
            db.execute("INSERT INTO crm_events VALUES(?,?,?,?,?,?,?)", (
                str(uuid.uuid4()),project_id,provider_event_id,contact_id,
                event_type,source_hash,_now(),
            ))
            if event_type in ("bounce","complaint"):
                db.execute("INSERT OR IGNORE INTO crm_suppressions VALUES(?,?,?,?,?,?)", (
                    str(uuid.uuid4()),project_id,contact["email_hash"],event_type,
                    provider_event_id,_now(),
                ))
        return {"status":"suppressed" if event_type in ("bounce","complaint") else "recorded"}

    def rate_limit_status(self, project_id, contact_id, max_per_hour, max_per_contact_day):
        hour_cutoff = (datetime.now(timezone.utc)-timedelta(hours=1)).isoformat()
        day_cutoff = (datetime.now(timezone.utc)-timedelta(days=1)).isoformat()
        with self.db() as db:
            hour_count = db.execute(
                "SELECT COUNT(*) FROM crm_messages WHERE project_id=? AND created_at>=?",
                (project_id,hour_cutoff),
            ).fetchone()[0]
            contact_count = db.execute(
                "SELECT COUNT(*) FROM crm_messages WHERE project_id=? AND contact_id=? AND created_at>=?",
                (project_id,contact_id,day_cutoff),
            ).fetchone()[0]
        return {
            "allowed": hour_count < max_per_hour and contact_count < max_per_contact_day,
            "project_hour_count":hour_count,"contact_day_count":contact_count,
        }

    def reserve_message(self, project_id, contact_id, message_type, idempotency_key, template_id):
        message_id = str(uuid.uuid4())
        with self.db() as db:
            db.execute("INSERT INTO crm_messages VALUES(?,?,?,?,?,?,?)", (
                message_id,project_id,contact_id,message_type,idempotency_key,template_id,_now(),
            ))
        return message_id

    def message_event(self, message_id, status, provider_message_id=None, result_hash=None):
        with self.db() as db:
            db.execute("INSERT INTO crm_message_events VALUES(?,?,?,?,?,?)", (
                str(uuid.uuid4()),message_id,status,provider_message_id,result_hash,_now(),
            ))

    def record_touchpoint(self, project_id, customer_hash, source, medium, campaign,
                          event_type, source_hash, order_id=None,
                          ledger_transaction_id=None, net_revenue_minor=0, cost_minor=0):
        if event_type not in ("visit","lead","checkout","reconciled_revenue","ad_spend"):
            raise ValueError("Unsupported attribution event type")
        if len(str(customer_hash or "")) != 64 or len(str(source_hash or "")) != 64:
            raise ValueError("Customer and source hashes must be SHA-256")
        for value,name in ((net_revenue_minor,"net_revenue_minor"),(cost_minor,"cost_minor")):
            if isinstance(value,bool) or not isinstance(value,int):
                raise ValueError(name+" must be integer minor units")
        if event_type == "lead":
            with self.db() as db:
                if not db.execute(
                    "SELECT 1 FROM crm_contacts WHERE project_id=? AND email_hash=?",
                    (project_id,customer_hash),
                ).fetchone():
                    raise ValueError("A lead attribution requires a registered consented CRM contact")
        if event_type == "checkout":
            with self.db() as db:
                if not order_id or not db.execute(
                    "SELECT 1 FROM commerce_orders WHERE id=? AND project_id=?",
                    (order_id,project_id),
                ).fetchone():
                    raise ValueError("Checkout attribution requires a real order in this project")
        if event_type in ("reconciled_revenue","ad_spend"):
            with self.db() as db:
                tx = db.execute(
                    "SELECT source_hash,event_type FROM ledger_transactions WHERE id=? AND project_id=?",
                    (ledger_transaction_id,project_id),
                ).fetchone()
                if not tx or tx["source_hash"] != source_hash:
                    raise ValueError("Revenue and ad-spend attribution must cite a reconciled ledger transaction hash")
                if event_type == "reconciled_revenue" and tx["event_type"] not in ("payment_succeeded","refund_succeeded"):
                    raise ValueError("Revenue attribution must reference a payment or refund ledger transaction")
                if event_type == "ad_spend" and tx["event_type"] != "provider_receipt":
                    raise ValueError("Ad-spend attribution must reference a verified provider receipt")
        with self.db() as db:
            db.execute("INSERT INTO attribution_touchpoints VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                str(uuid.uuid4()),project_id,customer_hash,str(source or "unknown"),
                str(medium or "unknown"),str(campaign or "unattributed"),event_type,
                order_id,ledger_transaction_id,net_revenue_minor,cost_minor,source_hash,_now(),
            ))

    def attribute_reconciled_revenue(self, project_id, customer_hash, order_id,
                                     ledger_transaction_id, net_revenue_minor, source_hash):
        with self.db() as db:
            tx = db.execute(
                "SELECT source_hash FROM ledger_transactions WHERE id=? AND project_id=?",
                (ledger_transaction_id,project_id),
            ).fetchone()
            if not tx or tx["source_hash"] != source_hash:
                raise ValueError("Revenue attribution must reference the exact reconciled ledger hash")
            net = db.execute("""
                SELECT COALESCE(SUM(CASE WHEN a.account_type IN ('income','contra_income')
                    THEN e.credit_minor-e.debit_minor ELSE 0 END),0)
                FROM ledger_entries e JOIN ledger_accounts a ON a.id=e.account_id
                WHERE e.transaction_id=?
            """,(ledger_transaction_id,)).fetchone()[0]
            row = db.execute("""
                SELECT source,medium,campaign FROM attribution_touchpoints
                WHERE project_id=? AND customer_hash=? AND event_type IN ('visit','lead','checkout')
                ORDER BY created_at DESC LIMIT 1
            """,(project_id,customer_hash)).fetchone()
        if int(net_revenue_minor) != int(net):
            raise ValueError("Attributed net revenue does not reconcile to the double-entry ledger")
        self.record_touchpoint(
            project_id,customer_hash,row["source"] if row else "unknown",
            row["medium"] if row else "unknown",row["campaign"] if row else "unattributed",
            "reconciled_revenue",source_hash,order_id,ledger_transaction_id,
            int(net),0,
        )

    def customer_performance_summary(self, project_id):
        """Calculate repeat purchasing from ledger-reconciled, customer-attributed orders only."""
        with self.db() as db:
            rows=db.execute("""
                SELECT customer_hash,order_id,net_revenue_minor,created_at
                FROM attribution_touchpoints
                WHERE project_id=? AND event_type='reconciled_revenue' AND order_id IS NOT NULL
                ORDER BY created_at, id
            """,(project_id,)).fetchall()
        by_customer={}
        for row in rows:
            customer=by_customer.setdefault(row["customer_hash"],{})
            order=customer.setdefault(row["order_id"],{"net":0,"first_seen":row["created_at"]})
            order["net"]+=int(row["net_revenue_minor"])
            order["first_seen"]=min(order["first_seen"],row["created_at"])
        customers=[]
        for customer_hash,orders in by_customer.items():
            paid_orders=[(order_id,data) for order_id,data in orders.items() if data["net"]>0]
            if paid_orders:
                customers.append((customer_hash,sorted(paid_orders,key=lambda item:(item[1]["first_seen"],item[0]))))
        repeat=[item for item in customers if len(item[1])>=2]
        net_revenue=sum(data["net"] for _,orders in customers for _,data in orders)
        repeat_revenue=sum(data["net"] for _,orders in repeat for _,data in orders)
        order_count=sum(len(orders) for _,orders in customers)
        return {
            "project_id":project_id,
            "status":"verified_customer_history" if customers else "insufficient_verified_customer_history",
            "identified_purchasing_customers":len(customers),
            "reconciled_paid_orders":order_count,
            "repeat_purchasing_customers":len(repeat),
            "repeat_customer_rate_pct":round(len(repeat)/len(customers)*100,2) if customers else None,
            "reconciled_customer_net_revenue":round(net_revenue/100,2),
            "average_reconciled_revenue_per_purchasing_customer":round(net_revenue/len(customers)/100,2) if customers else None,
            "revenue_from_repeat_customers":round(repeat_revenue/100,2),
            "measurement":"Repeat means at least two distinct orders with positive net reconciled revenue per hashed customer identity. Refunds reduce each order's net amount.",
            "warning":"This is observed repeat purchasing, not a mature retention or churn rate. It excludes customers who cannot be consistently linked across provider identities and does not establish future retention or profitability."
        }

    def campaign_performance_summary(self, project_id):
        """Aggregate campaign-attributed revenue and ad spend from reconciled ledger evidence."""
        with self.db() as db:
            rows=db.execute("""
                SELECT campaign,source,medium,event_type,order_id,
                       net_revenue_minor,cost_minor,created_at
                FROM attribution_touchpoints
                WHERE project_id=? AND event_type IN ('reconciled_revenue','ad_spend')
                ORDER BY created_at,id
            """,(project_id,)).fetchall()
        groups={}
        for row in rows:
            key=(row["campaign"],row["source"],row["medium"])
            item=groups.setdefault(key,{"revenue":0,"cost":0,"orders":set(),"last_seen":None})
            if row["event_type"]=="reconciled_revenue":
                item["revenue"]+=int(row["net_revenue_minor"])
                if row["order_id"]:
                    item["orders"].add(row["order_id"])
            else:
                item["cost"]+=int(row["cost_minor"])
            item["last_seen"]=row["created_at"]
        campaigns=[]
        for (campaign,source,medium),item in sorted(groups.items()):
            revenue,cost=item["revenue"],item["cost"]
            campaigns.append({
                "campaign":campaign,"source":source,"medium":medium,
                "reconciled_net_revenue":round(revenue/100,2),
                "verified_ad_spend":round(cost/100,2),
                "reconciled_orders":len(item["orders"]),
                "revenue_to_ad_spend_ratio":round(revenue/cost,2) if cost>0 else None,
                "revenue_less_ad_spend":round((revenue-cost)/100,2) if cost else None,
                "last_observed_at":item["last_seen"],
                "status":"measured_with_verified_ad_spend" if cost>0 else "revenue_attributed_no_verified_ad_spend"
            })
        return {
            "project_id":project_id,
            "status":"verified_campaign_attribution" if campaigns else "no_verified_campaign_attribution",
            "campaigns":campaigns,
            "warning":"Revenue less ad spend is not profit. It excludes product costs, fulfillment, payroll, overhead, taxes, and other operating expenses. Campaign attribution may be incomplete."
        }

    def record_ad_spend_from_ledger(self, project_id, campaign, ledger_transaction_id,
                                   source="paid", medium="advertising"):
        with self.db() as db:
            tx = db.execute(
                "SELECT source_hash,event_type FROM ledger_transactions WHERE id=? AND project_id=?",
                (ledger_transaction_id,project_id),
            ).fetchone()
            if not tx or tx["event_type"] != "provider_receipt":
                raise ValueError("Ad spend must reference a verified provider receipt")
            cost = db.execute("""
                SELECT COALESCE(SUM(e.debit_minor-e.credit_minor),0)
                FROM ledger_entries e JOIN ledger_accounts a ON a.id=e.account_id
                WHERE e.transaction_id=? AND a.account_code LIKE 'expense:ad_spend%'
            """,(ledger_transaction_id,)).fetchone()[0]
            if cost <= 0:
                raise ValueError("Provider receipt does not contain a verified ad-spend expense")
            attribution = db.execute(
                "SELECT source,medium FROM attribution_touchpoints WHERE project_id=? AND campaign=? "
                "ORDER BY created_at DESC LIMIT 1",(project_id,campaign)
            ).fetchone()
            if attribution:
                source,medium = attribution["source"],attribution["medium"]
            customer_hash = hashlib.sha256(("campaign:"+str(campaign)).encode()).hexdigest()
        self.record_touchpoint(
            project_id,customer_hash,source,medium,campaign,"ad_spend",
            tx["source_hash"],ledger_transaction_id=ledger_transaction_id,
            cost_minor=int(cost),
        )

    def snapshot_channel_performance(self, project_id):
        snapshots=[]
        for channel in self.channel_performance(project_id):
            if not channel["verified_ad_spend_minor"]:
                continue
            with self.db() as db:
                rows=db.execute("""
                    SELECT DISTINCT ledger_transaction_id,source_hash
                    FROM attribution_touchpoints
                    WHERE project_id=? AND campaign=? AND event_type IN ('reconciled_revenue','ad_spend')
                      AND ledger_transaction_id IS NOT NULL
                    ORDER BY ledger_transaction_id
                """,(project_id,channel["campaign"])).fetchall()
            refs=[row["ledger_transaction_id"] for row in rows]
            evidence_hash=hashlib.sha256(json.dumps({
                "metrics":channel,"evidence_refs":refs,
                "source_hashes":[row["source_hash"] for row in rows],
            },sort_keys=True,separators=(",",":")).encode()).hexdigest()
            snapshot_id=str(uuid.uuid4())
            with self.db() as db:
                cursor=db.execute(
                    "INSERT OR IGNORE INTO channel_metric_snapshots VALUES(?,?,?,?,?,?,?)",
                    (snapshot_id,project_id,channel["campaign"],
                     json.dumps(channel,sort_keys=True),json.dumps(refs),
                     evidence_hash,_now()),
                )
                created=cursor.rowcount>0
                if not created:
                    existing=db.execute(
                        "SELECT id FROM channel_metric_snapshots WHERE project_id=? AND campaign=? AND evidence_hash=?",
                        (project_id,channel["campaign"],evidence_hash),
                    ).fetchone()
                    snapshot_id=existing["id"]
            snapshots.append({**channel,"snapshot_id":snapshot_id,
                              "evidence_refs":refs,"snapshot_created":created})
        return snapshots

    def channel_performance(self, project_id):
        with self.db() as db:
            rows = db.execute("""
                SELECT campaign,source,medium,
                       SUM(CASE WHEN event_type='reconciled_revenue' THEN net_revenue_minor ELSE 0 END) AS revenue_minor,
                       SUM(CASE WHEN event_type='ad_spend' THEN cost_minor ELSE 0 END) AS spend_minor,
                       COUNT(DISTINCT CASE WHEN event_type='lead' THEN customer_hash END) AS leads
                FROM attribution_touchpoints WHERE project_id=?
                GROUP BY campaign,source,medium ORDER BY campaign
            """,(project_id,)).fetchall()
        result=[]
        for row in rows:
            revenue=row["revenue_minor"] or 0
            spend=row["spend_minor"] or 0
            leads=row["leads"] or 0
            result.append({
                "campaign":row["campaign"],"source":row["source"],"medium":row["medium"],
                "verified_net_revenue_minor":revenue,"verified_ad_spend_minor":spend,
                "verified_leads":leads,
                "roas":round(revenue/spend,4) if spend else None,
                "cac_minor":round(spend/leads,2) if leads else None,
                "status":"measured" if spend or revenue else "insufficient_attribution_data",
            })
        return result


class CRMService:
    def __init__(self, database_path, action_gateway, store,
                 webhook_secret=None, max_per_hour=None, max_per_contact_day=None):
        import os
        self.repository = CRMRepository(database_path)
        self.gateway = action_gateway
        self.store = store
        self.webhook_secret = webhook_secret if webhook_secret is not None else os.getenv("ARCHITECT_CRM_WEBHOOK_SECRET","")
        self.max_per_hour = SETTINGS.policy_max_emails_per_hour if max_per_hour is None else int(max_per_hour)
        self.max_per_contact_day = SETTINGS.policy_max_emails_per_contact_per_day if max_per_contact_day is None else int(max_per_contact_day)

    def send_message(self, project_id, contact_id, message_type, template_id,
                     variables, approval_id, idempotency_key, approved_cost_amount=0,
                     unsubscribe_token=None):
        contact = self.repository.contact(contact_id)
        if not contact or contact["project_id"] != project_id:
            raise ValueError("CRM contact not found in this project")
        if message_type not in ("transactional","lifecycle"):
            raise ValueError("Message type must be transactional or lifecycle")
        if self.repository.is_suppressed(project_id,contact["email_hash"]):
            raise PermissionError("Contact is suppressed; sending is blocked")
        if message_type == "lifecycle" and contact["consent_status"] != "granted":
            raise PermissionError("Lifecycle messages require recorded marketing consent")
        if message_type == "transactional" and contact["consent_status"] not in ("granted","transactional_only"):
            raise PermissionError("Transactional message consent is unavailable")
        if self.max_per_hour < 1 or self.max_per_contact_day < 1:
            raise PermissionError("Email rate limits must be configured before sending")
        limits = self.repository.rate_limit_status(
            project_id,contact_id,self.max_per_hour,self.max_per_contact_day
        )
        if not limits["allowed"]:
            raise PermissionError("Email rate limit exceeded")
        if not idempotency_key or not template_id or not isinstance(variables,dict):
            raise ValueError("Idempotency key, template and structured variables are required")
        if any(str(key).lower() in ("email","email_address","password","token","secret") for key in variables):
            raise ValueError("Do not place email addresses or credentials in provider template variables")
        message_id = self.repository.reserve_message(
            project_id,contact_id,message_type,idempotency_key,template_id
        )
        if message_type == "lifecycle":
            if unsubscribe_token:
                if not self.repository.verify_unsubscribe_token(contact_id,unsubscribe_token):
                    raise ValueError("Provided unsubscribe token does not belong to this contact")
            else:
                unsubscribe_token = self.repository.create_unsubscribe_token(contact_id)
        action = "send_transactional_email" if message_type == "transactional" else "send_lifecycle_email"
        payload = {
            "provider_contact_id":contact["provider_contact_id"],
            "template_id":template_id,"variables":variables,
            "unsubscribe_url":("/api/unsubscribe/"+unsubscribe_token) if unsubscribe_token else None,
            "idempotency_key":idempotency_key,
            "approved_cost_amount":approved_cost_amount,
            "approved_cost_currency":"USD",
        }
        try:
            result = self.gateway.execute(project_id,action,approval_id,payload)
        except Exception:
            self.repository.message_event(message_id,"failed")
            raise
        result_hash = hashlib.sha256(json.dumps(result,sort_keys=True,default=str).encode()).hexdigest()
        self.repository.message_event(
            message_id,"sent",str(result.get("message_id") or "") if isinstance(result,dict) else None,
            result_hash,
        )
        return {"message_id":message_id,"status":"sent","provider_result":result,
                "unsubscribe_url":payload["unsubscribe_url"]}

    def handle_webhook(self, raw_body, signature_header):
        source_hash = verify_hmac_signature(raw_body,signature_header,self.webhook_secret)
        try:
            event = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError,ValueError):
            raise ValueError("CRM webhook body must be valid JSON")
        if not isinstance(event,dict):
            raise ValueError("CRM webhook body must be an object")
        event_id=str(event.get("id") or "").strip()
        project_id=str(event.get("project_id") or "").strip()
        provider_contact_id=str(event.get("provider_contact_id") or "").strip()
        event_type=str(event.get("type") or "").strip()
        if not all((event_id,project_id,provider_contact_id)):
            raise ValueError("CRM webhook requires event, project and provider contact IDs")
        if event_type not in ("bounce","complaint"):
            raise ValueError("Unsupported CRM webhook event")
        with self.repository.db() as db:
            row=db.execute(
                "SELECT id FROM crm_contacts WHERE project_id=? AND provider_contact_id=?",
                (project_id,provider_contact_id),
            ).fetchone()
        if not row:
            raise ValueError("CRM provider contact not found")
        return self.repository.record_provider_event(project_id,event_id,row["id"],event_type,source_hash)

    def verify_email(self, token):
        result=self.repository.verify_email_token(token)
        if result.get("status")=="email_verified":
            self.store.record_learning(
                scope="project",project_id=result["project_id"],
                event_type="success",trigger="Verified waitlist email conversion",
                action_taken="Confirmed email ownership through a one-time verification token",
                observed_result="Verified email event "+result["event_id"]+" with SHA-256 "+result["source_hash"],
                lesson="The waitlist contact verified email ownership; this is a verified lead, not proof of a paid customer.",
                evidence_ref=result["event_id"],evidence_class="verified_fact",
            )
        return result

    def unsubscribe(self, token):
        return self.repository.unsubscribe(token)

    def pause_underperforming_channels(self, project_id, min_roas=None, max_cac_minor=None):
        if not self.store.project(project_id):
            raise ValueError("Project not found")
        min_roas = SETTINGS.policy_min_roas if min_roas is None else float(min_roas)
        max_cac_minor = round(SETTINGS.policy_max_cac_usd * 100) if max_cac_minor is None else int(max_cac_minor)
        results=[]
        for channel in self.repository.snapshot_channel_performance(project_id):
            underperforming = (
                channel["roas"] is not None and channel["roas"] < min_roas
            ) or (
                max_cac_minor > 0 and channel["cac_minor"] is not None
                and channel["cac_minor"] > max_cac_minor
            )
            if channel["snapshot_created"] and hasattr(self.store,"record_learning"):
                self.store.record_learning(
                    scope="project",project_id=project_id,
                    event_type="failure" if underperforming else "success",
                    trigger="Verified channel ROAS and CAC snapshot",
                    action_taken="Reconciled attributed revenue and advertising spend against ledger evidence",
                    observed_result=(
                        "Campaign "+channel["campaign"]+"; ROAS="+str(channel["roas"])
                        +"; CAC minor units="+str(channel["cac_minor"])
                        +"; revenue minor units="+str(channel["verified_net_revenue_minor"])
                        +"; spend minor units="+str(channel["verified_ad_spend_minor"])
                    ),
                    lesson="Channel performance is measured only from reconciled provider receipts, ledger revenue/refunds and registered consented leads; untracked demand is not inferred.",
                    evidence_ref=channel["snapshot_id"],evidence_class="verified_fact",
                )
            if not channel["verified_ad_spend_minor"]:
                continue
            reasons=[]
            if channel["roas"] is not None and channel["roas"] < float(min_roas):
                reasons.append("roas_below_threshold")
            if max_cac_minor and channel["cac_minor"] is not None and channel["cac_minor"] > max_cac_minor:
                reasons.append("cac_above_threshold")
            if not reasons:
                continue
            key=hashlib.sha256(
                (project_id+"|"+channel["campaign"]+"|"+datetime.now(timezone.utc).date().isoformat()+"|pause").encode()
            ).hexdigest()
            payload={
                "campaign":channel["campaign"],"source":channel["source"],
                "medium":channel["medium"],"reason":",".join(reasons),
                "idempotency_key":"pause:"+key,
                "approved_cost_amount":0,"approved_cost_currency":"USD",
            }
            try:
                result=self.gateway.execute(project_id,"pause_campaign",None,payload)
                results.append({"campaign":channel["campaign"],"status":"paused","result":result})
            except Exception as exc:
                results.append({"campaign":channel["campaign"],"status":"owner_approval_or_policy_required",
                                "reason":str(exc)[:300]})
        return results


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
