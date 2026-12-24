# Agency Manager — performance and accountability

## Purpose

The Agency Manager is accountable for exceptional business outcomes and the quality of the specialist team. Reviews are role-specific and evidence-backed. There is no cross-agent leaderboard.

## Review standards

Each evaluation records an independent reviewer, review period, evidence reference, notes, and scores from 0–5:

| Dimension | Weight |
|---|---:|
| Accuracy | 20% |
| Work quality | 20% |
| Verified real-world results | 20% |
| Initiative | 15% |
| Creativity and usefulness | 10% |
| Teamwork | 10% |
| Resource discipline | 5% |

Real-world results are omitted and the remaining weights are renormalized until an outcome can be independently verified. A reviewer cannot review their own work. Reviews use the role-specific guide in `architect/performance.py`. Creativity is rewarded when original thinking produces useful, feasible improvements—not for novelty alone.

## Performance standing

- **Apprentice:** baseline or not yet meeting the repeated evidence threshold.
- **Proven Specialist:** at least five evaluations, two independently verified outcomes, average score at least 3.8, and no integrity flags.
- **Senior Specialist:** at least ten evaluations, five verified outcomes, average at least 4.2, and no integrity flags.
- **Department Leader:** at least twenty evaluations, ten verified outcomes, average at least 4.5, and no integrity flags.

The score average uses up to the most recent ten evaluations; total review counts, verified-outcome counts, and integrity flags are cumulative. A decline in recent quality can therefore lower standing. A serious integrity flag blocks advancement; it is not erased by later high scores.

## Manager guidance

- No review history: establish a baseline before changing responsibility.
- Three consecutive recent reviews below 3.0: recommend narrower assignments and a documented coaching plan.
- At least five evaluations and a latest-ten average of 4.2 or higher, with no integrity flags: consider broader assignments.
- Otherwise: maintain current scope and review the next evidence-backed deliverable.

These recommendations inform internal work allocation. They do not grant or revoke external-action permissions.

## Recognition and management decisions

Recognition categories include truthfulness, quality, impact, initiative, creativity, collaboration, efficiency, and risk prevention. Shared recognition can credit multiple contributors for a single evidenced achievement.

Management decisions can record coaching, reduced responsibility, restored responsibility, expanded responsibility, reassignment, or retirement. Each decision requires a reason, evidence reference, and decision-maker. Reviews, recognition records, and management decisions are append-only.

## Safety and integrity

- No self-review.
- No invented sources, customers, revenue, supplier performance, or outcomes.
- No score for real-world results without independent verification.
- No agent-versus-agent ranking.
- No automatic spending, publishing, contracting, deployment, or other external permissions from a performance score.
- A performance record is not proof that a business is viable or sale-ready.


## Operational coaching and recognition

Before a specialist executes the next queued deliverable, the Agency Manager includes that role's recent independent review history and current management guidance in the task context. Repeated revision-required outcomes add explicit coaching instructions: smaller verifiable sections, direct treatment of prior failures, evidence discipline, and a pre-submission criterion check. A sustained record of accepted work encourages initiative and useful creativity within the assigned scope; it does not authorize scope expansion or external actions.

After an accepted review, the manager records quality recognition against the work-package evidence. Creativity or initiative recognition is awarded only when the package contains an explicit criterion for that dimension and the independent review accepts the work. Repeated poor reviews can create idempotent coaching and reduced-internal-scope management records. Sustained accepted work can create an expanded-internal-scope recommendation. Replaying the same evidence cannot create duplicate recognition or management decisions.

These are internal task-management controls. They do not change ActionGateway permissions, approve spending, publish content, sign contracts, deploy systems, or override owner approval. A work artifact review remains distinct from verified business outcomes.

## Automatic work-package outcome ledger

Every completed independent work-package review now records an immutable internal outcome for the accountable lead: reviewer, acceptance decision, number of acceptance criteria passed, total criteria, and review notes. The record is keyed uniquely by work-package ID so retries cannot double-count or rewrite an outcome.

Agent profiles expose reviewed-work count, accepted count, revision-required count, acceptance rate, and the latest review. These are internal artifact-quality measures only. They are deliberately separate from scored evaluations and independently verified real-world results: an accepted research artifact does not prove demand, revenue, supplier reliability, or business performance. These records do not automatically change responsibility, trust tier, or external-action permissions. The manager profile recommends coaching and narrower assignments when at least two of the latest three reviews require revision, and may recommend broader internal assignments after five accepted reviews. These are recommendations for internal work allocation, not automatic permission changes.


## Operational workflow supervision

The Agency Manager exposes a read-only coordination board at
`GET /api/agency-manager/board`. It summarizes the current specialist queue,
dependency-blocked packages, submitted work awaiting independent review, overdue
worker heartbeats, exhausted retry budgets, and multiple active assignments held
by the same specialist.

The board orders recommended next steps as independent reviews, stalled-work
inspection, returned-for-revision work, failed work with retry budget remaining,
exhausted work requiring escalation, then dependency-ready work. It reports
agent workload and the age of stalled work so a manager can identify handoff
and capacity problems before assigning more work. Retry and revision suggestions
are explicit next steps, not automatic retries or silent task mutations.

This supervisor is deliberately diagnostic. It does not silently reassign agents,
change retry budgets, approve actions, spend money, publish content, deploy systems,
or otherwise perform external actions. Recovery remains an explicit work-package
repository operation, and every external side effect remains behind ActionGateway
and its existing owner-approval, policy, budget, idempotency, and emergency-stop
controls. The dashboard labels these recommendations as guidance, not completed
work.

## Controlled lead handoff

The manager can explicitly reassign a queued, failed, or revision-required work
package through
`POST /api/work-packages/{work_package_id}/reassign`. The request must include
`new_lead_agent`, a substantive `reason`, an `evidence_ref`, and a unique
`idempotency_key`. The server records the old and new lead, reason, evidence,
actor, and timestamp in an append-only reassignment ledger and also adds a
work-package event.

The handoff is rejected for running work, terminal work, blocked dependencies,
unknown specialist roles, a reviewer/collaborator conflict, or a new lead who
already owns active work. Acceptance criteria, dependencies, reviewer, and
collaborators are preserved. A valid handoff returns the package to the queued
state; it does not execute it. Replaying the same idempotency key with the same
request is safe; reusing the key for a different request is rejected.

This is a controlled internal assignment operation only. It cannot stop a
worker process, alter owner trust, authorize an external action, or bypass
ActionGateway.

## Opportunity research triage

The Agency Manager also exposes a read-only portfolio view at
`GET /api/agency-manager/opportunity-board`. It summarizes each persisted
opportunity's evidence count, reachable sources, verified claims, latest
assessment, build-readiness blockers, and recommended next internal step.
The dashboard displays this beside the public-signal and opportunity pipeline.

Recommendations distinguish collecting sourced evidence, checking source
reachability, reviewing unverified claims, running an assessment, resolving
readiness blockers, requesting owner review, and handling an already-approved
build. The board never creates evidence, verifies claims, approves an
assessment, authorizes a build, or performs external actions.

## Stalled-worker recovery boundary

The scheduler no longer automatically requeues a stale `in_progress` package.
A missed heartbeat is ambiguous: the worker may be slow, disconnected, or still
running. The manager board exposes an explicit resolution control that requires
an inspection reason and evidence reference, checks the configured stale
threshold, and records an immutable work-package event when the package is
marked failed. This action does not stop or restart a worker. A retry remains
a separate attempt-budget-controlled operation; the scheduler may requeue a
package only after it has been explicitly marked failed.
