# Kept session attach investigation, 2026-11-30

Read-only investigation of `cveta2-it-20261129-185018-c815` (namespace UID
`da3d1360-da95-4cb4-aeb9-4af3d3919783`). The modified lifecycle's `env`
returned 1, wrote zero bytes to stdout, and named CVAT on stderr. A second
forward setup using the same recorded listeners left the original processes running.
ClearML API authentication and the fileserver root request passed through
separate temporary host forwards.

The CVAT initializer Job completed at 2026-11-29 18:50:55 UTC. CVAT Redis had
restarted twice, with the current container started at 2026-11-30 05:36:55 UTC.
Redis reported an empty keyspace and zero members in the CVAT migration set.
The Redis manifest disables RDB snapshots and AOF. The installed CVAT
entrypoint applies the migrations during initialization and blocks backend
startup on `migrateredis --check`. The installed check uses in-memory Redis
for migration records. The backend was waiting for Redis migrations and OPA
reported connection refused. The nginx 502 and refused Uvicorn socket
reported by the parent probe are consistent with this startup sequence.

The legacy namespace was left intact throughout the investigation.

## Disposable restart drill

On `cveta2-it-20261130-163528-5482` (namespace UID
`ca881ecd-6bc4-4b59-8331-1ea5ce109c83`), the healthy attach returned 0.
Restarting CVAT Redis reduced the applied migration set from seven entries to
zero. Restarting the CVAT backend reproduced the migration wait. Attach
returned 1, emitted no exports and named CVAT.

The repair enabled AOF on a dedicated CVAT Redis claim and raised the session
quota by one claim and 1 GiB. Running the image's Redis migrations and periodic
job synchronization repopulated the damaged disposable instance. After a
second Redis and backend restart, all seven migration records were still
present. Attach succeeded through host and runner probes, and the installed
CLI listed the managed dataset with its seeded CVAT source.

The integrated quota allows three claims and 7 GiB of requested storage per
session (CVAT database 5 GiB, Redis 1 GiB, runner workspace 1 GiB). The two-stand
target therefore requires capacity for six claims and 14 GiB. Two simultaneous
bindings remain part of the integrated live drill.
