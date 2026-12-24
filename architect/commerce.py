"""Signed commerce webhooks, strict order transitions and ledger reconciliation."""
from urllib.parse import urlparse
from datetime import datetime, timedelta, timezone
from pathlib import Path
import hashlib
import hmac
import json
import sqlite3
import time
import uuid
from decimal import Decimal, ROUND_HALF_UP

from .ledger import LedgerRepository, VerifiedProviderEvent
from .source_verification import SourceVerifier


ORDER_TRANSITIONS = {
    "created": {"authorized"},
    "authorized": {"paid"},
    "paid": {"fulfilling", "refunded", "disputed"},
    "fulfilling": {"fulfilled", "refunded", "disputed"},
    "fulfilled": {"refunded", "disputed"},
    "refunded": set(),
    "disputed": set(),
}


def _now():
    return datetime.now(timezone.utc).isoformat()


def verify_stripe_signature(raw_body, signature_header, secret, tolerance_seconds=300, now=None):
    if not isinstance(raw_body, bytes):
        raise PermissionError("Stripe webhook body must be the original raw request bytes")
    if not isinstance(secret, str) or not secret:
        raise PermissionError("Stripe webhook secret is not configured")
    if not isinstance(signature_header, str) or not signature_header.strip():
        raise PermissionError("Stripe-Signature header is missing or invalid")
    if (isinstance(tolerance_seconds, bool) or not isinstance(tolerance_seconds, int)
            or tolerance_seconds < 0):
        raise ValueError("Stripe signature tolerance must be a non-negative integer")
    values={}
    for part in str(signature_header or "").split(","):
        if "=" in part:
            key,value=part.split("=",1)
            values.setdefault(key.strip(),[]).append(value.strip())
    try:
        timestamp=int(values.get("t",[""])[0])
    except (TypeError,ValueError):
        raise PermissionError("Stripe signature timestamp is missing or invalid")
    current=int(time.time() if now is None else now)
    if abs(current-timestamp)>int(tolerance_seconds):
        raise PermissionError("Stripe webhook signature timestamp is outside the permitted tolerance")
    signed_payload=str(timestamp).encode("ascii")+b"."+raw_body
    expected=hmac.new(secret.encode("utf-8"),signed_payload,hashlib.sha256).hexdigest()
    if not any(hmac.compare_digest(expected,candidate) for candidate in values.get("v1",[])):
        raise PermissionError("Stripe webhook signature is invalid")
    return hashlib.sha256(raw_body).hexdigest()


def verify_hmac_signature(raw_body, signature_header, secret):
    if not secret or not isinstance(raw_body, bytes) or not signature_header:
        raise ValueError("Webhook signing secret, raw body and signature are required")
    supplied = signature_header.removeprefix("sha256=").strip()
    expected = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, supplied):
        raise ValueError("Invalid fulfillment webhook signature")
    return hashlib.sha256(raw_body).hexdigest()


class CommerceRepository:
    def __init__(self, database_path):
        self.path = Path(database_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS commerce_orders(
                    id TEXT PRIMARY KEY, project_id TEXT NOT NULL, order_reference TEXT NOT NULL,
                    state TEXT NOT NULL, amount_minor INTEGER NOT NULL CHECK(amount_minor>0),
                    currency TEXT NOT NULL, customer_ref TEXT NOT NULL, sku TEXT NOT NULL,
                    fulfillment_kind TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_commerce_orders_project
                    ON commerce_orders(project_id,state,created_at);
                CREATE TABLE IF NOT EXISTS commerce_order_supply(
                    id TEXT PRIMARY KEY, project_id TEXT NOT NULL, order_id TEXT NOT NULL UNIQUE,
                    supplier_quote_id TEXT NOT NULL, quantity INTEGER NOT NULL,
                    unit_cost_minor INTEGER NOT NULL, total_cost_minor INTEGER NOT NULL,
                    currency TEXT NOT NULL, source_hash TEXT NOT NULL, created_at TEXT NOT NULL
                );
                CREATE TRIGGER IF NOT EXISTS prevent_order_supply_update
                BEFORE UPDATE ON commerce_order_supply BEGIN SELECT RAISE(ABORT,'Order supplier quote linkage is immutable'); END;
                CREATE TRIGGER IF NOT EXISTS prevent_order_supply_delete
                BEFORE DELETE ON commerce_order_supply BEGIN SELECT RAISE(ABORT,'Order supplier quote linkage is immutable'); END;
                CREATE TABLE IF NOT EXISTS digital_assets(
                    id TEXT PRIMARY KEY, project_id TEXT NOT NULL, sku TEXT NOT NULL,
                    file_path TEXT NOT NULL, file_name TEXT NOT NULL, sha256 TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL, max_downloads INTEGER NOT NULL,
                    created_at TEXT NOT NULL, UNIQUE(project_id,sku)
                );
                CREATE TABLE IF NOT EXISTS digital_fulfillments(
                    id TEXT PRIMARY KEY, project_id TEXT NOT NULL, order_id TEXT NOT NULL,
                    asset_id TEXT NOT NULL, token_hash TEXT NOT NULL, expires_at TEXT NOT NULL,
                    downloads_remaining INTEGER NOT NULL, created_at TEXT NOT NULL,
                    idempotency_key TEXT, request_hash TEXT,
                    UNIQUE(project_id,order_id)
                );
                DROP TRIGGER IF EXISTS constrain_digital_fulfillment_update;
                CREATE TRIGGER IF NOT EXISTS prevent_digital_fulfillment_delete
                BEFORE DELETE ON digital_fulfillments BEGIN SELECT RAISE(ABORT,'Digital fulfillment records are immutable'); END;
                CREATE TABLE IF NOT EXISTS digital_download_events(
                    id TEXT PRIMARY KEY, fulfillment_id TEXT NOT NULL, event_hash TEXT NOT NULL,
                    downloaded_at TEXT NOT NULL
                );
                CREATE TRIGGER IF NOT EXISTS prevent_digital_asset_update
                BEFORE UPDATE ON digital_assets BEGIN SELECT RAISE(ABORT,'Digital asset records are immutable'); END;
                CREATE TRIGGER IF NOT EXISTS prevent_digital_asset_delete
                BEFORE DELETE ON digital_assets BEGIN SELECT RAISE(ABORT,'Digital asset records are immutable'); END;
                CREATE TRIGGER IF NOT EXISTS prevent_digital_download_event_update
                BEFORE UPDATE ON digital_download_events BEGIN SELECT RAISE(ABORT,'Digital download events are immutable'); END;
                CREATE TRIGGER IF NOT EXISTS prevent_digital_download_event_delete
                BEFORE DELETE ON digital_download_events BEGIN SELECT RAISE(ABORT,'Digital download events are immutable'); END;
                CREATE TABLE IF NOT EXISTS commerce_order_transitions(
                    id TEXT PRIMARY KEY, project_id TEXT NOT NULL, order_id TEXT NOT NULL,
                    from_state TEXT, to_state TEXT NOT NULL, provider_event_id TEXT NOT NULL,
                    source_hash TEXT NOT NULL, transitioned_at TEXT NOT NULL,
                    UNIQUE(project_id,provider_event_id,to_state)
                );
                CREATE TRIGGER IF NOT EXISTS prevent_order_transition_update
                BEFORE UPDATE ON commerce_order_transitions BEGIN
                    SELECT RAISE(ABORT,'Order transition history is immutable');
                END;
                CREATE TRIGGER IF NOT EXISTS prevent_order_transition_delete
                BEFORE DELETE ON commerce_order_transitions BEGIN
                    SELECT RAISE(ABORT,'Order transition history is immutable');
                END;
                CREATE TABLE IF NOT EXISTS commerce_checkout_sessions(
                    id TEXT PRIMARY KEY, project_id TEXT NOT NULL, order_id TEXT NOT NULL,
                    provider_session_id TEXT NOT NULL, checkout_url TEXT NOT NULL,
                    idempotency_key TEXT NOT NULL, response_hash TEXT NOT NULL,
                    created_at TEXT NOT NULL, UNIQUE(project_id,idempotency_key),
                    UNIQUE(project_id,order_id)
                );
                CREATE TRIGGER IF NOT EXISTS prevent_checkout_session_update
                BEFORE UPDATE ON commerce_checkout_sessions BEGIN
                    SELECT RAISE(ABORT,'Checkout session records are immutable');
                END;
                CREATE TRIGGER IF NOT EXISTS prevent_checkout_session_delete
                BEFORE DELETE ON commerce_checkout_sessions BEGIN
                    SELECT RAISE(ABORT,'Checkout session records are immutable');
                END;
                CREATE TABLE IF NOT EXISTS commerce_events(
                    id TEXT PRIMARY KEY, project_id TEXT NOT NULL, order_id TEXT NOT NULL,
                    provider_event_id TEXT NOT NULL, event_type TEXT NOT NULL,
                    target_state TEXT, source_hash TEXT NOT NULL, verification_method TEXT NOT NULL,
                    received_at TEXT NOT NULL, UNIQUE(project_id,provider_event_id)
                );
                CREATE INDEX IF NOT EXISTS idx_commerce_events_order
                    ON commerce_events(order_id,received_at);
                CREATE TABLE IF NOT EXISTS commerce_fulfillment_intents(
                    project_id TEXT NOT NULL, order_id TEXT NOT NULL, component TEXT NOT NULL,
                    idempotency_key TEXT NOT NULL, payload_hash TEXT NOT NULL,
                    status TEXT NOT NULL CHECK(status IN ('dispatching','accepted','rejected')),
                    result_json TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                    PRIMARY KEY(project_id,order_id,component),
                    UNIQUE(project_id,idempotency_key)
                );
                CREATE INDEX IF NOT EXISTS idx_fulfillment_intents_status
                    ON commerce_fulfillment_intents(status,updated_at);
                CREATE TRIGGER IF NOT EXISTS constrain_fulfillment_intent_update
                BEFORE UPDATE ON commerce_fulfillment_intents
                WHEN OLD.status!='dispatching' OR NEW.project_id!=OLD.project_id
                  OR NEW.order_id!=OLD.order_id OR NEW.component!=OLD.component
                  OR NEW.idempotency_key!=OLD.idempotency_key
                  OR NEW.payload_hash!=OLD.payload_hash OR NEW.created_at!=OLD.created_at
                  OR NEW.status NOT IN ('accepted','rejected')
                BEGIN SELECT RAISE(ABORT,'Fulfillment intent may only resolve once'); END;
                CREATE TRIGGER IF NOT EXISTS prevent_fulfillment_intent_delete
                BEFORE DELETE ON commerce_fulfillment_intents
                BEGIN SELECT RAISE(ABORT,'Fulfillment intent history is immutable'); END;
                CREATE TRIGGER IF NOT EXISTS prevent_commerce_event_update
                BEFORE UPDATE ON commerce_events BEGIN
                    SELECT RAISE(ABORT,'Commerce event history is immutable');
                END;
                CREATE TRIGGER IF NOT EXISTS prevent_commerce_event_delete
                BEFORE DELETE ON commerce_events BEGIN
                    SELECT RAISE(ABORT,'Commerce event history is immutable');
                END;
            """)
            fulfillment_columns={row["name"] for row in db.execute("PRAGMA table_info(digital_fulfillments)")}
            if "idempotency_key" not in fulfillment_columns:
                db.execute("ALTER TABLE digital_fulfillments ADD COLUMN idempotency_key TEXT")
            if "request_hash" not in fulfillment_columns:
                db.execute("ALTER TABLE digital_fulfillments ADD COLUMN request_hash TEXT")
            db.execute("""
                CREATE TRIGGER constrain_digital_fulfillment_update
                BEFORE UPDATE ON digital_fulfillments
                WHEN NEW.id!=OLD.id OR NEW.project_id!=OLD.project_id OR NEW.order_id!=OLD.order_id
                  OR NEW.asset_id!=OLD.asset_id OR NEW.token_hash!=OLD.token_hash
                  OR NEW.expires_at!=OLD.expires_at OR NEW.created_at!=OLD.created_at
                  OR NEW.idempotency_key IS NOT OLD.idempotency_key
                  OR NEW.request_hash IS NOT OLD.request_hash
                  OR NEW.downloads_remaining!=OLD.downloads_remaining-1
                BEGIN SELECT RAISE(ABORT,'Digital fulfillment records only permit one-download decrements'); END;
            """)

    def db(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA foreign_keys=ON")
        db.row_factory = sqlite3.Row
        return _Connection(db)

    def create_order(self, project_id, order_reference, amount_minor, currency,
                     customer_ref, sku, fulfillment_kind="digital"):
        if not project_id or not order_reference or not customer_ref or not sku:
            raise ValueError("Project, order reference, customer reference and SKU are required")
        if "@" in str(customer_ref):
            raise ValueError("Store a provider contact ID or SHA-256 customer hash, never a raw email address")
        if isinstance(amount_minor, bool) or not isinstance(amount_minor, int) or amount_minor <= 0:
            raise ValueError("Order amount must be positive integer minor units")
        currency = str(currency or "").upper()
        if len(currency) != 3 or not currency.isalpha():
            raise ValueError("Currency must be a three-letter code")
        if fulfillment_kind not in ("digital", "physical", "hybrid"):
            raise ValueError("Fulfillment kind must be digital, physical or hybrid")
        order_id, stamp = str(uuid.uuid4()), _now()
        with self.db() as db:
            db.execute("INSERT INTO commerce_orders VALUES(?,?,?,?,?,?,?,?,?,?,?)", (
                order_id, project_id, str(order_reference), "created", amount_minor,
                currency, str(customer_ref), str(sku), fulfillment_kind, stamp, stamp,
            ))
            initial_hash=hashlib.sha256(json.dumps({
                "project_id":project_id,"order_id":order_id,"amount_minor":amount_minor,
                "currency":currency,"sku":sku,"fulfillment_kind":fulfillment_kind,
            },sort_keys=True).encode()).hexdigest()
            db.execute("INSERT INTO commerce_order_transitions VALUES(?,?,?,?,?,?,?,?)", (
                str(uuid.uuid4()),project_id,order_id,None,"created",
                "local:create:"+order_id,initial_hash,stamp,
            ))
        return self.get_order(order_id)

    def get_order(self, order_id):
        with self.db() as db:
            row = db.execute("SELECT * FROM commerce_orders WHERE id=?", (order_id,)).fetchone()
        return dict(row) if row else None

    def validate_supplier_quote_for_order(self, project_id, supplier_quote_id, quantity, currency):
        if isinstance(quantity,bool) or not isinstance(quantity,int) or quantity<1 or quantity>10000:
            raise ValueError("Supplier purchase quantity must be between 1 and 10,000")
        with self.db() as db:
            quote=db.execute("""
                SELECT q.*,v.created_at AS verified_at
                FROM supplier_quotes q JOIN supplier_quote_verifications v ON v.quote_id=q.id
                WHERE q.id=? AND q.project_id=? ORDER BY v.created_at DESC LIMIT 1
            """,(supplier_quote_id,project_id)).fetchone()
        if not quote:
            raise ValueError("Physical/hybrid fulfillment requires an owner-verified supplier quote")
        if quote["currency"]!="USD" or str(currency).upper()!="USD":
            raise ValueError("Physical supplier purchase orders currently require verified USD quotes")
        if quantity<int(quote["moq"]):
            raise ValueError("Supplier order quantity is below the verified quote MOQ")
        unit_minor=int((Decimal(str(quote["unit_cost"]))*Decimal("100")).quantize(
            Decimal("1"),rounding=ROUND_HALF_UP))
        if unit_minor<=0:
            raise ValueError("Verified supplier quote must have a positive unit cost")
        digest=str(quote["source_hash"] or "").lower()
        if len(digest)!=64 or any(ch not in "0123456789abcdef" for ch in digest):
            raise ValueError("Supplier quote source hash is invalid")
        return {"supplier_quote_id":supplier_quote_id,"supplier_name":quote["supplier_name"],
                "supplier_domain":quote["supplier_domain"],"quantity":quantity,
                "unit_cost_minor":unit_minor,"total_cost_minor":unit_minor*quantity,
                "currency":"USD","source_hash":digest,"lead_time_days":quote["lead_time_days"],
                "sla":quote["sla"]}

    def attach_supplier_quote_to_order(self, project_id, order_id, supplier_quote_id, quantity):
        order=self.get_order(order_id)
        if not order or order["project_id"]!=project_id or order["fulfillment_kind"] not in ("physical","hybrid"):
            raise ValueError("Supplier quotes may only be attached to physical/hybrid orders in this project")
        supply=self.validate_supplier_quote_for_order(
            project_id,supplier_quote_id,quantity,order["currency"])
        with self.db() as db:
            existing=db.execute(
                "SELECT * FROM commerce_order_supply WHERE order_id=?",(order_id,)
            ).fetchone()
            if existing:
                if existing["supplier_quote_id"]!=supplier_quote_id or existing["quantity"]!=quantity:
                    raise ValueError("An order's verified supplier quote linkage is immutable")
                return dict(existing)
            supply_id=str(uuid.uuid4())
            db.execute("INSERT INTO commerce_order_supply VALUES(?,?,?,?,?,?,?,?,?,?)",(
                supply_id,project_id,order_id,supplier_quote_id,quantity,
                supply["unit_cost_minor"],supply["total_cost_minor"],
                supply["currency"],supply["source_hash"],_now(),
            ))
        return self.supplier_quote_for_order(order_id)

    def supplier_quote_for_order(self, order_id):
        with self.db() as db:
            row=db.execute(
                "SELECT s.*,q.supplier_name,q.supplier_domain,q.lead_time_days,q.sla "
                "FROM commerce_order_supply s JOIN supplier_quotes q ON q.id=s.supplier_quote_id "
                "WHERE s.order_id=?",(order_id,)
            ).fetchone()
        return dict(row) if row else None

    def register_digital_asset(self, project_id, sku, file_path, file_name,
                               sha256, size_bytes, max_downloads=3):
        if len(str(sha256))!=64 or any(ch not in "0123456789abcdef" for ch in str(sha256).lower()):
            raise ValueError("Digital asset requires a SHA-256 digest")
        if int(size_bytes)<1 or int(size_bytes)>100*1024*1024:
            raise ValueError("Digital asset size must be between 1 byte and 100 MB")
        if int(max_downloads)<1 or int(max_downloads)>20:
            raise ValueError("Digital asset download limit must be between 1 and 20")
        asset_id=str(uuid.uuid4())
        with self.db() as db:
            db.execute("INSERT INTO digital_assets VALUES(?,?,?,?,?,?,?,?,?)",(
                asset_id,project_id,str(sku),str(file_path),str(file_name),
                str(sha256).lower(),int(size_bytes),int(max_downloads),_now(),
            ))
        return self.digital_asset(asset_id)

    def digital_asset(self, asset_id):
        with self.db() as db:
            row=db.execute("SELECT * FROM digital_assets WHERE id=?",(asset_id,)).fetchone()
        return dict(row) if row else None

    def digital_asset_for_sku(self, project_id, sku):
        with self.db() as db:
            row=db.execute(
                "SELECT * FROM digital_assets WHERE project_id=? AND sku=?",
                (project_id,str(sku)),
            ).fetchone()
        return dict(row) if row else None

    def issue_digital_fulfillment(self, project_id, order_id, secret,
                                  idempotency_key=None, request_hash=None):
        if not secret or len(str(secret))<32:
            raise RuntimeError("Digital license signing secret must contain at least 32 characters")
        if idempotency_key is not None and (not str(idempotency_key).strip() or len(str(idempotency_key))>256):
            raise ValueError("Digital fulfillment idempotency key is invalid")
        if request_hash is not None and (
            len(str(request_hash))!=64 or any(ch not in "0123456789abcdef" for ch in str(request_hash).lower())
        ):
            raise ValueError("Digital fulfillment request fingerprint is invalid")
        if request_hash is not None:
            request_hash=str(request_hash).lower()
        order=self.get_order(order_id)
        allowed_states=("paid","fulfilling") if order and order["fulfillment_kind"]=="hybrid" else ("paid",)
        if not order or order["project_id"]!=project_id or order["state"] not in allowed_states:
            raise ValueError("Digital fulfillment requires a paid order or an in-progress hybrid order in this project")
        with self.db() as db:
            existing=db.execute(
                "SELECT * FROM digital_fulfillments WHERE project_id=? AND order_id=?",
                (project_id,order_id),
            ).fetchone()
            if existing:
                if idempotency_key is not None and (
                    existing["idempotency_key"]!=idempotency_key
                    or existing["request_hash"]!=request_hash
                ):
                    raise RuntimeError("Existing digital license does not match the requested idempotency key and payload fingerprint")
                return {"status":"digital_license_issued","fulfillment_id":existing["id"]}
            asset=db.execute(
                "SELECT * FROM digital_assets WHERE project_id=? AND sku=?",
                (project_id,order["sku"]),
            ).fetchone()
            if not asset:
                raise ValueError("No verified digital asset is registered for this project SKU")
            fulfillment_id=str(uuid.uuid4())
            token=hmac.new(
                str(secret).encode(),(fulfillment_id+":"+order_id).encode(),hashlib.sha256
            ).hexdigest()
            token_hash=hashlib.sha256(token.encode()).hexdigest()
            expires=(datetime.now(timezone.utc)+timedelta(days=30)).isoformat()
            db.execute(
                "INSERT INTO digital_fulfillments("
                "id,project_id,order_id,asset_id,token_hash,expires_at,downloads_remaining,"
                "created_at,idempotency_key,request_hash) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (fulfillment_id,project_id,order_id,asset["id"],token_hash,
                 expires,asset["max_downloads"],_now(),idempotency_key,request_hash),
            )
        return {"status":"digital_license_issued","fulfillment_id":fulfillment_id}

    def reconcile_digital_fulfillment(self, intent):
        """Read-only exact match for a previously issued local license."""
        if not isinstance(intent,dict) or intent.get("status") not in ("dispatching","response_received"):
            raise ValueError("Only a persisted unresolved fulfillment intent can be reconciled")
        if intent.get("component")!="digital":
            raise ValueError("Only local digital fulfillment intents are supported")
        project_id=str(intent.get("project_id") or "")
        order_id=str(intent.get("order_id") or "")
        key=str(intent.get("idempotency_key") or "")
        digest=str(intent.get("payload_hash") or "").lower()
        if not project_id or not order_id or not key or len(digest)!=64:
            raise ValueError("Fulfillment intent is missing exact reconciliation identifiers")
        with self.db() as db:
            row=db.execute(
                "SELECT f.id,f.idempotency_key,f.request_hash,o.sku,a.sku AS asset_sku,a.sha256 "
                "FROM digital_fulfillments f "
                "JOIN commerce_orders o ON o.id=f.order_id AND o.project_id=f.project_id "
                "JOIN digital_assets a ON a.id=f.asset_id AND a.project_id=f.project_id "
                "WHERE f.project_id=? AND f.order_id=?",
                (project_id,order_id),
            ).fetchone()
        if not row:
            return None
        # Pre-migration licenses have no stored dispatch fingerprint; they are visible but not auto-resolved.
        if row["idempotency_key"] is None or row["request_hash"] is None:
            return None
        if (
            row["idempotency_key"]!=key or row["request_hash"]!=digest
            or row["sku"]!=row["asset_sku"]
        ):
            raise ValueError("Local digital fulfillment exists but does not exactly match the persisted intent")
        return {
            "status":"digital_license_issued",
            "fulfillment_id":row["id"],
            "project_id":project_id,
            "order_id":order_id,
            "idempotency_key":key,
            "payload_hash":digest,
            "asset_sha256":row["sha256"],
            "reconciled":True,
        }

    def digital_download_token(self, fulfillment_id, secret):
        if not secret or len(str(secret))<32:
            raise RuntimeError("Digital download signing secret is not configured")
        with self.db() as db:
            row=db.execute(
                "SELECT order_id,token_hash FROM digital_fulfillments WHERE id=?",(fulfillment_id,)
            ).fetchone()
        if not row:
            raise ValueError("Digital fulfillment not found")
        token=hmac.new(
            str(secret).encode(),(fulfillment_id+":"+row["order_id"]).encode(),hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest(hashlib.sha256(token.encode()).hexdigest(),row["token_hash"]):
            raise PermissionError("Digital download signing secret does not match the issued license")
        return token

    def resolve_digital_download(self, token, secret, consume=False):
        if not token or len(str(token))!=64 or not secret or len(str(secret))<32:
            raise PermissionError("Digital download token is invalid")
        token_hash=hashlib.sha256(str(token).encode()).hexdigest()
        with self.db() as db:
            row=db.execute("""
                SELECT f.*,a.file_path,a.file_name,a.sha256,a.size_bytes
                FROM digital_fulfillments f JOIN digital_assets a ON a.id=f.asset_id
                WHERE f.token_hash=?
            """,(token_hash,)).fetchone()
            if not row:
                raise PermissionError("Digital download token is invalid")
            expected=hmac.new(
                str(secret).encode(),(row["id"]+":"+row["order_id"]).encode(),hashlib.sha256
            ).hexdigest()
            if not hmac.compare_digest(expected,str(token)):
                raise PermissionError("Digital download token is invalid")
            if row["expires_at"]<=_now() or row["downloads_remaining"]<1:
                raise PermissionError("Digital download token has expired or reached its download limit")
            result=dict(row)
            if consume:
                cursor=db.execute(
                    "UPDATE digital_fulfillments SET downloads_remaining=downloads_remaining-1 "
                    "WHERE id=? AND downloads_remaining>0",(row["id"],),
                )
                if cursor.rowcount!=1:
                    raise PermissionError("Digital download limit has been reached")
                event_hash=hashlib.sha256((row["id"]+":"+str(row["downloads_remaining"])).encode()).hexdigest()
                db.execute("INSERT INTO digital_download_events VALUES(?,?,?,?)",(
                    str(uuid.uuid4()),row["id"],event_hash,_now(),
                ))
                result["downloads_remaining"]=row["downloads_remaining"]-1
        return result

    def record_checkout_session(self, project_id, order_id, provider_session_id,
                                checkout_url, idempotency_key, response_hash):
        with self.db() as db:
            order=db.execute(
                "SELECT id FROM commerce_orders WHERE id=? AND project_id=?",
                (order_id,project_id),
            ).fetchone()
            if not order:
                raise ValueError("Checkout session order does not belong to the project")
            existing=db.execute(
                "SELECT * FROM commerce_checkout_sessions WHERE project_id=? AND idempotency_key=?",
                (project_id,idempotency_key),
            ).fetchone()
            if existing:
                if existing["order_id"]!=order_id or existing["response_hash"]!=response_hash:
                    raise ValueError("Checkout idempotency key conflicts with an existing session")
                return dict(existing)
            session_id=str(uuid.uuid4())
            db.execute("INSERT INTO commerce_checkout_sessions VALUES(?,?,?,?,?,?,?,?)", (
                session_id,project_id,order_id,provider_session_id,checkout_url,
                idempotency_key,response_hash,_now(),
            ))
        return self.checkout_session(order_id)

    def checkout_session(self, order_id):
        with self.db() as db:
            row=db.execute(
                "SELECT * FROM commerce_checkout_sessions WHERE order_id=?",
                (order_id,),
            ).fetchone()
        return dict(row) if row else None

    def order_transitions(self, order_id):
        with self.db() as db:
            rows=db.execute(
                "SELECT * FROM commerce_order_transitions WHERE order_id=? ORDER BY transitioned_at,id",
                (order_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def begin_fulfillment_intent(self, project_id, order_id, component, idempotency_key, payload):
        component=str(component or "").strip()
        key=str(idempotency_key or "").strip()
        if not project_id or not order_id or not component or not key or len(key)>256:
            raise ValueError("Project, order, fulfillment component and stable idempotency key are required")
        digest=hashlib.sha256(json.dumps(
            payload,sort_keys=True,separators=(",",":"),default=str
        ).encode()).hexdigest()
        stamp=_now()
        with self.db() as db:
            order=db.execute(
                "SELECT 1 FROM commerce_orders WHERE id=? AND project_id=?",
                (order_id,project_id),
            ).fetchone()
            if not order:
                raise ValueError("Fulfillment order does not belong to this project")
            existing=db.execute(
                "SELECT * FROM commerce_fulfillment_intents WHERE project_id=? AND order_id=? AND component=?",
                (project_id,order_id,component),
            ).fetchone()
            if existing:
                if existing["idempotency_key"]!=key or existing["payload_hash"]!=digest:
                    raise ValueError("Fulfillment retry conflicts with the original component payload or idempotency key")
                if existing["status"]=="accepted":
                    return {"status":"accepted","result":json.loads(existing["result_json"])}
                raise RuntimeError("Fulfillment outcome is unresolved or rejected; reconcile the provider before any retry")
            key_owner=db.execute(
                "SELECT order_id,component FROM commerce_fulfillment_intents WHERE project_id=? AND idempotency_key=?",
                (project_id,key),
            ).fetchone()
            if key_owner:
                raise ValueError("Fulfillment idempotency key is already assigned to another order component")
            db.execute(
                "INSERT INTO commerce_fulfillment_intents VALUES(?,?,?,?,?,'dispatching',NULL,?,?)",
                (project_id,order_id,component,key,digest,stamp,stamp),
            )
        return {"status":"dispatching","result":None}

    def complete_fulfillment_intent(self, project_id, order_id, component, result):
        result_json=json.dumps(result,sort_keys=True,separators=(",",":"),default=str)
        with self.db() as db:
            cursor=db.execute(
                "UPDATE commerce_fulfillment_intents SET status='accepted',result_json=?,updated_at=? "
                "WHERE project_id=? AND order_id=? AND component=? AND status='dispatching'",
                (result_json,_now(),project_id,order_id,component),
            )
            if cursor.rowcount!=1:
                row=db.execute(
                    "SELECT status,result_json FROM commerce_fulfillment_intents "
                    "WHERE project_id=? AND order_id=? AND component=?",
                    (project_id,order_id,component),
                ).fetchone()
                if not row or row["status"]!="accepted" or row["result_json"]!=result_json:
                    raise RuntimeError("Fulfillment intent could not be safely finalized")
        return {"status":"accepted","result":result}

    def reject_fulfillment_intent(self, project_id, order_id, component):
        with self.db() as db:
            db.execute(
                "UPDATE commerce_fulfillment_intents SET status='rejected',updated_at=? "
                "WHERE project_id=? AND order_id=? AND component=? AND status='dispatching'",
                (_now(),project_id,order_id,component),
            )

    def get_fulfillment_intent(self, project_id, order_id, component):
        with self.db() as db:
            row=db.execute(
                "SELECT project_id,order_id,component,idempotency_key,payload_hash,status,"
                "result_json,created_at,updated_at FROM commerce_fulfillment_intents "
                "WHERE project_id=? AND order_id=? AND component=?",
                (project_id,order_id,component),
            ).fetchone()
        return dict(row) if row else None

    def fulfillment_intents(self, project_id=None, unresolved_only=False, limit=100):
        limit=max(1,min(int(limit),500))
        clauses=[]; args=[]
        if project_id:
            clauses.append("project_id=?"); args.append(project_id)
        if unresolved_only:
            clauses.append("status='dispatching'")
        where=(" WHERE "+" AND ".join(clauses)) if clauses else ""
        with self.db() as db:
            rows=db.execute(
                "SELECT project_id,order_id,component,idempotency_key,payload_hash,status,created_at,updated_at "
                "FROM commerce_fulfillment_intents"+where+" ORDER BY updated_at DESC LIMIT ?",
                (*args,limit),
            ).fetchall()
        return [dict(row) for row in rows]

    def has_local_fulfillment_started(self, project_id, order_id):
        with self.db() as db:
            row=db.execute(
                "SELECT 1 FROM commerce_events WHERE project_id=? AND order_id=? "
                "AND event_type='supplier_purchase_order.dispatched' LIMIT 1",
                (project_id,order_id),
            ).fetchone()
        return bool(row)

    def record_local_fulfillment_started(self, project_id, order_id, idempotency_key, provider_result):
        event_id="supplier-po:"+order_id
        source_hash=hashlib.sha256(json.dumps(provider_result,sort_keys=True,default=str).encode()).hexdigest()
        with self.db() as db:
            existing=db.execute(
                "SELECT id FROM commerce_events WHERE project_id=? AND provider_event_id=?",
                (project_id,event_id),
            ).fetchone()
            order=db.execute(
                "SELECT state FROM commerce_orders WHERE id=? AND project_id=?",
                (order_id,project_id),
            ).fetchone()
            if not order:
                raise ValueError("Supplier purchase order does not match this project")
            if existing:
                return {"status":"already_dispatched","event_id":event_id,"source_hash":source_hash}
            current=order["state"]
            if current not in ("paid","fulfilling"):
                raise ValueError("Supplier purchase order requires a paid or fulfilling order")
            db.execute("INSERT INTO commerce_events VALUES(?,?,?,?,?,?,?,?,?)",(
                str(uuid.uuid4()),project_id,order_id,event_id,
                "supplier_purchase_order.dispatched","fulfilling",source_hash,"action_gateway",_now(),
            ))
            if current=="paid":
                db.execute("INSERT INTO commerce_order_transitions VALUES(?,?,?,?,?,?,?,?)",(
                    str(uuid.uuid4()),project_id,order_id,"paid","fulfilling",
                    event_id,source_hash,_now(),
                ))
                db.execute("UPDATE commerce_orders SET state='fulfilling',updated_at=? WHERE id=?",
                           (_now(),order_id))
        return {"status":"fulfilling","event_id":event_id,"source_hash":source_hash}

    def record_local_digital_fulfillment(self, project_id, order_id, fulfillment_id):
        event_id="digital-fulfillment:"+fulfillment_id
        source_hash=hashlib.sha256(event_id.encode()).hexdigest()
        with self.db() as db:
            existing=db.execute(
                "SELECT id FROM commerce_events WHERE project_id=? AND provider_event_id=?",
                (project_id,event_id),
            ).fetchone()
            order=db.execute(
                "SELECT state,fulfillment_kind FROM commerce_orders WHERE id=? AND project_id=?",
                (order_id,project_id),
            ).fetchone()
            if not order:
                raise ValueError("Digital fulfillment order not found in this project")
            if existing:
                return {"status":"already_issued","event_id":event_id,"source_hash":source_hash}
            current=order["state"]
            if order["fulfillment_kind"]=="hybrid":
                physical_complete=db.execute(
                    "SELECT 1 FROM commerce_events WHERE project_id=? AND order_id=? "
                    "AND event_type='fulfillment.completed' LIMIT 1",(project_id,order_id),
                ).fetchone()
                path=["fulfilling","fulfilled"] if current=="paid" and physical_complete else (
                    ["fulfilling"] if current=="paid" else
                    ["fulfilled"] if current=="fulfilling" and physical_complete else []
                )
                final_state=path[-1] if path else current
                event_target="fulfilled" if final_state=="fulfilled" else "fulfilling"
            else:
                path=["fulfilling","fulfilled"] if current=="paid" else ["fulfilled"] if current=="fulfilling" else []
                final_state=path[-1] if path else current
                event_target="fulfilled"
            if current not in ("paid","fulfilling","fulfilled"):
                raise ValueError("Digital fulfillment requires a paid or fulfilling order")
            db.execute("INSERT INTO commerce_events VALUES(?,?,?,?,?,?,?,?,?)",(
                str(uuid.uuid4()),project_id,order_id,event_id,
                "digital_fulfillment.completed",event_target,source_hash,"action_gateway",_now(),
            ))
            previous=current
            for next_state in path:
                if next_state not in ORDER_TRANSITIONS[previous]:
                    raise ValueError("Invalid digital fulfillment state transition")
                db.execute("INSERT INTO commerce_order_transitions VALUES(?,?,?,?,?,?,?,?)",(
                    str(uuid.uuid4()),project_id,order_id,previous,next_state,
                    event_id,source_hash,_now(),
                ))
                previous=next_state
            if path:
                db.execute("UPDATE commerce_orders SET state=?,updated_at=? WHERE id=?",
                           (final_state,_now(),order_id))
        return {"status":"fulfilled" if final_state=="fulfilled" else "digital_component_issued",
                "event_id":event_id,"source_hash":source_hash}

    def apply_verified_event(self, *, project_id, order_id, provider_event_id,
                             event_type, target_state, source_hash, verification_method):
        with self.db() as db:
            order = db.execute(
                "SELECT * FROM commerce_orders WHERE id=? AND project_id=?",
                (order_id, project_id),
            ).fetchone()
            if not order:
                raise ValueError("Order does not exist in the verified project workspace")
            existing = db.execute(
                "SELECT id,order_id,source_hash FROM commerce_events WHERE project_id=? AND provider_event_id=?",
                (project_id, provider_event_id),
            ).fetchone()
            if existing:
                if existing["order_id"] != order_id or existing["source_hash"] != source_hash:
                    raise ValueError("Provider event ID was replayed with conflicting order or payload provenance")
                return {"status": "duplicate", "order": dict(order)}
            if target_state=="fulfilled" and event_type=="fulfillment.completed" and order["fulfillment_kind"]=="hybrid":
                digital=db.execute(
                    "SELECT 1 FROM digital_fulfillments WHERE order_id=? LIMIT 1",(order_id,)
                ).fetchone()
                if not digital:
                    target_state="fulfilling"
            transition_path=[]
            current_state=order["state"]
            if target_state:
                if target_state==current_state:
                    transition_path=[]
                elif current_state=="created" and target_state=="paid" and event_type in (
                    "payment_intent.succeeded","checkout.session.completed"
                ):
                    transition_path=["authorized","paid"]
                elif current_state=="paid" and target_state=="fulfilled" and event_type=="fulfillment.completed":
                    transition_path=["fulfilling","fulfilled"]
                else:
                    transition_path=[target_state]
                for next_state in transition_path:
                    if next_state not in ORDER_TRANSITIONS[current_state]:
                        raise ValueError("Invalid order transition: " + current_state + " -> " + next_state)
                    current_state=next_state
            db.execute("INSERT INTO commerce_events VALUES(?,?,?,?,?,?,?,?,?)", (
                str(uuid.uuid4()), project_id, order_id, provider_event_id,
                event_type, target_state, source_hash, verification_method, _now(),
            ))
            previous_state=order["state"]
            for next_state in transition_path:
                db.execute("INSERT INTO commerce_order_transitions VALUES(?,?,?,?,?,?,?,?)", (
                    str(uuid.uuid4()),project_id,order_id,previous_state,next_state,
                    provider_event_id,source_hash,_now(),
                ))
                previous_state=next_state
            if transition_path:
                db.execute("UPDATE commerce_orders SET state=?,updated_at=? WHERE id=? AND state=?",
                           (transition_path[-1], _now(), order_id, order["state"]))
        return {"status": "processed", "order": self.get_order(order_id)}

    def list_orders(self, project_id):
        with self.db() as db:
            rows = db.execute(
                "SELECT * FROM commerce_orders WHERE project_id=? ORDER BY created_at DESC",
                (project_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def operating_summary(self, project_id):
        """Summarize the order pipeline without treating checkout totals as recognized revenue."""
        with self.db() as db:
            rows=db.execute("""
                SELECT state,COUNT(*) AS order_count,
                       COALESCE(SUM(amount_minor),0) AS amount_minor
                FROM commerce_orders
                WHERE project_id=? AND currency='USD'
                GROUP BY state
            """,(project_id,)).fetchall()
            supply=db.execute("""
                SELECT COUNT(*) AS quoted_orders,
                       COALESCE(SUM(s.total_cost_minor),0) AS supplier_commitment_minor
                FROM commerce_order_supply s
                JOIN commerce_orders o ON o.id=s.order_id AND o.project_id=s.project_id
                WHERE s.project_id=?
            """,(project_id,)).fetchone()
            event_count=db.execute("""
                SELECT COUNT(*) FROM commerce_events
                WHERE project_id=? AND verification_method IN
                    ('stripe_hmac_sha256','provider_receipt_hmac_sha256')
            """,(project_id,)).fetchone()[0]
        by_state={row["state"]:dict(row) for row in rows}
        def count(state):
            return int(by_state.get(state,{}).get("order_count",0))
        def amount(state):
            return round(int(by_state.get(state,{}).get("amount_minor",0))/100,2)
        total=sum(int(row["order_count"]) for row in rows)
        provider_confirmed=sum(count(state) for state in
                               ("authorized","paid","fulfilling","fulfilled","refunded","disputed"))
        return {
            "project_id":project_id,
            "currency":"USD",
            "status":"order_pipeline_observed" if total else "no_orders",
            "total_orders":total,
            "provider_confirmed_orders":provider_confirmed,
            "created_orders":count("created"),
            "authorized_orders":count("authorized"),
            "paid_not_fulfilling_orders":count("paid"),
            "fulfilling_orders":count("fulfilling"),
            "fulfilled_orders":count("fulfilled"),
            "refunded_orders":count("refunded"),
            "disputed_orders":count("disputed"),
            "paid_not_fulfilling_value":amount("paid"),
            "fulfilling_value":amount("fulfilling"),
            "fulfilled_order_value":amount("fulfilled"),
            "refunded_order_value":amount("refunded"),
            "disputed_order_value":amount("disputed"),
            "supplier_quoted_orders":int(supply["quoted_orders"]),
            "verified_supplier_quote_commitment":round(int(supply["supplier_commitment_minor"])/100,2),
            "verified_provider_event_count":int(event_count),
            "interpretation":"Order-state values are pipeline indicators, not recognized revenue or profit. Use the reconciled ledger for revenue, refunds, expenses, fees, cash and net profit."
        }

    def record_provider_receipt_event(self, project_id, provider_event_id, source_hash):
        with self.db() as db:
            existing = db.execute(
                "SELECT source_hash,event_type FROM commerce_events WHERE project_id=? AND provider_event_id=?",
                (project_id,provider_event_id),
            ).fetchone()
            if existing:
                if existing["source_hash"] != source_hash or existing["event_type"] != "provider.receipt":
                    raise ValueError("Provider receipt event ID was replayed with conflicting content")
                return {"status":"duplicate"}
            db.execute("INSERT INTO commerce_events VALUES(?,?,?,?,?,?,?,?,?)", (
                str(uuid.uuid4()),project_id,"receipt:"+provider_event_id,provider_event_id,
                "provider.receipt",None,source_hash,"provider_receipt_hmac_sha256",_now(),
            ))
        return {"status":"processed"}


class CommerceService:
    def __init__(self, database_path, action_gateway=None, ledger=None,
                 stripe_secret=None, fulfillment_secret=None, store=None, crm=None, demand=None,
                 digital_asset_root=None, digital_license_secret=None):
        import os
        self.repository = CommerceRepository(database_path)
        self.ledger = ledger or LedgerRepository(database_path)
        self.action_gateway = action_gateway
        self.store = store
        self.crm = crm
        self.demand = demand
        self.digital_asset_root=Path(digital_asset_root or os.getenv("ARCHITECT_DIGITAL_ASSET_ROOT","assets/digital")).resolve()
        self.digital_license_secret=digital_license_secret or os.getenv("ARCHITECT_DIGITAL_LICENSE_SECRET","")
        self.stripe_secret = stripe_secret if stripe_secret is not None else os.getenv("ARCHITECT_STRIPE_WEBHOOK_SECRET", "")
        self.fulfillment_secret = fulfillment_secret if fulfillment_secret is not None else os.getenv("ARCHITECT_FULFILLMENT_WEBHOOK_SECRET", "")
        self.provider_receipt_secret = os.getenv("ARCHITECT_PROVIDER_RECEIPT_SECRET", self.fulfillment_secret)

    def create_order(self, **kwargs):
        if self.store and not self.store.project(kwargs.get("project_id")):
            raise ValueError("Project not found")
        supplier_quote_id=kwargs.pop("supplier_quote_id",None)
        quantity=kwargs.pop("quantity",1)
        fulfillment_kind=kwargs.get("fulfillment_kind","digital")
        if fulfillment_kind=="hybrid" and not self.repository.digital_asset_for_sku(
            kwargs["project_id"],kwargs.get("sku")
        ):
            raise ValueError("Hybrid orders require a registered digital asset for the SKU")
        if fulfillment_kind in ("physical","hybrid"):
            if not supplier_quote_id:
                raise ValueError("Physical/hybrid orders require an owner-verified supplier quote")
            self.repository.validate_supplier_quote_for_order(
                kwargs["project_id"],supplier_quote_id,quantity,kwargs.get("currency"))
        elif supplier_quote_id:
            raise ValueError("Digital-only orders do not accept supplier purchase quotes")
        order=self.repository.create_order(**kwargs)
        if supplier_quote_id:
            self.repository.attach_supplier_quote_to_order(
                order["project_id"],order["id"],supplier_quote_id,quantity)
        return order

    def create_checkout_session(self, project_id, approval_id, *,
                                order_reference, amount_minor, currency, customer_ref,
                                sku, product_name, success_url, cancel_url,
                                idempotency_key, fulfillment_kind="digital",
                                stripe_customer_id=None, experiment_id=None,
                                supplier_quote_id=None, quantity=1):
        if not self.action_gateway:
            raise RuntimeError("Checkout creation requires ActionGateway")
        for value,name in ((success_url,"success_url"),(cancel_url,"cancel_url")):
            parsed=urlparse(str(value or ""))
            if parsed.scheme!="https" or not parsed.hostname or parsed.username or parsed.password or parsed.port not in (None,443):
                raise ValueError(name+" must be a public HTTPS URL")
        if "{CHECKOUT_SESSION_ID}" not in success_url:
            raise ValueError("success_url must include Stripe's CHECKOUT_SESSION_ID placeholder")
        if not idempotency_key or len(str(idempotency_key))>200:
            raise ValueError("A stable checkout idempotency key is required")
        if fulfillment_kind in ("digital","hybrid") and not self.repository.digital_asset_for_sku(project_id,sku):
            raise ValueError("Checkout requires a registered, integrity-verified digital asset for the SKU")
        for value in (success_url,cancel_url):
            SourceVerifier._validate_url(value)
        experiment=None
        if experiment_id:
            experiment=self.demand.get_experiment(experiment_id) if self.demand else None
            if not experiment or experiment["project_id"]!=project_id:
                raise ValueError("Checkout experiment must belong to the same project workspace")
        order=self.create_order(
            project_id=project_id,order_reference=order_reference,
            amount_minor=amount_minor,currency=currency,customer_ref=customer_ref,
            sku=sku,fulfillment_kind=fulfillment_kind,
            supplier_quote_id=supplier_quote_id,quantity=quantity,
        )
        metadata={"project_id":project_id,"order_id":order["id"]}
        if experiment_id:
            metadata["experiment_id"]=experiment_id
        line_item={
            "price_data":{
                "currency":order["currency"].lower(),
                "unit_amount":order["amount_minor"],
                "product_data":{"name":str(product_name or sku)[:200]},
            },
            "quantity":1,
        }
        payload={
            "api_path":"v1/checkout/sessions","operation":"create_checkout_session",
            "mode":"payment","success_url":success_url,"cancel_url":cancel_url,
            "line_items":[line_item],"metadata":metadata,
            "payment_intent_data":{"metadata":metadata},
            "idempotency_key":idempotency_key,
            "approved_cost_amount":0,"approved_cost_currency":"USD",
        }
        if stripe_customer_id:
            payload["customer"]=stripe_customer_id
        result=self.action_gateway.execute(
            project_id,"create_checkout_session",approval_id,payload
        )
        if not isinstance(result,dict) or not result.get("id") or not result.get("url"):
            raise RuntimeError("Stripe provider did not return a checkout session ID and URL")
        response_hash=hashlib.sha256(
            json.dumps(result,sort_keys=True,separators=(",",":"),default=str).encode()
        ).hexdigest()
        session=self.repository.record_checkout_session(
            project_id,order["id"],str(result["id"]),str(result["url"]),
            idempotency_key,response_hash,
        )
        return {"order":order,"checkout_session":session,"provider_result":result}

    def _finalize_digital_license(self, project_id, order, result):
        order_id=order["id"]
        transition=self.repository.record_local_digital_fulfillment(
            project_id,order_id,result["fulfillment_id"])
        result["download_url"]="/api/digital-download/"+self.repository.digital_download_token(
            result["fulfillment_id"],self.digital_license_secret)
        result["order"]=self.repository.get_order(order_id)
        if self.store:
            self.store.record_learning(
                scope="project",project_id=project_id,event_type="success",
                trigger="Digital license fulfillment completed",
                action_taken="Issued a signed, expiring download license through ActionGateway",
                observed_result="Fulfillment "+result["fulfillment_id"]+" recorded; order state "+result["order"]["state"],
                lesson="Digital fulfillment was completed and recorded; monitor actual download and refund outcomes separately.",
                evidence_ref=transition["event_id"],evidence_class="verified_fact",
            )
        result["customer_notification"]="owner_delivery_required"
        if self.crm:
            contact=self.crm.repository.contact_for_provider_contact_id(
                project_id,order["customer_ref"])
            from .config import SETTINGS
            if contact and SETTINGS.policy_autonomy_enabled and "send_transactional_email" in SETTINGS.policy_allowed_actions:
                try:
                    self.crm.send_message(
                        project_id,contact["id"],"transactional","digital_delivery",
                        {"download_url":result["download_url"],"sku":order["sku"]},
                        None,"digital-delivery:"+result["fulfillment_id"],
                    )
                    result["customer_notification"]="sent"
                except Exception:
                    result["customer_notification"]="blocked_by_consent_budget_or_action_policy"
        return result

    def _execute_fulfillment_component(self, project_id, order_id, component,
                                       action_name, approval_id, payload):
        intent=self.repository.begin_fulfillment_intent(
            project_id,order_id,component,payload.get("idempotency_key"),payload)
        if intent["status"]=="accepted":
            return intent["result"]
        result=self.action_gateway.execute(project_id,action_name,approval_id,payload)
        valid_reference = (
            bool(str(result.get("fulfillment_id") or "").strip())
            if component=="digital" and isinstance(result,dict)
            else bool(str(result.get("purchase_order_id") or result.get("id") or "").strip())
            if component=="physical" and isinstance(result,dict)
            else False
        )
        if (not isinstance(result,dict) or result.get("status") in (
            "failed","error","rejected","not_configured"
        ) or not valid_reference):
            self.repository.reject_fulfillment_intent(project_id,order_id,component)
            raise RuntimeError("Fulfillment provider response lacked explicit acceptance and a stable fulfillment reference")
        self.repository.complete_fulfillment_intent(project_id,order_id,component,result)
        return result

    def reconcile_fulfillment_intent(self, project_id, order_id, component, provider):
        """Resolve a dispatching intent only from the adapter's exact independent lookup."""
        if component!="digital":
            raise ValueError("Only local digital fulfillment has an exact reconciliation contract")
        if len(self.digital_license_secret)<32:
            raise RuntimeError("Digital license signing secret must be configured before fulfillment recovery")
        intent=self.repository.get_fulfillment_intent(project_id,order_id,component)
        if not intent:
            raise ValueError("Fulfillment intent not found in this project")
        if intent["status"]!="dispatching":
            return {"status":intent["status"]}
        evidence=provider.reconcile(intent)
        if evidence is None:
            return {"status":"unresolved","reason":"No exact local resource match was found; no retry or new dispatch was attempted."}
        if (
            not isinstance(evidence,dict)
            or evidence.get("status")!="digital_license_issued"
            or evidence.get("project_id")!=project_id
            or evidence.get("order_id")!=order_id
            or evidence.get("idempotency_key")!=intent["idempotency_key"]
            or evidence.get("payload_hash")!=intent["payload_hash"]
            or not evidence.get("fulfillment_id")
            or evidence.get("reconciled") is not True
        ):
            raise RuntimeError("Reconciliation adapter returned evidence that did not exactly match the persisted intent")
        accepted={"status":"digital_license_issued","fulfillment_id":evidence["fulfillment_id"]}
        self.repository.complete_fulfillment_intent(project_id,order_id,component,accepted)
        transition=self.repository.record_local_digital_fulfillment(
            project_id,order_id,evidence["fulfillment_id"])
        accepted["download_url"]="/api/digital-download/"+self.repository.digital_download_token(
            evidence["fulfillment_id"],self.digital_license_secret)
        accepted["order"]=self.repository.get_order(order_id)
        accepted["reconciliation"]={
            "status":"verified_local_match",
            "asset_sha256":evidence.get("asset_sha256"),
            "fulfillment_event_id":transition.get("event_id"),
        }
        accepted["customer_notification"]="owner_delivery_required"
        return {"status":"reconciled","result":accepted}

    def dispatch_fulfillment(self, project_id, approval_id, order_id, idempotency_key,
                             digital_approval_id=None):
        order=self.repository.get_order(order_id)
        if not order or order["project_id"]!=project_id:
            raise ValueError("Order not found in this project")
        if not self.action_gateway:
            raise RuntimeError("Fulfillment requires ActionGateway")
        kind=order["fulfillment_kind"]
        if kind=="digital":
            if order["state"] not in ("paid","fulfilled"):
                raise ValueError("Only paid digital orders may be fulfilled")
            payload={
                "project_id":project_id,"order_id":order_id,"sku":order["sku"],
                "fulfillment_kind":kind,"idempotency_key":idempotency_key,
                "approved_cost_amount":0,"approved_cost_currency":"USD",
            }
            result=self._execute_fulfillment_component(
                project_id,order_id,"digital","fulfill_digital",approval_id,payload)
            if isinstance(result,dict) and result.get("status")=="digital_license_issued":
                return self._finalize_digital_license(project_id,order,result)
            return result

        if kind not in ("physical","hybrid"):
            raise ValueError("Unsupported fulfillment kind")
        if order["state"] not in ("paid","fulfilling"):
            raise ValueError("Physical/hybrid fulfillment requires a paid order")
        supply=self.repository.supplier_quote_for_order(order_id)
        if not supply:
            raise ValueError("Physical/hybrid fulfillment requires a verified supplier quote linked to the order")
        physical_result={"status":"already_dispatched"}
        if not self.repository.has_local_fulfillment_started(project_id,order_id):
            physical_payload={
                "project_id":project_id,"order_id":order_id,"sku":order["sku"],
                "fulfillment_kind":kind,"supplier_quote_id":supply["supplier_quote_id"],
                "supplier_name":supply["supplier_name"],"supplier_domain":supply["supplier_domain"],
                "quantity":supply["quantity"],"unit_cost_minor":supply["unit_cost_minor"],
                "purchase_order_total_minor":supply["total_cost_minor"],
                "lead_time_days":supply["lead_time_days"],"sla":supply["sla"],
                "quote_source_hash":supply["source_hash"],"currency":supply["currency"],
                "idempotency_key":"supplier-po:"+order_id,
                "approved_cost_amount":float(Decimal(supply["total_cost_minor"])/Decimal("100")),
                "approved_cost_currency":supply["currency"],
            }
            physical_result=self._execute_fulfillment_component(
                project_id,order_id,"physical","supplier_purchase_order",approval_id,physical_payload)
            self.repository.record_local_fulfillment_started(
                project_id,order_id,physical_payload["idempotency_key"],physical_result)
        if kind=="physical":
            physical_result["order"]=self.repository.get_order(order_id)
            return physical_result

        digital_payload={
            "project_id":project_id,"order_id":order_id,"sku":order["sku"],
            "fulfillment_kind":"hybrid","idempotency_key":str(idempotency_key)+":digital",
            "approved_cost_amount":0,"approved_cost_currency":"USD",
        }
        try:
            digital_result=self._execute_fulfillment_component(
                project_id,order_id,"digital","fulfill_digital",digital_approval_id,digital_payload)
        except Exception:
            return {"status":"partial_fulfillment","physical":physical_result,
                    "digital_status":"blocked_by_approval_budget_or_policy",
                    "order":self.repository.get_order(order_id)}
        if isinstance(digital_result,dict) and digital_result.get("status")=="digital_license_issued":
            digital_result=self._finalize_digital_license(project_id,order,digital_result)
            return {"status":"hybrid_fulfillment_started","physical":physical_result,
                    "digital":digital_result,"download_url":digital_result["download_url"],
                    "order":self.repository.get_order(order_id)}
        return {"status":"partial_fulfillment","physical":physical_result,
                "digital_status":"provider_did_not_issue_license",
                "order":self.repository.get_order(order_id)}

    def register_digital_asset(self, project_id, sku, asset_path, max_downloads=3):
        candidate=Path(asset_path)
        if not candidate.is_absolute():
            candidate=self.digital_asset_root/candidate
        path=candidate.resolve()
        if not path.is_relative_to(self.digital_asset_root):
            raise ValueError("Digital asset path must remain inside ARCHITECT_DIGITAL_ASSET_ROOT")
        if not path.is_file():
            raise ValueError("Digital asset file does not exist")
        size=path.stat().st_size
        if size<1 or size>100*1024*1024:
            raise ValueError("Digital asset must be between 1 byte and 100 MB")
        digest=hashlib.sha256(path.read_bytes()).hexdigest()
        return self.repository.register_digital_asset(
            project_id,sku,str(path),path.name,digest,size,max_downloads)

    def download_digital_asset(self, token):
        if not self.digital_license_secret:
            raise PermissionError("Digital download signing is not configured")
        record=self.repository.resolve_digital_download(
            token,self.digital_license_secret,consume=False)
        path=Path(record["file_path"]).resolve()
        if not path.is_relative_to(self.digital_asset_root) or not path.is_file():
            raise PermissionError("Digital asset is unavailable")
        content=path.read_bytes()
        if len(content)!=record["size_bytes"] or hashlib.sha256(content).hexdigest()!=record["sha256"]:
            raise PermissionError("Digital asset integrity verification failed")
        self.repository.resolve_digital_download(
            token,self.digital_license_secret,consume=True)
        return content,record["file_name"]

    def _process_event(self, event, source_hash, verification_method):
        event_id = str(event.get("id") or "").strip()
        event_type = str(event.get("type") or "").strip()
        obj = (event.get("data") or {}).get("object") or event.get("object") or {}
        metadata = obj.get("metadata") or {}
        project_id = str(metadata.get("project_id") or event.get("project_id") or "").strip()
        order_id = str(metadata.get("order_id") or event.get("order_id") or "").strip()
        if event_type == "provider.receipt" and not order_id:
            order_id = "receipt:" + event_id
        if not all((event_id, event_type, project_id, order_id)):
            raise ValueError("Verified webhook must identify provider event, project and order or receipt")
        if self.store and not self.store.project(project_id):
            raise ValueError("Webhook project does not exist")
        mapping = {
            "payment_intent.amount_capturable_updated": ("authorized", None),
            "order.authorized": ("authorized", None),
            "payment_intent.succeeded": ("paid", "payment_succeeded"),
            "checkout.session.completed": (
                ("paid","payment_succeeded") if obj.get("payment_status")=="paid"
                else ("authorized",None)
            ),
            "checkout.session.async_payment_succeeded": ("paid","payment_succeeded"),
            "charge.refunded": ("refunded", "refund_succeeded"),
            "charge.dispute.created": ("disputed", "dispute_opened"),
            "fulfillment.started": ("fulfilling", None),
            "fulfillment.completed": ("fulfilled", None),
            "provider.receipt": (None, "provider_receipt"),
        }
        if event_type not in mapping:
            raise ValueError("Unsupported provider webhook event type")
        target_state, ledger_type = mapping[event_type]
        order = self.repository.get_order(order_id) if ledger_type != "provider_receipt" else None
        if ledger_type != "provider_receipt" and (not order or order["project_id"] != project_id):
            raise ValueError("Order does not exist in the verified project workspace")
        verified = None
        ledger_amount = None
        refund_reconciliation = None
        if ledger_type:
            amount = obj.get("amount_minor") if ledger_type == "provider_receipt" else obj.get("amount_received", obj.get("amount_total", obj.get("amount_refunded", obj.get("amount"))))
            if not isinstance(amount, int) or isinstance(amount, bool) or amount <= 0:
                raise ValueError("Signed financial event must contain a positive integer amount in minor units")
            ledger_amount = amount
            if ledger_type == "refund_succeeded":
                prior_refunds = self.ledger.refunded_amount_minor(project_id,order_id,order["currency"])
                if amount < prior_refunds:
                    raise ValueError("Cumulative provider refund amount is older than the already reconciled refund total")
                if amount > order["amount_minor"]:
                    raise ValueError("Cumulative provider refunds cannot exceed the original order total")
                ledger_amount = amount - prior_refunds
                refund_reconciliation = {
                    "provider_cumulative_refunds_minor":amount,
                    "previously_reconciled_refunds_minor":prior_refunds,
                    "new_refund_minor":ledger_amount,
                    "remaining_refundable_minor":order["amount_minor"]-amount,
                }
                target_state = (
                    "refunded" if amount == order["amount_minor"] else order["state"]
                )
            currency = str(obj.get("currency") or (order["currency"] if order else "")).upper()
            if order and currency != order["currency"]:
                raise ValueError("Signed financial event currency does not match the order")
            if ledger_type == "payment_succeeded" and amount != order["amount_minor"]:
                raise ValueError("Payment amount does not match the full order total")
            fee = obj.get("fee_minor", 0)
            if not isinstance(fee, int) or isinstance(fee, bool) or fee < 0:
                raise ValueError("Provider fee must be a non-negative integer minor-unit amount")
            verified = VerifiedProviderEvent(
                event_id=event_id, event_type=ledger_type, project_id=project_id,
                order_id=order_id, amount_minor=ledger_amount, currency=currency,
                source_hash=source_hash, verification_method=verification_method,
                fee_minor=fee,
                expense_category=str(obj.get("expense_category") or "operating_expense"),
                attribution_campaign=str(obj.get("campaign") or ""),
            )
        if ledger_type == "provider_receipt":
            result = self.repository.record_provider_receipt_event(project_id,event_id,source_hash)
        else:
            result = self.repository.apply_verified_event(
                project_id=project_id, order_id=order_id, provider_event_id=event_id,
                event_type=event_type, target_state=target_state, source_hash=source_hash,
                verification_method=verification_method,
            )
        if refund_reconciliation is not None:
            result["refund_reconciliation"] = refund_reconciliation
        if verified:
            if ledger_amount > 0:
                ledger_result = self.ledger.post_verified_event(verified)
            else:
                ledger_result = {"status":"no_new_refund_delta","provider_event_id":event_id}
            result["ledger"] = ledger_result
            if ledger_result.get("status") == "posted" and self.crm:
                if ledger_type == "provider_receipt":
                    if verified.expense_category.startswith("ad_spend") and verified.attribution_campaign:
                        self.crm.repository.record_ad_spend_from_ledger(
                            project_id,verified.attribution_campaign,
                            ledger_result["transaction_id"],
                        )
                else:
                    order_record = self.repository.get_order(order_id)
                    customer_hash = self.crm.repository.customer_hash_for_provider_contact(
                        project_id, order_record["customer_ref"]
                    ) or hashlib.sha256(order_record["customer_ref"].encode()).hexdigest()
                    self.crm.repository.attribute_reconciled_revenue(
                        project_id, customer_hash, order_id, ledger_result["transaction_id"],
                        verified.amount_minor if ledger_type == "payment_succeeded" else -verified.amount_minor,
                        source_hash,
                    )
            if ledger_result.get("status") == "posted" and ledger_type == "payment_succeeded" and self.demand:
                experiment_id=str(metadata.get("experiment_id") or "")
                if experiment_id:
                    order_record=self.repository.get_order(order_id)
                    customer_hash=(
                        self.crm.repository.customer_hash_for_provider_contact(
                            project_id,order_record["customer_ref"]
                        ) if self.crm else None
                    ) or (
                        order_record["customer_ref"]
                        if len(order_record["customer_ref"])==64
                        else hashlib.sha256(order_record["customer_ref"].encode()).hexdigest()
                    )
                    result["demand_conversion"] = self.demand.record_verified_conversion(
                        experiment_id,event_id,"preorder_paid","verified_checkout",
                        customer_hash,source_hash,"signed_stripe_webhook",
                    )
            if ledger_result.get("status") == "posted" and self.store:
                is_revenue = ledger_type == "payment_succeeded"
                is_receipt = ledger_type == "provider_receipt"
                self.store.record_learning(
                    scope="project", project_id=project_id,
                    event_type="success" if (is_revenue or is_receipt) else "failure",
                    trigger="Signed provider webhook " + event_type,
                    action_taken="Reconciled verified provider event into the double-entry ledger",
                    observed_result=(
                        str(verified.amount_minor) + " " + verified.currency
                        + " minor units; ledger transaction " + ledger_result["transaction_id"]
                    ),
                    lesson=(
                        "A signed provider payment was reconciled as collected revenue."
                        if is_revenue else
                        "A signed provider expense receipt was reconciled into operating costs."
                        if is_receipt else
                        "A signed refund or dispute was reconciled separately from collected revenue; preserve the reason and resolution evidence before changing operating strategy."
                    ),
                    evidence_ref=ledger_result["transaction_id"],
                    evidence_class="verified_fact",
                )
        return result

    def handle_stripe_webhook(self, raw_body, signature_header):
        source_hash = verify_stripe_signature(raw_body, signature_header, self.stripe_secret)
        try:
            event = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise ValueError("Stripe webhook body must be valid JSON")
        if not isinstance(event, dict):
            raise ValueError("Stripe webhook body must be a JSON object")
        return self._process_event(event, source_hash, "stripe_hmac_sha256")

    def handle_provider_receipt_webhook(self, raw_body, signature_header):
        source_hash = verify_hmac_signature(raw_body,signature_header,self.provider_receipt_secret)
        try:
            event = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError,ValueError):
            raise ValueError("Provider receipt body must be valid JSON")
        if not isinstance(event,dict):
            raise ValueError("Provider receipt body must be a JSON object")
        event["type"] = "provider.receipt"
        return self._process_event(event,source_hash,"provider_receipt_hmac_sha256")

    def handle_fulfillment_webhook(self, raw_body, signature_header):
        source_hash = verify_hmac_signature(raw_body, signature_header, self.fulfillment_secret)
        try:
            event = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise ValueError("Fulfillment webhook body must be valid JSON")
        if not isinstance(event, dict):
            raise ValueError("Fulfillment webhook body must be a JSON object")
        event.setdefault("type", "fulfillment.completed")
        return self._process_event(event, source_hash, "fulfillment_hmac_sha256")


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
