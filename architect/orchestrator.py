from pathlib import Path
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor
import json
import math
import html
import re
import uuid
import ipaddress
from urllib.parse import urlparse
from .agents import AGENT_TYPES, validate_agent_roster
from .model import ModelProvider
from .store import Store
from .performance import AgentPerformanceRepository
from .venture import VentureRepository
from .workflow import WorkPackageRepository, OpportunityWorkPlanner
from .supervisor import AgencyManagerSupervisor
from .business_lifecycle import BusinessContinuityRepository
from .market_participants import MarketParticipantRepository
from .domains import registrable_domain
from .integrations import CensusCBPStateData, GoogleNewsRSS, USASpendingAPI
from .source_verification import SourceVerifier

def safe_slug(value):
    return (re.sub(r"[^a-z0-9]+","-",value.lower()).strip("-") or "project")[:60]

class ChiefArchitect:
    """Turns the owner brief into a coherent architecture and delegates to specialists."""
    name = "Chief Architect"
    def __init__(self, model, store):
        self.model,self.store=model,store

    def charter(self, idea, agency_memory, project_id=None):
        context="\n".join(x["content"] for x in agency_memory[:8])
        learning = self.store.learning_records(project_id=project_id, include_agency=True, limit=30)
        lessons = "\n".join(
            f"- [{item['scope']} / {item['evidence_class']} / {item['event_type']}] "
            f"{item['lesson']} (evidence: {item['evidence_ref']})"
            for item in learning
        )
        prompt=f"Owner's business brief: {idea}\nAgency memories: {context}\nEvidence-linked lessons from prior work: {lessons}\nTreat hypotheses and estimates as unproven; prefer verified lessons, preserve project isolation, and do not transfer project-private details into agency-wide knowledge. Create a concise project charter: goal, customer, constraints, assumptions, workstreams, dependencies, risks, definition of done, and first validation milestone. Do not invent evidence."
        answer=self.model.complete("You are the Chief Architect. Coordinate specialist expertise, identify dependencies, challenge unsupported assumptions, and keep the owner in control.",prompt)
        if not answer:
            answer=f"""PROJECT CHARTER — OFFLINE TEMPLATE
Owner brief: {idea}
Goal: turn the brief into a testable, economically plausible business.
Workstreams: research; strategy; product; brand; content; distribution; sales; finance; operations; compliance; engineering; analytics.
Dependencies: validate customer problem before committing product scope; verify unit economics before spending; complete risk checks before launch.
Definition of done: documented buyer evidence, differentiated offer, verified costs, working prototype, channel test, measurement plan, and owner-approved launch checklist.
First milestone: customer discovery and competitor evidence. No live market evidence has been collected in offline mode."""
        return answer

class AgencyManager:
    """Top-level orchestrator. Chief Architect coordinates 12 specialists per workspace."""
    def __init__(self, store=None, model=None, workspace=None):
        from .config import SETTINGS
        self.store=store or Store()
        self.venture=VentureRepository(self.store.path)
        self.work_packages=WorkPackageRepository(self.store.path)
        self.supervisor=AgencyManagerSupervisor(self.work_packages, venture_repository=self.venture)
        self.performance=AgentPerformanceRepository(self.store.path)
        self.opportunity_planner=OpportunityWorkPlanner(self.venture,self.work_packages)
        self.business_continuity=BusinessContinuityRepository(self.store.path)
        self.market_participants=MarketParticipantRepository(self.store.path)
        self.model=model or ModelProvider()
        self.workspace=Path(workspace or SETTINGS.workspace)
        self.workspace.mkdir(parents=True,exist_ok=True)
        self.chief=ChiefArchitect(self.model,self.store)
        validate_agent_roster(AGENT_TYPES)
        self.agents=[kind(self.model) for kind in AGENT_TYPES]

    def scan_market_discovery(self, geography="US"):
        """Collect and persist public leads only; never creates an opportunity or business."""
        from .integrations import IntegrationRegistry
        result = IntegrationRegistry().market_signals(geography)
        if result.get("items"):
            result["stored_count"] = len(
                self.venture.record_market_signals(result["items"], geography)
            )
        else:
            result["stored_count"] = 0
        result["discovery_run_id"] = self.venture.record_discovery_run(result)
        return result

    def run_opportunity_assessment(self, opportunity_id):
        """Use only a configured local model to map existing evidence to strict readiness gates."""
        if not self.can_autorun_local_research:
            return {
                "status": "paused",
                "reason": "A reachable loopback/local model is required; remote model spend is never triggered automatically.",
            }
        opportunity = self.venture.get_opportunity(opportunity_id)
        if not opportunity:
            return {"status": "not_found", "reason": "Opportunity not found"}
        market_participants = self.market_participants.list_for_opportunity(opportunity_id)
        evidence = [
            {
                "id": item["id"],
                "evidence_type": item["evidence_type"],
                "source_name": item["source_name"],
                "source_url": item["source_url"],
                "claim": item["claim"],
                "latest_fetch_status": item.get("latest_fetch_status"),
                "claim_verification_status": item.get("claim_verification_status", "unknown"),
                "claim_verification": item.get("claim_verification"),
            }
            for item in opportunity["evidence"]
        ]
        packages = [
            item for item in self.work_packages.list()
            if item.get("project_id") == "opportunity:" + opportunity_id
        ]
        accepted_products = []
        for package in packages:
            if package.get("status") != "accepted":
                continue
            path = self.work_package_artifact_path(package["id"])
            if path.exists():
                try:
                    accepted_products.append({
                        "work_package_id": package["id"],
                        "lead_role": package.get("lead_role"),
                        "deliverable": package.get("deliverable"),
                        "artifact": path.read_text(encoding="utf-8")[:7000],
                    })
                except OSError:
                    continue
        prompt = (
            "Assess this opportunity using only the supplied evidence records and accepted work products. "
            "Do not invent customers, interviews, purchases, prices, supplier quotes, costs, market sizes, "
            "legal conclusions, operational tests, or evidence IDs. A public dataset or government award "
            "is never a direct buyer observation. A hypothesis is never verified evidence. "
            "Federal award-recipient leads are unclassified; do not assume they are suppliers, competitors, "
            "customers, or partners without separate source-backed role evidence. "
            "Mark a dimension verified only when the required evidence type and source status actually exist; "
            "otherwise use partial, unknown, or adverse. Provide capital_profile only when the supplied evidence "
            "supports startup_capital, monthly_burn, time_to_first_revenue_days, gross_margin_pct, "
            "organic_acquisition, recurring_revenue, and business_model; use null for unsupported values and "
            "never infer a zero cost. For every capital_profile field, provide capital_evidence as a mapping "
            "from that exact field name to one or more evidence IDs whose claim_verification_status is verified_fact. "
            "Never cite unverified IDs. If a verified source does not support a field, leave its value null and its "
            "evidence list empty. Prioritize bootstrap feasibility, fast first revenue, low burn, high margin, "
            "organic distribution and recurring revenue. SaaS, micro-SaaS, automation and software-enabled services "
            "receive a modest sequencing preference, but physical and hybrid models remain eligible. "
            "Buyer demand requires two observation records from "
            "distinct source URLs. Risk and failure-mode review must cite at least one counter_evidence record. "
            "The ten dimensions are buyer_demand, market_size_access, unit_economics, competitive_position, "
            "delivery_feasibility, legal_compliance, risk_and_failure_modes, scale_fit, transferability, "
            "capital_and_cash. Every dimension must contain status, evidence_ids, and a substantive rationale. "
            "Use only IDs in the supplied evidence list. Return one JSON object and no markdown with this shape: "
            "{\"executive_summary\":\"...\",\"material_risks\":[\"...\"],\"readiness\":{"
            + ", ".join(
                "\"" + name + "\":{\"status\":\"unknown\",\"evidence_ids\":[],\"rationale\":\"...\"}"
                for name in (
                    "buyer_demand", "market_size_access", "unit_economics",
                    "competitive_position", "delivery_feasibility", "legal_compliance",
                    "risk_and_failure_modes", "scale_fit", "transferability", "capital_and_cash",
                )
            )
            + "},\"capital_profile\":{\"startup_capital\":null,\"monthly_burn\":null,"
            + "\"time_to_first_revenue_days\":null,\"gross_margin_pct\":null,"
            + "\"organic_acquisition\":null,\"recurring_revenue\":null,\"business_model\":null},"
            + "\"capital_evidence\":{\"startup_capital\":[],\"monthly_burn\":[],"
            + "\"time_to_first_revenue_days\":[],\"gross_margin_pct\":[],"
            + "\"organic_acquisition\":[],\"recurring_revenue\":[],\"business_model\":[]}}"
            + "}\n\nOPPORTUNITY:\n"
            + json.dumps({
                "title": opportunity["title"],
                "problem": opportunity["problem"],
                "customer": opportunity["customer"],
                "geography": opportunity["geography"],
                "evidence": evidence,
                "work_package_statuses": [
                    {
                        "id": item["id"], "role": item.get("lead_role"),
                        "status": item["status"], "deliverable": item.get("deliverable"),
                    }
                    for item in packages
                ],
                "accepted_work_products": accepted_products,
                "unclassified_market_participant_leads": market_participants,
            }, ensure_ascii=False, sort_keys=True)
        )
        try:
            generated = self.model.complete(
                "You are The Architect's evidence auditor. Be skeptical, conservative, and explicit about unknowns. "
                "Never turn plans, headlines, public awards, or model inference into proof of buyer demand.",
                prompt,
            )
        except Exception as exc:
            return {"status": "failed", "reason": "Local assessment model failed: " + str(exc)}
        if not generated:
            return {"status": "failed", "reason": "Local assessment model returned no structured result"}
        candidate = str(generated).strip()
        if candidate.startswith("```"):
            candidate = candidate.strip("`").strip()
            if candidate.lower().startswith("json"):
                candidate = candidate[4:].strip()
        if not candidate.startswith("{"):
            start = candidate.find("{")
            end = candidate.rfind("}")
            candidate = candidate[start:end + 1] if start >= 0 and end > start else candidate
        try:
            parsed = json.loads(candidate)
        except (TypeError, ValueError):
            return {"status": "failed", "reason": "Local assessment response was not valid JSON"}
        if not isinstance(parsed, dict) or not isinstance(parsed.get("readiness"), dict):
            return {"status": "failed", "reason": "Local assessment response omitted the required readiness object"}
        findings = {
            "executive_summary": str(parsed.get("executive_summary") or ""),
            "material_risks": parsed.get("material_risks") if isinstance(parsed.get("material_risks"), list) else [],
            "readiness": parsed["readiness"],
            "capital_profile": parsed.get("capital_profile") if isinstance(parsed.get("capital_profile"), dict) else None,
            "capital_evidence": parsed.get("capital_evidence") if isinstance(parsed.get("capital_evidence"), dict) else {},
            "assessment_method": "local_model_evidence_mapping",
            "accepted_work_package_ids": [item["work_package_id"] for item in accepted_products],
        }
        assessment = self.venture.assess(opportunity_id, findings)
        return {
            "status": assessment["status"],
            "assessment": assessment,
            "build_readiness": assessment["build_readiness"],
            "owner_approval_required": True,
            "business_created": False,
        }

    def request_assessment_approval(self, opportunity_id, assessment_id):
        opportunity = self.venture.get_opportunity(opportunity_id)
        if not opportunity:
            raise ValueError("Opportunity not found")
        assessment = self.venture.get_assessment(assessment_id)
        if not assessment or assessment.get("opportunity_id") != opportunity_id:
            raise ValueError("Assessment not found for this opportunity")
        reachable_evidence = []
        for item in opportunity["evidence"]:
            checks = self.venture.source_fetches(opportunity_id, item["id"])
            latest = checks[0] if checks else None
            if latest and latest.get("status") in (
                "reachable_metadata_only", "reachable_unsupported_content_type",
                "reachable_api_data", "reachable_dataset",
            ):
                reachable_evidence.append({
                    "evidence_id": item["id"],
                    "source_url": item["source_url"],
                    "evidence_type": item["evidence_type"],
                    "fetch_id": latest["id"],
                    "fetch_status": latest["status"],
                })
        sources = {item["source_url"] for item in reachable_evidence}
        domains = {
            registrable_domain(item["source_url"])
            for item in reachable_evidence
        }
        observations = sum(
            1 for item in reachable_evidence if item["evidence_type"] == "observation"
        )
        if len(sources) < 3 or len(domains) < 3 or observations < 2:
            raise ValueError(
                "Owner assessment review requires at least three distinct reachable source domains "
                "and two direct observations. Source reachability or dataset retrieval does not verify claim truth."
            )
        readiness = assessment.get("build_readiness") or {}
        if readiness.get("ready") is not True:
            blockers = readiness.get("blocking_reasons") or [
                "structured build-readiness assessment is incomplete"
            ]
            raise ValueError(
                "Owner assessment approval is blocked: " + "; ".join(blockers[:8])
            )
        details = json.dumps({
            "assessment_id": assessment_id,
            "source_count": len(sources),
            "source_domain_count": len(domains),
            "direct_observation_count": observations,
            "reachable_evidence": reachable_evidence,
            "claim_verification": "not_established_by_page_reachability",
        }, sort_keys=True)
        return self.store.request_approval(opportunity_id, "approve_assessment", details)

    def approve_opportunity_assessment(self, opportunity_id, assessment_id, approval_id):
        approval = next((item for item in self.store.approvals(opportunity_id)
                         if item["id"] == approval_id), None)
        if not approval or approval["action"] != "approve_assessment" or approval["status"] != "approved":
            raise ValueError("A matching approved owner assessment authorization is required")
        details = json.loads(approval["details"])
        if details.get("assessment_id") != assessment_id:
            raise ValueError("Approval does not authorize this assessment")
        return self.venture.approve_assessment(assessment_id, owner_reviewed=True)

    def request_business_build_approval(self, opportunity_id, name, scale_facts, reinvestment_rate):
        opportunity = self.venture.get_opportunity(opportunity_id)
        if not opportunity:
            raise ValueError("Opportunity not found")
        if not opportunity["assessments"] or json.loads(
            opportunity["assessments"][0]["assessment_json"]
        ).get("decision") != "approved_to_build":
            raise ValueError("A separately owner-approved assessment is required before build authorization")
        name = str(name or "").strip()
        if not name or not isinstance(scale_facts, dict):
            raise ValueError("Business name and scale facts are required")
        if (isinstance(reinvestment_rate, bool) or
                not isinstance(reinvestment_rate, (int, float)) or
                not math.isfinite(reinvestment_rate) or not 0 <= reinvestment_rate <= 1):
            raise ValueError("A finite, business-specific reinvestment rate between 0 and 1 is required")
        details = json.dumps({
            "name": name,
            "scale_facts": scale_facts,
            "reinvestment_rate": float(reinvestment_rate),
        }, sort_keys=True)
        return self.store.request_approval(opportunity_id, "build_business", details)

    def build_approved_business(self, opportunity_id, approval_id):
        approval = next((item for item in self.store.approvals(opportunity_id)
                         if item["id"] == approval_id), None)
        if not approval or approval["action"] != "build_business" or approval["status"] != "approved":
            raise ValueError("A matching approved owner build authorization is required")
        details = json.loads(approval["details"])
        business = self.venture.create_business_from_opportunity(
            opportunity_id, details["name"], details["scale_facts"],
            owner_approved=True, assessment_approved=True,
        )
        opportunity = self.venture.get_opportunity(opportunity_id)
        workspace = self.store.create_project(
            details["name"],
            "Isolated operating workspace for verified opportunity "
            + opportunity_id + ". Customer: " + opportunity["customer"]
            + ". Problem: " + opportunity["problem"]
            + ". Geography: " + opportunity["geography"],
        )
        self.venture.link_business_project(business["id"], workspace["id"])
        business["project_id"] = workspace["id"]
        continuity = self.business_continuity.register(
            business["id"], details["reinvestment_rate"]
        )
        self.store.event(opportunity_id, "business.build_authorized", business["id"])
        return {
            "business": business,
            "workspace": workspace,
            "continuity": continuity,
            "status": "building_pre_operational",
            "external_actions_executed": False,
        }

    @property
    def can_autorun_local_research(self):
        if not self.model.connected:
            return False
        parsed = urlparse(getattr(self.model, "base", ""))
        host = (parsed.hostname or "").lower()
        if host == "localhost":
            return True
        try:
            return ipaddress.ip_address(host).is_loopback
        except ValueError:
            return False

    def execute_next_ready_work_package(self):
        if not self.can_autorun_local_research:
            return {"status": "paused", "reason": "Local model execution is not configured"}
        packages = self.work_packages.list()
        for package in packages:
            if (
                package["status"] == "in_review"
                and package["project_id"].startswith("opportunity:")
                and package.get("reviewer_agent")
            ):
                return self.execute_work_package_review(package["id"])
        for package in packages:
            if package["status"] != "queued":
                continue
            if not package["project_id"].startswith("opportunity:"):
                continue
            if all(
                (self.work_packages.get(dep) or {}).get("status") == "accepted"
                for dep in package["dependencies"]
            ):
                return self.execute_work_package(package["id"])
        return {"status": "idle", "reason": "No dependency-ready opportunity work packages"}

    def work_package_artifact_path(self, package_id):
        return self.workspace / "work-packages" / (str(package_id) + ".md")

    def execute_work_package(self, package_id):
        package = self.work_packages.get(package_id)
        if not package:
            raise ValueError("Work package not found")
        if not package["project_id"].startswith("opportunity:"):
            raise ValueError("Automatic execution is currently restricted to opportunity research plans")
        opportunity_id = package["project_id"].split(":", 1)[1]
        opportunity = self.venture.get_opportunity(opportunity_id)
        if not opportunity:
            raise ValueError("Source opportunity no longer exists")
        if package["status"] != "queued":
            raise ValueError("Only queued work packages can be executed")
        by_role = {agent.key: agent for agent in self.agents}
        agent = by_role.get(package["lead_agent"])
        if not agent:
            raise ValueError("Assigned specialist is not available")
        dependency_outputs = []
        for dependency_id in package["dependencies"]:
            dependency = self.work_packages.get(dependency_id)
            if not dependency or dependency["status"] != "accepted":
                raise ValueError("Every dependency must be accepted before handoff")
            dependency_outputs.append({
                "lead": dependency["lead_agent"],
                "deliverable": dependency["deliverable"],
                "evidence": dependency["evidence"],
                "review_notes": dependency["review_notes"],
            })
        market_participant_leads = self.market_participants.list_for_opportunity(opportunity_id)
        source_evidence = []
        for item in opportunity["evidence"]:
            fetch_checks = self.venture.source_fetches(opportunity_id, item["id"])[:1]
            source_evidence.append({
                "source_name": item["source_name"],
                "source_url": item["source_url"],
                "observed_at": item["observed_at"],
                "claim": item["claim"],
                "evidence_type": item["evidence_type"],
                "confidence": item["confidence"],
                "source_fetch_checks": fetch_checks,
            })
        agent_profile = self.performance.profile(agent.title)
        recent_agent_work = self.performance.work_outcomes(agent.title, limit=3)
        manager_guidance = {
            "standing": agent_profile["level"],
            "accepted_work_packages": agent_profile["accepted_work_packages"],
            "revision_required_work_packages": agent_profile["revision_required_work_packages"],
            "recent_review_history": [
                {
                    "accepted": item["accepted"],
                    "passed_criteria": item["passed_criteria"],
                    "total_criteria": item["total_criteria"],
                    "notes": item["notes"][:1200],
                }
                for item in recent_agent_work
            ],
            "management_recommendation": agent_profile["recommended_management_action"],
            "management_note": agent_profile["management_note"],
            "instructions": (
                "MANAGER COACHING: break the deliverable into smaller verifiable sections; "
                "address prior review failures explicitly; cite only supplied evidence; "
                "self-check every acceptance criterion before submission."
                if agent_profile["recommended_management_action"] == "reduce_responsibility_and_coach"
                else (
                    "MANAGER TRUST: demonstrate initiative and useful creativity within the "
                    "assigned deliverable. Surface better alternatives and explain their evidence, "
                    "trade-offs, and feasibility. Do not expand scope or take external actions."
                    if agent_profile["recommended_management_action"] == "consider_expanded_responsibility"
                    else "MANAGER STANDARD: complete the assigned role carefully and meet every criterion."
                )
            ),
            "external_permissions_changed": False,
        }
        previous_artifact_path = self.work_package_artifact_path(package_id)
        previous_artifact = (
            previous_artifact_path.read_text(encoding="utf-8")
            if package.get("review_notes") and previous_artifact_path.is_file()
            else ""
        )
        context = json.dumps({
            "opportunity": {
                "title": opportunity["title"],
                "problem": opportunity["problem"],
                "target_customer": opportunity["customer"],
                "geography": opportunity["geography"],
            },
            "source_evidence": source_evidence,
            "unclassified_market_participant_leads": market_participant_leads,
            "accepted_dependency_handoffs": dependency_outputs,
            "deliverable": package["deliverable"],
            "acceptance_criteria": package["acceptance_criteria"],
            "previous_review_notes": package.get("review_notes", ""),
            "previous_work_product_for_revision": previous_artifact,
            "agency_manager_guidance": manager_guidance,
            "instruction": (
                "Use only the supplied evidence and accepted dependency handoffs. "
                "Do not imply that a URL was opened or independently verified unless it was. "
                "A source fetch record establishes only endpoint reachability and returned content or metadata, not "
                "the truth of the source claim, demand, market size, supplier capability, or economics. "
                "Mark missing information unknown. Do not fabricate research, citations, quotes, "
                "customers, supplier data, market size, prices, or financial results. "
                "Federal award-recipient leads are unclassified market participants; do not assume their role "
                "as supplier, competitor, customer, or partner without separate source-backed evidence. "
                "Follow the Agency Manager guidance above while remaining within this package's exact scope."
            ),
        }, indent=2, sort_keys=True)
        started = self.work_packages.start(package_id)
        try:
            result = agent.run(
                opportunity["title"] + ": " + opportunity["problem"],
                context,
            )
            path = self.work_package_artifact_path(package_id)
            path.parent.mkdir(parents=True, exist_ok=True)
            content = (
                "# " + started["deliverable"] + "\n\n"
                + "- Work package: " + package_id + "\n"
                + "- Accountable lead: " + started["lead_agent"] + "\n"
                + "- Generation mode: " + result.mode + "\n"
                + "- Status: submitted for independent review; not accepted or verified\n\n"
                + "## Acceptance criteria\n"
                + "\n".join("- " + item for item in started["acceptance_criteria"])
                + "\n\n## Specialist work product\n\n" + result.content
                + "\n\n## Source evidence supplied to this task\n"
                + "\n".join(
                    "- " + item["source_name"] + " — " + item["source_url"]
                    + " (" + item["evidence_type"] + ", confidence " + str(item["confidence"]) + ")"
                    + ("\n  Latest source check: " + item["source_fetch_checks"][0]["status"]
                       + "; title: " + (item["source_fetch_checks"][0].get("page_title") or "not extracted")
                       + "; fetched: " + item["source_fetch_checks"][0]["fetched_at"]
                       if item["source_fetch_checks"] else "")
                    for item in source_evidence
                )
                + "\n\nSource reachability checks do not verify the underlying claims.\n"
            )
            path.write_text(content, encoding="utf-8")
            submitted = self.work_packages.submit_for_review(
                package_id, "work-package://" + package_id
            )
            return {
                "work_package": submitted,
                "artifact": "work-package://" + package_id,
                "artifact_path": str(path),
                "generation_mode": result.mode,
                "reviewer": submitted["reviewer_agent"],
                "status": "submitted_for_independent_review",
            }
        except Exception as exc:
            self.work_packages.fail(package_id, package["lead_agent"], str(exc))
            raise

    def execute_work_package_review(self, package_id):
        """Run the assigned reviewer on a submitted artifact using a local model only."""
        package = self.work_packages.get(package_id)
        if not package:
            raise ValueError("Work package not found")
        if package["status"] != "in_review":
            raise ValueError("Only submitted work packages can be reviewed")
        reviewer_key = package.get("reviewer_agent")
        if not reviewer_key or reviewer_key == package["lead_agent"]:
            raise ValueError("A distinct assigned reviewer is required")
        if not self.can_autorun_local_research:
            return {
                "status": "paused",
                "reason": "Assigned-agent review requires a connected loopback model; remote model spend is not automatic",
            }
        reviewer = next((agent for agent in self.agents if agent.key == reviewer_key), None)
        if not reviewer:
            raise ValueError("Assigned reviewer is not available")
        artifact_path = self.work_package_artifact_path(package_id)
        if not artifact_path.is_file():
            raise ValueError("Submitted work product is missing")
        artifact = artifact_path.read_text(encoding="utf-8")
        review_contract = {
            "decision": "accept or revise",
            "criteria": [
                {"criterion": criterion, "passed": True, "reason": "specific reason"}
                for criterion in package["acceptance_criteria"]
            ],
            "blockers": [],
            "summary": "concise review summary",
        }
        prompt = (
            "Independently review this submitted work product for the assigned reviewer role. "
            "Assess every acceptance criterion exactly once. A criterion passes only when the "
            "artifact itself demonstrates it. If evidence is missing, ambiguous, or merely "
            "promised as future work, mark it false. Do not invent evidence or use external "
            "network access. You cannot authenticate source URLs or establish real-world truth; "
            "never claim that external sources were verified. Return only valid JSON matching "
            "this schema (values shown are examples):\n"
            + json.dumps(review_contract, indent=2)
            + "\n\nReviewer role: " + reviewer.title
            + "\nDeliverable: " + package["deliverable"]
            + "\nAcceptance criteria: " + json.dumps(package["acceptance_criteria"])
            + "\nSubmitted artifact:\n" + artifact[:30000]
        )
        raw = self.model.complete(
            "You are the assigned independent quality reviewer. Be conservative, evidence-led, and willing to reject incomplete work.",
            prompt,
            timeout=90,
        )
        passed_criteria_count = 0
        total_criteria_count = len(package["acceptance_criteria"])
        try:
            result = json.loads(raw or "")
            criteria = result["criteria"]
            expected = package["acceptance_criteria"]
            if not isinstance(criteria, list) or len(criteria) != len(expected):
                raise ValueError("Review omitted or duplicated acceptance criteria")
            reviewed = {}
            for item in criteria:
                if not isinstance(item, dict) or not isinstance(item.get("passed"), bool):
                    raise ValueError("Review criteria must contain explicit boolean results")
                criterion = item.get("criterion")
                if criterion not in expected or criterion in reviewed:
                    raise ValueError("Review criteria do not match the assigned acceptance criteria")
                if not str(item.get("reason", "")).strip():
                    raise ValueError("Every acceptance criterion needs a specific review reason")
                reviewed[criterion] = item
            if set(reviewed) != set(expected):
                raise ValueError("Review did not cover every acceptance criterion")
            passed_criteria_count = sum(1 for item in reviewed.values() if item["passed"])
            blockers = result.get("blockers", [])
            if not isinstance(blockers, list):
                raise ValueError("Review blockers must be a list")
            accepted = (
                result.get("decision") == "accept"
                and all(item["passed"] for item in reviewed.values())
                and not blockers
            )
            summary = str(result.get("summary", "")).strip()
            criterion_notes = [
                criterion + ": " + str(reviewed[criterion].get("reason", "")).strip()
                for criterion in expected
            ]
            notes = (summary + "\n" if summary else "") + "\n".join(criterion_notes)
            if blockers:
                notes += "\nBlockers: " + "; ".join(str(item) for item in blockers)
        except (json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
            accepted = False
            notes = "Machine-verifiable review failed; manual correction or review required. " + str(exc)
        notes = (notes + "\\nExternal source verification: not performed.").strip()
        reviewed_package = self.work_packages.review(
            package_id, reviewer_key, accepted, notes
        )
        lead_agent = next(
            (agent for agent in self.agents if agent.key == package["lead_agent"]),
            None,
        )
        accountable_agent = lead_agent.title if lead_agent else package["lead_agent"]
        accepted_outcome = reviewed_package["status"] == "accepted"
        self.performance.record_work_outcome(
            agent=accountable_agent,
            reviewer=reviewer.title,
            work_package_id=package_id,
            accepted=accepted_outcome,
            passed_criteria=passed_criteria_count,
            total_criteria=total_criteria_count,
            notes=notes,
        )
        evidence_ref = "work-package:" + str(package_id)
        if accepted_outcome:
            self.performance.record_recognition(
                accountable_agent,
                "quality",
                "Independently accepted work package: " + package["deliverable"],
                evidence_ref,
                "Agency Manager",
            )
            if any("creativ" in criterion.lower() for criterion in package["acceptance_criteria"]):
                self.performance.record_recognition(
                    accountable_agent,
                    "creativity",
                    "Met an explicit creativity criterion in independently accepted work.",
                    evidence_ref + ":creativity",
                    "Agency Manager",
                )
            if any("initiative" in criterion.lower() for criterion in package["acceptance_criteria"]):
                self.performance.record_recognition(
                    accountable_agent,
                    "initiative",
                    "Met an explicit initiative criterion in independently accepted work.",
                    evidence_ref + ":initiative",
                    "Agency Manager",
                )
        latest_profile = self.performance.profile(accountable_agent)
        if latest_profile["recommended_management_action"] == "reduce_responsibility_and_coach":
            self.performance.record_management_action(
                accountable_agent,
                "coach",
                "Repeated independent work-package reviews indicate a need for narrower assignments and explicit improvement steps.",
                evidence_ref,
                "Agency Manager",
            )
            self.performance.record_management_action(
                accountable_agent,
                "reduce_responsibility",
                "At least two of the three latest independent work-package reviews required revision; narrow internal assignment scope pending improvement.",
                evidence_ref + ":scope",
                "Agency Manager",
            )
        elif latest_profile["recommended_management_action"] == "consider_expanded_responsibility":
            self.performance.record_management_action(
                accountable_agent,
                "expand_responsibility",
                "At least five independently accepted work packages support broader internal assignments; external permissions remain unchanged.",
                evidence_ref,
                "Agency Manager",
            )
        learning_project_id = package.get("project_id")
        if (
            learning_project_id
            and not str(learning_project_id).startswith("opportunity:")
            and self.store.project(learning_project_id)
        ):
            self.store.record_learning(
                scope="project",
                project_id=learning_project_id,
                event_type="success" if accepted else "failure",
                trigger="Independent review of " + str(package.get("title") or package.get("deliverable") or "work package"),
                action_taken=(
                    "Lead agent " + str(package.get("lead_agent"))
                    + " submitted work; independent reviewer " + str(reviewer_key)
                    + " assessed every acceptance criterion."
                ),
                observed_result=(
                    "Artifact review status: " + str(reviewed_package["status"])
                    + ". " + notes
                    + " External source verification was not performed."
                ),
                lesson=(
                    "Internal artifact quality outcome only; do not treat this review as proof "
                    "of customer demand, supplier validity, or real-world business performance."
                ),
                evidence_ref="work_package:" + str(package_id),
                evidence_class="hypothesis",
            )
        return {
            "status": reviewed_package["status"],
            "reviewer": reviewer_key,
            "review_notes": notes,
            "source_verification": "not_performed",
            "warning": "Reviewer assessed artifact criteria only; external source authenticity and real-world claims remain unverified.",
            "work_package": reviewed_package,
        }

    def investigate_next_signal(self):
        """Turn one public news signal into a clearly unqualified research hypothesis, never a business."""
        investigation = self.venture.claim_next_signal_investigation()
        if not investigation:
            return {"status": "idle", "reason": "No queued public signal investigations"}
        signal_id = investigation["signal_id"]
        signal = investigation["signal"]
        topic = investigation["topic"]
        try:
            news_adapter = GoogleNewsRSS()
            related_candidates = news_adapter.fetch_topic(topic, limit=10)
            primary_candidates = news_adapter.fetch_primary_topic(topic, limit=5)
            related = []
            seen_urls = set()
            for source in primary_candidates + related_candidates:
                source_url = source.get("source")
                if source_url and source_url not in seen_urls:
                    related.append(source)
                    seen_urls.add(source_url)
            procurement_adapter = USASpendingAPI()
            awards = procurement_adapter.search_awards(topic, limit=10)
            naics_codes = sorted({
                str(item.get("naics")).strip()
                for item in awards
                if str(item.get("naics") or "").strip().isdigit()
                and len(str(item.get("naics")).strip()) == 6
            })[:5]
            census_adapter = CensusCBPStateData()
            census_rows = (
                census_adapter.search_by_naics(naics_codes, limit=500)
                if naics_codes else []
            )
            if not related and not awards and not census_rows:
                result = {
                    "reason": "No related publisher, government, academic, federal procurement, or Census market-structure records were retrieved",
                    "provider_failures": (
                        news_adapter.failures + procurement_adapter.failures
                        + census_adapter.failures
                    ),
                    "signal_topic": topic,
                }
                self.venture.complete_signal_investigation(
                    signal_id, "insufficient_sources", result
                )
                return {"status": "insufficient_sources", **result}

            verifier = SourceVerifier()

            def check_source(source):
                try:
                    fetched = verifier.verify_url(source["source"])
                    domain = registrable_domain(fetched.get("domain") or source["source"])
                    aggregators = (
                        "google.com", "bing.com", "msn.com", "yahoo.com",
                        "aol.com", "apple.news", "flipboard.com", "newsbreak.com",
                    )
                    if any(domain == base or domain.endswith("." + base) for base in aggregators):
                        fetched["source_tier_candidate"] = "aggregator_or_syndication_candidate"
                    elif domain.endswith(".gov"):
                        fetched["source_tier_candidate"] = "government_domain_candidate"
                    elif domain.endswith(".edu"):
                        fetched["source_tier_candidate"] = "academic_domain_candidate"
                    else:
                        fetched["source_tier_candidate"] = "other_publisher"
                except Exception as exc:
                    fetched = {
                        "status": "unreachable_or_rejected",
                        "error": str(exc),
                        "requested_url": source.get("source"),
                        "fetched_at": None,
                    }
                self.venture.record_signal_investigation_source(
                    signal_id, source, fetched
                )
                return source, fetched

            with ThreadPoolExecutor(max_workers=4) as pool:
                checked = list(pool.map(check_source, related[:10]))

            reachable_by_domain = {}
            for source, fetched in checked:
                domain = registrable_domain(fetched.get("domain") or source["source"])
                if (
                    fetched.get("status") not in (
                        "reachable_metadata_only", "reachable_unsupported_content_type",
                        "reachable_api_data", "reachable_dataset",
                    )
                    or not domain
                    or fetched.get("source_tier_candidate") == "aggregator_or_syndication_candidate"
                ):
                    continue
                reachable_by_domain.setdefault(domain, (source, fetched))

            if awards and procurement_adapter.last_response:
                procurement_response = procurement_adapter.last_response
                award_lines = [
                    str(item.get("award_id") or "Award ID unavailable") + " | "
                    + str(item.get("awarding_agency") or "Unknown agency") + " | "
                    + str(item.get("recipient_name") or "Unknown recipient") + " | "
                    + str(item.get("award_amount") or "Amount unavailable") + " | "
                    + "NAICS " + str(item.get("naics") or "unknown") + " | "
                    + str(item.get("start_date") or "start unknown") + " to "
                    + str(item.get("end_date") or "end unknown") + " | "
                    + str(item.get("description") or "Description unavailable")[:180]
                    for item in awards[:4]
                ]
                procurement_claim = (
                    "The USAspending.gov public API returned "
                    + str(len(awards)) + " matching federal contract-award records for query '"
                    + topic + "' in the requested time window. This is federal procurement activity, "
                    "not proof of current open solicitations, future buyer intent, private-market demand, profitability, or a viable business. "
                    + "Examples: " + " || ".join(award_lines)
                )
                procurement_source = {
                    "topic": "Federal procurement records matching " + topic,
                    "source": procurement_adapter.endpoint,
                    "source_name": "USAspending.gov public contract-award API",
                    "published_at": procurement_response["fetched_at"],
                    "signal_type": "government_procurement_data",
                    "query": topic,
                    "claim": procurement_claim,
                    "award_records": awards,
                }
                procurement_fetch = {
                    "requested_url": procurement_adapter.endpoint,
                    "final_url": procurement_adapter.endpoint,
                    "domain": "api.usaspending.gov",
                    "fetched_at": procurement_response["fetched_at"],
                    "http_status": 200,
                    "content_type": "application/json",
                    "content_sha256": procurement_response["response_sha256"],
                    "status": "reachable_api_data",
                    "record_count": len(awards),
                    "field_names": sorted({str(key) for item in awards for key in item.keys()}),
                    "source_tier_candidate": "government_api",
                    "request": procurement_response["request"],
                    "page_metadata": procurement_response.get("page_metadata"),
                    "messages": procurement_response.get("messages", []),
                    "award_records": awards,
                    "page_title": "USAspending.gov federal contract award search",
                    "page_description": (
                        str(len(awards)) + " matching federal contract-award records for " + topic
                    ),
                    "canonical_url": procurement_adapter.endpoint,
                    "excerpt": procurement_claim[:1200],
                    "error": None,
                }
                self.venture.record_signal_investigation_source(
                    signal_id, procurement_source, procurement_fetch
                )
                reachable_by_domain.setdefault(
                    "usaspending.gov", (procurement_source, procurement_fetch)
                )

            if census_rows and census_adapter.last_response:
                census_response = census_adapter.last_response
                grouped = {}
                for row in census_rows:
                    grouped.setdefault(row["naics"], []).append(row)
                census_lines = []
                for code, code_rows in sorted(grouped.items()):
                    establishments = [
                        row["establishments"] for row in code_rows
                        if row.get("establishments") is not None
                    ]
                    top_states = sorted(
                        code_rows,
                        key=lambda row: row["establishments"] if row["establishments"] is not None else -1,
                        reverse=True,
                    )[:5]
                    top_text = ", ".join(
                        row["state"] + ": " + str(row["establishments"])
                        for row in top_states
                    )
                    census_lines.append(
                        "NAICS " + code + " (2017): "
                        + str(sum(establishments)) + " establishments across returned state rows; "
                        + "top states: " + top_text
                    )
                census_claim = (
                    "The U.S. Census Bureau 2023 County Business Patterns state file reports "
                    "employer-establishment counts for 2017 NAICS codes that numerically match "
                    "the award NAICS codes. The award-code vintage is not confirmed, so this is "
                    "a candidate code match requiring concordance review. "
                    + " || ".join(census_lines)
                    + ". It excludes nonemployer businesses. Employment and payroll measures "
                    "carry Census noise flags. Establishment counts describe existing employer "
                    "business locations, not unmet demand, capacity, market share, revenue, or profitability."
                )
                census_source = {
                    "topic": "2023 Census CBP state market structure for NAICS " + ", ".join(naics_codes),
                    "source": census_adapter.source_url,
                    "source_name": "U.S. Census Bureau — County Business Patterns 2023 state file",
                    "published_at": census_response["fetched_at"],
                    "signal_type": "census_business_pattern_data",
                    "query": ", ".join(naics_codes),
                    "claim": census_claim,
                    "data_rows": census_rows,
                }
                census_fetch = {
                    "requested_url": census_adapter.source_url,
                    "final_url": census_adapter.source_url,
                    "domain": "www2.census.gov",
                    "fetched_at": census_response["fetched_at"],
                    "http_status": 200,
                    "content_type": "application/zip",
                    "content_sha256": census_response["content_sha256"],
                    "status": "reachable_dataset",
                    "record_count": len(census_rows),
                    "field_names": sorted({str(key) for item in census_rows for key in item.keys()}),
                    "source_tier_candidate": "government_dataset",
                    "page_title": "2023 County Business Patterns — State File",
                    "page_description": "State-level employer establishments, employment and payroll by 2017 NAICS.",
                    "canonical_url": census_adapter.source_url,
                    "excerpt": census_claim[:1200],
                    "dataset_year": census_response["dataset_year"],
                    "naics_vintage": census_response["naics_vintage"],
                    "data_file": census_response["data_file"],
                    "matched_naics_codes": census_response["matched_naics_codes"],
                    "award_naics_vintage": "not_confirmed",
                    "naics_match_basis": "exact numeric code match only; concordance review required",
                    "scope_limitations": census_response["scope_limitations"],
                    "census_state_rows": census_rows,
                    "error": None,
                }
                self.venture.record_signal_investigation_source(
                    signal_id, census_source, census_fetch
                )
                reachable_by_domain.setdefault(
                    "census.gov", (census_source, census_fetch)
                )

            if len(reachable_by_domain) < 3:
                result = {
                    "signal_topic": topic,
                    "related_articles_retrieved": len(related),
                    "federal_procurement_awards_found": len(awards),
                    "census_cbp_state_rows_found": len(census_rows),
                    "census_cbp_naics_codes": naics_codes,
                    "procurement_api_messages": (
                        procurement_adapter.last_response.get("messages", [])
                        if procurement_adapter.last_response else []
                    ),
                    "reachable_independent_domains": len(reachable_by_domain),
                    "required_independent_domains": 3,
                    "provider_failures": (
                        news_adapter.failures + procurement_adapter.failures + census_adapter.failures
                    ),
                    "reason": "Insufficient distinct reachable publisher domains; no opportunity was created.",
                }
                self.venture.complete_signal_investigation(
                    signal_id, "insufficient_sources", result
                )
                return {"status": "insufficient_sources", **result}

            geography = investigation.get("geography") or "US"
            existing = next((
                item for item in self.venture.opportunities()
                if item["title"] == topic and item["geography"] == geography
            ), None)
            if existing and existing["stage"] not in ("discovered", "researching"):
                result = {
                    "signal_topic": topic,
                    "existing_opportunity_id": existing["id"],
                    "reason": "A matching opportunity is no longer in a research stage; it was not altered automatically.",
                }
                self.venture.complete_signal_investigation(
                    signal_id, "deferred", result
                )
                return {"status": "deferred", **result}

            opportunity = existing or self.venture.create_opportunity(
                topic,
                "Unverified research hypothesis: public reporting suggests a possible market issue or change. "
                "Determine whether a real customer problem exists; do not assume demand.",
                "Unknown — identify and validate buyer segments through direct research.",
                geography,
            )
            current = self.venture.get_opportunity(opportunity["id"])
            existing_urls = {item["source_url"] for item in current["evidence"]}
            existing_evidence_by_source_claim = {
                (item["source_url"], item["claim"]): item["id"]
                for item in current["evidence"]
            }
            added_evidence = 0
            market_participant_leads_created = 0
            selected_sources = [
                value for domain, value in reachable_by_domain.items()
                if domain not in ("usaspending.gov", "census.gov")
            ][:5]
            procurement_source = reachable_by_domain.get("usaspending.gov")
            census_source = reachable_by_domain.get("census.gov")
            if procurement_source:
                selected_sources.append(procurement_source)
            if census_source:
                selected_sources.append(census_source)
            for source, fetched in selected_sources:
                source_url = source["source"]
                is_public_data = source.get("signal_type") in (
                    "government_procurement_data", "census_business_pattern_data"
                )
                if is_public_data:
                    evidence_claim = source["claim"]
                    evidence_type = "public_data"
                    confidence = 0.8
                else:
                    evidence_claim = (
                        "Secondary-source headline: " + source["topic"] +
                        ". This is a reported claim for research, not direct buyer evidence or proof of demand."
                    )
                    evidence_type = "hypothesis"
                    confidence = 0.2
                if source_url in existing_urls and not is_public_data:
                    continue
                evidence_id = existing_evidence_by_source_claim.get((source_url, evidence_claim))
                if not evidence_id:
                    evidence_id = self.venture.add_evidence(
                        opportunity["id"],
                        source.get("source_name") or "Unknown publisher",
                        source_url,
                        source.get("published_at") or source.get("observed_at") or datetime.now(timezone.utc).isoformat(),
                        evidence_claim,
                        evidence_type,
                        confidence,
                    )
                    added_evidence += 1
                self.venture.record_source_fetch_result(
                    opportunity["id"], evidence_id, fetched
                )
                if source.get("signal_type") == "government_procurement_data":
                    lead_result = self.market_participants.record_federal_award_recipients(
                        opportunity["id"], awards, evidence_id
                    )
                    market_participant_leads_created += lead_result["created"]

            plan = self.opportunity_planner.plan(opportunity["id"])
            source_tier_counts = {}
            for _, fetched in reachable_by_domain.values():
                tier = fetched.get("source_tier_candidate", "other_publisher")
                source_tier_counts[tier] = source_tier_counts.get(tier, 0) + 1
            result = {
                "signal_topic": topic,
                "opportunity_id": opportunity["id"],
                "opportunity_stage": opportunity["stage"],
                "opportunity_is_hypothesis_only": True,
                "customer_validation": "not_performed",
                "supplier_validation": "not_performed",
                "direct_buyer_evidence": "not_obtained",
                "federal_procurement_awards_found": len(awards),
                "census_cbp_state_rows_found": len(census_rows),
                "census_cbp_naics_codes": naics_codes,
                "procurement_api_messages": (
                    procurement_adapter.last_response.get("messages", [])
                    if procurement_adapter.last_response else []
                ),
                "provider_failures": (
                    news_adapter.failures + procurement_adapter.failures + census_adapter.failures
                ),
                "reachable_source_domains": sorted(reachable_by_domain),
                "source_tier_candidate_counts": source_tier_counts,
                "evidence_records_added": added_evidence,
                "market_participant_leads_created": market_participant_leads_created,
                "work_packages_created": len(plan["work_packages"]),
                "warning": "This creates a research hypothesis only. It is not a qualified opportunity, business, proof of demand, or authorization to build.",
            }
            self.venture.complete_signal_investigation(
                signal_id, "opportunity_created", result, opportunity["id"]
            )
            return {"status": "opportunity_created", **result}
        except Exception as exc:
            result = {"signal_topic": topic, "error": str(exc)}
            self.venture.complete_signal_investigation(
                signal_id, "failed", result
            )
            return {"status": "failed", **result}

    def create_project(self,name,idea):
        if not name.strip() or not idea.strip():
            raise ValueError("Workspace name and business idea are required")
        project=self.store.create_project(name,idea)
        self.run_project(project["id"])
        return self.detail(project["id"])

    def run_project(self,pid,request_launch_approval=True):
        project=self.store.project(pid)
        if not project: raise ValueError("Project not found")
        memories=self.store.memories(pid)
        charter=self.chief.charter(project["idea"],memories,pid)
        self.store.add_task(pid,"Chief Architect","Project charter and delegation",charter)
        context=charter
        results=[]
        for agent in self.agents:
            result=agent.run(project["idea"],context)
            self.store.add_task(pid,result.agent,result.title,result.content)
            results.append(result)
            context += "\n\n"+result.agent+" output:\n"+result.content
        folder=self.workspace/safe_slug(project["name"])/pid
        folder.mkdir(parents=True,exist_ok=True)
        charter_path=folder/"project_charter.md"
        charter_path.write_text("# Project charter\n\n"+charter,encoding="utf-8")
        self.store.add_artifact(pid,"project_charter","Project charter",charter_path)
        for result in results:
            filename=safe_slug(result.agent)+".md"
            path=folder/filename
            path.write_text("# "+result.agent+"\n\nMode: "+result.mode+"\n\n"+result.content,encoding="utf-8")
            self.store.add_artifact(pid,"agent_output",result.title,path)
        page_sections="".join("<section><h2>"+html.escape(x.agent)+"</h2><pre>"+html.escape(x.content)+"</pre></section>" for x in results)
        preview=("<!doctype html><html lang='en'><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>"+html.escape(project["name"])+"</title><style>body{font:16px/1.6 system-ui;background:#f4f6fa;color:#172033;margin:0}main{max-width:900px;margin:auto;padding:30px}header,section{background:white;padding:24px;margin:18px 0;border-radius:14px}pre{white-space:pre-wrap;font:inherit}</style><main><header><h1>"+html.escape(project["name"])+"</h1><p>"+html.escape(project["idea"])+"</p><small>Planning preview only — not a live store or deployed site.</small></header>"+page_sections+"</main></html>")
        preview_path=folder/"index.html"
        preview_path.write_text(preview,encoding="utf-8")
        self.store.add_artifact(pid,"website_preview","Local business blueprint preview",preview_path)
        self.store.event(pid,"project.blueprint_ready",str(folder))
        if request_launch_approval:
            self.store.request_approval(pid,"external_launch","Review all artifacts and complete evidence/compliance checks before any external launch.")
        return self.detail(pid)

    def detail(self,pid):
        project=self.store.project(pid)
        if not project: return None
        project["tasks"]=self.store.tasks(pid)
        project["artifacts"]=self.store.artifacts(pid)
        project["approvals"]=self.store.approvals(pid)
        project["memories"]=self.store.memories(pid)
        project["events"]=self.store.events(pid)
        return project

    def dashboard(self):
        return {
            "name":"The Architect",
            "version":"2.0.0",
            "mode":"AI-connected" if self.model.connected else "offline templates",
            "hierarchy":{"owner":"You","agency_manager":"Agency Manager","chief_architect":"Chief Architect","specialists":[x.title for x in self.agents]},
            "projects":self.store.projects(),
            "trust_levels":["TRAINING","PROVEN","TRUSTED"],
            "principles":["project-isolated memory","evidence before claims","approval-gated external actions","auditable work"]
        }
