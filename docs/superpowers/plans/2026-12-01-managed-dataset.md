# Managed dataset implementation plan

**Goal.** Initialize a dataset from CVAT projects and S3 CSVs, update it without losing reviewed work, and publish verified versions that can be inspected offline.

**Architecture.** The dataset owns its ordered source definition. Fetch records source status, update resolves one annotation per image, and publish freezes the classes against the cleaned CSV. Implement the managed workflow alongside the standalone bundle workflow. Reuse the CVAT reader, partitioner, verifier, class API client and ClearML adapter through their existing layer boundaries.

**Implementation baseline.** Python 3.12–3.13, pandas, Pydantic, Pandera and the existing CVAT, S3 and ClearML adapters. The branch at `d3c3d5f` has retired the previous managed commands. The old implementation on `main` is useful for examples, especially `tests/fixtures/class-api-sample.json`. Its global dataset definitions and matching by image content conflict with this design.

**Decision record.** [ADR 0017](../../adr/0017-managed-dataset-sources-and-publication.md) owns the agreed behavior. [ADR 0002](../../adr/0002-the-split-belongs-to-the-user.md) governs published splits, [ADR 0006](../../adr/0006-fetch-and-partition.md) governs CVAT completion and deletion, and [ADR 0013](../../adr/engineering/0013-dependency-and-side-effect-boundaries.md) governs SDK and filesystem boundaries.

## User workflow and artifacts

Proposed CLI spelling for the implementation:

```bash
cveta2 dataset init ./first --clearml-project Quality/Steel --dataset-name defects \
  --api-url https://registry.example/classes \
  --source cvat:123 --source cvat:456 --source s3://example-bucket/annotations/extra.csv
# Review the merged CSV and assign splits before first publication.
cveta2 dataset verify ./first --for-publish --output ./first-review
cveta2 dataset publish ./first
cveta2 dataset get Quality/Steel/defects --output ./downloaded-version
cveta2 dataset verify ./downloaded-version
cveta2 dataset update Quality/Steel/defects
cveta2 dataset verify ./defects --for-publish --output ./next-review
cveta2 dataset publish ./defects
cveta2 upload -p 123 -d ./defects/errors.csv --labels all --name defects-review
```

The default update takes one ClearML reference, `PROJECT[/SUBPROJECT...]/DATASET`. Split on the final slash. For `Quality/Steel/defects`, look up the latest finalized version of dataset `defects` in the exact project `Quality/Steel`. Pin its ClearML ID for all payload downloads and record it as the new draft’s expected parent. Use the ordered sources from that version’s metadata. If the dataset is missing, report the lookup result and point to `dataset init` for first creation.

The proposed default output is a fresh directory named after the dataset in the current directory, here `./defects`. Print the resolved parent and output path. If the directory already exists, preserve it and show the `--output` override. For an exact version use `dataset update --from-version ID --output ./next`. For an edited local draft use `dataset update --from-dir ./first --output ./revised` and retain its expected parent. The explicit local form keeps remote references unambiguous even if the same path exists on disk. Output naming, option spelling and the file-format field names below are implementation proposals.

### Get a writable copy

`cveta2 dataset get Quality/Steel/defects` resolves the same exact latest finalized version as update and saves it to `./defects`. Use `--output DIR` to choose another folder or `--from-version ID` to pin an older version. Get copies the published bytes of `dataset.csv`, `dataset.yaml`, `tasks.yaml` and every published `.csv.tar.gz` archive under `extended/` without refreshing CVAT annotations, S3 CSV sources, external images or the class API. The user can immediately verify the copy offline or edit it. Each payload file is a regular, user-writable file independent of the ClearML cache.

Keep the resolved version ID and exact dataset reference in a local checkout receipt (proposed path `.cveta2/checkout.yaml`). The payload remains byte-for-byte identical to the downloaded version. When the copy is published or passed to `update --from-dir`, use the checked-out version as the expected parent. The parent recorded *inside* the downloaded snapshot belongs to the previous generation. Offline verification uses the three root files and the extended tables declared by that version. The receipt is local bookkeeping and is excluded from publication.

### Managed publication storage

The managed dataset owns its optional `clearml.output_uri` in `dataset.yaml`, alongside its ClearML project and name. Preview and publish read the current draft. Pass its URI to ClearML when creating a version. If the key is absent, omit the SDK argument and use ClearML’s configured default. A writable checkout can change or remove the override for its next publication. Get preserves the value byte-for-byte, and update carries it into the new draft. The local `--output` option selects the writable directory.

| Artifact | First fetch or update | Publish and offline use |
|---|---|---|
| `dataset.csv` | All rows from the winning image annotation or the carried reviewed version. First fetch allows pending splits. | Stage the cleaned, canonicalized rows. Preserve negative images. Image files stay external. |
| `dataset.yaml` | Managed format/version, ClearML destination, `api_url`, ordered sources and the list of cveta2 image-cache directories containing dataset images. A fresh draft omits the generated class map. | Publish the cache directory list for the cleaned rows and every API class keyed by its quoted registry number. Offline readers use this frozen map. |
| `tasks.yaml` | Versioned inventory from fetch, including tasks with no published rows, S3 object identities and the per-image source index described below. | Carry the fetch-time inventory into the version. Reading a version requires neither source credentials nor access to previous versions. |
| `extended/` | One compressed CSV archive per companion table from the CVAT fetch, using the standalone fetch schemas and partition rules. | Describes the source annotations at fetch time, before publication cleanup. |
| `errors.csv` and verification report | Local diagnostics from verification before publish or from a publication attempt. | Keep the current attempt’s diagnostics accessible on successful and declined publication. ClearML receives the three root files and the declared extended CSVs. |

### Extended fetch tables

Keep the merged annotation file at the root as `dataset.csv`. Store extended tables only as individual `.csv.tar.gz` archives. Append `.tar.gz` to each standalone fetch CSV path inside `extended/`. The root `dataset.csv` and the local review file `errors.csv` stay plain CSV.

| Relative path | Contents |
|---|---|
| `extended/obsolete.csv.tar.gz` | Superseded CVAT annotations and the other obsolete rows selected by the existing partitioner. |
| `extended/in_progress.csv.tar.gz` | Unfinished annotations plus the pending-deletion and reopened-deletion rows emitted by `in_progress_table`. |
| `extended/deleted.csv.tar.gz` | Completed deletions in the standalone fetch schema. |
| `extended/raw.csv.tar.gz` | CVAT annotations and deletions before partitioning. |
| `extended/.tasks/task_<id>.csv.tar.gz` | The standalone per-task CSV for each task with annotation rows, including unannotated live frames. |

Managed init and update always write the first three partition tables. Each invocation defaults to `--raw` and `--save-tasks` off. `--raw` adds `extended/raw.csv.tar.gz`; `--save-tasks` adds the per-task files. The two flags can be combined. For example, `cveta2 dataset update Quality/Steel/defects --raw --save-tasks` requests both. Record the enabled options and the actual relative archive paths in `tasks.yaml`. Publish carries these files through unchanged, and get restores exactly the selected version’s paths without flags.

Each archive contains exactly one regular UTF-8 CSV member named after the original basename. For example, `extended/.tasks/task_123.csv.tar.gz` contains only `task_123.csv`. Omit directory entries and extra metadata files. Pandas infers tar compression from the filename and reads the sole CSV member directly:

```python
import pandas as pd

deleted = pd.read_csv("extended/deleted.csv.tar.gz")
```

For several CVAT projects, concatenate their respective companion tables in declared project order, preserving each project's fetch result. Task IDs are unique on the attached CVAT server. A conflict decided during the managed merge changes the root CSV; it does not reclassify a source row as obsolete in CVAT. An S3 CSV contributes to the managed merge and source index without inventing CVAT job or partition history. Empty partition tables retain their standard headers. Keep `errors.csv` as a separate local publication review file.

### Example dataset metadata

Illustrative published metadata, with the class map shortened for readability:

```yaml
format: cveta2-managed
schema_version: 1
clearml:
  project: Quality/Steel
  dataset: defects
  output_uri: s3://example-bucket/steel-datasets
api_url: https://registry.example/classes
sources:
  - {type: cvat-project, project_id: 123}
  - {type: cvat-project, project_id: 456}
  - {type: s3-csv, uri: 's3://example-bucket/annotations/extra.csv'}
images:
  local_root:
    - /mnt/cache-a/images/quality/Steel.123
    - /mnt/cache-b/images/quality/Steel.123
classes:
  "-1": {name: "Нет дефектов", is_empty: true}
  "0": {name: "Кромка", is_empty: false}
```

Use the existing cveta2 list key `images.local_root`. Each entry is an absolute **project image-cache directory** containing at least one referenced image. List every matching cache copy, even when the CSV's `image_path` names only the first copy. Preserve the configured cache-folder order within each source and deduplicate paths across sources. Match images by their resolved cache-relative paths, including nested directories, so an unrelated file with the same basename cannot qualify a folder. An S3 CSV contributes a root when its rows resolve to images in a cveta2 cache. Use an empty list when no cache directory contains a referenced image.

Collect the list on init and update against the draft rows. Recompute it for the cleaned rows during publication verification, and write it into the staged YAML. A folder holding only images removed during verification drops out. `get` preserves the list as published. Offline verification checks the field's structure without requiring the recorded mount points to exist on the reader's machine.

## Public Python API

Expose `from cveta2 import ManagedDataset`. An instance represents one local dataset directory. It owns the public contract for reading and parsing `dataset.yaml`. The managed CLI calls the same operations and translates typed results and exceptions to terminal output and exit statuses. Python callers supply choices as arguments and never need to invoke the CLI.

| Operation | Proposed Python interface | Result |
|---|---|---|
| Open an existing directory | `ManagedDataset.open(directory)` | Local handle with a validated definition. Works offline for drafts and published copies. |
| Read metadata from this directory | `ds.metadata` | Typed `ManagedDefinition` for the current YAML, including destination, API URL, ordered sources, image roots and optional frozen classes. |
| Parse YAML already in memory | `ManagedDataset.parse_yaml(text)` | Same typed definition from a YAML string or UTF-8 bytes. Requires no files, configuration, SDKs or network. |
| Initialize and fetch | `ManagedDataset.init(directory, *, reference, api_url, sources, raw=False, save_tasks=False)` | New local handle. Accept ordered source selectors such as `["cvat:123", "s3://example-bucket/extra.csv"]`. |
| Get a writable copy | `ManagedDataset.get(reference, *, output=None)` or `ManagedDataset.get(version_id=id, output=path)` | Handle for the independent, editable checkout. Supply exactly one of reference and version ID. |
| Update a remote version | `ManagedDataset.update_from(reference, *, output=None, raw=False, save_tasks=False)` or `ManagedDataset.update_from(version_id=id, output=path)` | Handle for the new draft, pinned to the same parent the CLI would use. |
| Update the current local draft | `ds.update(*, output, raw=False, save_tasks=False)` | Handle for the new directory, carrying the local edits and the expected parent according to the update rules. |
| Verify offline | `ds.verify()` | Typed verification result with readiness, blockers and findings. Reads the root files and the declared local extended CSVs. |
| Preview publication | `ds.verify(for_publish=True, output=review_dir)` | Typed result including report and review CSV paths and, when ready, preview paths. Uses the same autofix, registry and image checks as publish. |
| Publish | `ds.publish(*, force_resplit=False)` | Existing public `Publication` with dataset ID and version. On a declined publication, raise a `Cveta2Error` subtype carrying the verification result when available. |

```python
from cveta2 import ManagedDataset

ds = ManagedDataset.get("Quality/Steel/defects", output="./review")
metadata = ds.metadata
print(metadata.api_url, metadata.images.local_root)

draft = ds.update(output="./next")
review = draft.verify(for_publish=True, output="./next-review")
if review.ready:
    publication = draft.publish()
    print(publication.dataset_id)
```

**Reading and parsing.** `open` resolves the directory and reads its `dataset.yaml`. The file adapter reads the bytes and one shared decoder implements safe YAML loading, duplicate-key detection and schema validation. Expose that decoder through `ManagedDataset.parse_yaml`. Preserve source order, quoted registry-number keys (including `"-1"`), Unicode names, boolean types, and the difference between absent `classes` and an explicitly empty map. A malformed document reports the file path if known and the location or field of the error. Registry comparison and class presence checks belong to verification, where the CSV and registry evidence are available.

`metadata` returns a typed snapshot. Accessing it again reads the current file, so an edit made after opening is visible. Verify, local update and publish each read one fresh metadata snapshot at the start of the operation and use it throughout that call. The CLI and Python API must not independently decode the same file or use a previously accessed property as publication input. Access to local metadata and standalone parsing must work with all SDKs disconnected. Online operations use the existing connection configuration and service adapters. Managed publication reads its storage override from the dataset metadata. The separate CVAT review action remains available through `cveta2.upload(review.errors_csv, project=123, name="defects-review")`.

## Source evidence and update rules

`tasks.yaml` needs enough information to identify *which source to reread*. A list of task timestamps cannot tell update that task 180 once contributed `a.jpg` after task 240 disappears. Storing all losing boxes would reverse the decision to selectively refetch. Use the following compact, versioned records.

| Record | Capture at fetch | Used for |
|---|---|---|
| Snapshot | Format version, observation time, expected ClearML parent or null, source identities and order observed | Validate correspondence to the dataset and detect edited source membership/order on the next update. |
| CVAT project | Server identity, organization, project ID, label identity/name definitions or digest, effective ignored task IDs | Scope task IDs to their server and invalidate affected reads when label interpretation or task eligibility changes. Authentication stays in the existing configuration. |
| Task and jobs | Task ID, status, update time and read outcome, including ignored and no-data tasks. For each observable job store ID, type, frame range, stage, state and update time. | Compare actual membership and review state, including reopened tasks and tasks gaining data. A transient read failure cannot be recorded as an empty result. |
| S3 object | Exact bucket/key, version ID when available, otherwise ETag as an opaque validator. Capture the identity of the bytes actually read. | Compare object metadata without downloading unchanged CSV bodies. If no dependable identity is available, reread the object. |
| Candidate per image and source/task | `image_name`, source reference, eligible task ID when present, live/deleted/reopened outcome, selected winner, and a digest of the candidate’s normalized source annotation. | Locate fallbacks, distinguish a metadata-only change from a genuine annotation change and preserve deliberate removals. Store indexes and digests, with zero annotation bodies in the snapshot. |

Compute the annotation digest before reviewer edits and autofix. Include annotation content and frame state that can change the result. Exclude machine-local paths, fetch times and reviewer-owned splits. Compare canonical multisets so row order is immaterial and duplicate counts are preserved. The digest is evidence for incremental selection. A reviewer can still edit the working CSV before publication as specified by [ADR 0001](../../adr/0001-validate-current-files-no-hash-lock.md).

| Case for one `image_name` | Expected update |
|---|---|
| Tasks 180 and 240 both supply current completed annotations | Take all rows from task 240. A keyed candidate outranks a CSV candidate lacking a task ID. |
| Only CSV A and CSV B provide it and neither has a task ID | Take all rows from the earlier listed CSV. Reordering the definition can change the winner without downloading unrelated sources. |
| Same valid task ID occurs in two sources | Proposed tie-breaker is earlier source order. A CSV with a genuine CVAT task ID participates in numeric ranking. Treat the existing YOLO import placeholder `0` as unkeyed. Reject malformed IDs with source/row context. |
| Winner and its annotation are unchanged | Carry the current reviewed rows, splits and deliberate absence forward. An unrelated task or timestamp-only change cannot restore a removed image. |
| Reviewer removed the image, then a newer completed CVAT task wins | Restore the newer annotation automatically. Carry a known published split when available. New images remain pending until the user assigns a split. |
| Winning task disappears or was removed from the source definition | Re-rank remaining candidates. Reuse its new winner’s rows if already fetched, otherwise reread that task or CSV object. Remove the image if no eligible candidate remains. |
| Latest eligible result is a completed deletion, or fetch identified a reopened deletion | Respect the partition outcome. A lower-priority source must not resurrect the suppressed annotation. A merely unfinished reannotation follows the existing partition rules. |

For changes outside the explicitly agreed reviewer-removal example, the proposed default is to replace reviewed rows when the effective source annotation changes, and to retain them when only fetch metadata changes. Pin this distinction with examples before implementing the merge.

## Progress during long operations

The current fetch command logs selection, cache hits, completed transfers, elapsed time and written files. Its concurrent executor advances a tqdm bar when a task finishes. S3 sync and CVAT upload similarly count transferred and reused files. A single slow request can occupy the entire interval between two completions. Managed commands need a visible start and a timed status update during that interval. [Fetch examples](../../commands/fetch.md) · [Earlier managed fetch progress issue](https://github.com/BuckanovNikita/cveta2/issues/202) · [Stream compatibility](https://github.com/BuckanovNikita/cveta2/issues/174)

| Operation | Report before work and while waiting | Report at completion |
|---|---|---|
| Init and update | Named source and ordinal, ClearML lookup, task/job inventory, S3 HEAD/GET, cache scan, annotation reads, fallback reason, merge, CSV/archive writes | Parent ID when applicable, tasks reused/fetched/ignored/skipped, images changed, output folder and next command |
| Get | Version lookup, pinned ID, file/archive ordinal, download bytes when exposed, writable copy and validation | File count, writable path and offline verify command |
| Offline verify and local Python reads | Metadata/CSV parsing, archive members and row validation. For a large in-memory validation without counters show the active phase and elapsed time | Version or input directory, findings, failures and elapsed time |
| Verify for publish | Registry and parent lookup, external image inspection, cache roots, geometry and split verification, freeze, review CSV and preview writes | Ready or blocked, image changes, repairs and quarantine, artifact paths, destination and next command |
| Publish | Repeat verification, stage payload, recheck parent, create child, upload files, finalize and confirm remote manifest. Show created child ID as soon as known | Finalized ID/version or an actionable failure with reconciliation information |
| Explicit CVAT review upload | Follow existing upload stages for file transfers, frame attachment, job availability, shapes and issues. Identify resumed work and waits with unknown totals | CVAT task ID/link, frame, shape and issue counts |
| Automated repeat-cycle acceptance | Label the dataset and active public operation, capture its redirected progress logs and expose retry/backoff when applicable | Published, unchanged, failed, or held for review, with the working directory and reason |

**Proposed visibility target.** At default CLI verbosity, flush a phase-start line to stderr before the first potentially slow call. Use a single live bar on an interactive stderr when totals are known. With redirected stderr, emit periodic newline-delimited counts. With an unknown total or a blocking SDK call, emit the operation and elapsed time at least every ten seconds of silence while the process is running. Count bytes only when actually reported. Show source/task/file and retry attempt when known, respecting existing secret-redaction rules. Flush the terminal result, close progress on failure or interruption, and keep machine-readable stdout clean. The public Python entry points expose the same operation events to a caller-supplied observer without requiring a terminal.

**Automated proof.** Drive the public operation with a delayed service double, controlled clock and captured output. Observe a flushed start and two status updates *before releasing the call*. Exercise a TTY, redirected stderr, fast success, an empty workload, stalled finalization, a failed download and cancellation. Assert no post-exit ticks, duplicate nested bars, fake percentages or progress on stdout. Include a large local archive or image batch as well as an opaque network wait. The live acceptance replay captures progress and final IDs from the actual commands. The ten-second threshold is a proposed product default, not an observed test duration.

## Delivery sequence

Each task starts with a failing product test and ends with the named suite passing. The listed new modules and functions are proposed implementation locations. Use separately reviewable Conventional Commits per working slice. The existing standalone commands and their tests remain compatibility references.

### 1. Managed file contract and offline reader

**Files.** Add `cveta2/domain/managed/models.py`, `cveta2/adapters/files/managed_dataset.py`, and `tests/managed/test_contract.py`. Reuse the destination model, CSV reader and YAML utilities used by the standalone adapters.

- [ ] Introduce the public object in `cveta2/interfaces/managed_dataset.py` and export it through `cveta2/api.py` and the lazy exports in `cveta2/__init__.py`. Implement `open`, `metadata` and `parse_yaml` first. Use composition to supply file and service adapters to workflows. Add each remaining method and its CLI binding in the slice that implements the operation. Keep SDK calls and filesystem reads in adapters per ADR 0013.
- [ ] In `tests/managed/test_python_api.py`, compare `ManagedDataset.parse_yaml(text)`, the UTF-8 bytes overload and `ManagedDataset.open(path).metadata` on the same fixture. Edit the file after opening and assert a fresh metadata read observes the edit. Exercise malformed YAML, duplicate keys, invalid field types and missing metadata through the public object. Test the public import identities and offline behavior alongside `tests/test_api_compatibility.py` and `tests/test_architecture.py`.

- [ ] Define `ManagedDefinition`, `FetchSnapshot` and `FrozenClass`. Implement `read_managed(directory: Path)` and round-trip the three files with a real CSV, two sources and the registry numbers `"-1"` and `"0"`. Preserve source order, Unicode names and the difference between an omitted dictionary and a supplied empty one.
- [ ] Validate unique source identities, exact S3 object URIs, HTTP(S) registry URL and format versions. Reject duplicate YAML keys before a parser can silently collapse them. A missing required published file or a standalone bundle supplied to the managed reader gets an actionable error. Keep draft and published validation distinct.
- [ ] Resolve external images through portable storage references or source-scoped roots plus object keys. A cached absolute `image_path` may help local publication. A downloaded version must retain enough source context to interpret its external references after relocation.
- [ ] Reuse `ImageRoots.local_root` from `cveta2/domain/bundle/models.py` and the existing cache-location resolution (including `CacheLocations.project_image_dirs` for shared caches). In `tests/managed/test_contract.py`, use two mirrors holding the same nested image, a directory holding only an unrelated same-basename file, and a source with no cached image. Assert both matching roots in stable order, no duplicates, and an empty list in the uncached case. Exercise the same collector on draft rows and on cleaned rows where an entire project's images were quarantined. Relocate the payload and verify it after unmounting both mirrors.
- [ ] Run `uv run --locked pytest -n 0 tests/managed/test_contract.py tests/bundle/test_models.py`. Expect independent round-trips of managed and standalone metadata.

### 2. First full fetch and initialization

**Files.** Add `cveta2/application/ports/managed_sources.py`, `cveta2/application/use_cases/managed_update.py`, `cveta2/adapters/s3/managed_csv.py`, `cveta2/composition/managed.py`, and `cveta2/interfaces/commands/managed.py`. Register the managed group in `cveta2/interfaces/cli.py`. Reuse `prepare_fetch` and `fetch_one_task` in `cveta2/application/client/fetch.py`, the existing job-cache freshness rules and `cveta2/domain/partition.py`.

- [ ] In `tests/managed/test_init.py`, exercise the public `dataset init` entry with two CVAT projects and one S3 CSV. Include an unfinished task, a completed job in a multi-job unfinished task, an ignored task, a task without data, and an empty source. Assert inventory coverage, partition eligibility, merge order and matching populated CSV/snapshot.
- [ ] Implement `initialize(definition, output, services)` as the first update with no prior inventory. Bind each project ID to the attached server. Enumerate live metadata, read selected annotations under strict fetch error handling, and reuse the per-project ignore and cache behavior. Keep per-task outcomes identifiable before partitioning. Fetch each exact CSV object once and preserve taskless rows.
- [ ] Serialize each extended table using the existing CSV rules, then write one gzip-compressed tar containing that CSV. Reuse the deterministic gzip and tar metadata convention in `cveta2/adapters/files/archive.py`, preserving its standalone four-member archive contract. Stage or stream the CSV so the installed dataset contains only the compressed version. Test direct `pd.read_csv(archive_path)` against the corresponding standalone fetch DataFrame, including headers on an empty partition, Unicode labels and a nested per-task archive. Write the extended tables with the serializers in `cveta2/adapters/files/dataset.py` and `cveta2/adapters/files/task_output.py`. Route the merged dataset to the root and the three companion partition tables to `extended/`. Exercise all four raw/per-task option combinations, including a task without data, in CLI and Python. Compare headers and row contents with a standalone fetch on the same input.
- [ ] Implement the whole-image ranking table for the initial fetch in `cveta2/domain/managed/update.py`. Group an S3 CSV's rows by image and eligible task before cross-source ranking so multiple boxes from the same annotation stay together. Validate incoming CSV headers using the cveta2 annotation requirements and identify the S3 object when a required column is missing. Task 3 will reuse this selector with a previous snapshot.
- [ ] Stage the complete draft in a sibling temporary directory. Install it only once all sources have succeeded. An existing output directory, unreadable source, inconsistent observation during a fetch or failed write must leave the user’s input and previous output intact. A bounded retry for a changing source must compare the version actually read.
- [ ] Run `uv run --locked pytest -n 0 tests/managed/test_init.py tests/test_client_ops_fetch.py tests/test_partition.py`. Include retry after a failed second source and an empty but successfully observed project.

### 3. Incremental comparison, conflict resolution and curation

**Files.** Extend `cveta2/domain/managed/update.py` and add `tests/managed/test_update.py`. Extend the use case, source adapters and CLI from task 2. Use `cveta2/domain/merge.py` and `cveta2/domain/bundle/splits.py` for compatible whole-image and split operations. The two-input merge helper's default tie behavior differs from the proposed ordered-source tie rule.

- [ ] Implement `plan_update(previous, live_inventory, definition)` to return reads and invalidations by source identity. Read task/job headers and use S3 HEAD for comparison. Detect new tasks below the maximum ID, changed job membership or state, task deletion, no-data becoming readable, project label changes, source removal, source reorder and S3 object replacement. Use a version-specific or conditional object read where possible.
- [ ] Implement `resolve_images(previous_rows, previous_snapshot, current_candidates, fetched_rows)`. Apply CVAT partition rules, then the table above. Refetch a losing source only when its rows become necessary. Compare source evidence independently of the reviewer’s CSV. Keep a removed image’s prior candidate identity even while it has zero rows in the reviewed dataset.
- [ ] Resolve a positional reference through `ClearMLStore.latest(project, name)` once. Test a top-level project, a nested project, identically named datasets in sibling projects, a quoted name with spaces, a missing dataset, and malformed or empty path components. Read by the resulting version ID even if a newer version appears during download. Verify the destination in the downloaded metadata matches the request. Exercise the output collision and both explicit input forms through the CLI.
- [ ] Share exact-version resolution and payload download with `dataset get`. In `tests/managed/test_get.py`, use the real file adapter and a read-only fake SDK cache. Stage independent copies plus the local receipt, check the managed format and destination, then install the folder as a unit. Allow a new or empty destination, decline a nonempty one before writing, and clean up partial copies after failure. Prove editing each file leaves the cache and a second checkout intact. Cover an older pinned version, download failure on a nested per-task archive, and zero CVAT, source S3 or class API calls.
- [ ] For an update of a published parent, preserve its frozen map as the historical reference and create a fresh draft without its generated map. An explicit map supplied in the resulting draft is still checked at publish. A local draft’s explicitly supplied map must survive a local update for validation.
- [ ] Assert service call counts from a cold cache. An unchanged update with the same output options makes zero annotation-body reads and zero source S3 GETs. Reuse unchanged extended rows by task, replace contributions from changed tasks and discard removed contributions. Repartition affected images when a task changes eligibility. If newly requested raw or per-task evidence cannot be reconstructed faithfully from retained source data, fetch the necessary CVAT tasks. Exercise a no-change default update after a parent with both extras: the child carries only the required partition files. Removing task 240 while task 180 survives rereads only task 180 when its payload is unavailable. Replacing CSV A reads CSV A once. A source access error preserves the old rows and old snapshot together. Two updates targeting the same output cannot mix generations.
- [ ] Run `uv run --locked pytest -n 0 tests/managed/test_update.py tests/managed/test_get.py tests/test_merge.py tests/bundle/test_splits.py`. Compare incremental results with a full fetch for uncurated inputs and assert the distinct expected outcome for a reviewer removal.

### 4. Publication verification, autofix and frozen classes

**Files.** Add `cveta2/application/use_cases/managed_publication.py`, `cveta2/domain/managed/classes.py`, and `tests/managed/test_verification.py`. Reuse `cveta2/adapters/class_api/http.py`, `cveta2/domain/verification/validation.py`, and the applicable rules in `cveta2/domain/bundle/validation.py`.

- [ ] Expose the common publication checks through `dataset verify DIR --for-publish --output REVIEW_DIR`. Run them on the current draft with read access to the registry, external images and any required parent metadata. Write `report.json` with readiness and blockers, plus the upload-ready `errors.csv` from task 5. When ready, also write a preview of the cleaned `dataset.csv` and frozen `dataset.yaml` in the review directory. Preserve the editable input. Return a failing status when blocked, including for a supplied incorrect dictionary. Opening the preview must create zero CVAT tasks and zero ClearML versions.
- [ ] Print a concise terminal summary on both ready and blocked previews. Show added and removed images and split changes relative to the pinned parent (an empty baseline for the first version), counts of autofixes and quarantined images, the ClearML destination and storage choice, and where the report and review CSV were written. On a missing split, list the image names and print the verify command for the retained draft. When ready, print the explicit publish command for the draft, with shell-quoted paths. Test both outcomes on the first manual cycle.

- [ ] Make this review repeatable after edits. `publish DIR` reruns the same checks against the current files and services and retains the final parent check before creating a version. Verify in tests that stable inputs produce the same preview and publication payload, and that editing a split or changing the registry after a successful preview is caught at publish. A prior verification run is optional.

- [ ] Read the user's current CSV once and fetch the registry once per publication attempt. Run the cveta2 verification rules on the source annotation format and the applicable training/publication checks on the candidate payload, including media inspection, class membership, geometry, quarantine, splits and trainability. Use one positional mapping back to the original rows. Resolve external images on the publishing machine for image-content checks.
- [ ] Apply supported repairs using existing policy: clip eligible boxes and canonicalize unambiguous aliases identified by registry number, using parent names when known. Reject unresolvable labels through verification. Preserve the input for diagnostics. Revalidate the staged cleaned rows before publishing. Structural failure, no usable images, or outstanding split/trainability blockers decline publication.
- [ ] Implement `freeze_classes(records, clean_rows)`. Project every registry entry to its quoted number, exact name and boolean `is_empty`. Count retained object boxes across all splits. Reject ambiguous API records and any mismatch in a supplied map, including wrong types, missing entries, wrong names or flags. Standalone `empty` is an exclusion policy and must never be set from managed `is_empty` when filtering rows.
- [ ] Run `uv run --locked pytest -n 0 tests/managed/test_verification.py tests/verification/test_validation.py tests/bundle/test_classes.py`. Use the real registry fixture, including `id=302, number=-1`. Cover an API rename, an empty frame, the last box of a class quarantined, an explicitly empty dictionary and a bad registry response. Assert zero ClearML writes on a blocker.

### 5. Whole-image CVAT review export

**Files.** Add `cveta2/domain/managed/review.py` and `tests/managed/test_review_export.py`. Connect it to the local file adapter and publication diagnostics. Use original row positions, related findings and repaired values from verification. Cross-check with `cveta2/application/client/upload_mapping.py` and `cveta2/application/use_cases/upload/planning.py`.

- [ ] Implement `build_review_rows(original, validation, media)`. Select each image with an actionable unresolved finding. Start from **all original rows for that image**, including siblings quarantined because another row failed. Emit every uploadable box exactly once, with its label and corrected coordinates where verification provided a repair. Include valid and repaired boxes for context with blank issue fields. Group-quarantine bookkeeping alone should not create a finding on each sibling.
- [ ] Keep source-row identity through class canonicalization, clipping and quarantine. The current `ValidationResult.clean_row_positions` covers surviving rows only. Where a corrected value is needed for review after quarantine, carry that positional repair from the verification pass into export. Assert the repaired sibling's actual coordinates, including when its frame has no rows in the published CSV.
- [ ] For each distinct finding, set `issue_state=new` and nonblank `issue_text` describing the reason and what to inspect. Supply `image_name` and four finite in-bounds pixel coordinates. Reuse the shape’s row for its first issue. Use blank-label issue rows for additional comments or unuploadable labels. For an unusable position use a whole-frame marker when verified dimensions exist and explain it in the comment. List unplaceable findings and their reasons in the report.
- [ ] Write local `errors.csv` and `report.json` for the attempt, including declined attempts. If a global failure precludes row findings, emit a header-only review file and the cause in the report. Prevent a failed attempt from leaving an earlier attempt's findings presented as current. A successfully repaired box on an otherwise clean image generates no review task row.
- [ ] Run `uv run --locked pytest -n 0 tests/managed/test_review_export.py tests/test_issues.py`. Feed the generated CSV through the upload planning and issue-building entry points. Assert five shapes and two issues for the ADR example, a valid sibling on a quarantined image, and two distinct issue rectangles with the same comment.

### 6. ClearML publication and offline verification

**Files.** Extend the managed use cases, file adapter and CLI. In `cveta2/adapters/clearml/bundle.py`, reuse the staging, upload and finalization sequence with a caller-specific expected filename set. Add `tests/managed/test_publication.py` and `tests/managed/test_offline.py`.

- [ ] Use the existing `ClearMLDestination` URI validation when decoding managed `dataset.yaml`. Expose the optional value as `ds.metadata.clearml.output_uri`. Managed storage selection has no lookup or write in global configuration.
- [ ] Show the destination in the preview report. Assert that ClearML creation receives the current draft’s URI when set and omits the argument when absent, including when a standalone CVAT project has publication settings. Change and then remove the field in a writable checkout, verify publish observes the edit, and retrieve each finalized version from its own storage. Preserve the expected parent and stale-parent checks.

- [ ] Finalize `dataset.csv`, `dataset.yaml`, `tasks.yaml` and exactly the extended archives declared by the snapshot. Reject missing required partitions, invalid per-task archive paths or a missing declared optional archive before creating a version. Stage only validated relative paths under the defined layout and preserve nesting through upload and download. The current ClearML adapter checks the standalone four-file manifest before and after upload and finalization. Parameterize all those checks consistently, keeping the standalone default. An incompatible existing lineage or stale parent blocks managed publication. Verify the exact parent again just before child creation. Capture a created child ID on an ambiguous remote failure and require reconciliation before a retry creates another child.
- [ ] Compare the draft’s source identities and order to the snapshot before staging a version. If someone changed the source list after the last fetch, decline publication with the instruction to update the draft. Test swapping two unkeyed CSV sources between update and publish so uploaded metadata cannot claim a precedence the rows never used.
- [ ] Implement `verify_version(directory: Path)` behind `cveta2 dataset verify`. Parse the three root files locally and validate each declared archive, its sole regular member with the expected basename, and its CSV headers against the recorded output selection. Cover corrupt gzip data, a wrong member name and an extra tar member. Verify CSV structure, class membership, `is_empty`, splits, source identities, references from candidate/winner indexes, and task/job inventory consistency. Allow a recorded winner to have no CSV row after curation or quarantine. Verify a winner is consistent with the recorded candidates. The offline result describes internal consistency at fetch time. Live source freshness, historical API authenticity and image decoding require external evidence.
- [ ] Download the three root files and the declared extended subtree to a different root. Clear config, cache and credentials and deny network access. Verify successfully even if the publisher’s absolute image paths do not exist. Independently corrupt an `is_empty` flag, a winner’s task reference and a source identity. Require a specific diagnostic for each.
- [ ] Run `uv run --locked pytest -n 0 tests/managed/test_publication.py tests/managed/test_offline.py tests/bundle/test_upload.py tests/bundle/test_remote.py`. Check first publication, exact child manifest, immutable parent, changed parent before upload, failed finalization, and local diagnostics after a declined publish.

### 7. Live acceptance and user documentation

**Files.** Add `tests/integration/test_managed_dataset.py` using the existing CVAT, MinIO and ClearML stand. Extend the Russian `docs/dataset-format.md`, add a managed command page and a first-version/update workflow, and link from `README.md`. Document the optional `clearml.output_uri` under managed `dataset.yaml` in `docs/dataset-format.md` and show how `dataset get` creates an editable copy. Describe recovery at the command which detects the failure.

- [ ] Drive the CLI through initialization, split assignment, publication, offline verification, one-argument update by nested ClearML project and dataset name, and second publication. Assert that the published child references the version resolved by update. Cover an S3 CSV with no task IDs, an older fallback, a reviewer removal, and restoration from a newer completed annotation. Compare the parent’s downloaded files after publishing its child. Check that the local report and review CSV remain accessible. Publish a first version with both extended options, get it into a fresh folder and compare each relative path and its bytes. Publish a default-options child and verify that the parent retains its raw and per-task CSVs while the child contains just the three extended partition archives. Read the downloaded archives with `pd.read_csv(path)` and compare the tables with the corresponding fetch output.
- [ ] Cover CLI/Python parity in `tests/managed/test_python_api.py` using the same input fixture and separate output folders. Exercise init, get by name and ID, remote and local update, both verify modes, successful publish and a blocked publish. Compare normalized payloads, parent ID, effective output URI, repair/issue rows and blockers. Change the draft YAML between preview and publish and require publish to observe it. Document the object and an editable-checkout example in the Russian `docs/python-api.md`. Run `uv run --locked pytest -n 0 tests/managed/test_python_api.py tests/test_api_compatibility.py tests/test_architecture.py`.
- [ ] In a review task spanning two jobs, run `cveta2 upload --labels all` on the generated `errors.csv`. Read shapes, issues and first comments back through CVAT. Assert the exact labels and coordinates of all five boxes, the frame and job of each of the two issues, and zero issues for successful repairs. Verify a malformed box yields a reviewable frame plus its valid sibling.
- [ ] Demonstrate draft review immediately after init and again after update. Show a pending split blocking `verify --for-publish`, the user correcting the editable CSV, a successful second preview and the subsequent publish. Also show offline `dataset verify` after moving a downloaded version and online `dataset update` when the winning source disappears. Show that a supplied wrong class map declines publication and how to correct it or intentionally omit it to regenerate.
- [ ] Exercise the proposed unattended cycle inside the automated end-to-end test. Invoke the public update, preview and publish operations from the test runner. Use repeat runs to assert unchanged input yields zero new versions, a meaningful job or class change yields one child, missing splits fail and retain the draft with names, any quarantine holds for review, and dimension collisions identify both sources. Verify no automatic CVAT upload. Exercise failure after child creation and reconcile the child ID before retry. Production scheduling and overlapping runs are deferred.

- [ ] Run `uv run --locked task verify` for static checks and affected units. Use the repository’s clean-tip `uv run --locked task acceptance` workflow for integration and package evidence. Record the revision and results in dated evidence at implementation time.

## Completion evidence

The implementation is ready to review when a second machine can read and verify a finalized version offline, an unchanged update with the same output selection transfers zero annotation or CSV bodies from its CVAT and S3 sources, a disappeared winner triggers only the necessary fallback reads, and CVAT shows all of a selected image’s uploadable boxes with issues at the specific trouble spots. Also demonstrate that the standalone four-file bundle still passes its existing publication suite.
