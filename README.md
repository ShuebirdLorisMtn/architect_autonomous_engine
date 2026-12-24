> **PROPRIETARY — ALL RIGHTS RESERVED.** No general software license is granted. See [LICENSE](LICENSE) and [Intellectual Property Protection](docs/INTELLECTUAL_PROPERTY_PROTECTION.md). This repository is currently public; GitHub's Terms of Service permit users to view and fork public repositories. The notice does not override those platform terms. The legal copyright-owner placeholder must be completed and verified before treating this as a finalized ownership record.

# The Architect — Opportunity-First Venture Development Engine

The Architect is intended to discover real market opportunities, assess and compare them with source-level evidence, recommend the right business scale, build only approved opportunities, establish and prove real operations, and prepare successful businesses for sale.

Its objective is not maximum company size. It is the right business, at the right scale, with a credible path to sustainable operation and transfer to a buyer. A small local business can be the correct outcome; enterprise scale must be justified by evidence.

**Status: foundation under active development — not an operational autonomous venture studio.** The current implementation includes Google Trends and Google News RSS discovery, an automatic signal-investigation queue, related publisher search, USAspending federal award data, Census 2023 employer-market structure data, safe HTTPS page checks, hypothesis-only opportunity creation after a source-diversity gate, persistent specialist work packages, assigned-agent artifact review, owner-gated business lifecycle records, and partial financial/continuity records. The investigator creates research hypotheses, not qualified opportunities or businesses; source reachability does not prove claim truth or buyer demand. Direct customer validation, supplier verification, real commerce, customer acquisition, ongoing operations, accounting reconciliation and completed business exits are not yet integrated end to end.

## Current platform

- **Owner dashboard:** opportunity pipeline, sourced evidence capture, signal review, legacy workspace inspection, approvals, memory, integrations and audit events.
- **Agency Manager:** top-level orchestrator for project execution.
- **Chief Architect:** creates the project charter, dependencies, workstreams and definition of done.
- **12 specialists:** Market Research; Business Strategy; Product & Offer; Brand & Positioning; Content & Creative; Organic Growth & Distribution; Sales & Customer Journey; Unit Economics & Finance; Operations & Fulfillment; Risk & Compliance; Engineering & Automation; Analytics & Learning.
- **Project isolation:** SQLite records and generated files are scoped to each project.
- **Two memory scopes:** agency-wide lessons and private project lessons, each with evidence and confidence.
- **Trust framework:** Training → Proven → Trusted. Trust is explicit and visible; it never automatically authorizes purchases, outbound messages, publishing, account changes, billing, customer-data processing or deployment.
- **Recurring internal reviews:** optional schedules can rerun internal planning work. They do not perform external actions.
- **Approval records and audit log:** owner decisions and consequential workflow events are recorded.
- **Action Gateway:** registered external actions pass through a single policy, trust, emergency-stop, approval, budget, idempotency and audit gate. Every authorized dispatch now creates an immutable-identity outbound intent before provider execution; returned responses are fingerprinted and recorded separately from independently reconciled outcomes.
- **Provider adapters:** supplier, commerce, social, deployment, CRM, Stripe, DNS, hosting, GitHub and search-intent adapters are implemented behind the Action Gateway; live use remains disabled until real provider accounts, endpoints, credentials and owner policy are configured.
- **Optional model provider:** any OpenAI-compatible chat-completions endpoint, including a local Ollama endpoint.
- **Offline mode:** works without paid services using clearly labelled planning templates.
- **Integration registry:** reports configured, available and not-configured connectors honestly.
- **Public signal discovery:** Google Trends RSS plus 22 independent Google News query families covering local services, physical industries, digital services, supply constraints, property, infrastructure, manufacturing, acquisitions and more. Individual query failures do not abort the remaining scan. Signals remain leads, never proof of demand or automatic opportunities.
- **Opportunity repository:** separate opportunity, source evidence, assessment, and business records; new databases start empty.
- **Evidence gate:** a candidate with no sourced evidence is deferred. Evidence inputs enforce public HTTPS source URLs, ISO-8601 observation dates, and finite confidence values. Owner claim verification is bound to the exact evidence source and latest structured fetch hash; metadata-only pages and mismatched or malformed provenance cannot pass.
- **Scale-fit engine:** provisional recommendations across micro/local, owner-operated specialist, scalable small, high-growth, and enterprise archetypes. Missing facts are disclosed.
- **Build-to-sell checks:** records documentation gaps in financials, repeatable revenue, operations, founder independence, transferable assets, relationships, compliance and risks. A checklist never declares a business sale-ready.

## Start locally

Python 3.10 or newer. No third-party Python packages are required.

```bash
python architect_engine.py serve
```

Open http://127.0.0.1:8787. Stop with Ctrl+C.

The former business-idea-first command is retained only as legacy code and is not part of the new opportunity-first workflow. Start from researched opportunity records in the dashboard instead.

Print the operating principles:

```bash
python architect_engine.py constitution
```

## Run an isolated interactive test (recommended before more changes)

This starts the **real dashboard and HTTP API** against a disposable test database so you can inspect the application and exercise its controls before changing more code.

From the repository root:

```bash
python scripts/start_safe_test.py
```

Then open `http://127.0.0.1:8787` (or the port printed by the script) and paste the generated owner token into the dashboard's **Owner connection** panel.

The test launcher deliberately:
- Uses the real dashboard, routes, repositories, and orchestration code.
- Uses an offline model stub; it makes no model-provider network calls.
- Creates a temporary database with two clearly labelled test fixtures: a 13-role planning workspace and an unverified opportunity with **no evidence**. The latter must remain unqualified.
- Does not start the background scheduler.
- Keeps the emergency stop enabled, blocking external actions.
- Uses no real customers, supplier records, payment credentials, spending, or production data.
- Deletes the temporary database and workspace when you stop the process with Ctrl+C.

For GitHub Codespaces, keep the forwarded port **Private** and do not change the server to a public-facing deployment. This launcher is an inspection environment, not production hosting. The generated owner token is shown only in the terminal and is not saved to the repository.

Use this test to inspect the opportunity gate, specialist coordination, approvals, audit log, integrations, and observability. Record what works and what breaks; fix observed issues from that evidence rather than guessing.

## Optional AI model

The model adapter expects an OpenAI-compatible `/chat/completions` endpoint.

Local Ollama example (start Ollama and download the model separately):

```bash
ARCHITECT_MODEL_BASE_URL=http://localhost:11434/v1
ARCHITECT_MODEL=llama3.2
python architect_engine.py serve
```

For a hosted provider, also set `ARCHITECT_MODEL_API_KEY`. Hosted model usage may cost money. Local inference is not guaranteed to be available or unlimited. Without a configured endpoint, the system remains in offline-template mode.

## Configuration

Copy `.env.example` to `.env` and export the values in your shell or deployment environment. The app does not automatically load .env files.

- `ARCHITECT_HOST` — defaults to `127.0.0.1`.
- `ARCHITECT_PORT` — defaults to `8787`.
- `ARCHITECT_DB_PATH` — optional SQLite database path.
- `ARCHITECT_WORKSPACE` — optional generated workspace directory.
- `ARCHITECT_MODEL_BASE_URL`, `ARCHITECT_MODEL`, `ARCHITECT_MODEL_API_KEY`.
- `ARCHITECT_OWNER_TOKEN` — required bearer token; the server refuses to start without a unique value of at least 32 characters.
- `ARCHITECT_ALLOW_REMOTE` — must be explicitly set to `true` to bind beyond loopback; remote access also requires an owner token and an authenticated HTTPS reverse proxy.

**Do not expose the dashboard directly to the public internet.** It is intended for localhost or a properly secured private deployment. The owner token is a simple access gate, not a substitute for a full identity provider, CSRF strategy, rate limiting, HTTPS and production security review.

## Opportunity-first records

The dashboard records research hypotheses separately from businesses. Attach source name, URL, observation date and the actual claim before assessment. Trend topics and news headlines remain leads, not proof of demand or willingness to pay.

Business creation is not a one-click opportunity promotion. The backend now requires a structured, evidence-backed readiness review across buyer demand, market size/access, unit economics, competitive position, delivery feasibility, legal/compliance, counter-evidence and failure modes, scale fit, transferability, and capital/cash. Each dimension must cite reachable evidence; buyer demand requires two distinct direct-observation sources, and the risk review must include counter-evidence. Three distinct reachable source URLs and domains are also required. Owner assessment approval and a separate build approval remain mandatory. The dashboard shows readiness blockers. Legacy project outputs, where present, are planning artifacts—not live stores, verified supplier quotes, or deployed websites.

## API overview

- `GET /api/status`
- `GET /api/opportunities`
- `GET /api/agency-manager/opportunity-board` — read-only portfolio triage for evidence, assessments, and owner-review blockers.
- `GET /api/agency-manager/board` — read-only specialist queue and capacity diagnostics.
- `POST /api/work-packages/<id>/resolve-stalled` — mark a stale worker failed only after manager inspection with a reason and evidence reference; does not restart the worker.
- `POST /api/work-packages/<id>/reassign` — audited, idempotent manager handoff for eligible non-running work.
- `POST /api/opportunities` — intentionally disabled; public market signals cannot be manually promoted into opportunities.
- `POST /api/opportunities/<id>/evidence` — attach source evidence
- `POST /api/opportunities/<id>/evidence/<evidence_id>/verify` — safely check public HTTPS reachability and capture page metadata; this does not verify the claim.
- `GET /api/opportunities/<id>/evidence/<evidence_id>/fetches` — retrieve immutable source-fetch history.
- `POST /api/opportunities/<id>/evidence/<evidence_id>/verify-claim` — owner-review a claim against the exact latest structured source record and content hash.
- `GET /api/opportunities/<id>/market-participants` — unclassified federal award-recipient leads tied to the opportunity's public-data evidence.
- `POST /api/opportunities/<id>/assess` — record a conservative assessment/defer decision
- `POST /api/opportunities/<id>/assess-auto` — run a structured evidence assessment using a reachable local/loopback model only; it cannot trigger remote model spend or create a business.
- `GET /api/signals` — retrieved public market signals
- `GET /api/signal-investigations` — automatic research queue and investigation outcomes
- `GET /api/signal-investigations/<signal_id>/sources` — related publisher pages and source-check results.
- `GET /api/signal-investigations/<signal_id>/events` — append-only investigation event history.
- Federal procurement source: [USAspending Spending by Award API](https://api.usaspending.gov/api/v2/search/spending_by_award/) (public contract award records).
- Market-structure source: [U.S. Census County Business Patterns datasets](https://www.census.gov/programs-surveys/cbp/data/datasets.html) (2023 state file, employer establishments by 2017 NAICS).
- `GET /api/project/<id>`
- `POST /api/project/<id>/run` — reruns internal planning
- `GET /api/approvals`
- `POST /api/approvals/<id>` — JSON: `{"decision":"approved"}` or rejected
- `POST /api/project/<id>/trust` — JSON: `{"level":"TRAINING|PROVEN|TRUSTED"}`
- `GET /api/memories`; `POST /api/memories`
- `GET /api/integrations`
- `POST /api/research/trends` — JSON: `{"geo":"US"}`
- `GET /api/agent-performance` — role-specific profiles, individual reviews and recognition history
- `POST /api/agent-performance/evaluations` — record an independently reviewed, evidence-referenced scorecard
- `POST /api/agent-performance/recognitions` — record a specific evidence-backed contribution
- `POST /api/agent-performance/team-recognitions` — credit multiple contributors for one shared, evidence-backed outcome
- `GET /api/events`
- `GET /api/schedules`; `POST /api/schedules`

## Live activation requirements

The review branch has implementation coverage across Phases 1–8, and its latest recorded GitHub Actions run passed compilation, unittest discovery and pytest (237 tests in each runner, including 29 subtests). These are automated code and deterministic sandbox checks; they do not establish that a live venture has been launched or transacted.

The following owner-controlled activation work remains before real-world operation:

- Configure and verify the actual provider accounts, API endpoints and scoped credentials required by the chosen venture (supplier, commerce/Stripe, hosting, DNS, deployment, social, CRM and search-intent as applicable).
- Provider health reports configured credentials separately from verified connectivity. Generic external adapters explicitly report provider-side reconciliation as unsupported and fail closed. The local digital-license issuer is a narrow exception: it can recover only from its own immutable local license record when project, order, idempotency key and request fingerprint all match. This does not enable reconciliation for Stripe, suppliers, hosting, DNS, social, CRM or deployment providers.
- Configure production HTTPS, identity/access controls, secret storage, backups, database durability, monitoring and incident recovery for the selected hosting environment. The local owner-token gate is not a complete production identity platform.
- Register and verify live webhook endpoints and signing secrets; verify actual SKU files and digital-license secrets; complete provider-specific checkout, tax, inventory, fulfillment and refund configuration.
- Verify suppliers and quotes with the real supplier; physical and hybrid purchase orders remain owner-approved.
- Configure consented CRM contacts and provider suppression/webhook behavior before any customer communications.
- Run an owner-supervised end-to-end transaction using real provider test modes first, reconcile the provider events to the ledger, then authorize a limited live transaction.
- Validate deployment, TLS, health checks, rollback and recovery in the actual hosting account.
- Deployment records are created only after a provider returns a structured acceptance response with a deployment identifier. The deployment service accepts only explicit `staging` or `production` environments; production requires a persisted HTTPS smoke-test endpoint, and both the site and smoke endpoint must pass HTTP and TLS checks. Repeated failures activate the emergency stop unless a matching owner-approved rollback is supplied. A durable deployment-intent ledger reserves each idempotency key before provider dispatch, safely replays accepted results, rejects key reuse with changed payloads, and exposes unresolved dispatches at `/api/deployment-intents` for owner review; this endpoint is a queue, not provider-side reconciliation. Until a provider-specific authenticated lookup is configured and its result independently matches the original idempotency key and request fingerprint, the intent remains unresolved and retries stay blocked. Uncertain outcomes are never blindly redeployed.
- Run the first real opportunity through discovery, independent buyer validation, sourcing, deterministic economics, build, launch, operations and transfer-readiness review. Research hypotheses, secondary-source reachability, sandbox events and synthetic checks are not proof of demand, revenue, operational uptime or sale readiness.

The sandbox lifecycle is implemented and CI-verified. Live provider connectivity, real customer demand, live commerce, production deployment, actual revenue and a completed business exit are **not claimed** until they are demonstrated with independently verifiable evidence. No credentials are stored in the repository, and no live external action is enabled by default.

## Agent achievement, performance and advancement

The specialist organization is cooperative, not competitive. There are no agent leaderboards, winner-takes-all rewards, quotas that encourage needless output, or cross-agent performance rankings. No two agents own the same assigned deliverable. Each work item has one accountable lead; other specialists may provide a clearly scoped dependency, consultation, or independent quality review without competing for ownership or credit.

Each specialist has an exclusive role charter and explicit boundaries describing what it owns and what it must not duplicate. The Chief Architect coordinates handoffs and dependencies. The roster is validated to reject duplicate specialist keys or titles. Performance is evaluated against the agent's own role charter and its own history, never against another agent's score. Role-specific review guidance is shown with each profile.

When work is genuinely collaborative, recognition records the specific contributions of all participating agents. Shared business success is a team achievement; individual recognition reflects traceable contributions, not a contest. Correcting another agent's error, sharing useful knowledge, and preventing a bad decision are positive contributions.


The agent performance program rewards evidence-backed contribution rather than output volume or agreement with leadership. It recognizes accuracy, work quality, verified real-world results, initiative, collaboration and resource discipline. It explicitly values truthful uncertainty, correction of mistakes, rejection of weak opportunities and prevention of costly errors. It does not reward verbosity, flattery, optimistic unsupported claims or raw task counts.

Reviews require an independent reviewer, review period, notes and a traceable evidence reference. Outcome scoring is optional until results mature; when omitted, the score is normalized across the dimensions actually assessed. A self-review is rejected. Integrity concerns freeze advancement until resolved. Recognition categories include truthfulness, quality, impact, initiative, collaboration, efficiency and risk prevention.

Advancement is evidence-gated: Proven Specialist requires at least five reviews, two verified outcome observations and a recent average of 3.8/5; Senior Specialist requires ten reviews, five verified outcomes and 4.2/5; Department Leader requires twenty reviews, ten verified outcomes and 4.5/5. Any recorded integrity flag blocks advancement. These are initial conservative thresholds for calibration, not proof of intelligence or human-like feelings. Skill profiles summarize strengths and development areas from reviewed work.

**Advancement is not authorization.** It does not change trust settings, action permissions, budgets or approval requirements. Spending, supplier commitments, contracts, public publishing, customer outreach, deployment and other consequential actions remain governed by the owner-control policy.

## Tests

```bash
python -m compileall -q architect
python -m unittest discover -s tests -v
```

GitHub Actions runs compilation and the test suite on pushes and pull requests.

## Safety principles

1. Evidence before claims.
2. Agency knowledge and project memory remain separate.
3. No fabricated suppliers, prices, citations or outcomes.
4. External side effects require explicit owner approval and a real integration.
5. Trust levels do not bypass approval for high-impact external actions.
6. Preserve audit history and report failures plainly.
7. Keep the owner in control of scope, costs and risk.


## Additional operating controls

The implementation branch also contains persistent specialist work packages and business continuity controls.

### Work-package API

- `GET /api/work-packages` (optional `?project_id=...`)
- `POST /api/work-packages`
- `POST /api/work-packages/{id}/start`
- `POST /api/work-packages/{id}/submit`
- `POST /api/work-packages/{id}/review` — invokes the assigned reviewer; request-supplied reviewer names or decisions are ignored.
- `POST /api/work-packages/{id}/revise`

Each work package has one accountable specialist lead, explicit acceptance criteria, same-workspace dependencies, named collaborators, and a distinct assigned reviewer. Downstream work cannot start until dependencies are accepted. Work submitted for review needs an evidence reference. The review endpoint invokes the assigned reviewer using a connected loopback model only; it must return machine-verifiable results for every criterion, including a specific reason. Invalid or incomplete review output cannot accept work. This reviewer checks the artifact against its criteria only; it does not independently authenticate external URLs or prove real-world claims. Rejected work can be revised and resubmitted by its accountable lead.

### Business continuity and reinvestment API

- `GET /api/business-continuity`
- `POST /api/business-continuity/register`
- `POST /api/business-continuity/{business_id}/request-listing-approval` — requests owner approval before public sale listing.
- `POST /api/business-continuity/{business_id}/sale-status` — requires listing evidence and the matching approved owner authorization for the `listed` transition.
- `POST /api/business-continuity/{business_id}/reinvestment-rate`
- `POST /api/business-continuity/{business_id}/financial-allocation`
- `GET /api/business-continuity/{business_id}/financial-allocations` — immutable input/allocation snapshots and evidence references.
- `GET /api/business-continuity/{business_id}/sale-history` — append-only sale-stage evidence history.
- `POST /api/business-continuity/{business_id}/complete-sale`
- `POST /api/business-continuity/{business_id}/wind-down`

Sale-process status is stored separately from operating status: listing or buyer diligence does not pause operations. Public sale listing requires a matching approved owner authorization, and listing approvals cannot be requested once the business has advanced beyond the unlisted stage. Sale-completion approval cannot be requested until an offer is recorded. A completed transfer requires owner approval and transfer evidence. Wind-down requires a separate explicit approval and continuity plan. Each business has its own reinvestment rate. Allocation calculations first account for taxes, debt, working capital, maintenance/capital needs, and reserves; they do not establish audited cash or legal distributability.

These controls are foundations, not evidence that the platform is fully operational. Financial reconciliation is asserted by an authorized owner and linked to an evidence reference; the application does not independently reconcile bank statements, ledger balances, taxes, or legal distribution limits. Allocation snapshots are immutable after recording. The business lifecycle repository still needs a complete accounting integration and end-to-end validation before live portfolio use.


## Autonomous discovery foundation

The dashboard does not ask the owner to invent or manually submit business ideas. The public-signal scan collects Google Trends search-interest items and Google News industry-monitoring headlines, preserves source URLs and retrieval metadata, and records partial source failures. One new industry-news lead per scan enters an automatic investigation queue. Transient failures are retried after a stale interval, up to three attempts, with append-only source and event history. The investigator searches related publisher coverage plus government and academic domain candidates, checks the USAspending public federal contract-award API, and—when matching NAICS codes are available—uses the Census 2023 County Business Patterns state file to compare employer-establishment counts by state. It safely checks up to ten public HTTPS pages. USAspending records and Census County Business Patterns rows are stored as public data, not direct buyer observations or proof of private-market demand. Federal award recipients are stored as unclassified market-participant leads; they are not assumed to be suppliers, competitors, customers, or partners until independently researched. Census CBP is reference year 2023, uses 2017 NAICS codes, covers employer establishments only, and carries noise flags on employment and payroll values. USAspending award-code vintage is not confirmed, so numeric NAICS matches are provisional and require concordance review. Known news aggregators and syndication platforms do not count as independent publisher domains. Domain suffixes are only source-tier candidates, not proof of authority or truth. It creates a research-hypothesis opportunity only after finding at least three distinct reachable publisher domains. The problem is explicitly unverified, the customer remains unknown, and the articles are stored as low-confidence hypotheses. Insufficient source coverage creates no opportunity.

Manual opportunity creation through the public API remains disabled. The investigator does not create a business. Assessment approval requires three distinct reachable source domains and at least two direct observations; page reachability does not verify claim truth. The evidence-gated 12-specialist planner accepts only an existing research hypothesis with at least one sourced evidence record:

- `POST /api/opportunities/{id}/plan`

The planner creates one accountable work package per specialist role, with role-specific deliverables, acceptance criteria, explicit dependencies, and a different independent reviewer. Plans are idempotent. A work package cannot start until its dependencies have been accepted.

- `POST /api/opportunities/{id}/plan` — creates the evidence-gated, idempotent 12-specialist research plan.
- `POST /api/research/trends` — collects Google Trends and Google News RSS signals; signals are not automatically promoted into opportunities.
- Manual `POST /api/opportunities` intake is disabled.

The scheduler performs an initial public-signal scan when it starts, then repeats at `ARCHITECT_DISCOVERY_INTERVAL_MINUTES` (default 1440). Results and run history are persistent; repeated identical source/topic pairs are deduplicated. `GET /api/discovery-runs` exposes scan history. Scanning is research-only and never creates businesses, spends money, or contacts anyone.

Business continuity records begin in `pre_operational`, not `operating`. A built business must pass a documented, owner-approved activation gate before it is represented as live. Endpoints: `POST /api/business-continuity/{business_id}/request-activation-approval` and `POST /api/business-continuity/{business_id}/activate`. Sale completion and wind-down likewise require matching approved records in the owner approval queue; sale completion also requires an offer to have been recorded.

### Owner-gated opportunity-to-business lifecycle

- `POST /api/opportunities/{id}/request-assessment-approval`
- `POST /api/opportunities/{id}/approve-assessment`
- `POST /api/opportunities/{id}/request-build-approval`
- `POST /api/opportunities/{id}/build`

Assessment authorization requires at least three distinct reachable source domains and two direct observations, followed by an explicit owner decision. Each qualifying source must have a recorded successful HTTPS reachability check; this confirms page availability and metadata only, not claim truth. Build authorization is a separate approval and includes the business-specific reinvestment rate and scale facts. An approved build creates a venture record and a `pre_operational` continuity profile; it does not claim that a live business has launched. Activation is a separate approval-gated transition backed by launch evidence.

### Executable specialist work allocation

An opportunity research plan creates one accountable lead per deliverable, with explicit accepted dependencies and a distinct reviewer. `POST /api/work-packages/{id}/execute` runs only a queued package whose dependencies have been accepted. The assigned specialist receives the opportunity's recorded evidence and accepted dependency handoffs, then writes a persistent deliverable and submits it for review. Offline-template output is visibly labelled and is never treated as verified research or accepted work. `POST /api/work-packages/{id}/review` invokes the assigned reviewer; caller-supplied reviewer identities and decisions are ignored. The reviewer must return machine-verifiable results for every acceptance criterion, with a specific reason for each. Invalid, incomplete or malformed output cannot accept work. This is artifact-quality review only: source authenticity and real-world truth remain unverified. If review rejects work, the owner can return it to the accountable lead. That action requeues the package with reviewer feedback and the prior artifact in context; the lead must execute a new work product before resubmission. `GET /api/work-packages/{id}/events` provides append-only handoff history, `GET /work-package-artifact/{id}` retrieves the deliverable, and `POST /api/work-packages/{id}/retry` requeues a failed task.

When a loopback/local OpenAI-compatible model endpoint is configured, the scheduler prioritizes ready specialist work (including assigned-agent reviews) and performs at most one workflow step per polling cycle. When no specialist task is ready, it investigates the next queued public signal, even without a local model. Remote model endpoints are never auto-run, preserving the free-first/no-unapproved hosted-model-spend rule. Without a local model, specialist tasks remain queued; template output is never passed off as researched evidence.


## Outbound action intent ledger

Every Action Gateway dispatch now creates a project-scoped `external_action_intents` record in the same database transaction that consumes its owner approval, idempotency key and budget reservation. The record is committed before the provider adapter is invoked. Its project, idempotency key, action name, payload fingerprint, approval identity and narrowly allowlisted reconciliation descriptor are immutable; a provider response can advance it exactly once from `dispatching` to `response_received`. A stable-looking resource identifier and result hash may be recorded, but this status deliberately does **not** mean provider-side reconciliation or business completion has been verified.

If an adapter raises or the process loses its response, the intent stays `dispatching`. A later retry using the same key is blocked by the existing immutable idempotency reservation. The owner-authenticated `GET /api/external-action-intents` endpoint lists unresolved records by default; it accepts `project_id`, `unresolved_only` and a bounded `limit`. Only hashes, status and a provider resource reference are exposed; request bodies, result bodies and reconciliation descriptors are not copied into this queue. A registered adapter may support read-only exact lookup. The owner can request that lookup with `POST /api/external-action-intents/reconcile`; the gateway verifies the exact project, idempotency key, payload fingerprint and stable resource reference before recording an immutable `reconciliation_status: verified` evidence hash. For `fulfill_digital`, the owner route also reconciles the linked commerce fulfillment intent and restores its download link after the signing secret is verified; it does not send a customer notification automatically. A verified reconciliation is separate from a successful dispatch response and from business completion. Currently, the local digital-license adapter implements this contract; generic external providers remain unsupported until their own authenticated lookup contracts are implemented.

## Commerce fulfillment recovery

Every physical supplier purchase order and digital fulfillment component is recorded in a durable, project-scoped fulfillment intent before the Action Gateway is called. A confirmed provider result is persisted before local order finalization, so a later retry can safely replay the accepted result without issuing a second supplier order or digital license. If the provider call has an ambiguous outcome (for example, a timeout), the intent remains `dispatching`; the system blocks another dispatch until the provider outcome is reconciled. The owner-only `GET /api/fulfillment-intents` endpoint lists intent metadata, and `?project_id=...` scopes it to one business workspace; `?unresolved_only=true` shows unresolved dispatches. Provider result bodies and secrets are not exposed in this queue. A provider response is not treated as accepted unless it includes a stable fulfillment reference (a digital `fulfillment_id`, or a physical `purchase_order_id`/provider `id`); an empty HTTP 204-style response cannot silently advance an order.

Local digital-license recovery is available through the owner-authenticated `POST /api/fulfillment-intents/reconcile` endpoint with `project_id`, `order_id` and `component: "digital"`. New local license records persist the originating idempotency key and canonical request fingerprint; reconciliation independently reads the local license and its linked order/asset and requires an exact match before marking the intent accepted. It does not issue another license or automatically send a customer message. Legacy licenses without those fingerprints remain unresolved. Physical supplier intents still require a future supplier-specific authenticated lookup; they are not reconciled by this local mechanism.
