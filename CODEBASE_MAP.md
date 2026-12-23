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
- Provider adapters now exist for supplier, commerce, social, deployment and CRM operations. They are generic endpoint/token transports rather than complete vendor-specific integrations; they remain unusable until real provider APIs, scoped credentials, payload contracts and supervised tests are configured.
- ActionGateway now enforces Trusted status, persistent emergency stop, exact payload-bound single-use expiring approval, stable idempotency key and a configured per-project budget for every external action. Immutable audit records include actor, trust tier, payload/result hashes, safe result summary and approved cost reservation.
- TrustLevel remains a simple tier enum/helper, but ActionGateway now enforces the tier; Proven and Training cannot execute external actions.
- Scheduler remains an in-process polling daemon, but persisted owner leases and heartbeats prevent concurrent scheduler workers from polling simultaneously; this is not a distributed queue service.
- SourceVerifier is substantially hardened: HTTPS-only, public-IP validation, pinned HTTPS connection, redirect revalidation, 8-second timeout and 1.5 MB body cap. It extracts bounded JSON/CSV/TSV datasets. Source reachability alone is not claim verification; build readiness requires current owner claim verification bound to a structured source content hash.
- This historical 2026-12-18 audit did not run local tests because outbound GitHub cloning failed at DNS resolution. A later GitHub Actions run (#1465, PR event on commit `e4c015c8e454df839594776ee92c4d7317f14d15`) completed successfully; its job logs reported 215 unittest tests and 215 pytest tests, including 17 subtests. Subsequent documentation-only commits must receive their own CI run before being called verified. CI verifies code tests, not live third-party integrations or end-to-end production operation.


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


## Phase 5–8 implementation update (2026-12-19)

The expanded schema, environment contract, route list, policy thresholds and operational limitations are documented in [docs/PHASES_5_8_IMPLEMENTATION.md](docs/PHASES_5_8_IMPLEMENTATION.md).

### New modules

- `architect/finance.py`: Decimal unit economics plus project-scoped verification against payment ledger, verified supplier quote, provider receipts, CAC snapshots and latest verified dataset fields.
- `architect/sourcing.py`: RFQ dispatch through ActionGateway, supplier domain verification, immutable quote evidence and structured comparisons.
- `architect/demand.py`: budgeted search-intent/CPC feed calls, experiment tracking and verified conversion events.
- `architect/deployment.py`: gateway-mediated deployment, persisted synthetic HTTP/TLS/smoke checks, failure streaks, rollback/kill-switch handling and uptime learning.
- `architect/commerce.py`: Stripe Checkout Session creation through ActionGateway, quote-bound physical purchase orders, two-component hybrid fulfillment, HMAC-signed digital license issuance and integrity-checked downloads, Stripe timestamped HMAC verification, signed fulfillment/provider-receipt intake, strict order transition history and ledger reconciliation.
- `architect/ledger.py`: double-entry immutable ledger with verified provider event provenance and per-project P&L/cash runway/net margin.
- `architect/crm.py`: consent-aware contact handling, lifecycle/transactional send controls, unsubscribe and verification tokens, bounce/complaint suppression, attribution, immutable CAC/ROAS snapshots and campaign pause decisions.
- `architect/exit_readiness.py`: verified asset/IP inventory, action-history SOP drafts and owner verification, founder dependency scoring, readiness assessment and ledger-hashed buyer data room.
- `architect/logging_config.py`: structured JSON logs with credential redaction.
- `architect/providers.py`: environment-configured, pinned HTTPS GitHub, DNS, hosting, Stripe, search-intent, supplier, commerce, social, deployment and CRM adapters, plus deterministic sandbox transport.

### New routes

Research/sourcing/finance: `/api/public/demand/{id}/events` (token-authenticated public tracking), `/api/search-intent/fetch`, `/api/opportunities/{id}/evidence/{evidence_id}/promotion-policy`, `/api/suppliers/quotes`, `/api/suppliers/quotes/{id}/verify`, `/api/suppliers/compare`, `/api/suppliers/rfq`, `/api/finance/unit-economics`, `/api/opportunities/{id}/evidence/{evidence_id}/promote`.

Infrastructure/observability: `/api/infrastructure/actions`, `/api/providers`, `/api/providers/{name}/verify`, `/api/observability`, deployment and health routes.

Commerce/CRM: `/api/checkout-sessions`, `/api/digital-assets`, `/api/digital-download/{token}`, `/api/webhooks/stripe`, `/api/webhooks/fulfillment`, `/api/webhooks/provider-receipt`, `/api/webhooks/crm`, `/api/unsubscribe/{token}`, `/api/verify-email/{token}`, `/api/attribution`, `/api/crm/channel-performance`.

Transferability: `/api/business-continuity/{id}/exit-readiness`, `/api/business-continuity/{id}/data-room`, `/api/business-continuity/{id}/sops/generate`.

### New durable tables

- Demand: `demand_experiments`, `demand_events`, `demand_conversions`.
- Supplier: `supplier_quotes`, `supplier_quote_verifications`.
- Dataset policy: `dataset_promotion_policies`, `dataset_promotion_decisions`, `dataset_promotions`.
- Deployment: `deployments`, `deployment_health_checks`.
- Commerce: `commerce_orders`, `commerce_events`, `commerce_checkout_sessions`, `commerce_order_transitions`, `commerce_order_supply`, `digital_assets`, `digital_fulfillments`, `digital_download_events`.
- Ledger: `ledger_accounts`, `ledger_transactions`, `ledger_entries`.
- CRM/attribution: `crm_contacts`, `crm_suppressions`, `crm_unsubscribe_tokens`, `crm_email_verification_tokens`, `crm_email_verification_events`, `crm_events`, `crm_messages`, `crm_message_events`, `attribution_touchpoints`, `channel_metric_snapshots`.
- Exit: `business_assets`, `asset_verifications`, `operational_sops`, `sop_verifications`, `exit_assessments`, `data_room_exports`.

### Security and autonomy status

- Outbound infrastructure, commerce, CRM, supplier outreach, ad campaign and provider operations are invoked through ActionGateway.
- Trusted policy autonomy is allowlist-based, budget-reserved, idempotent and audited. Defaults are off/zero. High-risk operations remain owner-gated.
- Stripe signatures include timestamp validation and event replay deduplication. CRM bounce/complaint/unsubscribe suppression is enforced before sends.
- Revenue, refunds, disputes and provider receipts are reconciled to immutable double-entry ledger transactions. Financial calculations do not use model-generated values as facts.
- Search-intent and traffic signals are not counted as demand until a conversion is independently verified.
- Dataset promotion requires a current structured source hash, Trusted workspace, configured field mapping and deterministic quality thresholds; the default is disabled.
- Live providers remain unconfigured until the owner supplies provider endpoints and credentials. Passing sandbox tests is not evidence of live commerce, hosting, domain ownership, revenue or fulfillment.

### Test suite

The workflow now runs compile checks, `python -m unittest discover -s tests -v`, and `python -m pytest -q`. Sandbox coverage includes a full signal → verified waitlist/economics → policy-approved staging deploy → signed Stripe payment → fulfillment → ledger → learning → buyer data-room lifecycle, plus adversarial signature, replay, suppression, budget, emergency-stop and health-check tests.


## Final Phase 5–8 verification (2026-12-19)

- Code branch: `fix/safe-first-launch`.
- Latest verified code commit before this documentation update: `f26e6b6b5de4a056d07bda1776939384b81c6a38`.
- GitHub Actions runs #1403 and #1404 both passed: 207 unittest tests and 207 pytest tests, with 17 pytest subtests.
- Full gap-by-gap file/route/table/test mapping and the live-production activation boundary are in [docs/PHASES_5_8_IMPLEMENTATION.md](docs/PHASES_5_8_IMPLEMENTATION.md).
- The passing suite is deterministic sandbox/CI evidence. It is not proof of live provider credentials, real deployments, real customer payments, real email delivery, or a launched revenue-producing business.
