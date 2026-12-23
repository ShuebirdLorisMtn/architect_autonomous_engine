# Architecture review — owner checklist

## Implemented foundation
- [x] Local-first dashboard and owner-authenticated JSON API
- [x] Separate persistent project workspaces and agency/project memory scopes
- [x] Agency Manager, Chief Architect and 12 specialist roles
- [x] Opportunity-first discovery, evidence provenance and conservative assessment gates
- [x] Persistent work packages with one accountable lead, dependencies and independent review
- [x] Training → Proven → Trusted controls
- [x] ActionGateway with emergency stop, trust checks, payload-bound approvals, budgets, idempotency and immutable audit records
- [x] Provider adapter interfaces for supplier, commerce, social, deployment, CRM, Stripe, DNS, hosting, GitHub and search-intent services
- [x] Commerce, signed webhook, fulfillment, ledger, CRM, demand, sourcing, deployment and exit-readiness modules
- [x] Offline planning mode and deterministic sandbox transport
- [x] Automated compilation, unittest and pytest workflow

## Verified limitations — do not represent as production-ready
- Provider adapters are generic API transports, not complete vendor-specific integrations. Each chosen vendor still needs a verified API contract, account, scoped credential and supervised end-to-end test.
- The owner bearer token is a basic access gate, not a production identity provider. Keep the service local/private; do not expose the dashboard directly to the public internet.
- SQLite and the in-process scheduler are single-instance foundations, not a horizontally scalable production data/queue architecture.
- Public signals and reachable source pages are research leads. They do not prove customer demand, willingness to pay, supplier reliability or a viable business.
- Sandbox transport and synthetic health checks do not prove live provider behavior, revenue, fulfillment, uptime or accounting reconciliation.
- Live tax, privacy, consumer-protection, email, payment, supplier, hosting and jurisdictional requirements must be reviewed for the selected business and vendors.
- No live venture, real customer, verified revenue, or completed business exit is claimed by CI.

## Safe next sequence
1. Keep the system local and spending disabled.
2. Select one evidence-supported opportunity; reject it if buyer evidence or economics are weak.
3. Validate demand directly with real prospective buyers before committing to a build.
4. Verify the actual supplier/provider APIs and costs for that one business.
5. Run provider test modes and reconcile signed events before any limited live transaction.
6. Move to production hosting only after identity, secrets, backups, durable storage, monitoring and recovery are reviewed.
7. Measure real customer acquisition, delivery, margin and repeatability before expanding autonomy.

## Owner controls
- Do not merge or deploy as a production release on the strength of CI alone.
- Do not enable policy autonomy, spend, supplier commitments, outbound campaigns, production deployment or customer-data processing without explicit owner authorization.
- Preserve the emergency stop and append-only action/evidence history.
