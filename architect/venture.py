"""Evidence-led venture lifecycle primitives: opportunities, right-sizing and exit readiness.

This module deliberately does not discover or invent market facts. It stores sourced
observations and produces provisional decisions from explicitly supplied evidence.
"""
from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import uuid
from datetime import datetime, timezone
from urllib.parse import urlparse
from pathlib import Path
from .domains import registrable_domain

# A successful page fetch proves only reachability. It does not verify the
# assertions attached to an evidence record and must never satisfy a build gate.
# Only structured source data with a retained provenance record can qualify here.
REACHABLE_EVIDENCE_STATUSES = {
    "reachable_api_data",
    "reachable_dataset",
}

BUILD_READINESS_REQUIREMENTS = {
    "buyer_demand": {"types": {"observation"}, "minimum": 2},
    "market_size_access": {"types": {"public_data", "observation"}, "minimum": 1},
    "unit_economics": {"types": {"quote", "financial_record", "actual_transaction"}, "minimum": 1},
    "competitive_position": {"types": {"public_data", "observation"}, "minimum": 1},
    "delivery_feasibility": {"types": {"quote", "operational_test"}, "minimum": 1},
    "legal_compliance": {"types": {"official_source", "compliance_review"}, "minimum": 1},
    "risk_and_failure_modes": {
        "types": {"counter_evidence", "public_data", "observation", "official_source"},
        "minimum": 1,
    },
    "scale_fit": {"types": {"public_data", "observation", "estimate"}, "minimum": 1},
    "transferability": {"types": {"documentation", "operational_test"}, "minimum": 1},
    "capital_and_cash": {"types": {"financial_record", "quote", "actual_transaction"}, "minimum": 1},
}


def score_bootstrap_fit(profile, capital_evidence=None, verified_evidence_ids=None):
    """Rank capital efficiency from supplied facts only; unknown inputs never become zero-cost guesses."""
    if not isinstance(profile, dict):
        profile = {}
    required = (
        "startup_capital", "monthly_burn", "time_to_first_revenue_days",
        "gross_margin_pct", "organic_acquisition", "recurring_revenue",
        "business_model",
    )
    missing = [key for key in required if key not in profile or profile[key] is None]
    verified_ids = {str(item) for item in (verified_evidence_ids or [])}
    capital_evidence = capital_evidence if isinstance(capital_evidence, dict) else {}
    evidence_missing = []
    for key in required:
        refs = capital_evidence.get(key, [])
        if isinstance(refs, str):
            refs = [refs]
        if not isinstance(refs, (list, tuple)) or not refs or not any(str(ref) in verified_ids for ref in refs):
            evidence_missing.append(key + " (owner-verified evidence required)")
    if missing or evidence_missing:
        return {
            "status": "insufficient_data", "score": None,
            "missing_inputs": missing + evidence_missing, "eligible": True,
            "note": "No ranking is issued without owner-verified source records for every capital and operating input.",
        }
    numeric = ("startup_capital", "monthly_burn", "time_to_first_revenue_days", "gross_margin_pct")
    for key in numeric:
        value = profile[key]
        if (isinstance(value, bool) or not isinstance(value, (int, float))
                or not math.isfinite(value) or value < 0):
            raise ValueError(key + " must be a finite non-negative number")
    if profile["gross_margin_pct"] > 100:
        raise ValueError("gross_margin_pct cannot exceed 100")
    if not isinstance(profile["organic_acquisition"], bool) or not isinstance(profile["recurring_revenue"], bool):
        raise ValueError("organic_acquisition and recurring_revenue must be explicit booleans")
    model = str(profile["business_model"]).strip().lower()
    if not model:
        raise ValueError("business_model is required")

    capital = profile["startup_capital"]
    burn = profile["monthly_burn"]
    days = profile["time_to_first_revenue_days"]
    margin = profile["gross_margin_pct"]
    breakdown = {
        "startup_capital": 25 if capital <= 100 else 20 if capital <= 500 else 15 if capital <= 2000 else 10 if capital <= 5000 else 0,
        "monthly_burn": 20 if burn <= 25 else 15 if burn <= 100 else 10 if burn <= 500 else 0,
        "time_to_first_revenue": 15 if days <= 14 else 12 if days <= 30 else 8 if days <= 60 else 0,
        "gross_margin": 15 if margin >= 80 else 12 if margin >= 60 else 8 if margin >= 40 else 3,
        "organic_acquisition": 10 if profile["organic_acquisition"] else 0,
        "recurring_revenue": 10 if profile["recurring_revenue"] else 0,
        "low_overhead_model": 5 if model in (
            "saas", "micro_saas", "software_enabled_service", "automation",
            "digital_service", "service",
        ) else 0,
    }
    return {
        "status": "rankable", "score": sum(breakdown.values()),
        "breakdown": breakdown, "missing_inputs": [], "eligible": True,
        "business_model": model,
        "capital_strategy": "bootstrap_first",
        "note": (
            "SaaS and low-overhead service models receive a modest sequencing preference. "
            "Physical and hybrid models remain eligible and are not rejected by model type."
        ),
    }



OPPORTUNITY_FIT_DIMENSIONS = {
    "buyer_demand": 25,
    "market_access": 10,
    "unit_economics": 20,
    "delivery_feasibility": 15,
    "competitive_advantage": 10,
    "capital_efficiency": 10,
    "transferability": 5,
    "risk_control": 5,
}


def score_opportunity_fit(profile, evidence_refs=None, verified_evidence_ids=None):
    """Produce a transparent, evidence-referenced comparison score, never build authorization.

    Dimension scores are analyst assessments (0-100), not automatically discovered facts.
    Each dimension must cite at least one independently verified evidence record.
    """
    if not isinstance(profile, dict):
        raise ValueError("opportunity_fit profile must be an object")
    refs = evidence_refs if isinstance(evidence_refs, dict) else {}
    verified = {str(value) for value in (verified_evidence_ids or [])}
    missing = []
    normalized = {}
    for dimension in OPPORTUNITY_FIT_DIMENSIONS:
        value = profile.get(dimension)
        if value is None:
            missing.append(dimension)
            continue
        if (isinstance(value, bool) or not isinstance(value, (int, float))
                or not math.isfinite(value) or not 0 <= value <= 100):
            raise ValueError(dimension + " must be a finite score from 0 to 100")
        raw_refs = refs.get(dimension, [])
        if isinstance(raw_refs, str):
            raw_refs = [raw_refs]
        if not isinstance(raw_refs, (list, tuple)):
            raw_refs = []
        accepted = sorted({str(item) for item in raw_refs if str(item) in verified})
        if not accepted:
            missing.append(dimension + " (verified evidence reference required)")
        normalized[dimension] = float(value)
    if missing:
        return {
            "status": "insufficient_data", "score": None,
            "missing_inputs": missing, "dimensions": {},
            "weights": dict(OPPORTUNITY_FIT_DIMENSIONS),
            "decision_authority": "advisory_only",
            "note": "No comparison score is issued until every dimension has an independently verified evidence reference.",
        }
    contributions = {
        name: round(normalized[name] * weight / 100, 2)
        for name, weight in OPPORTUNITY_FIT_DIMENSIONS.items()
    }
    return {
        "status": "rankable",
        "score": round(sum(contributions.values()), 2),
        "dimensions": normalized,
        "weighted_contributions": contributions,
        "weights": dict(OPPORTUNITY_FIT_DIMENSIONS),
        "missing_inputs": [],
        "decision_authority": "advisory_only",
        "note": "Analyst-scored comparison supported by verified evidence references; not proof of demand, profitability, legal clearance, or permission to build.",
    }


def evaluate_build_readiness(readiness, evidence):
    """Require source-backed evidence across every business and exit-readiness dimension."""
    readiness = readiness if isinstance(readiness, dict) else {}
    evidence_by_id = {str(item.get("id")): item for item in evidence}
    dimensions = {}
    blockers = []

    for name, requirement in BUILD_READINESS_REQUIREMENTS.items():
        entry = readiness.get(name)
        if not isinstance(entry, dict):
            blockers.append(name + ": assessment dimension is missing")
            dimensions[name] = {"status": "missing", "verified_evidence_ids": []}
            continue
        rationale = str(entry.get("rationale") or "").strip()
        raw_evidence_ids = entry.get("evidence_ids", [])
        if not isinstance(raw_evidence_ids, (list, tuple, set)):
            raw_evidence_ids = []
        evidence_ids = list(dict.fromkeys(
            str(value) for value in raw_evidence_ids if str(value).strip()
        ))
        verified = []
        invalid = []
        for evidence_id in evidence_ids:
            item = evidence_by_id.get(evidence_id)
            if not item:
                invalid.append(evidence_id + ": unknown evidence ID")
                continue
            if item.get("evidence_type") not in requirement["types"]:
                invalid.append(
                    evidence_id + ": evidence type " + str(item.get("evidence_type"))
                    + " cannot verify " + name
                )
                continue
            if item.get("latest_fetch_status") not in REACHABLE_EVIDENCE_STATUSES:
                invalid.append(evidence_id + ": source is not verified reachable")
                continue
            if item.get("claim_verification_status") != "verified_fact":
                invalid.append(evidence_id + ": claim has not been independently reviewed and verified")
                continue
            verified.append(item)

        dimension_blockers = []
        if entry.get("status") != "verified":
            dimension_blockers.append("dimension status must be verified")
        if len(rationale) < 20:
            dimension_blockers.append("a substantive evidence-based rationale is required")
        if len(verified) < requirement["minimum"]:
            dimension_blockers.append(
                "requires at least " + str(requirement["minimum"])
                + " qualifying reachable evidence record(s)"
            )
        if name == "buyer_demand":
            buyer_sources = {item.get("source_url") for item in verified if item.get("source_url")}
            if len(buyer_sources) < 2:
                dimension_blockers.append("buyer demand requires two distinct direct-observation sources")
        if name == "risk_and_failure_modes" and not any(
            item.get("evidence_type") == "counter_evidence" for item in verified
        ):
            dimension_blockers.append("risk review must include at least one counter-evidence record")
        blockers.extend(name + ": " + item for item in dimension_blockers)
        blockers.extend(name + ": " + item for item in invalid)
        dimensions[name] = {
            "status": entry.get("status"),
            "rationale": rationale,
            "evidence_ids": evidence_ids,
            "verified_evidence_ids": [item["id"] for item in verified],
            "blockers": dimension_blockers + invalid,
        }

    reachable = [
        item for item in evidence
        if item.get("latest_fetch_status") in REACHABLE_EVIDENCE_STATUSES
    ]
    distinct_urls = {item.get("source_url") for item in reachable if item.get("source_url")}
    distinct_domains = {
        registrable_domain(item.get("source_url"))
        for item in reachable
        if item.get("source_url")
    }
    direct_observations = [
        item for item in reachable if item.get("evidence_type") == "observation"
    ]
    if len(distinct_urls) < 3:
        blockers.append("global evidence: at least three distinct reachable source URLs are required")
    if len(distinct_domains) < 3:
        blockers.append("global evidence: at least three distinct reachable source domains are required")
    if len(direct_observations) < 2:
        blockers.append("global evidence: at least two direct observations are required")

    return {
        "ready": not blockers,
        "dimensions": dimensions,
        "blocking_reasons": blockers,
        "reachable_source_count": len(distinct_urls),
        "reachable_source_domain_count": len(distinct_domains),
        "direct_observation_count": len(direct_observations),
        "required_dimensions": list(BUILD_READINESS_REQUIREMENTS),
        "status": "ready_for_owner_review" if not blockers else "research_required",
    }


SCALE_TYPES = {
    "MICRO_LOCAL": "Micro / local",
    "SPECIALIST": "Owner-operated specialist",
    "SCALABLE_SMALL": "Scalable small business",
    "HIGH_GROWTH": "High-growth venture",
    "ENTERPRISE": "Enterprise-scale venture",
}
VALID_STAGES = (
    "discovered", "researching", "assessed", "shortlisted", "approved_to_build",
    "building", "establishing", "proving", "sale_ready", "sold", "rejected", "deferred",
)


def _now():
    return datetime.now(timezone.utc).isoformat()


def _text(value, field):
    value = str(value or "").strip()
    if not value:
        raise ValueError(f"{field} is required")
    return value


def classify_business_scale(facts):
    """Return a transparent, provisional scale recommendation.

    Facts are not inferred. Missing inputs lower confidence and prevent a definitive
    classification. This is a decision aid, not a substitute for market evidence.
    """
    if not isinstance(facts, dict):
        raise ValueError("facts must be an object")
    demand = facts.get("reachable_customers")
    capacity = facts.get("owner_capacity")
    capital = facts.get("available_capital")
    market = facts.get("market_reach", "unknown")
    complexity = facts.get("operational_complexity", "unknown")
    repeatable = facts.get("repeatable_delivery")
    founder_dependency = facts.get("founder_dependency", "unknown")
    growth_intent = facts.get("growth_intent", "balanced")

    reasons = []
    missing = [k for k in ("reachable_customers", "owner_capacity", "available_capital",
                            "market_reach", "operational_complexity", "repeatable_delivery")
               if k not in facts or facts[k] is None]
    if demand is not None and (
        isinstance(demand, bool) or not isinstance(demand, (int, float))
        or not math.isfinite(demand) or demand < 0
    ):
        raise ValueError("reachable_customers must be a finite non-negative number")
    if capacity is not None and (
        isinstance(capacity, bool) or not isinstance(capacity, (int, float))
        or not math.isfinite(capacity) or capacity < 1
    ):
        raise ValueError("owner_capacity must be a finite positive number")
    if capital is not None and (
        isinstance(capital, bool) or not isinstance(capital, (int, float))
        or not math.isfinite(capital) or capital < 0
    ):
        raise ValueError("available_capital must be a finite non-negative number")
    if "repeatable_delivery" in facts and facts["repeatable_delivery"] is not None and not isinstance(
        facts["repeatable_delivery"], bool
    ):
        raise ValueError("repeatable_delivery must be an explicit boolean")
    if market not in ("local", "regional", "national", "global", "unknown"):
        raise ValueError("market_reach is invalid")
    if complexity not in ("low", "medium", "high", "unknown"):
        raise ValueError("operational_complexity is invalid")
    if growth_intent not in ("lifestyle", "balanced", "aggressive"):
        raise ValueError("growth_intent is invalid")

    # The classification favors demonstrated fit and operating capacity, not ambition alone.
    if demand is not None and demand <= 500 and market == "local" and complexity in ("low", "medium"):
        scale = "MICRO_LOCAL"
        reasons.append("Reachable demand appears local and bounded; a lean operation may serve it.")
    elif growth_intent == "lifestyle" or (capacity is not None and capacity <= 2 and complexity == "low"):
        scale = "SPECIALIST"
        reasons.append("Owner capacity or stated lifestyle objective favors a deliberately focused operation.")
    elif (market in ("national", "global") and repeatable is True and
          complexity in ("low", "medium") and growth_intent != "lifestyle"):
        scale = "SCALABLE_SMALL"
        reasons.append("Broader reach and repeatable delivery support system-led growth without assuming enterprise scale.")
    elif (market == "global" and complexity == "high" and
          capacity is not None and capacity >= 20 and capital is not None and capital >= 1_000_000):
        scale = "ENTERPRISE"
        reasons.append("The supplied operating capacity, capital and global complexity indicate potential enterprise scale.")
    elif (market in ("national", "global") and repeatable is True and
          complexity == "high" and growth_intent == "aggressive"):
        scale = "HIGH_GROWTH"
        reasons.append("Broad reach, repeatability, operational demands and explicit growth intent support a high-growth model.")
    else:
        scale = "SPECIALIST" if growth_intent == "lifestyle" else "SCALABLE_SMALL"
        reasons.append("Evidence does not justify a larger operating model; use a conservative, adaptable starting scale.")

    if missing:
        reasons.append("Missing inputs: " + ", ".join(missing) + ". Recommendation is provisional.")
    if founder_dependency == "high":
        reasons.append("High founder dependency is a transferability risk; document and systematize before scaling or sale.")
    if capital is not None and capital == 0:
        reasons.append("No available capital was supplied; do not assume paid growth or external financing.")
    return {
        "recommended_scale": scale,
        "scale_label": SCALE_TYPES[scale],
        "confidence": "low" if len(missing) >= 3 else ("medium" if missing else "provisional"),
        "provisional": True,
        "reasons": reasons,
        "missing_inputs": missing,
        "growth_is_not_automatic": True,
    }


EXIT_REQUIREMENTS = {
    "verified_financials": "Financial statements reconciled to bank/payment records",
    "repeatable_revenue": "Repeat customers, renewals, or repeatable acquisition evidence",
    "documented_operations": "Current SOPs and operating responsibilities",
    "founder_independence": "Business can operate without daily founder intervention",
    "transferable_assets": "Ownership and transferability of IP, domains, accounts and assets documented",
    "customer_supplier_transfer": "Contracts and customer/supplier relationships transferable where required",
    "compliance_clearance": "Material licenses, tax, legal and regulatory obligations reviewed",
    "risk_register": "Material risks, liabilities and disputes disclosed and addressed",
}


def evaluate_exit_readiness(evidence):
    """Score documentation completeness; never declares a business sale-ready by score alone."""
    if not isinstance(evidence, dict):
        raise ValueError("evidence must be an object")
    complete = [key for key in EXIT_REQUIREMENTS if evidence.get(key) is True]
    missing = [key for key in EXIT_REQUIREMENTS if evidence.get(key) is not True]
    pct = round(100 * len(complete) / len(EXIT_REQUIREMENTS))
    return {
        "documentation_completeness_pct": pct,
        "completed": complete,
        "gaps": [{"key": key, "requirement": EXIT_REQUIREMENTS[key]} for key in missing],
        "sale_ready": False,
        "status": "not_sale_ready",
        "note": "This checklist measures documented readiness only. A real buyer, due diligence, verified earnings and transferable legal rights are still required.",
    }


class VentureRepository:
    """SQLite persistence for opportunity-first records; no demo rows are inserted."""

    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.db() as conn:
            conn.executescript("""
            CREATE TABLE IF NOT EXISTS market_signals(
              id TEXT PRIMARY KEY, topic TEXT NOT NULL, approx_traffic TEXT,
              source_url TEXT NOT NULL, retrieved_at TEXT NOT NULL, geography TEXT NOT NULL,
              raw_json TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS market_signal_fingerprints(
              fingerprint TEXT PRIMARY KEY, signal_id TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS signal_investigations(
              id TEXT PRIMARY KEY, signal_id TEXT NOT NULL UNIQUE, status TEXT NOT NULL,
              attempt_count INTEGER NOT NULL, opportunity_id TEXT, created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL, result_json TEXT NOT NULL,
              FOREIGN KEY(signal_id) REFERENCES market_signals(id),
              FOREIGN KEY(opportunity_id) REFERENCES opportunities(id));
            CREATE TABLE IF NOT EXISTS signal_investigation_sources(
              id TEXT PRIMARY KEY, signal_id TEXT NOT NULL, source_url TEXT NOT NULL,
              source_name TEXT NOT NULL, headline TEXT NOT NULL, published_at TEXT,
              fetched_at TEXT NOT NULL, fetch_status TEXT NOT NULL, result_json TEXT NOT NULL,
              FOREIGN KEY(signal_id) REFERENCES market_signals(id));
            CREATE TABLE IF NOT EXISTS signal_investigation_events(
              id TEXT PRIMARY KEY, signal_id TEXT NOT NULL, event_type TEXT NOT NULL,
              details_json TEXT NOT NULL, created_at TEXT NOT NULL,
              FOREIGN KEY(signal_id) REFERENCES market_signals(id));
            CREATE TRIGGER IF NOT EXISTS prevent_signal_source_update
            BEFORE UPDATE ON signal_investigation_sources
            BEGIN
              SELECT RAISE(ABORT, 'Signal source records are immutable');
            END;
            CREATE TRIGGER IF NOT EXISTS prevent_signal_source_delete
            BEFORE DELETE ON signal_investigation_sources
            BEGIN
              SELECT RAISE(ABORT, 'Signal source records are immutable');
            END;
            CREATE TRIGGER IF NOT EXISTS prevent_signal_investigation_event_update
            BEFORE UPDATE ON signal_investigation_events
            BEGIN
              SELECT RAISE(ABORT, 'Signal investigation events are immutable');
            END;
            CREATE TRIGGER IF NOT EXISTS prevent_signal_investigation_event_delete
            BEFORE DELETE ON signal_investigation_events
            BEGIN
              SELECT RAISE(ABORT, 'Signal investigation events are immutable');
            END;
            CREATE TABLE IF NOT EXISTS discovery_runs(
              id TEXT PRIMARY KEY, started_at TEXT NOT NULL, completed_at TEXT NOT NULL,
              status TEXT NOT NULL, retrieved_count INTEGER NOT NULL, details_json TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS opportunities(
              id TEXT PRIMARY KEY, title TEXT NOT NULL, problem TEXT NOT NULL,
              customer TEXT NOT NULL, geography TEXT NOT NULL, stage TEXT NOT NULL,
              created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS opportunity_intakes(
              id TEXT PRIMARY KEY, opportunity_id TEXT NOT NULL UNIQUE,
              schema_version TEXT NOT NULL, payload_sha256 TEXT NOT NULL,
              source_count INTEGER NOT NULL, created_at TEXT NOT NULL,
              FOREIGN KEY(opportunity_id) REFERENCES opportunities(id));
            CREATE TRIGGER IF NOT EXISTS prevent_opportunity_intake_update
            BEFORE UPDATE ON opportunity_intakes BEGIN
              SELECT RAISE(ABORT, 'Opportunity intake records are immutable');
            END;
            CREATE TRIGGER IF NOT EXISTS prevent_opportunity_intake_delete
            BEFORE DELETE ON opportunity_intakes BEGIN
              SELECT RAISE(ABORT, 'Opportunity intake records are immutable');
            END;
            CREATE TABLE IF NOT EXISTS opportunity_evidence(
              id TEXT PRIMARY KEY, opportunity_id TEXT NOT NULL, source_name TEXT NOT NULL,
              source_url TEXT NOT NULL, observed_at TEXT NOT NULL, claim TEXT NOT NULL,
              evidence_type TEXT NOT NULL, confidence REAL NOT NULL,
              FOREIGN KEY(opportunity_id) REFERENCES opportunities(id));
            CREATE TABLE IF NOT EXISTS source_fetches(
              id TEXT PRIMARY KEY, opportunity_id TEXT NOT NULL, evidence_id TEXT NOT NULL,
              fetched_at TEXT NOT NULL, status TEXT NOT NULL, result_json TEXT NOT NULL,
              FOREIGN KEY(opportunity_id) REFERENCES opportunities(id),
              FOREIGN KEY(evidence_id) REFERENCES opportunity_evidence(id));
            CREATE TRIGGER IF NOT EXISTS prevent_source_fetch_update
            BEFORE UPDATE ON source_fetches
            BEGIN
              SELECT RAISE(ABORT, 'Source fetch records are immutable');
            END;
            CREATE TRIGGER IF NOT EXISTS prevent_source_fetch_delete
            BEFORE DELETE ON source_fetches
            BEGIN
              SELECT RAISE(ABORT, 'Source fetch records are immutable');
            END;
            CREATE TABLE IF NOT EXISTS evidence_claim_verifications(
              id TEXT PRIMARY KEY, opportunity_id TEXT NOT NULL, evidence_id TEXT NOT NULL,
              source_fetch_id TEXT NOT NULL, verifier TEXT NOT NULL,
              verification_note TEXT NOT NULL, content_sha256 TEXT NOT NULL,
              verified_at TEXT NOT NULL,
              FOREIGN KEY(opportunity_id) REFERENCES opportunities(id),
              FOREIGN KEY(evidence_id) REFERENCES opportunity_evidence(id),
              FOREIGN KEY(source_fetch_id) REFERENCES source_fetches(id)
            );
            CREATE INDEX IF NOT EXISTS idx_claim_verifications_evidence
              ON evidence_claim_verifications(evidence_id,verified_at);
            CREATE TRIGGER IF NOT EXISTS prevent_claim_verification_update
            BEFORE UPDATE ON evidence_claim_verifications BEGIN
              SELECT RAISE(ABORT, 'Claim verification records are immutable');
            END;
            CREATE TRIGGER IF NOT EXISTS prevent_claim_verification_delete
            BEFORE DELETE ON evidence_claim_verifications BEGIN
              SELECT RAISE(ABORT, 'Claim verification records are immutable');
            END;
            CREATE TABLE IF NOT EXISTS dataset_promotion_policies(
              id TEXT PRIMARY KEY, project_id TEXT NOT NULL, opportunity_id TEXT NOT NULL,
              evidence_id TEXT NOT NULL, expected_fields_json TEXT NOT NULL,
              claim_fields_json TEXT NOT NULL, min_records INTEGER NOT NULL,
              max_missing_ratio REAL NOT NULL, max_outlier_ratio REAL NOT NULL,
              enabled INTEGER NOT NULL CHECK(enabled IN (0,1)), created_at TEXT NOT NULL,
              UNIQUE(opportunity_id,evidence_id));
            CREATE TRIGGER IF NOT EXISTS prevent_dataset_policy_delete
            BEFORE DELETE ON dataset_promotion_policies BEGIN
              SELECT RAISE(ABORT,'Dataset promotion policies must be disabled, not deleted');
            END;
            CREATE TABLE IF NOT EXISTS dataset_promotion_decisions(
              id TEXT PRIMARY KEY, project_id TEXT NOT NULL, opportunity_id TEXT NOT NULL,
              evidence_id TEXT NOT NULL, source_fetch_id TEXT NOT NULL,
              policy_version TEXT NOT NULL, allowed INTEGER NOT NULL CHECK(allowed IN (0,1)),
              reason TEXT NOT NULL, content_sha256 TEXT NOT NULL, metrics_json TEXT NOT NULL,
              created_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS dataset_promotions(
              id TEXT PRIMARY KEY, project_id TEXT NOT NULL, opportunity_id TEXT NOT NULL,
              evidence_id TEXT NOT NULL, source_fetch_id TEXT NOT NULL,
              policy_version TEXT NOT NULL, schema_sha256 TEXT NOT NULL,
              record_count INTEGER NOT NULL, missing_ratio REAL NOT NULL,
              outlier_ratio REAL NOT NULL, content_sha256 TEXT NOT NULL,
              promoted_at TEXT NOT NULL, UNIQUE(opportunity_id,evidence_id,source_fetch_id));
            CREATE TRIGGER IF NOT EXISTS prevent_dataset_promotion_decision_update
            BEFORE UPDATE ON dataset_promotion_decisions BEGIN SELECT RAISE(ABORT,'Dataset promotion decisions are immutable'); END;
            CREATE TRIGGER IF NOT EXISTS prevent_dataset_promotion_decision_delete
            BEFORE DELETE ON dataset_promotion_decisions BEGIN SELECT RAISE(ABORT,'Dataset promotion decisions are immutable'); END;
            CREATE TRIGGER IF NOT EXISTS prevent_dataset_promotion_update
            BEFORE UPDATE ON dataset_promotions BEGIN SELECT RAISE(ABORT,'Dataset promotions are immutable'); END;
            CREATE TRIGGER IF NOT EXISTS prevent_dataset_promotion_delete
            BEFORE DELETE ON dataset_promotions BEGIN SELECT RAISE(ABORT,'Dataset promotions are immutable'); END;
            CREATE TABLE IF NOT EXISTS venture_assessments(
              id TEXT PRIMARY KEY, opportunity_id TEXT NOT NULL, assessment_json TEXT NOT NULL,
              created_at TEXT NOT NULL,
              FOREIGN KEY(opportunity_id) REFERENCES opportunities(id));
            CREATE TABLE IF NOT EXISTS venture_businesses(
              id TEXT PRIMARY KEY, opportunity_id TEXT NOT NULL UNIQUE, name TEXT NOT NULL,
              scale_type TEXT NOT NULL, stage TEXT NOT NULL, created_at TEXT NOT NULL,
              project_id TEXT,
              FOREIGN KEY(opportunity_id) REFERENCES opportunities(id));
            """)
            business_columns = {row["name"] for row in conn.execute("PRAGMA table_info(venture_businesses)")}
            if "project_id" not in business_columns:
                conn.execute("ALTER TABLE venture_businesses ADD COLUMN project_id TEXT")
    
    def db(self):
        conn = sqlite3.connect(self.path, timeout=30)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        return _Connection(conn)

    def record_market_signals(self, items, geography="US"):
        """Persist retrieved public signals with provenance; never promote them to opportunities."""
        if not isinstance(items, list):
            raise ValueError("items must be a list")
        stamp = _now()
        saved = []
        queued_in_this_batch = False
        with self.db() as c:
            for item in items:
                topic = _text(item.get("topic"), "topic")
                source = _text(item.get("source"), "source")
                fingerprint = hashlib.sha256((topic.casefold() + "|" + source.casefold()).encode()).hexdigest()
                sid = str(uuid.uuid4())
                inserted = c.execute(
                    "INSERT OR IGNORE INTO market_signal_fingerprints VALUES(?,?)",
                    (fingerprint, sid),
                ).rowcount
                if not inserted:
                    continue
                c.execute("INSERT INTO market_signals VALUES(?,?,?,?,?,?,?)",
                          (sid, topic, item.get("approx_traffic"), source, stamp,
                           _text(geography, "geography"), json.dumps(item, sort_keys=True)))
                saved.append(sid)
                if not queued_in_this_batch and item.get("signal_type") == "industry_news":
                    c.execute(
                        "INSERT OR IGNORE INTO signal_investigations "
                        "(id,signal_id,status,attempt_count,opportunity_id,created_at,updated_at,result_json) "
                        "VALUES(?,?,?,?,?,?,?,?)",
                        (str(uuid.uuid4()), sid, "queued", 0, None, stamp, stamp, "{}"),
                    )
                    c.execute(
                        "INSERT INTO signal_investigation_events VALUES(?,?,?,?,?)",
                        (str(uuid.uuid4()), sid, "queued", json.dumps({"topic": topic}), stamp),
                    )
                    queued_in_this_batch = True
        return saved

    def discovery_due(self, interval_minutes):
        if isinstance(interval_minutes, bool) or not isinstance(interval_minutes, int) or interval_minutes < 5:
            raise ValueError("Discovery interval must be an integer of at least five minutes")
        with self.db() as c:
            row = c.execute(
                "SELECT completed_at,status FROM discovery_runs ORDER BY completed_at DESC LIMIT 1"
            ).fetchone()
        if not row:
            return True
        from datetime import timedelta
        retry_minutes = interval_minutes if row["status"] == "success" else min(30, interval_minutes)
        last = datetime.fromisoformat(row["completed_at"])
        return datetime.now(timezone.utc) - last >= timedelta(minutes=retry_minutes)

    def record_discovery_run(self, result):
        if not isinstance(result, dict):
            raise ValueError("Discovery result must be an object")
        stamp = _now()
        run_id = str(uuid.uuid4())
        with self.db() as c:
            c.execute(
                "INSERT INTO discovery_runs VALUES(?,?,?,?,?,?)",
                (run_id, stamp, stamp, str(result.get("status", "unknown")),
                 int(result.get("retrieved_count", 0)), json.dumps(result, sort_keys=True)),
            )
        return run_id

    def discovery_runs(self, limit=20):
        with self.db() as c:
            return [dict(row) for row in c.execute(
                "SELECT * FROM discovery_runs ORDER BY completed_at DESC LIMIT ?", (int(limit),)
            )]

    def market_signals(self, limit=200):
        with self.db() as c:
            return [dict(row) for row in c.execute(
                "SELECT * FROM market_signals ORDER BY retrieved_at DESC LIMIT ?", (int(limit),))]

    def signal_investigation_queue(self, limit=100):
        with self.db() as c:
            rows = c.execute(
                "SELECT q.*,s.topic,s.source_url,s.retrieved_at,s.geography,s.raw_json "
                "FROM signal_investigations q JOIN market_signals s ON s.id=q.signal_id "
                "ORDER BY q.created_at,q.id LIMIT ?",
                (int(limit),),
            ).fetchall()
        return [
            {
                **dict(row),
                "signal": json.loads(row["raw_json"]),
                "result": json.loads(row["result_json"]),
            }
            for row in rows
        ]

    def claim_next_signal_investigation(self, stale_minutes=30):
        from datetime import timedelta
        now = datetime.now(timezone.utc)
        stale_before = (now - timedelta(minutes=stale_minutes)).isoformat()
        with self.db() as c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute(
                "SELECT signal_id FROM signal_investigations "
                "WHERE status='queued' OR "
                "((status IN ('in_progress','failed')) AND updated_at<? AND attempt_count<3) "
                "ORDER BY created_at,id LIMIT 1",
                (stale_before,),
            ).fetchone()
            if not row:
                return None
            signal_id = row["signal_id"]
            claimed_at = _now()
            c.execute(
                "UPDATE signal_investigations SET status='in_progress',"
                "attempt_count=attempt_count+1,updated_at=? WHERE signal_id=?",
                (claimed_at, signal_id),
            )
            c.execute(
                "INSERT INTO signal_investigation_events VALUES(?,?,?,?,?)",
                (str(uuid.uuid4()), signal_id, "claimed",
                 json.dumps({"claimed_at": claimed_at}), claimed_at),
            )
            result = c.execute(
                "SELECT q.*,s.topic,s.source_url,s.retrieved_at,s.geography,s.raw_json "
                "FROM signal_investigations q JOIN market_signals s ON s.id=q.signal_id "
                "WHERE q.signal_id=?",
                (signal_id,),
            ).fetchone()
        return {
            **dict(result),
            "signal": json.loads(result["raw_json"]),
            "result": json.loads(result["result_json"]),
        }

    def record_signal_investigation_source(self, signal_id, source, fetch_result):
        source_url = _text(source.get("source"), "source URL")
        fetch_result = dict(fetch_result or {})
        record_id = str(uuid.uuid4())
        fetched_at = fetch_result.get("fetched_at") or _now()
        with self.db() as c:
            inserted = c.execute(
                "INSERT INTO signal_investigation_sources "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    record_id, signal_id, source_url,
                    str(source.get("source_name") or "Unknown publisher"),
                    str(source.get("topic") or ""),
                    source.get("published_at"),
                    fetched_at,
                    str(fetch_result.get("status") or "unknown"),
                    json.dumps(fetch_result, sort_keys=True),
                ),
            ).rowcount
            c.execute(
                "INSERT INTO signal_investigation_events VALUES(?,?,?,?,?)",
                (
                    str(uuid.uuid4()), signal_id, "source_checked",
                    json.dumps({
                        "source_url": source_url,
                        "fetch_status": fetch_result.get("status", "unknown"),
                        "domain": fetch_result.get("domain"),
                        "source_fetched_at": fetched_at,
                    }, sort_keys=True),
                    _now(),
                ),
            )
        return record_id if inserted else None

    def signal_investigation_sources(self, signal_id):
        with self.db() as c:
            rows = c.execute(
                "SELECT * FROM signal_investigation_sources WHERE signal_id=? "
                "ORDER BY rowid",
                (signal_id,),
            ).fetchall()
        return [
            {
                "id": row["id"], "signal_id": row["signal_id"],
                "source_url": row["source_url"], "source_name": row["source_name"],
                "headline": row["headline"], "published_at": row["published_at"],
                "fetched_at": row["fetched_at"], "fetch_status": row["fetch_status"],
                "result": json.loads(row["result_json"]),
            }
            for row in rows
        ]

    def complete_signal_investigation(self, signal_id, status, result, opportunity_id=None):
        allowed = {"insufficient_sources", "opportunity_created", "failed", "deferred"}
        if status not in allowed:
            raise ValueError("Invalid signal investigation result status")
        with self.db() as c:
            cur = c.execute(
                "UPDATE signal_investigations SET status=?,opportunity_id=?,"
                "updated_at=?,result_json=? WHERE signal_id=? AND status='in_progress'",
                (status, opportunity_id, _now(), json.dumps(result, sort_keys=True), signal_id),
            )
            if cur.rowcount != 1:
                raise ValueError("Signal investigation is not currently in progress")
            c.execute(
                "INSERT INTO signal_investigation_events VALUES(?,?,?,?,?)",
                (
                    str(uuid.uuid4()), signal_id, status,
                    json.dumps({"result": result, "opportunity_id": opportunity_id}, sort_keys=True),
                    _now(),
                ),
            )
        with self.db() as c:
            row = c.execute(
                "SELECT q.*,s.topic,s.source_url,s.retrieved_at,s.geography,s.raw_json "
                "FROM signal_investigations q JOIN market_signals s ON s.id=q.signal_id "
                "WHERE q.signal_id=?",
                (signal_id,),
            ).fetchone()
        if not row:
            raise ValueError("Signal investigation record disappeared")
        return {
            **dict(row),
            "signal": json.loads(row["raw_json"]),
            "result": json.loads(row["result_json"]),
        }

    def signal_investigation_events(self, signal_id):
        with self.db() as c:
            rows = c.execute(
                "SELECT * FROM signal_investigation_events WHERE signal_id=? ORDER BY rowid",
                (signal_id,),
            ).fetchall()
        return [
            {
                "id": row["id"], "signal_id": row["signal_id"],
                "event_type": row["event_type"],
                "details": json.loads(row["details_json"]),
                "created_at": row["created_at"],
            }
            for row in rows
        ]

    def create_opportunity(self, title, problem, customer, geography):
        values = (_text(title, "title"), _text(problem, "problem"),
                  _text(customer, "customer"), _text(geography, "geography"))
        oid, stamp = str(uuid.uuid4()), _now()
        with self.db() as c:
            c.execute("INSERT INTO opportunities VALUES(?,?,?,?,?,?,?,?)",
                      (oid, *values, "discovered", stamp, stamp))
        return self.get_opportunity(oid)

    def intake_opportunity(self, payload):
        """Accept a sourced research lead, not an unsubstantiated user-entered business idea."""
        if not isinstance(payload, dict):
            raise ValueError("Intake payload must be an object")
        title = _text(payload.get("title"), "title")
        problem = _text(payload.get("problem"), "problem")
        customer = _text(payload.get("customer"), "customer")
        geography = _text(payload.get("geography"), "geography")
        sources = payload.get("sources")
        if not isinstance(sources, list) or not 1 <= len(sources) <= 10:
            raise ValueError("Intake requires between one and ten source records")
        normalized = []
        for index, source in enumerate(sources):
            if not isinstance(source, dict):
                raise ValueError("Each source record must be an object")
            name = _text(source.get("source_name"), "sources[" + str(index) + "].source_name")
            url = _text(source.get("source_url"), "sources[" + str(index) + "].source_url")
            claim = _text(source.get("claim"), "sources[" + str(index) + "].claim")
            content = _text(source.get("source_content"), "sources[" + str(index) + "].source_content")
            from urllib.parse import urlparse
            parsed = urlparse(url)
            if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.port not in (None, 443):
                raise ValueError("Source URLs must be public HTTPS URLs without credentials or custom ports")
            if len(content) < 50 or len(content) > 20000:
                raise ValueError("Source content must be between 50 and 20,000 characters")
            normalized.append({
                "source_name": name, "source_url": url, "claim": claim,
                "source_content_sha256": hashlib.sha256(content.encode("utf-8")).hexdigest(),
                "source_content_length": len(content),
            })
        payload_hash = hashlib.sha256(json.dumps({
            "title": title, "problem": problem, "customer": customer,
            "geography": geography, "sources": normalized,
        }, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
        oid, stamp = str(uuid.uuid4()), _now()
        with self.db() as c:
            c.execute("INSERT INTO opportunities VALUES(?,?,?,?,?,?,?,?)",
                      (oid, title, problem, customer, geography, "discovered", stamp, stamp))
            c.execute("INSERT INTO opportunity_intakes VALUES(?,?,?,?,?,?)",
                      (str(uuid.uuid4()), oid, "1.0", payload_hash, len(normalized), stamp))
            for source in normalized:
                eid, fetch_id = str(uuid.uuid4()), str(uuid.uuid4())
                c.execute("INSERT INTO opportunity_evidence VALUES(?,?,?,?,?,?,?,?)", (
                    eid, oid, source["source_name"], source["source_url"], stamp,
                    source["claim"], "hypothesis", 0.25,
                ))
                c.execute("INSERT INTO source_fetches VALUES(?,?,?,?,?,?)", (
                    fetch_id, oid, eid, stamp, "submitted_content_hash_only",
                    json.dumps({
                        "content_sha256": source["source_content_sha256"],
                        "content_length": source["source_content_length"],
                        "interpretation": "Submitted source excerpt hash only; not independently fetched or verified.",
                    }, sort_keys=True),
                ))
        return {"opportunity": self.get_opportunity(oid), "intake": {
            "schema_version": "1.0", "payload_sha256": payload_hash,
            "source_count": len(normalized), "status": "accepted_unverified_research_lead",
        }}

    def add_evidence(self, opportunity_id, source_name, source_url, observed_at, claim,
                     evidence_type="observation", confidence=0.5):
        source_name = _text(source_name, "source_name")
        source_url = _text(source_url, "source_url")
        observed_at = _text(observed_at, "observed_at")
        claim = _text(claim, "claim")
        if isinstance(confidence, bool):
            raise ValueError("confidence must be a finite number between 0 and 1")
        try:
            confidence = float(confidence)
        except (TypeError, ValueError) as exc:
            raise ValueError("confidence must be a finite number between 0 and 1") from exc
        if not math.isfinite(confidence) or not 0 <= confidence <= 1:
            raise ValueError("confidence must be a finite number between 0 and 1")
        parsed_url = urlparse(source_url)
        try:
            port = parsed_url.port
        except ValueError as exc:
            raise ValueError("Source URLs must be public HTTPS URLs without credentials or custom ports") from exc
        if (parsed_url.scheme.lower() != "https" or not parsed_url.hostname
                or parsed_url.username or parsed_url.password or port not in (None, 443)):
            raise ValueError("Source URLs must be public HTTPS URLs without credentials or custom ports")
        if parsed_url.fragment:
            raise ValueError("Source URLs must be public HTTPS URLs without fragments")
        try:
            datetime.fromisoformat(observed_at.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("observed_at must be a valid ISO-8601 date or timestamp") from exc
        if evidence_type not in (
            "observation", "estimate", "hypothesis", "counter_evidence", "public_data",
            "quote", "financial_record", "actual_transaction", "operational_test",
            "official_source", "compliance_review", "documentation",
        ):
            raise ValueError("invalid evidence_type")
        eid = str(uuid.uuid4())
        with self.db() as c:
            if not c.execute("SELECT 1 FROM opportunities WHERE id=?", (opportunity_id,)).fetchone():
                raise ValueError("Opportunity not found")
            c.execute("INSERT INTO opportunity_evidence VALUES(?,?,?,?,?,?,?,?)",
                      (eid, opportunity_id, source_name, source_url, observed_at, claim,
                       evidence_type, confidence))
        return eid

    def verify_evidence_source(self, opportunity_id, evidence_id, verifier=None):
        """Check source reachability and page metadata; never upgrade claim truth or confidence."""
        with self.db() as c:
            evidence = c.execute(
                "SELECT * FROM opportunity_evidence WHERE id=? AND opportunity_id=?",
                (evidence_id, opportunity_id),
            ).fetchone()
        if not evidence:
            raise ValueError("Evidence record not found for this opportunity")
        if verifier is None:
            from .source_verification import SourceVerifier
            verifier = SourceVerifier()
        result = verifier.verify_url(evidence["source_url"])
        return self.record_source_fetch_result(opportunity_id, evidence_id, result)

    def record_source_fetch_result(self, opportunity_id, evidence_id, result):
        """Persist a previously retrieved source result without making a second network request."""
        with self.db() as c:
            evidence = c.execute(
                "SELECT id FROM opportunity_evidence WHERE id=? AND opportunity_id=?",
                (evidence_id, opportunity_id),
            ).fetchone()
            if not evidence:
                raise ValueError("Evidence record not found for this opportunity")
        if not isinstance(result, dict):
            raise ValueError("Source fetch result must be an object")
        fetch_id = str(uuid.uuid4())
        fetched_at = result.get("fetched_at") or _now()
        with self.db() as c:
            c.execute(
                "INSERT INTO source_fetches VALUES(?,?,?,?,?,?)",
                (fetch_id, opportunity_id, evidence_id, fetched_at,
                 result.get("status", "unknown"), json.dumps(result, sort_keys=True)),
            )
        auto_promotion=None
        if result.get("status")=="reachable_dataset":
            auto_promotion=self.auto_promote_latest_dataset(opportunity_id,evidence_id,fetch_id)
        response = {
            "id": fetch_id,
            "opportunity_id": opportunity_id,
            "evidence_id": evidence_id,
            **result,
            "warning": (
                "This check establishes only that a public source endpoint was reachable and returned "
                "content or metadata. It does not verify the evidence claim, customer demand, "
                "market size, supplier capability, or any financial assertion."
            ),
        }
        if auto_promotion is not None:
            response["auto_promotion"]=auto_promotion
        return response

    def verify_evidence_claim(self, opportunity_id, evidence_id, verification_note,
                              verifier="owner"):
        """Owner-attest a claim only against the latest extracted structured source record."""
        note = _text(verification_note, "verification_note")
        if len(note) < 20:
            raise ValueError("Verification note must explain how the source supports the claim")
        verifier = _text(verifier, "verifier")
        with self.db() as c:
            evidence = c.execute(
                "SELECT id,source_url FROM opportunity_evidence WHERE id=? AND opportunity_id=?",
                (evidence_id, opportunity_id),
            ).fetchone()
            if not evidence:
                raise ValueError("Evidence record not found for this opportunity")
            fetch = c.execute(
                "SELECT id,status,result_json FROM source_fetches WHERE opportunity_id=? AND evidence_id=? "
                "ORDER BY fetched_at DESC,id DESC LIMIT 1",
                (opportunity_id, evidence_id),
            ).fetchone()
            if not fetch or fetch["status"] not in REACHABLE_EVIDENCE_STATUSES:
                raise ValueError("Claim verification requires a latest reachable structured dataset; page metadata is insufficient")
            result = json.loads(fetch["result_json"])
            digest = result.get("content_sha256")
            record_count = result.get("record_count")
            field_names = result.get("field_names")
            if (not isinstance(digest, str) or len(digest) != 64
                    or any(character not in "0123456789abcdef" for character in digest.lower())
                    or isinstance(record_count, bool) or not isinstance(record_count, int)
                    or record_count < 1 or not isinstance(field_names, list)
                    or not field_names or any(not isinstance(name, str) or not name.strip()
                                              for name in field_names)):
                raise ValueError("Structured source provenance is incomplete or malformed")
            if result.get("requested_url") != evidence["source_url"]:
                raise ValueError("Structured source provenance does not match the evidence source URL")
            if not result.get("final_url"):
                raise ValueError("Structured source provenance is missing its final URL")
            verification_id = str(uuid.uuid4())
            c.execute(
                "INSERT INTO evidence_claim_verifications VALUES(?,?,?,?,?,?,?,?)",
                (verification_id, opportunity_id, evidence_id, fetch["id"],
                 verifier, note, digest, _now()),
            )
        return {
            "id": verification_id, "opportunity_id": opportunity_id,
            "evidence_id": evidence_id, "source_fetch_id": fetch["id"],
            "verifier": verifier, "verification_note": note,
            "content_sha256": digest, "evidence_class": "verified_fact",
        }

    def configure_dataset_promotion_policy(self, project_id, opportunity_id, evidence_id,
                                            expected_fields, claim_fields, min_records=None,
                                            max_missing_ratio=None, max_outlier_ratio=None,
                                            enabled=True):
        from .config import SETTINGS
        fields=list(dict.fromkeys(str(x).strip() for x in (expected_fields or []) if str(x).strip()))
        claims=list(dict.fromkeys(str(x).strip() for x in (claim_fields or []) if str(x).strip()))
        if not fields or not claims or not set(claims).issubset(set(fields)):
            raise ValueError("A fixed schema and explicit field-to-claim mapping are required")
        min_records=SETTINGS.policy_dataset_min_records if min_records is None else int(min_records)
        max_missing_ratio=SETTINGS.policy_dataset_max_missing_ratio if max_missing_ratio is None else float(max_missing_ratio)
        max_outlier_ratio=SETTINGS.policy_dataset_max_outlier_ratio if max_outlier_ratio is None else float(max_outlier_ratio)
        if min_records<1 or not 0<=max_missing_ratio<=1 or not 0<=max_outlier_ratio<=1:
            raise ValueError("Dataset promotion policy thresholds are invalid")
        with self.db() as c:
            project=c.execute("SELECT trust_level FROM projects WHERE id=?",(project_id,)).fetchone()
            linked=c.execute(
                "SELECT 1 FROM venture_businesses WHERE project_id=? AND opportunity_id=?",
                (project_id,opportunity_id),
            ).fetchone()
            evidence=c.execute(
                "SELECT 1 FROM opportunity_evidence WHERE id=? AND opportunity_id=?",
                (evidence_id,opportunity_id),
            ).fetchone()
            if not project or project["trust_level"]!="TRUSTED":
                raise PermissionError("Automatic dataset promotion policy requires a Trusted project")
            if not linked or not evidence:
                raise ValueError("Dataset policy must belong to a linked business and its project evidence")
            policy_id=str(uuid.uuid4())
            c.execute("""
                INSERT INTO dataset_promotion_policies VALUES(?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(opportunity_id,evidence_id) DO UPDATE SET
                  expected_fields_json=excluded.expected_fields_json,
                  claim_fields_json=excluded.claim_fields_json,
                  min_records=excluded.min_records,
                  max_missing_ratio=excluded.max_missing_ratio,
                  max_outlier_ratio=excluded.max_outlier_ratio,
                  enabled=excluded.enabled,created_at=excluded.created_at
            """,(policy_id,project_id,opportunity_id,evidence_id,
                 json.dumps(fields),json.dumps(claims),min_records,
                 max_missing_ratio,max_outlier_ratio,1 if enabled else 0,_now()))
            row=c.execute(
                "SELECT * FROM dataset_promotion_policies WHERE opportunity_id=? AND evidence_id=?",
                (opportunity_id,evidence_id),
            ).fetchone()
        return {key:row[key] for key in row.keys() if key not in ("expected_fields_json","claim_fields_json")} | {
            "expected_fields":json.loads(row["expected_fields_json"]),
            "claim_fields":json.loads(row["claim_fields_json"]),
        }

    def auto_promote_latest_dataset(self, opportunity_id, evidence_id, source_fetch_id):
        with self.db() as c:
            policy=c.execute(
                "SELECT * FROM dataset_promotion_policies WHERE opportunity_id=? AND evidence_id=? AND enabled=1",
                (opportunity_id,evidence_id),
            ).fetchone()
        if not policy:
            return None
        return self.promote_dataset(
            policy["project_id"],opportunity_id,evidence_id,source_fetch_id,
            json.loads(policy["expected_fields_json"]),
            json.loads(policy["claim_fields_json"]),
            policy["min_records"],policy["max_missing_ratio"],
            policy["max_outlier_ratio"],
        )

    def promote_dataset(self, project_id, opportunity_id, evidence_id, source_fetch_id,
                        expected_fields, claim_fields, min_records=None,
                        max_missing_ratio=None, max_outlier_ratio=None):
        """Auto-promote only structured, current, anomalously clean datasets in Trusted workspaces."""
        from .config import SETTINGS
        policy_version = "trusted_dataset_auto_promotion_v1"
        fields = list(dict.fromkeys(str(x).strip() for x in (expected_fields or []) if str(x).strip()))
        claim_fields = list(dict.fromkeys(str(x).strip() for x in (claim_fields or []) if str(x).strip()))
        if not fields or not claim_fields or not set(claim_fields).issubset(set(fields)):
            raise ValueError("Expected schema fields and a non-empty claim-field mapping are required")
        min_records = SETTINGS.policy_dataset_min_records if min_records is None else int(min_records)
        max_missing_ratio = SETTINGS.policy_dataset_max_missing_ratio if max_missing_ratio is None else float(max_missing_ratio)
        max_outlier_ratio = SETTINGS.policy_dataset_max_outlier_ratio if max_outlier_ratio is None else float(max_outlier_ratio)
        if min_records < 1 or not 0 <= max_missing_ratio <= 1 or not 0 <= max_outlier_ratio <= 1:
            raise ValueError("Dataset policy thresholds are invalid")
        with self.db() as c:
            project = c.execute("SELECT trust_level FROM projects WHERE id=?", (project_id,)).fetchone()
            linked = c.execute(
                "SELECT 1 FROM venture_businesses WHERE opportunity_id=? AND project_id=?",
                (opportunity_id,project_id),
            ).fetchone()
            evidence = c.execute(
                "SELECT 1 FROM opportunity_evidence WHERE id=? AND opportunity_id=?",
                (evidence_id,opportunity_id),
            ).fetchone()
            fetch = c.execute(
                "SELECT * FROM source_fetches WHERE id=? AND opportunity_id=? AND evidence_id=?",
                (source_fetch_id,opportunity_id,evidence_id),
            ).fetchone()
            latest_fetch = c.execute(
                "SELECT id FROM source_fetches WHERE opportunity_id=? AND evidence_id=? "
                "ORDER BY fetched_at DESC,id DESC LIMIT 1",
                (opportunity_id,evidence_id),
            ).fetchone()
            reason = "eligible"
            result = json.loads(fetch["result_json"]) if fetch else {}
            records = result.get("structured_records") or []
            source_hash = str(result.get("content_sha256") or "")
            fields_available = set(result.get("field_names") or [])
            if not SETTINGS.policy_autonomy_enabled or not SETTINGS.policy_dataset_auto_promote_enabled:
                reason = "dataset_auto_promotion_policy_disabled"
            elif not project or project["trust_level"] != "TRUSTED":
                reason = "trusted_project_required"
            elif not linked:
                reason = "opportunity_not_linked_to_trusted_project"
            elif not evidence or not fetch:
                reason = "source_evidence_not_found"
            elif not latest_fetch or latest_fetch["id"] != source_fetch_id:
                reason = "source_fetch_is_not_latest"
            elif fetch["status"] != "reachable_dataset":
                reason = "latest_source_is_not_a_structured_dataset"
            elif len(source_hash) != 64:
                reason = "source_hash_missing"
            elif int(result.get("record_count") or 0) < min_records or len(records) < min_records:
                reason = "minimum_record_count_not_met"
            elif not set(fields).issubset(fields_available):
                reason = "required_schema_fields_missing"
            missing_ratio = 1.0
            outlier_ratio = 1.0
            if reason == "eligible":
                total_cells = len(records) * len(fields)
                missing = 0
                numeric_by_field = {field: [] for field in fields}
                for record in records:
                    for field in fields:
                        value = record.get(field) if isinstance(record,dict) else None
                        if value is None or (isinstance(value,str) and not value.strip()):
                            missing += 1
                            continue
                        if isinstance(value,bool):
                            continue
                        try:
                            number = float(value)
                            if math.isfinite(number):
                                numeric_by_field[field].append(number)
                            else:
                                missing += 1
                        except (TypeError,ValueError):
                            continue
                missing_ratio = missing / total_cells if total_cells else 1.0
                numeric_total = 0
                outlier_total = 0
                for values in numeric_by_field.values():
                    if len(values) < 3:
                        continue
                    ordered = sorted(values)
                    middle = len(ordered)//2
                    median = ordered[middle] if len(ordered)%2 else (ordered[middle-1]+ordered[middle])/2
                    deviations = sorted(abs(value-median) for value in values)
                    dm = len(deviations)//2
                    mad = deviations[dm] if len(deviations)%2 else (deviations[dm-1]+deviations[dm])/2
                    for value in values:
                        numeric_total += 1
                        if abs(value-median) > (6*mad if mad else 0):
                            outlier_total += 1
                outlier_ratio = outlier_total/numeric_total if numeric_total else 0.0
                if missing_ratio > max_missing_ratio:
                    reason = "missing_value_ratio_exceeded"
                elif outlier_ratio > max_outlier_ratio:
                    reason = "numeric_outlier_ratio_exceeded"
            schema_hash = str(result.get("schema_sha256") or hashlib.sha256("|".join(sorted(fields_available)).encode()).hexdigest())
            metrics = {"record_count":len(records),"reported_record_count":result.get("record_count"),
                       "missing_ratio":missing_ratio,"outlier_ratio":outlier_ratio,
                       "required_fields":fields,"claim_fields":claim_fields,
                       "schema_sha256":schema_hash}
            allowed = reason == "eligible"
            decision_id = str(uuid.uuid4())
            c.execute("INSERT INTO dataset_promotion_decisions VALUES(?,?,?,?,?,?,?,?,?,?,?)", (
                decision_id,project_id,opportunity_id,evidence_id,source_fetch_id,
                policy_version,1 if allowed else 0,reason,source_hash or "missing",
                json.dumps(metrics,sort_keys=True),_now(),
            ))
            if not allowed:
                return {"status":"not_promoted","reason":reason,"decision_id":decision_id,"metrics":metrics}
            promotion_id = str(uuid.uuid4())
            c.execute("INSERT INTO dataset_promotions VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", (
                promotion_id,project_id,opportunity_id,evidence_id,source_fetch_id,
                policy_version,schema_hash,len(records),missing_ratio,outlier_ratio,
                source_hash,_now(),
            ))
            verification_id = str(uuid.uuid4())
            note = (
                "Trusted dataset policy promoted this claim using configured schema mapping "
                + ",".join(claim_fields) + "; source SHA-256 " + source_hash
                + "; missing ratio " + str(missing_ratio) + "; outlier ratio " + str(outlier_ratio)
                + ". Semantic field-to-claim mapping is policy configuration, not an LLM judgment."
            )
            c.execute("INSERT INTO evidence_claim_verifications VALUES(?,?,?,?,?,?,?,?)", (
                verification_id,opportunity_id,evidence_id,source_fetch_id,
                "policy:"+policy_version,note,source_hash,_now(),
            ))
        return {"status":"promoted","promotion_id":promotion_id,
                "verification_id":verification_id,"decision_id":decision_id,
                "policy_version":policy_version,"metrics":metrics,
                "evidence_class":"verified_fact"}

    def source_fetches(self, opportunity_id, evidence_id=None):
        with self.db() as c:
            if evidence_id:
                rows = c.execute(
                    "SELECT * FROM source_fetches WHERE opportunity_id=? AND evidence_id=? "
                    "ORDER BY fetched_at DESC",
                    (opportunity_id, evidence_id),
                ).fetchall()
            else:
                rows = c.execute(
                    "SELECT * FROM source_fetches WHERE opportunity_id=? ORDER BY fetched_at DESC",
                    (opportunity_id,),
                ).fetchall()
        return [
            {
                "id": row["id"],
                "opportunity_id": row["opportunity_id"],
                "evidence_id": row["evidence_id"],
                "fetched_at": row["fetched_at"],
                "status": row["status"],
                **json.loads(row["result_json"]),
            }
            for row in rows
        ]

    def _evidence_with_fetch_status(self, db, opportunity_id):
        records = []
        rows = db.execute(
            "SELECT * FROM opportunity_evidence WHERE opportunity_id=? ORDER BY observed_at DESC",
            (opportunity_id,),
        ).fetchall()
        for row in rows:
            fetch = db.execute(
                "SELECT id,status FROM source_fetches WHERE evidence_id=? ORDER BY fetched_at DESC,id DESC LIMIT 1",
                (row["id"],),
            ).fetchone()
            verification = db.execute(
                "SELECT * FROM evidence_claim_verifications WHERE evidence_id=? "
                "ORDER BY verified_at DESC,id DESC LIMIT 1",
                (row["id"],),
            ).fetchone()
            item = dict(row)
            item["latest_fetch_status"] = fetch["status"] if fetch else None
            valid_verification = bool(
                fetch and verification and verification["source_fetch_id"] == fetch["id"]
            )
            item["claim_verification_status"] = (
                "verified_fact" if valid_verification else "unknown"
            )
            item["claim_verification"] = dict(verification) if valid_verification else None
            records.append(item)
        return records

    def assess(self, opportunity_id, findings):
        if not isinstance(findings, dict):
            raise ValueError("findings must be an object")
        with self.db() as c:
            row = c.execute("SELECT id FROM opportunities WHERE id=?", (opportunity_id,)).fetchone()
            if not row:
                raise ValueError("Opportunity not found")
            evidence = self._evidence_with_fetch_status(c, opportunity_id)
            readiness = evaluate_build_readiness(findings.get("readiness"), evidence)
            count = len(evidence)
            status = "insufficient_evidence" if count == 0 else readiness["status"]
            ready = readiness["ready"]
            payload = {
                "status": status,
                "evidence_count": count,
                "findings": findings,
                "build_readiness": readiness,
                "bootstrap_fit": (
                    score_bootstrap_fit(
                        findings.get("capital_profile"),
                        findings.get("capital_evidence"),
                        [item["id"] for item in evidence
                         if item.get("claim_verification_status") == "verified_fact"],
                    )
                    if findings.get("capital_profile") is not None
                    else {"status": "not_assessed", "score": None, "missing_inputs": ["capital_profile"]}
                ),
                "opportunity_fit": (
                    score_opportunity_fit(
                        findings.get("opportunity_fit"),
                        findings.get("opportunity_fit_evidence"),
                        [item["id"] for item in evidence
                         if item.get("claim_verification_status") == "verified_fact"],
                    )
                    if findings.get("opportunity_fit") is not None
                    else {"status": "not_assessed", "score": None,
                          "missing_inputs": ["opportunity_fit profile"]}
                ),
                "decision": "pending_owner_review" if ready else "defer",
                "reason": (
                    "All required readiness dimensions have reachable evidence; explicit owner approval remains required."
                    if ready else
                    "Build is blocked: " + "; ".join(readiness["blocking_reasons"][:8])
                ),
            }
            aid, stamp = str(uuid.uuid4()), _now()
            c.execute("INSERT INTO venture_assessments VALUES(?,?,?,?)",
                      (aid, opportunity_id, json.dumps(payload, sort_keys=True), stamp))
            c.execute("UPDATE opportunities SET stage='researching',updated_at=? WHERE id=?",
                      (stamp, opportunity_id))
        return {"id": aid, **payload}

    def get_assessment(self, assessment_id):
        with self.db() as c:
            row = c.execute(
                "SELECT id,opportunity_id,assessment_json,created_at FROM venture_assessments WHERE id=?",
                (assessment_id,),
            ).fetchone()
        if not row:
            return None
        return {
            "id": row["id"],
            "opportunity_id": row["opportunity_id"],
            "created_at": row["created_at"],
            **json.loads(row["assessment_json"]),
        }

    def get_opportunity(self, opportunity_id):
        with self.db() as c:
            row = c.execute("SELECT * FROM opportunities WHERE id=?", (opportunity_id,)).fetchone()
            if not row:
                return None
            result = dict(row)
            result["evidence"] = self._evidence_with_fetch_status(c, opportunity_id)
            result["assessments"] = []
            for assessment_row in c.execute(
                "SELECT * FROM venture_assessments WHERE opportunity_id=? ORDER BY created_at DESC",
                (opportunity_id,),
            ):
                assessment = dict(assessment_row)
                payload = json.loads(assessment.get("assessment_json") or "{}")
                assessment["status"] = payload.get("status")
                assessment["decision"] = payload.get("decision")
                assessment["build_readiness"] = payload.get("build_readiness")
                assessment["bootstrap_fit"] = payload.get("bootstrap_fit")
                assessment["opportunity_fit"] = payload.get("opportunity_fit")
                assessment["reason"] = payload.get("reason")
                result["assessments"].append(assessment)
            return result

    def opportunities(self):
        with self.db() as c:
            ids = [r["id"] for r in c.execute("SELECT id FROM opportunities")]
        items = [self.get_opportunity(oid) for oid in ids]
        for item in items:
            latest = item.get("assessments", [{}])[0] if item.get("assessments") else {}
            fit = latest.get("bootstrap_fit") or {
                "status": "not_assessed", "score": None, "missing_inputs": ["verified capital profile"]
            }
            item["bootstrap_fit"] = fit
            item["portfolio_priority"] = (
                "bootstrap_candidate" if fit.get("status") == "rankable"
                and fit.get("score") is not None else "needs_verified_capital_evidence"
            )
        items.sort(
            key=lambda item: (
                (item.get("assessments") or [{}])[0].get("opportunity_fit", {}).get("score") is not None,
                (item.get("assessments") or [{}])[0].get("opportunity_fit", {}).get("score")
                if (item.get("assessments") or [{}])[0].get("opportunity_fit", {}).get("score") is not None else -1,
                item["bootstrap_fit"].get("score") is not None,
                item["bootstrap_fit"].get("score") if item["bootstrap_fit"].get("score") is not None else -1,
                item.get("updated_at") or item.get("created_at") or "",
            ),
            reverse=True,
        )
        return items

    def approve_assessment(self, assessment_id, owner_reviewed=False):
        """Advance only after multi-source evidence and an explicit review action."""
        if owner_reviewed is not True:
            raise ValueError("Assessment approval requires an explicit owner review")
        with self.db() as c:
            row = c.execute(
                "SELECT opportunity_id,assessment_json FROM venture_assessments WHERE id=?",
                (assessment_id,)).fetchone()
            if not row:
                raise ValueError("Assessment not found")
            evidence = self._evidence_with_fetch_status(c, row["opportunity_id"])
            unique_sources = {item["source_url"] for item in evidence}
            observations = sum(1 for item in evidence if item["evidence_type"] == "observation")
            if len(unique_sources) < 3 or observations < 2:
                raise ValueError("Assessment requires at least three distinct sources and two direct observations")
            payload = json.loads(row["assessment_json"])
            readiness = evaluate_build_readiness(
                payload.get("findings", {}).get("readiness"), evidence
            )
            if not readiness["ready"]:
                raise ValueError(
                    "Build readiness is incomplete: " + "; ".join(readiness["blocking_reasons"][:8])
                )
            payload["build_readiness"] = readiness
            payload["decision"] = "approved_to_build"
            payload["status"] = "owner_reviewed"
            payload["reviewed_at"] = _now()
            c.execute("UPDATE venture_assessments SET assessment_json=? WHERE id=?",
                      (json.dumps(payload, sort_keys=True), assessment_id))
            c.execute("UPDATE opportunities SET stage='approved_to_build',updated_at=? WHERE id=?",
                      (_now(), row["opportunity_id"]))
        return {"id": assessment_id, **payload}

    def create_business_from_opportunity(self, opportunity_id, name, scale_facts,
                                         owner_approved=False, assessment_approved=False):
        if not owner_approved or not assessment_approved:
            raise ValueError("Business creation requires separate owner and assessment approval")
        opportunity = self.get_opportunity(opportunity_id)
        if not opportunity:
            raise ValueError("Opportunity not found")
        if not opportunity["evidence"]:
            raise ValueError("Business creation requires sourced opportunity evidence")
        with self.db() as c:
            latest = c.execute(
                "SELECT assessment_json FROM venture_assessments WHERE opportunity_id=? ORDER BY created_at DESC LIMIT 1",
                (opportunity_id,)).fetchone()
            current_evidence = self._evidence_with_fetch_status(c, opportunity_id)
        if not latest:
            raise ValueError("Business creation requires a recorded, owner-reviewed assessment approval")
        assessment_payload = json.loads(latest["assessment_json"])
        current_readiness = evaluate_build_readiness(
            assessment_payload.get("findings", {}).get("readiness"), current_evidence
        )
        if (
            assessment_payload.get("decision") != "approved_to_build"
            or assessment_payload.get("build_readiness", {}).get("ready") is not True
            or not current_readiness["ready"]
        ):
            raise ValueError(
                "Business creation requires current, complete, owner-reviewed build readiness: "
                + "; ".join(current_readiness["blocking_reasons"][:8])
            )
        scale = classify_business_scale(scale_facts)
        bid, stamp = str(uuid.uuid4()), _now()
        with self.db() as c:
            try:
                c.execute("INSERT INTO venture_businesses(id,opportunity_id,name,scale_type,stage,created_at,project_id) VALUES(?,?,?,?,?,?,NULL)",
                          (bid, opportunity_id, _text(name, "name"),
                           scale["recommended_scale"], "building", stamp))
                c.execute("UPDATE opportunities SET stage='approved_to_build',updated_at=? WHERE id=?",
                          (stamp, opportunity_id))
            except sqlite3.IntegrityError as exc:
                raise ValueError("A business already exists for this opportunity") from exc
            return {"id": bid, "opportunity_id": opportunity_id, "name": name,
                "scale": scale, "stage": "building", "project_id": None}

    def link_business_project(self, business_id, project_id):
        with self.db() as c:
            if not c.execute("SELECT 1 FROM venture_businesses WHERE id=?", (business_id,)).fetchone():
                raise ValueError("Business not found")
            if not c.execute("SELECT 1 FROM projects WHERE id=?", (project_id,)).fetchone():
                raise ValueError("Business workspace project not found")
            current = c.execute("SELECT project_id FROM venture_businesses WHERE id=?", (business_id,)).fetchone()
            if current["project_id"] and current["project_id"] != project_id:
                raise ValueError("Business is already linked to another workspace")
            c.execute("UPDATE venture_businesses SET project_id=? WHERE id=?", (project_id, business_id))
        return {"business_id": business_id, "project_id": project_id}

    def business(self, business_id):
        with self.db() as c:
            row = c.execute("SELECT * FROM venture_businesses WHERE id=?", (business_id,)).fetchone()
        return dict(row) if row else None


class _Connection:
    def __init__(self, conn): self.conn = conn
    def __enter__(self): return self.conn
    def __exit__(self, kind, value, traceback):
        if kind: self.conn.rollback()
        else: self.conn.commit()
        self.conn.close()
