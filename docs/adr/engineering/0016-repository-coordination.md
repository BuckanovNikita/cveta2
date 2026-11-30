# Track work in Linear and make concurrent sessions visible

Pinned source references use `BuckanovNikita/cveta2@8bf1e29ad4176e47419c87797b554315798051b3`.

## Tracking work

At the recorded revision, in team SIP and project cveta2, readiness maps to a Linear status. Todo means agent-ready, Triage handles unresolved reports, and a human-ready item also carries its designated label. Use native relations for blockers and parent issues. The issue identifier at the end of a PR title associates the merge with the issue. Snapshot tracker conventions (`docs/agents/issue-tracker.md`) · snapshot triage mapping (`docs/agents/triage-labels.md`)

Current GitHub issue and triage conventions are in `docs/agents/issue-tracker.md`. The current domain lookup and review instructions are in `AGENTS.md`.

## Concurrent sessions

The session-start script reports the current branch against local main, pending changes, other worktrees, unmerged branches and a kept live session. This identifies concurrent work before staging files or stopping the stand. Hook installation is machine-specific. Status script (`scripts/session_status.sh`)

## Domain decisions

Use the project vocabulary and flag a proposed change that conflicts with a recorded decision. The original rationale for the tracker status mapping is unknown. Snapshot domain guide (`docs/agents/domain.md`)

A supervised acceptance attempt owns a detached checkout in its run directory.
The checkout has its own Git metadata and is outside the registered developer
worktrees. The user-systemd service owns checkout removal while active. Status
can reconcile a stranded checkout once the service has stopped. Logs and
receipts remain addressable by run ID across checkouts and retries.
Live-session ownership binds the namespace UID and worktree identity. The
default kept record is published by atomic rename. Handoff changes the
namespace owner with a resource-version precondition. Agents can inspect
inventory and queue state from another checkout.
