# Evidence quality and provenance gates

The Architect treats an opportunity as a research lead until the evidence needed
for a build decision has been fetched, checked, and reviewed. A URL being
reachable is not proof that its attached claim is true.

## Evidence intake

Evidence records require:
- a non-empty source name and claim;
- a public HTTPS URL with no embedded credentials, custom port, or fragment;
- an ISO-8601 observation date or timestamp; and
- a finite confidence value from 0 through 1.

Confidence is a recorded assessment, not a substitute for source verification.
Invalid numeric values (including NaN and infinities) are rejected.

## Source verification versus claim verification

A source fetch is recorded as provenance. It does not independently prove
customer demand, market size, pricing, supplier capability, or financial claims.
Only supported structured datasets can be considered for claim verification.
Metadata-only HTML, unsupported content, and submitted excerpts cannot pass
the structured-source gate.

An owner claim verification is bound to:
- the exact evidence record and its source URL;
- the latest structured fetch for that evidence;
- the fetch content SHA-256 digest;
- a positive record count and non-empty field names; and
- a substantive review note explaining how the source supports the claim.

A fetch from another URL cannot be attached to the evidence record to verify
its claim. Malformed digests or incomplete structured provenance are rejected.
A later fetch supersedes the prior claim verification for current readiness
purposes; the historical verification record remains available for audit.

## Build readiness

Build readiness requires evidence across all configured dimensions, including
direct buyer demand from distinct sources, economics, competition, delivery,
compliance, failure modes, scale fit, transferability, and capital/cash.
A source fetch or confidence score alone cannot satisfy these gates.

Dataset auto-promotion is a separate, opt-in policy with fixed expected fields,
explicit claim-field mapping, minimum record counts, missing-value and outlier
limits, and Trusted-project restrictions. It does not bypass the other build
readiness dimensions or owner approval gates.

## Operating boundary

These checks improve evidence integrity; they do not guarantee truth or replace
professional review. Build, deployment, spending, publishing, and other external
actions remain subject to the existing ActionGateway, project controls, and
required owner approvals.
