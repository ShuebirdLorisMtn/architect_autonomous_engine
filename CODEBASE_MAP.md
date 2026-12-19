# Codebase Map — The Architect
Audited branch: `fix/safe-first-launch`
Audited commit: `2cf1fd8a12b14467bb746676196fb51fbc9c91b4`
Audit date: 2026-12-18

## Module map
- HTTP/API: `architect/server.py` — `ArchitectHTTPServer`, `make_handler`, GET/POST dispatch; `dashboard.html` — browser UI and bearer-token sessionStorage.
- Agent hierarchy: `architect/agents.py` — 12 specialist classes and roster validation; `architect/orchestrator.py` — `ChiefArchitect`, `AgencyManager`.
- Discovery: `architect/integrations.py` — Trends RSS, Google News RSS, USAspending, Census CBP; `architect/domains.py`; `architect/market_participants.py`.
- Evidence/assessment: `architect/source_verification.py` — `SourceVerifier`; `architect/venture.py` — `VentureRepository`, evidence, assessment, scale, exit-readiness.
- Work execution: `architect/workflow.py` — `WorkPackageRepository`, `OpportunityWorkPlanner`; `architect/scheduler.py` — `Scheduler`.
- Security/control: `architect/security.py` — `authorize`; `architect/autonomy.py` — `TrustLevel`, `permitted`; `architect/actions.py` — `ActionGateway`.
- Business lifecycle: `architect/business_lifecycle.py` — `BusinessContinuityRepository`, approvals, allocations and sale transitions.
- Persistence: `architect/store.py` — `Store`; `architect/performance.py` — `AgentPerformanceRepository`.
- Model/config: `architect/config.py`, `architect/model.py`, `architect/providers.py`; entrypoint: `architect_engine.py`.

## SQLite tables
- Store: projects, tasks, artifacts, approvals, memories, events, integrations, schedules.
- Venture: market_signals, market_signal_fingerprints, signal_investigations, signal_investigation_sources, signal_investigation_events, discovery_runs, opportunities, opportunity_evidence, source_fetches, venture_assessments, venture_businesses.
- Workflow: work_packages, work_package_events.
- Business lifecycle: business_continuity, business_financial_allocations, approvals, business_sale_stage_events.
- Market participants: market_participants.
- Agent performance: agent_evaluations, agent_recognitions.

## API route families
GET: /; /api/status; /api/opportunities; opportunity market-participants and evidence fetch histories; /api/business-continuity and its financial-allocations/sale-history; /api/work-packages and events; /work-package-artifact/{id}; /api/agent-performance; /api/signals; /api/signal-investigations and sources/events; /api/discovery-runs; /api/projects; /api/approvals; /api/schedules; /api/events; /api/integrations; /api/memories; /api/project/{id}; /artifact/{id}.
POST: business-continuity register/approval/activation/sale/wind-down/financial-allocation routes; opportunity assessment/build approvals, build, plan, evidence, verification, assessment; work-package create/execute/retry/start/submit/revise/review; agent performance evaluations/recognitions; project run/trust; approvals; memories; schedules; research/trends. Manual opportunity intake deliberately returns 410.

## Phase bindings
1. Security/auth/secrets/isolation/SQLite: security.py, config.py, server.py, dashboard.html, store.py, venture.py, workflow.py, business_lifecycle.py, market_participants.py, performance.py.
2. Evidence integrity: venture.py, source_verification.py, orchestrator.py, integrations.py, market_participants.py, business_lifecycle.py.
3. Durability/idempotency: venture.py, workflow.py, store.py, scheduler.py, actions.py.
4. Trust/action control: actions.py, autonomy.py, store.py, server.py, config.py.
5. Discovery/economics/sourcing: integrations.py, orchestrator.py, venture.py, market_participants.py, providers.py; new deterministic finance and supplier modules/tests required.
6. Build/commerce/fulfillment: providers.py, business_lifecycle.py, server.py, venture.py; real provider adapters, webhook endpoints, ledger and tests required.
7. Transferability/learning/exit: performance.py, business_lifecycle.py, store.py, venture.py; outcome-linked learning, SOP verification, asset inventory, data-room and valuation modules/tests required.

## Findings confirmed by source inspection
- Supplier, commerce, social, deployment and CRM adapters are explicit `not_configured` placeholders; they refuse execution.
- ActionGateway now enforces Trusted status, persistent emergency stop, exact payload-bound single-use expiring approval, stable idempotency key and a configured per-project budget for every external action. Immutable audit records include actor, trust tier, payload/result hashes, safe result summary and approved cost reservation.
- TrustLevel remains a simple tier enum/helper, but ActionGateway now enforces the tier; Proven and Training cannot execute external actions.
- Scheduler remains an in-process polling daemon, but persisted owner leases and heartbeats prevent concurrent scheduler workers from polling simultaneously; this is not a distributed queue service.
- SourceVerifier is substantially hardened: HTTPS-only, public-IP validation, pinned HTTPS connection, redirect revalidation, 8-second timeout and 1.5 MB body cap. It extracts bounded JSON/CSV/TSV datasets. Source reachability alone is not claim verification; build readiness requires current owner claim verification bound to a structured source content hash.
- Local tests were not run in this audit environment because outbound GitHub cloning failed at DNS resolution. GitHub Actions run #961 for the branch head completed successfully: 135 tests passed. CI verifies the test suite, not live third-party integrations or end-to-end production operation.


## Implementation addendum — 2026-12-18

- `architect/store.py`: persistent `agency_controls` stores a fail-closed emergency stop (enabled by default); `learning_records` stores append-only, evidence-linked agency/project lessons; `action_budgets` and `action_budget_reservations` enforce per-project UTC daily and per-action spend ceilings; action approval consumption binds to the SHA-256 hash of the exact owner-reviewed payload.
- `architect/actions.py`: external actions require Trusted status, emergency stop released, registered adapter, a matching unexpired single-use owner approval, and—on spend actions—an owner-approved cost plus available budget. Spend reservations remain immutable and are conservatively counted even if the adapter fails.
- `architect/server.py`: authenticated `/api/controls`, `/api/controls/emergency-stop`, `/api/project/{id}/budget`, and `/api/action-approvals` routes.
- `dashboard.html`: owner-visible emergency stop and per-workspace spending limit controls.
- `architect/source_verification.py`: safely extracts bounded JSON arrays/record collections and CSV/TSV datasets, retaining source URL, fetch time, HTTP status, content hash, fields, record count and a small excerpt. Structured extraction establishes dataset accessibility, not the truth of any claim.
- `architect/venture.py`: bootstrap-first scoring is exposed in assessments when evidence supports all inputs; missing costs remain unknown. SaaS/software-enabled services receive a modest sequencing preference; physical and hybrid models remain eligible.
- `architect/store.py` / `architect/orchestrator.py`: agency and project learning histories are separate; the Chief Architect consults relevant evidence-linked lessons when drafting new charters.
- Tests cover fail-closed emergency stop, approval payload binding, budget exhaustion, structured data extraction, bootstrap ranking, and append-only learning isolation. CI status for the latest branch head must be checked before declaring the addendum verified.


## Additional integrity and prioritization changes — 2026-12-18

- `architect/venture.py`: `evidence_claim_verifications` is append-only. A claim can be owner-verified only against the latest reachable structured dataset/API record with content hash, record count and fields. A new fetch invalidates the old verification. Build-readiness evidence must have both structured source reachability and current owner claim verification.
- `architect/server.py` / `dashboard.html`: owners can inspect extracted record fields/excerpts and submit a claim-specific verification note. Metadata-only pages cannot be used for this step.
- `architect/orchestrator.py`: opportunity assessment receives claim-verification provenance. Bootstrap inputs must each cite an owner-verified evidence ID; unproven costs/timing/margins remain unranked. The opportunity pipeline sorts rankable candidates by verified bootstrap fit, with no exclusion of physical/hybrid models.
- Government procurement and Census records now retain explicit record counts and field names, allowing the owner to review the actual structured data before verifying a claim.
- `Store.record_learning` rejects `verified_fact` lessons unless the reference resolves to an immutable owner-verified claim/source-fetch record. Independent work-package reviews automatically record project-scoped internal quality outcomes as hypotheses, never as market truth.
- Every external action—not only named spending actions—requires a configured project budget reservation, including explicit zero-cost reservations. Non-finite costs and limits are rejected.


## Durable action execution update — 2026-12-18

- `action_idempotency` is an immutable per-project ledger. Every external action must supply a stable idempotency key; duplicate keys are rejected before adapter execution. Authorization, idempotency reservation and budget reservation commit atomically under a SQLite savepoint.
- Authenticated `/api/action-audit` and `/api/action-idempotency` read-only endpoints expose execution history. The dashboard Audit log now displays action outcomes, actor/trust tier, approved cost reservation, payload/result hashes and idempotency keys.
