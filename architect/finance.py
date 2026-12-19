"""Deterministic unit economics. Inputs must carry source-backed evidence references."""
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
