# The Architect — Autonomous Business-Building Workspace

This review branch contains a runnable first-pass platform foundation: central Agency Manager, specialist workflow, isolated persistent workspaces, dashboard, local website-preview artifacts, optional model adapter, audit events and approval records.

## Start
Python 3.10+; no pip dependencies.

```bash
python architect_engine.py serve
```
Open http://127.0.0.1:8787. Stop with Ctrl+C.

Create from terminal:
```bash
python architect_engine.py run --name "Smart Bird Feeders" --idea "A differentiated feeder for backyard bird watchers"
```

## Optional AI
Set an OpenAI-compatible endpoint. Ollama example:
```bash
ARCHITECT_MODEL_BASE_URL=http://localhost:11434/v1
ARCHITECT_MODEL=llama3.2
python architect_engine.py serve
```
Hosted model keys may incur charges. Keep secrets out of source control. Without a model endpoint the app uses labelled offline templates.

## What works
- Dashboard and JSON API.
- Separate project workspaces with SQLite persistence.
- Research, strategy, product/sourcing due diligence, marketing and website-preview agents.
- Local HTML artifact generation with escaping.
- Approval queue and audit events.
- Standard-library-only runtime.

## Honest limitations
This is not yet a revenue-generating autonomous business or a fully integrated agent network. It does not perform live market research, verify suppliers, create stores, process payments, message customers, publish social posts or deploy to hosting. Those require verified APIs, credentials, security, and explicit approval. Approval records are a review queue, not an execution-permission system. Dashboard has no authentication: keep bound to localhost and do not expose publicly.

## Next integrations
Authentication/roles; live sourced research; supplier verification; commerce and fulfillment; social publishing; staging/rollback deployment; measured outcome learning; Training → Proven → Trusted autonomy levels.
