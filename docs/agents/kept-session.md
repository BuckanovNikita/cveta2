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
same full SHA to retry with a new run ID. The foreground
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
