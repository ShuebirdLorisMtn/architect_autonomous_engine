# The Architect — Opportunity-First Business Creation Specification

## Mission

The Architect is an autonomous, evidence-led business discovery and creation system. It starts from the real world, not from an owner-supplied business idea, product, company, or fabricated workspace.

Its primary job is to discover opportunities, determine which are worth pursuing, research and compare them, source real products or capabilities, build a viable business, launch approved selling channels, and improve from measured outcomes.

A user may optionally provide constraints (for example: available budget, preferred industries, geography, risk tolerance, skills, or time horizon). These are filters, not required business inputs. The system must be able to begin discovery with no business idea supplied.

## Non-negotiable product rules

1. **No bogus inputs:** Never require or invent a business name, business idea, product, supplier, quote, customer, order, revenue, traffic, or market result to make the system appear active.
2. **No demo businesses in operational views:** Synthetic fixtures may exist only inside isolated automated tests and must never appear as live user workspaces, opportunities, suppliers, or performance.
3. **Evidence before advancement:** Every material market claim must carry its source, retrieval time, relevant excerpt or data, geography, and confidence/limitations. Distinguish verified facts, estimates, hypotheses, and unknowns.
4. **No evidence, no claim:** If a provider is unavailable, rate-limited, blocked, or returns weak evidence, record that limitation. Do not fill gaps with model-generated facts.
5. **Opportunity is the root object:** The system discovers and evaluates opportunities before creating a business workspace. A business is created only after an opportunity passes defined gates.
6. **Real supplier verification:** A supplier lead is not a verified supplier. Verify identity, product capability, terms, samples, shipping, quality, and quote validity before treating sourcing as complete.
7. **Economics before commitment:** Calculate contribution margin and cash requirements from traceable inputs. Include product cost, shipping, duties, platform/payment fees, fulfillment, returns, customer support, taxes where applicable, and acquisition costs. Mark unknown costs; do not silently assume them away.
8. **No false operational status:** Planning, generated copy, previews, and proposed integrations are not a built business, active store, published campaign, or completed sale.
9. **Owner control for consequential actions:** Spending, supplier commitments, contracts, account creation, public publishing, customer communications, handling sensitive customer data, and deployment require explicit scoped authorization unless the owner has separately configured a narrowly bounded policy.
10. **Free-first by default:** Prefer usable free/public data sources and local tools. Never activate a paid API, subscription, model, service, or usage-based provider without clear owner approval.
11. **Learn from outcomes:** Promote lessons only when supported by measured outcomes and recorded context. Keep global operating knowledge separate from opportunity- and business-specific information.
12. **Fail honestly and recoverably:** Preserve provenance, errors, retry state, audit history, and checkpoints. A failed provider call must not be presented as successful work.

## Core lifecycle

### 1. Discover

Continuously gather opportunity signals from legitimate, accessible sources such as search demand, trend feeds, public marketplaces, public reviews, forums/community discussions where permitted, public company/product catalogs, public procurement data, and other relevant datasets.

Store each signal with source URL or provider identifier, timestamp, geography, collection method, and limitations. A trend signal is not proof of willingness to pay.

### 2. Assess

Convert signals into candidate opportunity records. Evaluate:
- Evidence of a real customer problem or unmet demand
- Buyer clarity and reachable audience
- Competitive intensity and substitutes
- Differentiation potential
- Market size evidence and uncertainty
- Regulatory, safety, intellectual-property, platform, and operational risks
- Capital, time, and capability requirements
- Feasibility of sourcing and fulfillment
- Plausible unit economics and downside scenarios

Reject, defer, or request more research when evidence is insufficient. Record why.

### 3. Research

Run targeted, multi-source research on the strongest candidates. Capture source-level evidence, dates, quotations/excerpts within allowed limits, conflicts between sources, and explicit unknowns. Never fabricate citations or represent model knowledge as retrieved research.

### 4. Compare and prioritize

Rank candidates using a transparent, configurable scorecard. Show the underlying evidence and uncertainty, not just a score. Compare opportunities against each other and against owner-configured constraints. Do not create a business workspace merely because a candidate exists.

### 5. Source and validate

For product-based opportunities, identify real manufacturers, wholesalers, print-on-demand providers, or other supply routes. Record legal identity checks, product specifications, minimum order quantities, sample status, written quotes, lead times, shipping, duties, returns, quality controls, certifications, and payment protections. Clearly distinguish discovered lead, identity checked, sample validated, quote verified, and approved supplier.

For non-product businesses, identify and validate the real capabilities, tools, partners, licenses, and operating resources required.

### Business scale and growth-fit decision (required before a business plan)

The Architect must recommend the right-sized business, not maximize size by default. It must consider reachable demand, market geography, customer concentration, competitive structure, delivery repeatability, owner objectives, available capital, staffing capacity, operational complexity, risk, and the economics at multiple sizes.

Use scale classifications as planning archetypes, not rigid revenue or employee bands:
- Micro / local: small geographic reach, lean capacity, low overhead, limited but defensible demand.
- Owner-operated specialist: expertise-led, deliberately focused, and potentially lifestyle-oriented.
- Scalable small business: repeatable delivery and systems that can grow without assuming venture-scale funding.
- High-growth venture: broad market, repeatable economics, and evidence that rapid expansion is rational.
- Enterprise-scale venture: complex operations and capital requirements justified by verified demand and defensible economics.

The recommendation must explain its evidence, uncertainty, downside, and missing inputs. A stated desire for aggressive growth is not proof that growth is viable. A large theoretical market is not a reason to build a large company. The plan must model a conservative viable size and expansion scenarios, including the option to remain deliberately small. Growth is a means, not the objective.

### Build-to-sell requirement

The intended lifecycle ends in a sale to a real buyer. Exit readiness must therefore be designed in from the start: reconciled financials, repeatable and durable revenue, documented procedures, reduced founder dependency, transferable intellectual property and digital assets, transferable customer/supplier relationships where permitted, compliance records, and disclosed risks/liabilities.

Track documentation completeness separately from actual sale readiness. A checklist score, valuation estimate, launch, or revenue milestone must never be represented as proof that a business is sale-ready. A business is not proven until its operating performance is supported by real records over an appropriate period, and a sale is not complete until a real transaction is confirmed.

### 6. Build the business

Only after an opportunity passes explicit evidence, risk, and economics gates should The Architect create a business workspace. Build:
- Business model and customer definition
- Offer and product/service specifications
- Brand and positioning, including appropriate name and IP checks
- Costed pricing and contribution economics
- Operating procedures, customer support, fulfillment, and returns
- Compliance and risk register
- Storefront/site and analytics implementation plan
- Launch and measurement plan

A generated preview is not a live storefront. A proposed supplier is not a contracted supplier.

### 7. Launch and sell

Connect real commerce, payment, fulfillment, analytics, social, advertising, and customer-service providers only through verified integrations and owner-authorized scopes. Test end-to-end in the provider's supported test mode first; then require explicit launch approval for live transactions or public activity.

Report actual published URLs, provider confirmations, order IDs, transaction states, and measured results where available. Never infer a sale from a click or a successful API request.

### 8. Operate and learn

Monitor real orders, fulfillment, refunds, support, cash flow, channel performance, customer feedback, and business health. Detect issues, recommend or perform authorized bounded actions, and record outcomes. Update lessons only with evidence and confidence.

## Agent achievement, performance and advancement

The specialist organization is cooperative, not competitive. There are no agent leaderboards, winner-takes-all rewards, quotas that encourage needless output, or cross-agent performance rankings. No two agents own the same assigned deliverable. Each work item has one accountable lead; other specialists may provide a clearly scoped dependency, consultation, or independent quality review without competing for ownership or credit.

Each specialist has an exclusive role charter and explicit boundaries describing what it owns and what it must not duplicate. The Chief Architect coordinates handoffs and dependencies. The roster is validated to reject duplicate specialist keys or titles. Performance is evaluated against the agent's own role charter and its own history, never against another agent's score. Role-specific review guidance is shown with each profile.

When work is genuinely collaborative, recognition records the specific contributions of all participating agents. Shared business success is a team achievement; individual recognition reflects traceable contributions, not a contest. Correcting another agent's error, sharing useful knowledge, and preventing a bad decision are positive contributions.


The agent performance program rewards evidence-backed contribution rather than output volume or agreement with leadership. It recognizes accuracy, work quality, verified real-world results, initiative, collaboration and resource discipline. It explicitly values truthful uncertainty, correction of mistakes, rejection of weak opportunities and prevention of costly errors. It does not reward verbosity, flattery, optimistic unsupported claims or raw task counts.

Reviews require an independent reviewer, review period, notes and a traceable evidence reference. Outcome scoring is optional until results mature; when omitted, the score is normalized across the dimensions actually assessed. A self-review is rejected. Integrity concerns freeze advancement until resolved. Recognition categories include truthfulness, quality, impact, initiative, collaboration, efficiency and risk prevention.

Advancement is evidence-gated: Proven Specialist requires at least five reviews, two verified outcome observations and a recent average of 3.8/5; Senior Specialist requires ten reviews, five verified outcomes and 4.2/5; Department Leader requires twenty reviews, ten verified outcomes and 4.5/5. Any recorded integrity flag blocks advancement. These are initial conservative thresholds for calibration, not proof of intelligence or human-like feelings. Skill profiles summarize strengths and development areas from reviewed work.

**Advancement is not authorization.** It does not change trust settings, action permissions, budgets or approval requirements. Spending, supplier commitments, contracts, public publishing, customer outreach, deployment and other consequential actions remain governed by the owner-control policy.

## Required system architecture

- **Opportunity Discovery Engine:** source connectors, scheduled collection, deduplication, signal normalization, provenance.
- **Evidence & Research Engine:** source retrieval, extraction, citation records, freshness, conflict resolution, confidence and uncertainty.
- **Assessment Engine:** explicit viability criteria, risk gates, downside analysis, rejection/defer decisions.
- **Comparison Engine:** transparent ranking and sensitivity analysis.
- **Sourcing & Verification Engine:** supplier discovery, identity checks, RFQ/quote tracking, samples, terms and quality validation.
- **Business Creation Engine:** creates isolated business workspaces only from approved opportunities.
- **Commerce & Operations Engine:** storefront, payments, inventory, fulfillment, customer service, returns and finance integrations.
- **Growth & Sales Engine:** channel strategy, content, publishing, lead/customer journeys, campaign measurement.
- **Learning Engine:** outcome-linked lessons with agency-wide and business-specific scopes.
- **Agency Manager / Chief Architect:** coordinate specialist agents, enforce dependencies, route decisions and maintain a complete execution ledger.
- **Owner Control Plane:** budgets, permissions, approvals, provider connections, autonomy boundaries, audit and emergency stop.

Specialist agents are workers within these controlled workflows. They are not independent authorities to invent evidence, spend money, or perform unapproved external actions.

## Data model: opportunity first

At minimum, persist these first-class records:
- Source and SourceFetch
- MarketSignal
- Opportunity
- Evidence
- Assessment
- OpportunityComparison
- SupplierLead and SupplierVerification
- ProductSpec, Quote, and Sample
- Business (created only after opportunity approval)
- BusinessBuildTask and Artifact
- IntegrationConnection and scoped permissions
- Approval, ExternalAction, and AuditEvent
- Order, Fulfillment, Refund, and BusinessMetric
- Lesson with evidence, outcome, scope, and confidence

Every record must have stable identity, timestamps, provenance where applicable, and explicit status. Do not use one generic project record to represent all stages.

## Autonomy and approval boundaries

The system may autonomously collect public data, analyze it, draft internal reports, compare candidates, maintain research queues, and recommend next steps within configured limits.

Owner approval is required before paid spend, supplier commitments, legal agreements, account creation, public launch/publishing, customer outreach, customer-data processing beyond authorized scopes, or any action with material financial, legal, privacy, or reputational consequences.

Trust levels may reduce repetitive review only for explicitly allowlisted, reversible, low-risk actions. They never override hard approval boundaries or budget caps.

## Completion gates — no cosmetic definition of done

The product is not operational merely because the dashboard loads, agents return text, a workspace can be created, or unit tests pass.

A capability is complete only when:
- A real provider is selected and its documented API is implemented.
- Credentials are securely stored and scoped; secrets are never committed or exposed in logs.
- Provider health and permission checks are real.
- Data is retrieved from the provider and stored with provenance.
- Failure, timeout, retry, pagination, rate limits, and duplicate handling are tested.
- User-facing status reflects actual provider state.
- The workflow passes an end-to-end test using the provider's supported test environment or real authorized data.
- Live financial/public actions remain gated by owner authorization.
- The system can reconcile the external result and record it in its audit trail.

The overall platform must not be labelled fully operational until discovery-to-assessment, assessment-to-sourcing, business creation, and launch-to-sale/operations workflows have each passed their relevant real-provider end-to-end gates.

## Immediate implementation order

1. Replace the current business-idea-required entry point with an opportunity-discovery-first lifecycle.
2. Design and migrate the persistence model around opportunities, evidence, sources, assessments, comparisons, and provenance.
3. Implement source connector contracts, freshness, citations, deduplication, retries, and honest source health.
4. Implement assessment and comparison gates with explicit evidence thresholds and rejection/defer outcomes.
5. Implement sourcing verification and costed economics.
6. Create business workspaces only from approved opportunity records.
7. Implement real commerce, fulfillment, growth, analytics, and customer-operation adapters.
8. Add secure deployment, secret management, permissions, budgets, monitoring, backups, and recovery.
9. Validate each capability end-to-end against real provider test environments before calling it operational.

## Current status

This document defines the intended product architecture. It does not claim these capabilities are implemented. The current branch contains an opportunity/evidence repository, Google Trends and Google News RSS signal collection, government/academic source searches, USAspending federal contract-award data, Census 2023 employer-market structure data by state and NAICS, safe HTTPS source-reachability checks, specialist work-package execution and assigned-agent artifact review, owner-gated build/activation/sale controls, and partial financial/continuity records. These remain foundation components: market signals are not automatically converted into qualified opportunities; source reachability does not verify claims; direct buyer evidence, multi-source primary research, supplier validation, real commerce, accounting reconciliation, ongoing customer operations, and completed buyer transactions are not integrated end to end.


## Continuous operation while marketed for sale

A business remains an operating business throughout the buyer-search and sale process. Being listed, under broker representation, in diligence, or awaiting a suitable buyer is not grounds to suspend or abandon operations. Continue serving customers, maintaining quality, protecting staff and supplier relationships, maintaining compliance, reconciling financials, and pursuing economically justified improvements until a sale has actually closed and ownership has transferred. If operations become unsustainable, require a separate documented owner decision and a continuity/wind-down plan; never silently idle a business because it is for sale.

## Investment, reinvestment, and creator distributions

Treat investment broadly: capital, time, expertise, labor, systems, facilities, equipment, and commitment. Evaluate the resources required for each business at its evidence-supported appropriate scale. Each operating business must have its own reinvestment policy and percentage/range, reviewed against its maturity, opportunity, cash needs, risk, and return on incremental investment. Do not impose a universal reinvestment rate.

Calculate distributable cash only after reconciling revenue and expenses and accounting for taxes, debt and contractual obligations, working capital, maintenance/capital needs, refunds/returns, and prudent reserves. Allocate the approved reinvestment share to the business; distribute only the remaining legally available amount to the creator/parent organization under documented ownership and governance arrangements. Accounting profit is not automatically cash available for distribution. Never invent profit or cash flow.

## Physical, digital, and hybrid opportunity coverage

The opportunity universe is not limited to internet-native businesses. Evaluate physical, digital, and hybrid business models across industries. Physical operations may require premises, equipment, inventory, vehicles, labor, permits, insurance, professional licenses, logistics, and working capital; digital operations may require software, hosting, intellectual property, platform access, and cybersecurity; hybrid models may require both. Do not reject a category merely because it is unfamiliar or physical. Do not imply that current tools can execute every activity: identify capability gaps, qualified partners, regulatory gates, financing needs, and owner approvals. Reject or defer only on evidence-based feasibility, economics, risk, or capability grounds.

## Business buyer distribution and financing (later phase)

Buyer discovery, qualification, transaction support, and sale execution are part of the intended distribution lifecycle. Financing options such as buyer acquisition loans, seller financing, and other lawful structures are a later implementation phase. Do not offer, arrange, promise, or underwrite financing until the core opportunity, build, operation, proof, and buyer-distribution workflows are established and qualified legal/financial review is available.

## Dynamic work allocation and accountable handoffs

Every work package has one accountable specialist lead, a defined deliverable, explicit acceptance criteria, and a persistent status. Dependencies must reference existing work in the same business workspace and must be accepted before downstream work starts. Collaboration and independent review are explicit roles, not duplicate ownership. The assigned reviewer must be different from the lead; submitted work requires an evidence reference and review notes. Rejected work returns for revision. The system records assignments, handoffs, evidence, decisions, and timestamps. Agent advancement or performance recognition never changes permissions or owner approval requirements.


## Autonomous market discovery (initial adapter layer)

The dashboard must not ask the owner to supply business ideas or seed fake candidates. The public-signal layer collects Google Trends search-interest signals and Google News industry headlines, stores provenance and retrieval metadata, and reports source failures. One new industry-news lead per discovery batch enters an automatic investigation queue. The investigator searches related publisher coverage plus government and academic domain candidates, queries USAspending for matching federal contract awards, and uses the Census 2023 County Business Patterns state file when award records supply matching 6-digit NAICS codes. Census data is employer-establishment market-structure evidence, not unmet demand; it uses 2017 NAICS, excludes nonemployers, and carries noise flags on employment and payroll. USAspending award-code vintage is not confirmed, so numeric matches are provisional until a NAICS concordance is verified. The investigator safely checks up to ten public HTTPS pages. Procurement records and Census CBP rows are separate public-data evidence classes, never direct buyer observations. Known aggregators and syndication platforms do not count toward independent source diversity. It creates a research-hypothesis opportunity only after finding at least three distinct reachable publisher domains. The problem is explicitly unverified, the customer remains unknown, and the articles are stored as low-confidence hypotheses. If source coverage is insufficient, the signal remains unqualified and no opportunity is created. Search attention and headlines are not demand validation, willingness to pay, a verified market gap, or an investment case.

Manual opportunity creation remains disabled at the API boundary. The automated investigator does not create a business or qualify an opportunity for build. Assessment approval requires at least three distinct reachable source domains and two direct observations; page reachability does not establish the truth of a source claim. Primary-source research, competitor/substitute analysis, direct customer evidence, reachable market sizing, operating feasibility, and traceable economics remain necessary before an opportunity can be approved to build. No synthetic businesses or operating records may appear in operational views.

A hypothesis opportunity with sourced evidence can receive an idempotent 12-specialist research plan. Each role owns one unique deliverable with acceptance criteria, explicit dependencies, and assigned-agent artifact review. Downstream work waits for accepted dependencies. This plan is a research and diligence workflow, not a declaration that a business should be built.

Sale and wind-down transitions require real approval records in the shared owner-approval queue. Request the relevant approval, review it in the owner queue, and only then submit the completion evidence. A sale cannot complete until an offer has been recorded. A non-empty approval string alone is never sufficient.

## Owner-gated build and operating activation

Assessment approval and build authorization are distinct owner decisions. Before assessment approval, a structured build-readiness review must verify buyer demand, market size/access, unit economics, competitive position, delivery feasibility, legal/compliance, risk and failure modes, scale fit, transferability, and capital/cash. Each dimension must cite qualifying evidence IDs with reachable source records. Buyer demand requires two direct observations from distinct source URLs; risk review must include counter-evidence. Public datasets and procurement awards can support market structure, competition, and scale analysis but can never substitute for direct buyer observations. At least three distinct reachable source URLs and three distinct source domains are required. The repository rechecks readiness during assessment approval and again at business creation so stale or bypassed evidence cannot authorize a build. Build authorization is separately requested with the proposed business name, evidence-based scale facts, and its own reinvestment rate. A matching approved authorization record is required before a venture business record can be created.

A created venture begins in a pre-operational state. It must not be represented as trading, serving customers, earning revenue, or sale-eligible until it passes a separate owner-approved activation gate supported by actual launch evidence. Once operating, sale listing and buyer diligence do not suspend operations. A completed transfer requires an offer, transfer evidence, and a matching approved owner authorization.


## Structured build-readiness dimensions

The assessment payload must include a `readiness` object. Each dimension must have `status: "verified"`, a substantive rationale, and evidence IDs that belong to the opportunity and have a reachable source record.

- `buyer_demand`: at least two direct-observation records from distinct source URLs.
- `market_size_access`: public-data or direct-observation evidence.
- `unit_economics`: quote, financial-record, or actual-transaction evidence.
- `competitive_position`: public-data or direct-observation evidence.
- `delivery_feasibility`: quote or operational-test evidence.
- `legal_compliance`: official-source or compliance-review evidence.
- `risk_and_failure_modes`: must include at least one counter-evidence record.
- `scale_fit`: public-data, direct-observation, or estimate evidence.
- `transferability`: documented procedures/assets or operational-test evidence.
- `capital_and_cash`: financial-record, quote, or actual-transaction evidence.

Hypotheses and unverified narrative do not satisfy these gates. Public procurement awards and Census employer-establishment data are public-data evidence only; they do not establish unmet demand, willingness to pay, or customer commitments. Any numeric NAICS join between USAspending award records and Census 2017 NAICS data remains provisional until code-vintage concordance is verified. The dashboard must display each dimension's status and blocking reasons. Missing evidence means defer, not infer. The dashboard's automatic assessment action uses a reachable loopback/local model only, maps existing opportunity evidence and accepted specialist work products to the readiness dimensions, and stores a conservative assessment. It must not call remote models automatically, invent evidence IDs, or create a business. Federal award recipients may be stored as opportunity-scoped, unclassified market-participant leads tied to the exact public-data evidence record. They must never be labeled suppliers, competitors, customers, or partners without separate source-backed role verification.
