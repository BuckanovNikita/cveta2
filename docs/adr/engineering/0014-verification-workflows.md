# Give fast local checks and clean-tip acceptance distinct entry points

Pinned source references use `BuckanovNikita/cveta2@8bf1e29ad4176e47419c87797b554315798051b3`.

## Local checks

Task runs isolate tool caches by worktree. Affected-unit runs use testmon history and the environment fingerprint. A full-unit run refreshes that history. Use property exploration for randomized cases, the fetch benchmark for controlled latency and changed-function mutation for targeted test strength. Mutation findings are advisory by default and can fail a strict run. Task definitions (`Taskfile.yml`) · Test selection inputs (`scripts/testmon_environment.py`) · Mutation scope (`scripts/mutation.py`)

## Live checks and acceptance

Preflight checks Kubernetes availability before running CVAT, MinIO and ClearML in a dedicated session. A kept session can be inspected and stopped later. Cloning and seeding provide live fixtures. Clean-tip acceptance checks the worktree before and after static checks, a temporary build, property tests and the live coverage run. A distinct preflight outcome identifies infrastructure unavailability. Integration lifecycle (`tests/integration/lifecycle.py`) · Acceptance sequence (`Taskfile.yml`) · Live fixtures (`tests/integration/conftest.py`)

Supervised acceptance reserves capacity before the read-only preflight. The
fixture uses the same reservation. Foreground acceptance still runs preflight. Each
supervised attempt records its pinned SHA, pytest exit and live-case outcomes,
teardown and cleanup evidence in durable host state. The supervisor publishes a
pass only after the required cases pass, live teardown completes, and the
checkout is verified and removed. An absent service and an absent terminal
receipt are reconciled as an interruption.

Live-session admission records FIFO requests and quota claims in the coordinator. A short Lease serializes admission.
The version of the registry object fences concurrent updates. An assigned pod
consumes its part of the claim as it starts. The live fixture transitions the
same run ID supplied to acceptance preflight. Automatic sessions renew their
expiry while alive. Kept sessions persist until the owner releases them.
