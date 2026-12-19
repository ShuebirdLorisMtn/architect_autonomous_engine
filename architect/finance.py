"""Deterministic unit economics. Inputs must carry source-backed evidence references."""
import hashlib
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP


def _money(value, name):
    if isinstance(value, bool) or value is None:
        raise ValueError(name + " must be a finite non-negative number")
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValueError(name + " must be a finite non-negative number")
    if not result.is_finite() or result < 0:
        raise ValueError(name + " must be a finite non-negative number")
    return result


def _round(value):
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def calculate_unit_economics(*, selling_price, variable_cost, monthly_fixed_cost,
                             customer_acquisition_cost=None, monthly_contribution_per_customer=None,
                             evidence_refs=None, target_cac_share=Decimal("1")):
    """Calculate contribution, margin, CAC ceiling, payback and break-even without model estimates."""
    refs = evidence_refs if isinstance(evidence_refs, dict) else {}
    required = ["selling_price", "variable_cost", "monthly_fixed_cost"]
    if customer_acquisition_cost is not None:
        required.append("customer_acquisition_cost")
    if monthly_contribution_per_customer is not None:
        required.append("monthly_contribution_per_customer")
    missing = [key for key in required if not str(refs.get(key, "")).strip()]
    if missing:
        raise ValueError("Verified evidence references required for: " + ", ".join(missing))
    price = _money(selling_price, "selling_price")
    cost = _money(variable_cost, "variable_cost")
    fixed = _money(monthly_fixed_cost, "monthly_fixed_cost")
    cac = _money(customer_acquisition_cost, "customer_acquisition_cost") if customer_acquisition_cost is not None else None
    share = _money(target_cac_share, "target_cac_share")
    if share > 1:
        raise ValueError("target_cac_share cannot exceed 1")
    if price <= 0:
        raise ValueError("selling_price must be greater than zero")
    contribution = price - cost
    margin_pct = (contribution / price) * Decimal("100")
    cac_ceiling = max(Decimal("0"), contribution) * share
    payback = None
    if monthly_contribution_per_customer is not None and cac is not None:
        monthly = _money(monthly_contribution_per_customer, "monthly_contribution_per_customer")
        if monthly > 0:
            payback = _round(cac / monthly)
    break_even = None
    if contribution > 0:
        break_even = int((fixed / contribution).to_integral_value(rounding="ROUND_CEILING"))
    return {
        "currency": "USD",
        "selling_price": str(_round(price)),
        "variable_cost": str(_round(cost)),
        "contribution_per_unit": str(_round(contribution)),
        "gross_margin_pct": str(_round(margin_pct)),
        "cac_ceiling": str(_round(cac_ceiling)),
        "customer_acquisition_cost": str(_round(cac)) if cac is not None else None,
        "payback_months": str(payback) if payback is not None else None,
        "break_even_units_per_month": break_even,
        "status": "economically_viable_at_unit_level" if contribution > 0 else "negative_unit_contribution",
        "evidence_refs": {key: str(refs[key]) for key in required},
        "method": "decimal_arithmetic_v1",
    }


class FinanceService:
    """Validates each financial input against immutable project-scoped source evidence."""
    def __init__(self, database_path, store):
        import sqlite3
        from pathlib import Path
        self.path = Path(database_path)
        self.store = store

    def _db(self):
        import sqlite3
        db=sqlite3.connect(self.path,timeout=30)
        db.execute("PRAGMA foreign_keys=ON")
        db.row_factory=sqlite3.Row
        return db

    @staticmethod
    def _minor(value,name):
        amount=_money(value,name)
        return int((amount*Decimal("100")).quantize(Decimal("1"),rounding=ROUND_HALF_UP))

    def _dataset_value(self, project_id, reference, value, name):
        import json
        if not isinstance(reference,dict) or not reference.get("id") or not reference.get("field"):
            raise ValueError(name+" requires a verified dataset reference with id and field")
        db=self._db()
        try:
            row=db.execute("""
                SELECT v.id,f.id AS fetch_id,f.evidence_id,f.opportunity_id,
                       f.status,f.result_json,f.fetched_at,v.content_sha256,b.project_id
                FROM evidence_claim_verifications v
                JOIN source_fetches f ON f.id=v.source_fetch_id
                JOIN venture_businesses b ON b.opportunity_id=v.opportunity_id
                WHERE v.id=? AND b.project_id=?
            """,(reference["id"],project_id)).fetchone()
            if not row or row["status"]!="reachable_dataset":
                raise ValueError(name+" evidence is not a verified structured dataset in this project")
            latest=db.execute(
                "SELECT id FROM source_fetches WHERE evidence_id=? AND opportunity_id=? "
                "ORDER BY fetched_at DESC,id DESC LIMIT 1",
                (row["evidence_id"],row["opportunity_id"]),
            ).fetchone()
            result=json.loads(row["result_json"])
            digest=str(row["content_sha256"] or "").lower()
            if not latest or latest["id"]!=row["fetch_id"] or len(digest)!=64 or any(ch not in "0123456789abcdef" for ch in digest):
                raise ValueError(name+" source provenance is incomplete")
            records=result.get("structured_records") or []
            field=reference["field"]
            values=[]
            for record in records:
                if not isinstance(record,dict) or field not in record:
                    raise ValueError(name+" source dataset is missing the mapped field")
                try:
                    parsed=Decimal(str(record[field]))
                except (InvalidOperation,ValueError):
                    raise ValueError(name+" source field is not numeric")
                if not parsed.is_finite():
                    raise ValueError(name+" source field contains non-finite values")
                values.append(parsed)
            if not values or any(item != values[0] for item in values):
                raise ValueError(name+" dataset field does not establish one consistent value")
            if values[0] != _money(value,name):
                raise ValueError(name+" value does not match the verified dataset field")
            return row["content_sha256"]
        finally:
            db.close()

    def _ledger_revenue(self, project_id, transaction_id):
        db=self._db()
        try:
            row=db.execute(
                "SELECT event_type,source_hash FROM ledger_transactions WHERE id=? AND project_id=?",
                (transaction_id,project_id),
            ).fetchone()
            if not row or row["event_type"]!="payment_succeeded":
                raise ValueError("Selling price must reference a reconciled payment ledger transaction")
            amount=db.execute("""
                SELECT COALESCE(SUM(e.credit_minor-e.debit_minor),0)
                FROM ledger_entries e JOIN ledger_accounts a ON a.id=e.account_id
                JOIN ledger_transactions t ON t.id=e.transaction_id
                WHERE t.id=? AND a.account_code='revenue'
            """,(transaction_id,)).fetchone()[0]
            return int(amount),row["source_hash"]
        finally:
            db.close()

    def _verified_quote_cost(self, project_id, quote_id):
        db=self._db()
        try:
            row=db.execute("""
                SELECT q.unit_cost,q.currency,q.source_hash
                FROM supplier_quotes q JOIN supplier_quote_verifications v ON v.quote_id=q.id
                WHERE q.id=? AND q.project_id=? ORDER BY v.created_at DESC LIMIT 1
            """,(quote_id,project_id)).fetchone()
            digest=str(row["source_hash"] or "").lower() if row else ""
            if not row or row["currency"]!="USD" or len(digest)!=64 or any(ch not in "0123456789abcdef" for ch in digest):
                raise ValueError("Variable cost must reference an owner-verified USD supplier quote with a SHA-256 source hash")
            return Decimal(row["unit_cost"]),digest
        finally:
            db.close()

    def _verified_fixed_cost(self, project_id, transaction_ids):
        ids=transaction_ids if isinstance(transaction_ids,list) else [transaction_ids]
        if not ids or any(not str(x).strip() for x in ids):
            raise ValueError("Monthly fixed cost requires one or more provider receipt ledger IDs")
        db=self._db()
        try:
            total=0
            hashes=[]
            for transaction_id in ids:
                tx=db.execute(
                    "SELECT event_type,source_hash,currency FROM ledger_transactions WHERE id=? AND project_id=?",
                    (transaction_id,project_id),
                ).fetchone()
                if not tx or tx["event_type"]!="provider_receipt" or tx["currency"]!="USD":
                    raise ValueError("Fixed costs must reference verified USD provider receipts")
                amount=db.execute("""
                    SELECT COALESCE(SUM(e.debit_minor-e.credit_minor),0)
                    FROM ledger_entries e JOIN ledger_accounts a ON a.id=e.account_id
                    WHERE e.transaction_id=? AND a.account_type='expense'
                """,(transaction_id,)).fetchone()[0]
                total+=int(amount)
                hashes.append(tx["source_hash"])
            return total,hashes
        finally:
            db.close()

    def _verified_cac(self, project_id, snapshot_id):
        import json
        db=self._db()
        try:
            row=db.execute(
                "SELECT metrics_json,evidence_hash FROM channel_metric_snapshots WHERE id=? AND project_id=?",
                (snapshot_id,project_id),
            ).fetchone()
            if not row:
                raise ValueError("CAC must reference an immutable verified channel metric snapshot")
            metrics=json.loads(row["metrics_json"])
            if metrics.get("cac_minor") is None:
                raise ValueError("Channel metric snapshot does not contain a verified CAC")
            return int(Decimal(str(metrics["cac_minor"]))),row["evidence_hash"]
        finally:
            db.close()

    def calculate_for_project(self, project_id, *, selling_price, variable_cost,
                               monthly_fixed_cost, customer_acquisition_cost=None,
                               monthly_contribution_per_customer=None,
                               evidence_refs=None, target_cac_share=Decimal("1")):
        if not self.store.project(project_id):
            raise ValueError("Finance project not found")
        refs=evidence_refs if isinstance(evidence_refs,dict) else {}
        required=("selling_price","variable_cost","monthly_fixed_cost")
        missing=[key for key in required if not refs.get(key)]
        if missing:
            raise ValueError("Verified evidence references required for: "+", ".join(missing))
        verified_hashes={}
        if isinstance(refs["selling_price"],dict):
            verified_hashes["selling_price"]=self._dataset_value(
                project_id,refs["selling_price"],selling_price,"selling_price")
        else:
            amount,digest=self._ledger_revenue(project_id,str(refs["selling_price"]))
            if amount!=self._minor(selling_price,"selling_price"):
                raise ValueError("Selling price does not match reconciled payment amount")
            verified_hashes["selling_price"]=digest
        if isinstance(refs["variable_cost"],dict):
            verified_hashes["variable_cost"]=self._dataset_value(
                project_id,refs["variable_cost"],variable_cost,"variable_cost")
        else:
            quote_cost,digest=self._verified_quote_cost(project_id,str(refs["variable_cost"]))
            if quote_cost!=_money(variable_cost,"variable_cost"):
                raise ValueError("Variable cost does not match the verified supplier quote")
            verified_hashes["variable_cost"]=digest
        fixed_minor,fixed_hashes=self._verified_fixed_cost(
            project_id,refs["monthly_fixed_cost"])
        if fixed_minor!=self._minor(monthly_fixed_cost,"monthly_fixed_cost"):
            raise ValueError("Monthly fixed cost does not match the cited provider receipts")
        verified_hashes["monthly_fixed_cost"]=hashlib.sha256("|".join(fixed_hashes).encode()).hexdigest()
        if customer_acquisition_cost is not None:
            if not refs.get("customer_acquisition_cost"):
                raise ValueError("CAC requires a verified channel metric reference")
            cac_minor,cac_hash=self._verified_cac(project_id,str(refs["customer_acquisition_cost"]))
            if cac_minor!=self._minor(customer_acquisition_cost,"customer_acquisition_cost"):
                raise ValueError("CAC does not match the verified channel metric snapshot")
            verified_hashes["customer_acquisition_cost"]=cac_hash
        if monthly_contribution_per_customer is not None:
            if not isinstance(refs.get("monthly_contribution_per_customer"),dict):
                raise ValueError("Monthly contribution per customer requires a verified dataset field mapping")
            verified_hashes["monthly_contribution_per_customer"]=self._dataset_value(
                project_id,refs["monthly_contribution_per_customer"],
                monthly_contribution_per_customer,"monthly_contribution_per_customer")
        result=calculate_unit_economics(
            selling_price=selling_price,variable_cost=variable_cost,
            monthly_fixed_cost=monthly_fixed_cost,
            customer_acquisition_cost=customer_acquisition_cost,
            monthly_contribution_per_customer=monthly_contribution_per_customer,
            evidence_refs=refs,target_cac_share=target_cac_share,
        )
        result["verified_source_hashes"]=verified_hashes
        result["verification_status"]="all_inputs_matched_to_project_scoped_verified_evidence"
        return result
