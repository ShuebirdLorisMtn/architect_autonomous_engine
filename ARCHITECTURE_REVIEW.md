# Architecture review — owner checklist

## Included in this candidate
- [x] Local-first dashboard and JSON API
- [x] Separate persistent project workspaces
- [x] Agency Manager and specialist workflow
- [x] Optional OpenAI-compatible model adapter
- [x] Honest offline fallback; no fake supplier data
- [x] Research, strategy, product, marketing and preview artifacts
- [x] Approval queue and event audit
- [x] Basic security controls and automated tests
- [x] No mandatory paid services

## Known limitations
- Dashboard has no login; keep it on localhost.
- Model adapter expects OpenAI-compatible /chat/completions.
- Research is a planning brief, not a live web crawler.
- Supplier, commerce, payment, social and deployment integrations are not active.
- Approval records are not yet enforced execution permissions.
- Lesson storage is reserved for outcome-based learning; automated learning UI is not implemented.
- Single-process SQLite is a local prototype, not a multi-user production service.

## Review order
1. Confirm mission and constitutional rules.
2. Confirm agent roster and reporting hierarchy.
3. Decide local-first or hosted deployment.
4. Set allowed actions at Training, Proven and Trusted levels.
5. Choose integrations after verifying APIs and costs.
6. Add authentication before public hosting.
7. Run tests and review generated artifacts before merging to main.
