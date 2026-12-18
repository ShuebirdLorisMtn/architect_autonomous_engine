# Codebase Map — The Architect
Audited branch: `fix/safe-first-launch`
Audited commit: `a8151a331cb274fc2f05c07f7312da682cdcd1dd`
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
- ActionGateway checks an approved matching record but lacks one-time/expiry semantics, scoped budgets, a kill switch and a complete immutable action ledger.
- TrustLevel is a policy helper, not a complete execution authorization control plane.
- Scheduler is an in-process polling daemon; no persisted lease/heartbeat protocol was found.
- SourceVerifier is substantially hardened: HTTPS-only, public-IP validation, pinned HTTPS connection, redirect revalidation, 8-second timeout and 1.5 MB body cap. Its status is reachability metadata, not claim verification.
- Local tests were not run in this audit environment because outbound GitHub cloning failed at DNS resolution. GitHub Actions run #744 for the audited commit completed successfully. A passing CI run is not proof that all application routes or real-world integrations work.
