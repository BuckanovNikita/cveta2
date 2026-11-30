# Run the checkout in a kept session

From the checkout root, start a seeded Docker Desktop session. The Docker CLI must use the image store shared with the Kubernetes node. The first build downloads the pinned Python base and the runtime wheels listed in the lockfile. Later builds reuse the dependency layer.

```bash
session() { uv run --locked python -m tests.integration.lifecycle "$@"; }
session up
session run -- cveta2 dataset list
```

Each invocation starts in `/workspace`. The session supplies the CVAT project `seeded`, the managed dataset `managed`, writable personal and global configuration files, and access to the session's MinIO, class registry and ClearML services. Use `session env` for host-side port-forwards. Use `--namespace NAME` before `--` to target an explicitly named session.

## Stage a script and retrieve its output

Save the split-assignment script in `docs/workflows.md` as `assign_split.py` locally. Shell redirections below run on the host. The script, datasets and downloaded images are shared between all runner commands in this session.

```bash
session run -- tee assign_split.py < assign_split.py > /dev/null
tag=$(session run -- printenv INTEGRATION_RUN_TAG)
session run -- cveta2 fetch -p "$tag coco8-dev" -o out/fetch --images-dir /workspace/fetch-images
session run -- cveta2 verify out/fetch --non-interactive --s3-root "s3://$tag"
session run -- python assign_split.py out/fetch-prepared/dataset.csv out/fetch-prepared/dataset.csv
session run -- cat out/fetch-prepared/dataset.csv > reviewed.csv
session run --receipt publish.json -- cveta2 upload-dataset out/fetch-prepared
```

Use the prepared directory printed by `verify` if a previous run already occupied `out/fetch-prepared`. The runner passes argument boundaries, binary input, output, error output and exit status through to the executable.

## Refresh or replay a build

`session up` builds a wheel from the current checkout, including uncommitted packaged changes. Subsequent commands use that installed package. After editing the checkout, run `session refresh` to explicitly install a new wheel. The runner pod changes, while its workspace volume, configuration and seeded services remain available.

Every `run` writes its namespace, Git revision, wheel SHA-256, artifact ID and exit status to a new local JSON receipt under `.cache/session-results/<namespace>/`. To select a receipt path, pass `--receipt NEW_FILE` before `--`. The artifact ID covers the wheel, revision, locked requirements and Dockerfile with its pinned base image. The checkout retains those build inputs in `.cache/session-artifacts/<artifact-id>/`.

```bash
session refresh
session run --receipt refreshed.json -- cveta2 --help
artifact=$(python3 -c 'import json; print(json.load(open("refreshed.json"))["artifact"])')
session stop
session up --artifact "$artifact"
session run -- cveta2 dataset list
session stop
```

Retrieve the files you need before `stop`. Stopping deletes the session's workspace volume together with its namespace. The local receipts and archived artifacts remain available for replay.

## Supervised clean-tip acceptance

A host with user-systemd can accept a committed ref in a dedicated checkout.
Use the same absolute `CVETA2_STAND_STATE_DIR` from every observer checkout.
It defaults to `${XDG_STATE_HOME:-$HOME/.local/state}/cveta2`.
Submit a revision containing the supervised acceptance task and save the printed run ID.

```bash
uv run --locked task acceptance-submit -- HEAD
uv run --locked task acceptance-status -- RUN_ID
uv run --locked task acceptance-logs -- RUN_ID
uv run --locked task acceptance-cancel -- RUN_ID
```

The service owns a detached checkout separate from the team's registered Git
worktrees and survives client disconnection while the user-systemd manager is
running. The log, live pytest outcomes, coverage data when available and
terminal receipt are stored under `acceptance/RUN_ID/` in the state directory.
Read status again after a host restart to reconcile a stranded run. Inspect
the live stand inventory for abandoned resources before retrying. Submit the
same full SHA to retry with a new run ID. A receipt with incomplete namespace
teardown retains the checkout and collected diagnostics. Use its namespace
and UID to reconcile the session before retiring that checkout. The foreground
`uv run --locked task acceptance` remains available.

## Verify managed dataset fetch

Run the focused product gate from the clean candidate worktree after the stand
is available. Pytest provisions one fresh seeded session for these cases and
tears it down when they finish. Leave `INTEGRATION_KEEP_DATA` unset for this run.

```bash
uv run --locked pytest -o addopts='' -vv \
  tests/integration/test_managed_dataset.py::test_live_packaged_dataset_fetch
```

The three cases build and install the candidate wheel in a temporary directory
and call its `cveta2` console script with separate configurations and output
directories. Check that all three pass. The first checks JSON, seeded task
records and stderr progress. The second checks visible and silent ignore
entries and their effect on saved records. The third requests a missing MinIO
object after reading CVAT and checks for a nonzero exit without saved output or
completion messages.

The full supervised acceptance run requires all three individual case outcomes
in its receipt. Record the candidate SHA and the acceptance run ID alongside
the result in dated evidence.
## Find, wait for, or release a stand

```bash
session status --json
session inventory
session up
session wait RUN_ID --timeout 60
session status --json RUN_ID
session cancel RUN_ID
session handoff NAMESPACE /absolute/path/to/another/checkout
session stop NAMESPACE
```

`up` prints a run ID and starts a local background worker. Its log is
`$CVETA2_STAND_STATE_DIR/RUN_ID.log`, with `~/.local/state/cveta2` as the
default directory. Another `up` from the same checkout joins its pending
default start. A timed-out observer exits 3 and preserves the queued request.
Set `CVETA2_STAND_WAIT_TIMEOUT` to limit the admission request itself.
Cancellation is restricted to the requesting checkout and to queued runs.
The worker renews its queue entry while building and waiting. A request whose
worker stops renewing expires without blocking the next waiter indefinitely.

Supervised acceptance queues at the live stage before its read-only preflight.
The preflight and fixture use the same acceptance run ID. To have foreground
acceptance wait for admission at the live stage, give it a fresh run ID.

```bash
run_id=$(session new-run-id) &&
  CVETA2_STAND_RUN_ID="$run_id" uv run --locked task acceptance
```

The test launcher renews the reservation until the live fixture claims it,
including while workers run earlier tests. Terminal stand status is kept for
up to 24 hours and at most 256 entries. The coordinator rejects replay of
pruned IDs. Use a fresh ID for a new attempt and use `acceptance-status` for
the durable receipts of supervised attempts.

After handoff, use the explicit namespace from the destination checkout. Use
the runner's `--namespace` option before `--`. Legacy records remain available
for inspection. Verify their live UID and retention intent with the stand
operator before reconciling them.

## Set up and inspect coordination and cleanup

From a checkout controlled by the stand operator, create the stable coordinator
once with `kubectl --context docker-desktop create -f tests/integration/operations/coordinator.yaml`.
Bind the named Role to the stand operator identities in that namespace. They
also need the existing provisioner permissions for namespaces and workloads,
and read access to nodes and pods. Set the limit by patching only `data.limit`
on the registry ConfigMap. Reapplying the initial registry contents would
overwrite the active queue. Use `CVETA2_STAND_COORDINATOR` for isolated drills.

Inspect cleanup with `session janitor`. The policy renews automatic sessions every
20 seconds with a 180-second expiry. A kept session is eligible for manual
release through `session stop`. The cleanup request includes the namespace UID
and resource version. A renewal or handoff committed after the janitor read
causes its deletion request to fail. Terminating namespaces remain visible in
inventory.

To schedule reporting, install the two `cveta2-janitor` units from
`tests/integration/operations/` into `~/.config/systemd/user/`. In
`~/.config/cveta2/janitor.env`, set `CVETA2_JANITOR_CHECKOUT` to the operator's
checkout and `CVETA2_JANITOR_UV` to the full path to `uv`. Then run
`systemctl --user daemon-reload` and
`systemctl --user enable --now cveta2-janitor.timer`. Inspect runs with
`journalctl --user -u cveta2-janitor.service`. Compare report-only selections
with the shared janitor report. On the shared scanner covered by
`tests/integration/operations/shared_janitor_cutover_v1.py`, run its `verify`
command to confirm that the shared scanner excludes cveta2 stands before setting
`CVETA2_JANITOR_APPLY=1`. Remove that variable from the environment file to return
to report-only. For shared scanner migration and rollback, see
`docs/evidence/2026-11-30-janitor-cutover.md`.

## Attach from the host and recover a failed startup

Run host replay commands in a shell that stops if the attach fails.

```bash
exports=$(session env) || exit $?
eval "$exports"
unset exports
```

The attach checks CVAT login and the seeded project, the class registry, MinIO
image access and both ClearML services. If the namespace has a runner, the
attach also checks those services from the runner. An attach reuses its
recorded listeners when it can identify them and otherwise binds new loopback
ports. Keep those exports in the shell that will use them. For manual fetch
replays, allocate a separate configuration file and output directory for each
case. Check each configuration-generation command before running its fetch.

A failed `session up` leaves a created namespace available for inspection.
Review `.cache/session-evidence/<namespace>/<run-id>/` and run
`kubectl --context docker-desktop -n NAME get deployments,pods,pvc` for the
namespace named on stderr. The evidence records scheduling and container
status and selected startup messages. Once the failing service is restored,
retry `session env NAME` and use the checked assignment above. If seeding
never completed, retrieve any files you need, then use `session stop NAME`
and start a new session.

The CVAT Redis claim preserves migration records across pod restarts. On
sessions created before that claim was added, a completed initializer and a
backend waiting for Redis migrations after a Redis restart indicate that the
transient migration records may have been lost. Inspect the logs and retain
the workspace before making changes. Creating a new session uses the updated
Redis configuration.
