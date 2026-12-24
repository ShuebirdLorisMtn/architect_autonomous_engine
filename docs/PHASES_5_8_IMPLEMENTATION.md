# Phases 5–8 implementation record

**Branch:** `fix/safe-first-launch`  
**Baseline:** `2cf1fd8a12b14467bb746676196fb51fbc9c91b4`  
**Policy:** all outbound side effects remain behind `ActionGateway`; policy autonomy is opt-in and fail-closed.

## Exact schema additions

All tables are created with idempotent `CREATE TABLE IF NOT EXISTS` migrations in the owning repository constructors. Append-only event/evidence tables have update/delete rejection triggers.

| Domain | Tables | Purpose |
|---|---|---|
| Demand | `demand_experiments` (hashed tracking token), `demand_events`, `demand_conversions` | Public landing-page events, waitlist, verified email, checkout and purchase events; deduplication and provenance hashes |
| Sourcing | `supplier_quotes`, `supplier_quote_verifications` | RFQ intake, supplier/source identity, quote document hash, owner verification |
| Dataset promotion | `dataset_promotion_policies`, `dataset_promotion_decisions`, `dataset_promotions` | One-time field-to-claim schema policy, versioned Trusted-project anomaly decisions and immutable successful promotions |
| Deployment | `deployments`, `deployment_health_checks` | Release/rollback target, scheduled health, TLS, smoke status and failure streak |
| Commerce | `commerce_orders`, `commerce_events`, `commerce_checkout_sessions`, `commerce_order_transitions`, `commerce_order_supply`, `digital_assets`, `digital_fulfillments`, `digital_download_events` | Order state machine, signed event deduplication, Stripe session linkage, quote-bound purchase orders, signed download licenses and immutable transition/download history |
| Ledger | `ledger_accounts`, `ledger_transactions`, `ledger_entries` | Double-entry, integer-minor-unit, source-hash-linked financial events |
| CRM | `crm_contacts`, `crm_suppressions`, `crm_unsubscribe_tokens`, `crm_email_verification_tokens`, `crm_email_verification_events`, `crm_events`, `crm_messages`, `crm_message_events` | Hashed contact identifiers, consent, suppression, one-time tokens, immutable provider events and send reservations |
| Attribution | `attribution_touchpoints`, `channel_metric_snapshots` | UTM-to-lead-to-order-to-ledger attribution, verified ROAS/CAC snapshots |
| Exit readiness | `business_assets`, `asset_verifications`, `operational_sops`, `sop_verifications`, `exit_assessments`, `data_room_exports` | Transferable asset/IP inventory, action-history SOP drafts, owner verification and ledger-hashed data rooms |
| Policy | `action_policies`, `policy_decisions` | Versioned policy records and allowed/denied decision audit |

The pre-existing `action_idempotency`, `action_budget_reservations`, `action_audit`, `agency_controls`, and single-use payload-bound approval tables remain the only authorization/execution path.

## Policy threshold configuration

Defaults intentionally prevent automatic external execution unless an owner explicitly enables and budgets it.

| Environment key | Default | Meaning |
|---|---:|---|
| `ARCHITECT_POLICY_AUTONOMY_ENABLED` | `false` | Master Trusted policy switch |
| `ARCHITECT_POLICY_ALLOWED_ACTIONS` | empty | Exact action-name allowlist |
| `ARCHITECT_POLICY_MAX_SINGLE_ACTION_USD` | `0` | Maximum automatic action cost |
| `ARCHITECT_POLICY_DAILY_ACTION_BUDGET_USD` | `0` | Daily automatic action cap |
| `ARCHITECT_POLICY_APPROVAL_REQUIRED_ABOVE_USD` | `0` | Higher-cost owner approval threshold |
| `ARCHITECT_POLICY_DATASET_AUTO_PROMOTE_ENABLED` | `false` | Trusted dataset auto-promotion switch |
| `ARCHITECT_POLICY_DATASET_MIN_RECORDS` | `10` | Minimum sampled/available structured records |
| `ARCHITECT_POLICY_DATASET_MAX_MISSING_RATIO` | `0.02` | Maximum missing required-field ratio |
| `ARCHITECT_POLICY_DATASET_MAX_OUTLIER_RATIO` | `0.05` | Maximum numeric outlier ratio |
| `ARCHITECT_POLICY_MIN_ROAS` | `1.5` | Channel ROAS pause threshold |
| `ARCHITECT_POLICY_MAX_CAC_USD` | `0` | CAC ceiling; zero disables this secondary threshold |
| `ARCHITECT_POLICY_MAX_EMAILS_PER_HOUR` | `20` | Project send rate ceiling |
| `ARCHITECT_POLICY_MAX_EMAILS_PER_CONTACT_PER_DAY` | `2` | Per-contact send ceiling |

Automatic policy execution still requires a `TRUSTED` project, explicit allowlisting, persistent emergency stop released, a project action budget, per-action budget reservation, stable idempotency key, audit record and provider adapter. Domain purchase, payout/bank linking, supplier purchase orders, exit transfer, marketing blast, production deployment, destructive DNS and payment-account/webhook setup remain owner-gated.

## Provider configuration

Each live provider uses a provider-specific adapter with environment-configured base URL/token, pinned public HTTPS, bounded response size and no redirect following. Owner-authenticated `GET /api/providers/{name}/verify` uses SourceVerifier for a read-only authenticated health/API check; optional `ARCHITECT_{PROVIDER}_VERIFY_PATH` overrides the provider's safe default verification path. The credential itself is never returned or logged:

- `ARCHITECT_GITHUB_API_URL`, `ARCHITECT_GITHUB_API_TOKEN`
- `ARCHITECT_DNS_API_URL`, `ARCHITECT_DNS_API_TOKEN`
- `ARCHITECT_HOSTING_API_URL`, `ARCHITECT_HOSTING_API_TOKEN`
- `ARCHITECT_STRIPE_API_URL`, `ARCHITECT_STRIPE_API_TOKEN`
- `ARCHITECT_SUPPLIER_API_URL`, `ARCHITECT_SUPPLIER_API_TOKEN`
- `ARCHITECT_COMMERCE_API_URL`, `ARCHITECT_COMMERCE_API_TOKEN`
- `ARCHITECT_DEPLOYMENT_API_URL`, `ARCHITECT_DEPLOYMENT_API_TOKEN`
- `ARCHITECT_SOCIAL_API_URL`, `ARCHITECT_SOCIAL_API_TOKEN`
- `ARCHITECT_CRM_API_URL`, `ARCHITECT_CRM_API_TOKEN`
- `ARCHITECT_SEARCH_INTENT_API_URL`, `ARCHITECT_SEARCH_INTENT_API_TOKEN`

Webhook secrets:

- `ARCHITECT_STRIPE_WEBHOOK_SECRET` — Stripe timestamped `t=...,v1=...` HMAC signature with five-minute tolerance.
- `ARCHITECT_FULFILLMENT_WEBHOOK_SECRET` — fulfillment and provider-receipt HMAC; override receipts with `ARCHITECT_PROVIDER_RECEIPT_SECRET`.
- `ARCHITECT_CRM_WEBHOOK_SECRET` — bounce/complaint webhook HMAC.

Stripe requests are form-encoded and receive an `Idempotency-Key` header. GitHub repository creation/push, DNS record changes, hosting deployment and Stripe setup are explicit ActionGateway operations. Provider base URLs should be the official API host/base path; operation-specific relative paths are supplied in the action payload and path traversal is rejected.

The search-intent provider contract returns `source_url` and a `keywords` array containing `keyword`, `monthly_searches`, `cpc_minor`, and `currency`. CPC/search volume is only an intent/pricing signal, never proof of demand.

## Implemented routes

- Demand and research: `POST /api/opportunities/intake`, `POST /api/search-intent/fetch`, demand experiment/event/conversion routes, public `POST /api/public/demand/{id}/events` with experiment-specific token and exact-origin CORS.
- Supplier and finance: `POST /api/suppliers/quotes`, `POST /api/suppliers/quotes/{id}/verify`, `POST /api/suppliers/compare`, `POST /api/suppliers/rfq`, `POST /api/finance/unit-economics`.
- Dataset policy: `POST /api/opportunities/{opportunity_id}/evidence/{evidence_id}/promotion-policy` configures one schema/claim map; later structured fetches auto-promote under Trusted policy. `POST /api/opportunities/{opportunity_id}/evidence/{evidence_id}/promote` remains the explicit one-off path.
- Infrastructure: `POST /api/infrastructure/actions`, deployment/health routes, `GET /api/providers`, `GET /api/providers/{name}/verify`, `GET /api/observability`.
- Commerce: `POST /api/checkout-sessions`, `POST /api/digital-assets`, public token-based `GET /api/digital-download/{token}`, order/session/transition reads, `POST /api/webhooks/stripe`, `POST /api/webhooks/fulfillment`, `POST /api/webhooks/provider-receipt`.
- CRM: `POST /api/crm/contacts`, contact send/token routes, `POST /api/webhooks/crm`, `GET /api/unsubscribe/{token}`, `GET /api/verify-email/{token}`, `POST /api/attribution`, channel performance reads.
- Exit readiness: business continuity, `GET /api/business-continuity/{id}/exit-readiness`, `GET /api/business-continuity/{id}/data-room`, `POST /api/business-continuity/{id}/sops/generate`.

Webhook and one-click token endpoints are public by design but authenticate using signatures or unguessable, single-use tokens. All management routes remain owner-authenticated.

## Evidence and operational limits

- Dataset auto-promotion is disabled by default. When enabled, it requires a Trusted business workspace, latest structured source fetch, source SHA-256, configured field-to-claim mapping, minimum records and missing/outlier thresholds. This is deterministic schema/anomaly validation; it is not semantic fact-checking of a claim.
- Finance API inputs must match project-scoped payment ledger entries, owner-verified supplier quotes, provider-receipt ledger entries, verified CAC snapshots or a field-mapped owner/policy-verified dataset. Missing CAC/payback inputs remain null; they are not assumed to be zero.
- Only signed provider events create payment/refund/dispute/receipt ledger entries. Ledger postings are double-entry and append-only. Digital licenses are issued by an ActionGateway provider, token hashes are stored, downloads expire after 30 days, download counts are bounded, and file integrity is checked before consumption. Physical/hybrid purchase orders require an owner-verified supplier quote, MOQ compliance, exact deterministic quote cost and an owner approval/budget reservation through ActionGateway. Hybrid orders dispatch the physical PO and digital license as separate ActionGateway actions; the order remains `fulfilling` until both the digital license and signed physical completion event are present.
- Public landing-page tracking tokens are stored as hashes, rotate on owner request, and accept only unverified page/waitlist-interest events; per-session/per-experiment rate limits and exact landing-page-origin CORS apply. Verified email and signed checkout events are separate conversions.
- CRM stores hashed email identifiers, requires consent for lifecycle sends, enforces project/contact rate limits, suppresses bounce/complaint/unsubscribed contacts and attributes revenue only after ledger reconciliation.
- Provider clients are implemented, but live connectivity is not claimed until the corresponding endpoint and credential are supplied. No live provider credentials are included in the repository. Sandbox transports are deterministic and do not call external services.
- Supplier purchase orders, payout setup, domain purchase, exit transfer and production deployment remain approval-gated.
- Buyer data rooms are JSON manifests with verified ledger hashes, verified SOPs/assets and explicit limitations; they are not valuations or legal due-diligence opinions.
- CI runs compile checks, unittest discovery and the full pytest suite. Passing sandbox tests do not prove that a live provider account, domain, payment account, or business is operational.


## Gap-by-gap implementation map

| Gap | Implemented files | Primary routes / durable tables | Main tests |
|---|---|---|---|
| 1. Customer discovery and demand | `integrations.py`, `demand.py`, `venture.py`, `source_verification.py`, `server.py` | `POST /api/opportunities/intake`, `POST /api/public/demand/{id}/events`, search-intent and experiment routes; market signals, source fetches, demand experiments/events/conversions | `test_demand.py`, `test_dataset_promotion.py`, `test_source_verification.py`, `test_autonomous_lifecycle.py` |
| 2. Supplier qualification and deterministic economics | `sourcing.py`, `finance.py`, `market_participants.py`, `commerce.py` | Supplier quote/RFQ/compare routes and `POST /api/finance/unit-economics`; supplier quotes/verifications and immutable order-supply links | `test_sourcing.py`, `test_finance_service.py`, `test_commerce.py` |
| 3. Build, deployment and observability | `providers.py`, `deployment.py`, `scheduler.py`, `observability.py`, `server.py`, `dashboard.html` | Infrastructure/deployment/health/provider verification/observability routes; deployments and health checks | `test_deployment.py`, `test_infrastructure_providers.py`, `test_observability.py` |
| 4. Commerce and fulfillment | `commerce.py`, `providers.py`, `server.py` | Checkout, digital asset/download, order fulfillment, Stripe and fulfillment webhooks; orders, signed events, state transitions, order-supply, digital asset/license/download tables | `test_commerce.py`, `test_autonomous_lifecycle.py` |
| 5. Reconciled finance | `ledger.py`, `finance.py`, `business_lifecycle.py`, `server.py` | Business-continuity finance views; ledger accounts, transactions and entries | `test_ledger.py`, `test_finance_service.py`, `test_commerce.py` |
| 6. CRM and acquisition lifecycle | `crm.py`, `providers.py`, `server.py` | Contact/send, attribution, unsubscribe, verification and signed CRM webhook routes; contacts, suppressions, tokens, messages, touchpoints and channel snapshots | `test_crm.py`, `test_autonomous_lifecycle.py` |
| 7. Transferability and learning | `exit_readiness.py`, `performance.py`, `orchestrator.py`, `store.py` | Exit-readiness, SOP and data-room routes; asset/SOP verification, assessments, data-room exports and scoped learning | `test_exit_readiness.py`, `test_architect.py`, `test_autonomous_lifecycle.py` |
| 8. End-to-end/adversarial verification | `tests/` | Sandbox lifecycle and security regression suite | `test_autonomous_lifecycle.py`, `test_actions.py`, `test_source_verification.py`, `test_commerce.py`, `test_deployment.py`, `test_crm.py` |

## Production activation boundary

The sandbox lifecycle is verified; live production operation is not claimed. Before a venture can transact with real customers:

1. Configure the relevant provider endpoint and credential in the deployment environment, then use the read-only provider verification route.
2. Configure Stripe webhook signing secrets and register the actual webhook endpoint in the Stripe account through an owner-approved setup action.
3. Register and hash-verify every digital SKU asset under `ARCHITECT_DIGITAL_ASSET_ROOT`; configure a strong `ARCHITECT_DIGITAL_LICENSE_SECRET`.
4. Configure the supplier API and verify supplier quotes. Physical/hybrid purchase orders require an owner approval whose payload matches the exact quote, quantity and budget.
5. Configure a CRM provider, transactional templates and consented contacts. Automatic delivery requires the `send_transactional_email` action to be explicitly policy-allowed; otherwise the owner receives the download link for manual delivery.
6. Configure the deployment, DNS and TLS providers; add a smoke URL for checkout/form validation. Health failures trigger the configured rollback approval or emergency stop.
7. Configure search-intent and social/ad providers; CPC/traffic feeds remain intent signals and never become demand proof without verified conversions.

Provider adapters use a common pinned-HTTPS client for configurable endpoints; several vendor-specific workflows still require the relevant provider account, endpoint contract and credential. The tests use deterministic transports and do not make real purchases, deploy real infrastructure, email customers or create revenue. Data-room exports are JSON manifests with evidence hashes, not a ZIP archive or legal/valuation opinion.

## Agency Manager oversight additions

The later supervisor work adds two read-only coordination views and controlled
internal management operations:

- `GET /api/agency-manager/board` reports ready, blocked, review, revision,
  retryable-failed, exhausted, stalled, and capacity-conflict work.
- `GET /api/agency-manager/opportunity-board` reports opportunity evidence,
  claim verification, assessment status, readiness blockers, and next research
  or owner-review steps.
- `POST /api/work-packages/{id}/reassign` performs an audited, idempotent
  lead handoff only for eligible non-running packages. It preserves task scope
  and cannot reset the attempt budget.
- `POST /api/work-packages/{id}/resolve-stalled` records an evidence-backed
  manager inspection and marks stale work failed. The scheduler no longer
  automatically requeues a stale `in_progress` task; a retry is separate and
  remains within the attempt budget.

Business scale and bootstrap-fit calculations also reject booleans masquerading as numbers, NaN, infinity, negative values, and non-boolean repeatable-delivery claims. Missing facts remain explicitly missing; no financial or capacity assumptions are silently converted into plausible rankings.

Evidence intake now rejects non-finite confidence values, invalid ISO-8601
observation dates, and unsafe or malformed source URLs. Claim verification is
bound to the exact evidence source URL and latest structured fetch, and rejects
malformed SHA-256/record/field provenance. These controls improve integrity;
they do not turn source reachability into proof of a claim or bypass owner
approval and ActionGateway.


## Evidence-referenced opportunity comparison

Opportunity assessments can include an eight-dimension weighted fit score covering buyer demand, market access, unit economics, delivery feasibility, competitive advantage, capital efficiency, transferability, and risk control. The weights total 100. Every dimension requires a finite 0–100 analyst assessment and at least one independently verified evidence reference. Missing dimensions or references suppress the score rather than treating unknown values as zero. This is an advisory comparison only: it does not prove demand or profitability, approve construction, authorize spending, or replace the separate build-readiness and owner-review gates.

## Demand evidence semantics

Demand experiment summaries deliberately separate verified email leads from paid preorders. A one-time email verification proves control of a reachable email address and is recorded as a verified lead; it does not establish willingness to pay or a paying customer. Only independently verified paid-preorder events contribute to the paid-preorder rate and the `paid_demand_evidence` status. Page views, unverified waitlist events, search volume and CPC remain non-demand signals. The legacy `verified_conversion_rate_pct` field is retained for compatibility but now reports the stricter paid-preorder rate; consumers should prefer the explicit `verified_lead_rate_pct` and `paid_preorder_rate_pct` fields.

Demand experiments also require an existing opportunity record when an opportunity ID is supplied. Once an opportunity has an operating business workspace, experiment creation rejects any project/workspace mismatch; experiments cannot be attached to a different operating business by supplying an unrelated project ID.

## Opportunity-level demand validation

Each opportunity can expose a consolidated demand summary across its linked experiments. The summary aggregates views, verified email leads, and independently verified paid preorders separately, computes rates over the combined view denominator, and lists a bounded set of paid-evidence references. It rejects summaries if an operating business is linked to a different project/workspace than any experiment. The dashboard presents these figures as evidence signals only; it does not treat a positive result as proof of sustainable profitability, market-wide demand, or automatic build authorization.
Demand experiments are isolated to one research project per opportunity. The first experiment binds the opportunity to that workspace; later experiments from another project are rejected, and summaries verify the binding again. Existing legacy opportunities with conflicting project histories are not silently merged into one demand result.
Workspace binding is written atomically with experiment creation only after all experiment inputs pass validation. Invalid drafts do not reserve an opportunity's workspace, and the binding is append-only/immutable once established.
If historical records already contain experiments for one opportunity in multiple projects, the system refuses to aggregate them as one demand result; it does not silently merge the conflicting workspaces.


## Verified operating, customer and campaign performance

The business-continuity board now combines three distinct evidence layers:

- The commerce order pipeline reports project-scoped order states and verified supplier quote commitments. Pipeline totals are not treated as recognized revenue or profit.
- The operating ledger remains the source for signed-provider-reconciled gross revenue, refunds, fees/expenses, net profit, margin and cash metrics.
- Customer performance is derived only from customer-attributed ledger-reconciled order events. Repeat purchasing means at least two distinct orders with positive net reconciled revenue for the same hashed customer identity. Refunds reduce the relevant order's net amount. The result is observed repeat purchasing, not a mature churn, cohort-retention or lifetime-value model.
- Campaign performance aggregates reconciled net revenue and verified provider-receipt ad spend by campaign/source/medium. Revenue-to-ad-spend ratio is not a full profit or contribution-margin calculation; product, fulfillment, payroll, overhead, tax and other operating costs remain separate.

These views never invent missing data. Unlinked or inconsistent customer identities can understate repeat purchasing; incomplete attribution can understate campaign results. No campaign is automatically increased, paused, or funded by these summary calculations. Any external action remains subject to existing policy, ActionGateway, budget and approval controls.

Exit-readiness assessments and buyer data-room manifests also carry the same verified commerce pipeline, customer repeat-purchase evidence and campaign-attribution summaries. These are informational evidence sections, not automatic sale-readiness gates: repeat purchasing is not appropriate or yet measurable for every business model, and campaign ROAS is not net profit.

## Financial sustainability evidence

Ledger summaries now expose verified revenue and expense transaction counts, first/last verified transaction timestamps, and the elapsed history window. Exit-readiness results include a separate financial-health profile for positive/negative net profit, cash position, expense-evidence coverage and history duration. Missing operating-cost evidence and short histories are warnings, not universal sale blockers: business models and maturity differ, and the system must not manufacture a one-size-fits-all profitability gate. The dashboard reads this profile through a read-only endpoint; viewing the dashboard does not create assessment snapshots or mutate financial records.

Ledger summaries also provide up to twelve chronological monthly performance periods calculated directly from immutable double-entry entries: gross revenue, refunds, net revenue, verified expenses, net profit and transaction count. These are observed ledger periods, not forecasts; missing expense events remain missing rather than being inferred. The business board displays the available periods to help distinguish a one-time transaction spike from a developing operating history.

A verified operating-cost evidence record is required before the system labels a business buyer-review ready. This is an evidence-completeness gate, not a positive-profit gate: a loss-making but transparently documented business may still be reviewed, while an apparent profit with no cost coverage cannot pass as buyer-review ready. The separate warnings retain the distinctions between negative profit, cash constraints and short history.

Stripe cumulative refund events are reconciled as incremental deltas against previously posted order refunds. Partial refunds leave the order in its current operating state; the order becomes refunded only when the cumulative provider-confirmed refund equals the original order total. Cumulative over-refunds and stale totals are rejected, and repeated cumulative totals do not create duplicate ledger expense/revenue reversals. The original signed webhook remains the provenance for each delta.
