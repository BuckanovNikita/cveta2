# Namespace cleanup cutover on 2026-11-30

The `docker-desktop` shared CronJob `infra-janitor/janitor` kept its
`*/30 * * * *` schedule, Europe/Moscow timezone and existing dry-run
policy. The versioned migration changed only `janitor.py` in the mounted
`janitor-program` ConfigMap. It excludes `cveta2-coordination` by name
and cveta2 stands by `app.kubernetes.io/part-of=cveta2-integration`,
including legacy stands that have no registered owner. The patch checks
the ConfigMap UID and resource version and rejects unexpected source.
Running it twice returned the same installed digest
`715e8a8a47e4edf3ed0dd5958cbc98050d319a5f981f645257847eccc53ad5b4`.

Before installing the repository timer, job `janitor-cveta2-cutover-1130`
completed in dry-run at 16:42:01 UTC. Its report omitted the coordinator and
all four labeled cveta2 namespaces present at the start of the cutover.
It still reported the two analytics namespaces and the shared sweeper
canary as would-drop candidates. The shared last-run result was OK.

The isolated drill `cveta2-janitor-drill-efb57614` ran the installed
systemd service with the production unit and a disposable coordinator.
With `CVETA2_JANITOR_APPLY=0` it reported the expired namespace and all
five disposable namespace UIDs survived without a deletion timestamp.
With `CVETA2_JANITOR_APPLY=1` only the expired stand was selected and its
deletion committed. The retained stand, unexpired automatic stand,
unrelated namespace and drill coordinator kept their original UIDs and
had no deletion timestamp. Remaining drill namespaces were removed
using their recorded UIDs. The two unknown legacy namespaces
`cveta2-it-20261129-142758-4c81` and `cveta2-it-20261129-185018-c815`
remained active. The production report and timer invocation selected
no namespace for deletion.

## Installed configuration

- Clean standalone checkout at `~/.local/share/cveta2/janitor` with
  revision `dabd09ad963e3d54e0d6f86b887c2f23bbe042b8`.
- Installed service and timer in `~/.config/systemd/user/`. User
  lingering was already enabled.
- Environment file `~/.config/cveta2/janitor.env` points to that checkout
  and `~/.local/bin/uv` using absolute paths. It sets
  `CVETA2_STAND_COORDINATOR=cveta2-coordination` and
  `CVETA2_JANITOR_APPLY=1`.
- A temporary runtime timer override fired the installed service at
  19:43:03 MSK and it finished successfully at 19:43:04. After removal
  of the override, the enabled timer showed the normal half-hour
  calendar schedule with its next run at 20:00 MSK. The deployed
  half-hour tick itself was pending when this evidence was recorded.

## Rollback

Set `CVETA2_JANITOR_APPLY=0` in the environment file to keep reporting.
To stop repository collection, run
`systemctl --user disable --now cveta2-janitor.timer` followed by
`systemctl --user stop cveta2-janitor.service`. Keep the exclusion while
the repository owns the stands. If restoring shared ownership, first
confirm the shared collector policy and agree on how to protect active
and retained stands. Then run
`python3 tests/integration/operations/shared_janitor_cutover_v1.py rollback`
with the timer stopped. The rollback uses the same resource-version guard.
