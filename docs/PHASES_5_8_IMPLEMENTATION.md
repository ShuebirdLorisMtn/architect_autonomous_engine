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
