# Use separate identities for annotation reuse and image transfers

Pinned source references use `BuckanovNikita/cveta2@8bf1e29ad4176e47419c87797b554315798051b3`.

## Reusing annotations

Validate a cached task against its task and job metadata. Read jobs live because a change of stage or state can change the partition. The cache can be local or backed by S3. Refresh repopulates it, and off bypasses reads and writes. Public cache modes (`tests/test_api_fetch.py`) · Cache invalidation cases (`tests/test_task_cache.py`)

## Locating images

Fetch downloads selected frames to the configured cache or an explicit directory unless images are disabled. `s3-sync` lists a whole sync root. The root selects source objects and the ignored prefix determines local paths. Resolve destination collisions before transfers begin. Later syncs can reuse files already present. Sync layout through the API (`tests/test_api_projects.py`) · Collision and partial-transfer cases (`tests/test_review_storage.py`)

Each managed publication check runs the same full-root sync for every declared CVAT project only when a writable shared cache folder lacks an image of the dataset, or when resolving an image needs the S3 listing; otherwise it makes no S3 request. Sync writes reusable copies into the configured shared cache folders. Publication requires a declared CVAT project and shared cache configuration, and can continue from readable copies when some synchronization operations fail. See ADR 0017 for how publication uses the cached files.

## Interpreting failures

Per-file failures can appear in `DownloadStats.failed`. Bucket listing can raise the original SDK exception in Python. CLI dispatch translates supported S3 failures and reports incomplete transfers. The Python guide at the baseline grouped S3 errors under `Cveta2Error`; the current guide names the SDK exceptions. Guide at the baseline (`docs/commands/s3-sync.md:132`) · Error boundary (`cveta2/adapters/s3/errors.py`) · [SIP-343](https://linear.app/sip-ds-team/issue/SIP-343/clarify-which-s3-failures-escape-the-public-python-api)

## Shared cache folders

When the global configuration lists `cache_folders`, both caches live in every listed folder. The personal file no longer names cache directories, so without `cache_folders` only the cache base under `XDG_CACHE_HOME` is used:

```text
<folder>/images/<organization>/<CVAT project name>.<CVAT ID>/<S3 key without the stripped prefix>
<folder>/task_annotations/v<cache schema version>/project_<CVAT ID>/task_<ID>/
```

The organization is the session organization the project was resolved in, `%empty` when none is selected (a global file without an organization, or `/PROJECT`); both names use the existing safe encoding. The CVAT ID in the directory name keeps two projects apart. A project renamed in CVAT gets a new directory, the old one stays on disk and its images are downloaded again; the owner accepted that cost. A folder serves one CVAT server. Upload manifests, prompt history and the project list stay per user. Existing caches are not moved into the folders.

### Annotation entries

A read tries the readable folders in list order, then S3. The first entry that matches the live task wins; an entry that does not match is skipped, not treated as a miss. The winning entry is then written to each writable folder whose entry is missing or invalid. A folder hit never contacts S3, and an S3 hit is not written back to S3. A write goes to every writable folder, then to S3.

A shared folder belongs to the whole team, so a read never deletes an entry: an entry that no longer matches is overwritten by the next write. `keep_only` still removes the entries of the task being read whose job is gone or no longer cacheable, but only inside this version's `v<N>` subtree, so two cveta2 versions can share a folder without touching each other's entries. Nothing is cleaned automatically: `prune` and the legacy-entry cleanup skip the folders, because another user's run may still need the entries. Deleting anything inside a folder by hand is safe: the next read fetches it again.

Invalidation after a task change removes the task's directory from every `v*` subtree of every writable folder, then from S3, and never stops the command. It does not fail quietly either. A folder that fails as a whole during the removal is switched off with the warning that it may hold out-of-date annotation entries. A directory whose entries could not be listed or removed, while the folder stays in use, gets a warning of its own that names the directory, says that the task's entries were not removed and tells the user to repair the permissions and then run `fetch --force`: the folder goes on serving those entries, and a later fetch would trust them and copy them into the other folders. A `v<N>` subtree that cannot be listed does not keep the other versions from being cleared.

Strict invalidation, which annotation promotion (ADR 0006) runs for a task before it changes that task's jobs, checks every folder again first. Since 2026-12-03 promotion runs in `fetch`, `dataset init` and `dataset update`, and strict invalidation runs only for a task that has jobs to promote. A folder that is unavailable or fails as a whole only gets the warning that it may hold out-of-date annotation entries, and the command continues. A level that is a symlink or not a directory is never entered, and the command continues too, because no reader passes that level either: it warns, naming the directory, when the `task_annotations` level itself is one or when a `v<N>` or `project_<ID>` level became one after it was listed. It passes over a link or a file found in the place of a `v<N>`, `project_<ID>` or `task_<ID>` directory, and a `task_<ID>` directory that became a link after it was listed, without a warning. A removal that races with another user's run is tried up to three times. The command stops in three cases: a task directory that can be reached still holds entries; the task directories of a folder cannot be listed, for instance a level without read permission, because they may hide entries a later fetch would trust; or S3 fails. An error from a folder names the directory.

One stale case remains. An entry is returned while its header matches the live task, so invalidation matters only for a change that moves none of the compared fields, such as creating or resolving an issue. If a folder was unavailable or read-only during such a change, or its entries could not be removed, its old entry can be returned later and copied back into the other folders. The commands that change CVAT tasks announce these cases with a warning that advises `fetch --force`, which rewrites the entries in every writable folder. A folder that was switched off earlier in the run without that advice gets it when it fails again while entries are removed. For a read-only folder the advice says that a member with write permission has to run it.

### Availability

Each folder is checked once per command. A folder that is missing, not a directory, unreadable or read-only gives one warning and the command continues with the others. An error that concerns the whole folder during the run (root missing or not a directory, read-only file system, no space, quota exceeded, I/O error) switches the folder off for the rest of the run with one warning. An error on one path warns once per directory, saying whether a read or a write failed, and the folder stays in use; an error on one path of a folder that is already switched off adds no warning. An annotation entry that cannot be read is skipped with its own warning.

A command stops only when no folder can be read, and `s3-sync` when none can be written. When folders can be read but none written, `fetch` continues and saves nothing new in the folders: an image no folder holds fails without an S3 request, and annotation entries read from CVAT are still written to S3 when the annotation cache is also kept there. A fetch that was told to put its images into the folders and then finds none configured, because the global file lost `cache_folders` between two reads of one command, stops with the same error as when no folder can be read, before it reads any annotation. The `task` subcommands and `upload` change CVAT tasks and make this check before their first CVAT write. Since 2026-12-03 `fetch`, `dataset init` and `dataset update` change CVAT tasks through annotation promotion (ADR 0006) and make the check for it only when a task has jobs to promote, still before the first CVAT change and also when the annotation cache is off: no task changes while no folder can be read. Only this check waits for a task to promote. A run that keeps its caches in the folders still stops when none can be read, so a run with nothing to promote stops for unreadable folders exactly where the same run with promotion turned off would.

The team provisions each root and its group permissions before attachment. Setup verifies every root without creating a missing directory. An unmounted disk can otherwise be mistaken for an empty local directory, so each entry should name a directory inside the mount. The filesystem root is refused. Every directory created beneath a root inherits its group and setgid bit. Shared files inherit the root's group so members can work on the same cache.

### Symlinks below a folder root

A shared folder is group-writable, so another member of the group can plant a symlink in it, also while a command runs, for example an image name that points at a private file. cveta2's own writes into a folder, its copies between folders, its removals and its reads of annotation entries therefore never follow a symlink strictly below the folder root. The folder root itself may be a symlink, because a team may configure a symlinked mount path, and `image_path` keeps the configured spelling so the same folder gives the same path on every machine.

Where the platform has directory descriptors, each of these operations opens every level below the root relative to the descriptor of the level above, without following a link, so a level swapped for a link at any moment is refused instead of leading out of the folder:

- A write (`write_file_atomic`) creates the missing levels, the temporary file and the rename relative to those descriptors. A link that is at the destination when the write starts is refused; one planted after that is replaced by the rename, never followed.
- A read of an annotation entry, and of an image copied from one folder into another, goes through `read_file_below`: the file is opened relative to its directory with `O_NOFOLLOW`, and anything that is not a regular file is refused without being read.
- The annotation cache lists and removes through `open_directory_below`: `keep_only` and invalidation list the directory by its descriptor, keep only real directories and files, and unlink or remove relative to that descriptor.
- The presence look of the image store walks the levels the same way and looks at the file relative to the last one without following a link; a link at the file counts neither as the image nor as its absence, so it is never copied from, written through or replaced.

Where the platform has no directory descriptors, or for a removal where `shutil.rmtree` does not walk by them, a link that is there when the operation starts is refused (`check_real_levels`) and the rest works by path, so a level swapped for a link between that check and the use is followed.

A linked level or file is an error of that one path: the folder stays in use with a warning.

The other readers of a folder follow the same rule:

- `doctor --cache` walks a folder by directory descriptors: it lists a directory by its descriptor, examines each entry beside that descriptor without following a link and opens a subdirectory the same way. A link is never entered, examined or changed, also one put in the place of a directory while the walk runs, and `--fix` sets a mode only through a descriptor of the very entry it examined.
- The `upload` and `convert` searches refuse a symlink that is there when they look, at a directory level or at the file: a linked file or a file behind a linked level is not found there. A directory inside a folder that cannot be read is skipped with a warning.

What these guards do not cover:

- `image_path` is a name, not an open file. It skips a link at the file, a file this user cannot read, and a project directory in which a linked subdirectory leads outside that directory. The levels between a folder root and the project directory (`images`, the organization, `<project>.<ID>`) are not walked: a link at one of them is followed, and `image_path` then names the file behind it.
- Where the platform has no directory descriptors, `doctor --cache` walks a folder by path like the operations above: a link that is there is never entered, examined or changed, but a directory swapped for a link during the walk is walked through.
- The `upload` and `convert` searches work by path, also where the platform has directory descriptors, and return a path that is opened later, by name. A directory swapped for a link while the search runs is searched through the link, and nothing is promised for a file swapped for a link after the search.
- An `--image-dir` that reaches a folder through another spelling than the configured one (another symlink or another mount of the same directory) is searched by the ordinary rules, which follow links.
- A hard link is not a symlink: to every guard here a second name of a file from outside the folder is a regular file.

### Images

Presence is a look at every folder for a regular file, made without following a link; contents are not compared. An image present in every folder is skipped when this user can open at least one copy. An image present in some is copied from the first folder that can be read into the folders lacking it, without contacting S3. An image present in none is downloaded once and written to every writable folder that still lacks it when the bytes arrive. An image held only by copies this user cannot read is treated as absent: it is downloaded into the writable folders that lack it, and when no folder lacks it, it fails without an S3 request and each folder that holds such a copy gets the read warning, because no `image_path` could name it either. `DownloadStats.copied` counts the second case on its own, so `downloaded + cached + copied + failed == total`. An image another writer saved first is not a failure: when no folder took the downloaded bytes, the image still counts as downloaded if no enabled writable folder lacks it any more and an enabled folder holds it. Otherwise an image counts as failed when no folder kept it. When no folder is writable, an absent image fails without an S3 request; once every writable folder has been switched off during the run, an image no folder holds fails without a request too, so a root that vanished costs one request, not one per file. `fetch --images-dir` and `s3_sync(target_dir=)` replace the folders for one run. The managed publication check first applies this presence rule, without copying or downloading, to every file an image of the dataset claims below the current-name directory of a project it can sync, by the image's S3 key or by an `image_path` below one of the project's directories. It opens one copy of a file that no writable folder lacks, as the sync does, and runs the sync only when a writable folder lacks a claimed file or an S3 key can only be told apart from a second candidate key by the listing. `tests/test_cache_folders.py` · `tests/test_folder_task_cache.py` · `tests/test_image_downloader.py` · `tests/managed/test_publication_cache_lookup.py`
