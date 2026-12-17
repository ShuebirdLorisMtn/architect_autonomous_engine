# The Architect 2.0 — Autonomous Business-Building Workspace

The Architect is a local-first, owner-controlled business-building platform. It turns an owner brief into a coordinated set of specialist work products, stores each project's work separately, maintains agency-wide and project-specific knowledge, and supports recurring internal review.

## Current platform

- **Owner dashboard:** create and inspect business workspaces, agent deliverables, artifacts, approvals, memory, integrations and audit events.
- **Agency Manager:** top-level orchestrator for project execution.
- **Chief Architect:** creates the project charter, dependencies, workstreams and definition of done.
- **12 specialists:** Market Research; Business Strategy; Product & Offer; Brand & Positioning; Content & Creative; Organic Growth & Distribution; Sales & Customer Journey; Unit Economics & Finance; Operations & Fulfillment; Risk & Compliance; Engineering & Automation; Analytics & Learning.
- **Project isolation:** SQLite records and generated files are scoped to each project.
- **Two memory scopes:** agency-wide lessons and private project lessons, each with evidence and confidence.
- **Trust framework:** Training → Proven → Trusted. Trust is explicit and visible; it never automatically authorizes purchases, outbound messages, publishing, account changes, billing, customer-data processing or deployment.
- **Recurring internal reviews:** optional schedules can rerun internal planning work. They do not perform external actions.
- **Approval records and audit log:** owner decisions and consequential workflow events are recorded.
- **Action Gateway:** future external adapters must be explicitly registered and present a matching owner-approved record before execution. No external adapter is active by default.
- **Provider contracts:** supplier, commerce, social, deployment and CRM providers refuse execution until a real connector is implemented and configured.
- **Optional model provider:** any OpenAI-compatible chat-completions endpoint, including a local Ollama endpoint.
- **Offline mode:** works without paid services using clearly labelled planning templates.
- **Integration registry:** reports configured, available and not-configured connectors honestly.
- **Public trend signal adapter:** optional Google Trends RSS retrieval when the runtime has internet access.

## Start locally

Python 3.10 or newer. No third-party Python packages are required.

```bash
python architect_engine.py serve
```

Open http://127.0.0.1:8787. Stop with Ctrl+C.

Create a workspace from the command line:

```bash
python architect_engine.py run --name "Smart Bird Feeders" --idea "A differentiated feeder for backyard bird watchers"
```

Print the operating principles:

```bash
python architect_engine.py constitution
```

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
- `ARCHITECT_OWNER_TOKEN` — optional bearer token required for API access.
- `ARCHITECT_ALLOW_REMOTE` — must be explicitly set to `true` to bind beyond loopback; remote access also requires an owner token and an authenticated HTTPS reverse proxy.

**Do not expose the dashboard directly to the public internet.** It is intended for localhost or a properly secured private deployment. The owner token is a simple access gate, not a substitute for a full identity provider, CSRF strategy, rate limiting, HTTPS and production security review.

## Workspace outputs

Each project gets a separate folder under `workspaces/<project-slug>/<project-id>/` containing a project charter, specialist briefs and an HTML business blueprint preview. These are planning artifacts—not live stores, verified supplier quotes, or deployed websites.

## API overview

- `GET /api/status`
- `GET /api/projects`
- `POST /api/projects` — JSON: `{"name":"...","idea":"..."}`
- `GET /api/project/<id>`
- `POST /api/project/<id>/run` — reruns internal planning
- `GET /api/approvals`
- `POST /api/approvals/<id>` — JSON: `{"decision":"approved"}` or rejected
- `POST /api/project/<id>/trust` — JSON: `{"level":"TRAINING|PROVEN|TRUSTED"}`
- `GET /api/memories`; `POST /api/memories`
- `GET /api/integrations`
- `POST /api/research/trends` — JSON: `{"geo":"US"}`
- `GET /api/events`
- `GET /api/schedules`; `POST /api/schedules`

## What is not connected yet

The platform foundation is implemented and tested, but the following require real provider accounts, verified APIs, scoped credentials and additional integration work:

- Live multi-source web research and citation/evidence extraction.
- Supplier directories, identity verification, quotes, samples and procurement.
- Storefront creation, checkout, payments, tax, inventory and fulfillment.
- Social network publishing, inboxes, email and CRM.
- Cloud hosting deployment, staging, rollback and domain management.
- Full identity provider, role management, encrypted secret vault and production hardening.
- Outcome-driven automatic lesson scoring and evaluation across agent versions.

No connector is marked live merely because a plan or adapter interface exists. No fake supplier, price, customer, revenue or deployment claims are produced. Approval records currently record review decisions; they are not a general-purpose execution engine for third-party actions.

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
