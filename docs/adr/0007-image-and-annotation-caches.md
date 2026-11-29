# Use separate identities for annotation reuse and image transfers

## Reusing annotations

Validate a cached task against its task and job metadata. Read jobs live because a change of stage or state can change the partition. The cache can be local or backed by S3. Refresh repopulates it, and off bypasses reads and writes. [Public cache modes](https://github.com/BuckanovNikita/cveta2/blob/8bf1e29ad4176e47419c87797b554315798051b3/tests/test_api_fetch.py) · [Cache invalidation cases](https://github.com/BuckanovNikita/cveta2/blob/8bf1e29ad4176e47419c87797b554315798051b3/tests/test_task_cache.py)

## Locating images

Fetch downloads selected frames to the configured cache or an explicit directory unless images are disabled. `s3-sync` lists a whole sync root. The root selects source objects and the ignored prefix determines local paths. Resolve destination collisions before transfers begin. Later syncs can reuse files already present. [Sync layout through the API](https://github.com/BuckanovNikita/cveta2/blob/8bf1e29ad4176e47419c87797b554315798051b3/tests/test_api_projects.py) · [Collision and partial-transfer cases](https://github.com/BuckanovNikita/cveta2/blob/8bf1e29ad4176e47419c87797b554315798051b3/tests/test_review_storage.py)

## Interpreting failures

Per-file failures can appear in `DownloadStats.failed`. Bucket listing can raise the original SDK exception in Python. CLI dispatch translates supported S3 failures and reports incomplete transfers. The Python guide at the baseline grouped S3 errors under `Cveta2Error`; the current guide names the SDK exceptions. [Guide at the baseline](https://github.com/BuckanovNikita/cveta2/blob/8bf1e29ad4176e47419c87797b554315798051b3/docs/commands/s3-sync.md#L132) · [Error boundary](https://github.com/BuckanovNikita/cveta2/blob/8bf1e29ad4176e47419c87797b554315798051b3/cveta2/adapters/s3/errors.py) · [SIP-343](https://linear.app/sip-ds-team/issue/SIP-343/clarify-which-s3-failures-escape-the-public-python-api)

## Shared cache folders

When the global configuration lists `cache_folders`, both caches live in every listed folder and the personal cache directories are not used:

```text
<folder>/images/<organization>/<CVAT project name>.<CVAT ID>/<S3 key without the stripped prefix>
<folder>/task_annotations/v<cache schema version>/project_<CVAT ID>/task_<ID>/
```

The organization is the one the project was resolved in, `%empty` for the personal workspace; both names use the existing safe encoding. The CVAT ID in the directory name keeps two projects apart. A project renamed in CVAT gets a new directory, the old one stays on disk and its images are downloaded again; the owner accepted that cost. A folder serves one CVAT server. Upload manifests, prompt history and the project list stay per user. Existing caches are not moved into the folders.

### Annotation entries

A read tries the readable folders in list order, then S3. The first entry that matches the live task wins; an entry that does not match is skipped, not treated as a miss. The winning entry is then written to each writable folder whose entry is missing or invalid. A folder hit never contacts S3, and an S3 hit is not written back to S3. A write goes to every writable folder, then to S3.

A shared folder belongs to the whole team, so a read never deletes an entry: an entry that no longer matches is overwritten by the next write. `keep_only` still removes the entries of the task being read whose job is gone or no longer cacheable, but only inside this version's `v<N>` subtree, so two cveta2 versions can share a folder without touching each other's entries. Nothing is cleaned automatically: `prune` and the legacy-entry cleanup skip the folders, because another user's run may still need the entries. Deleting anything inside a folder by hand is safe: the next read fetches it again.

Invalidation after a task change removes the task's directory from every `v*` subtree of every writable folder, then from S3, and never stops the command. Strict invalidation, used by `fetch --skip-validation` before it changes CVAT tasks, checks every folder again first. A folder that is unavailable only gets the warning that it may hold out-of-date annotation entries, and the command continues. A removal that races with another user's run is tried up to three times; the command stops only while the task directory still holds entries.

One stale case remains. An entry is returned while its header matches the live task, so invalidation matters only for a change that moves none of the compared fields, such as creating or resolving an issue. If a folder was unavailable during such a change, its old entry can be returned later and copied back into the other folders. `fetch --force` rewrites the entries in every writable folder.

### Availability

Each folder is checked once per command. A folder that is missing, not a directory, unreadable or read-only gives one warning and the command continues with the others. An error that concerns the whole folder during the run (root missing or not a directory, read-only file system, no space, quota exceeded, I/O error) switches the folder off for the rest of the run with one warning. An error on one path warns once per directory and the folder stays in use.

A command stops only when no folder can be read, and `s3-sync` when none can be written. When folders can be read but none written, `fetch` continues and saves nothing new. Commands that change CVAT tasks (`task` subcommands, `upload`, `fetch --skip-validation`) make this check before their first CVAT write.

No ordinary command ever creates a folder root or a parent of one, so a disk that is not mounted is not silently replaced by a local directory. Only `setup --global --cache-folder` creates a root: its last component, with mode 2775, after checking every listed root before anything is written. For the same reason each entry should be a directory inside the mounted disk, not the mount point itself: the mount point of an unmounted disk is an existing empty directory, and writes would then collect on the local disk. Every directory created below a root keeps the setgid bit and the root's group, and every file gets the root's group, so each member of the group can write beside the others.

### Symlinks below a folder root

A shared folder is group-writable, so another member of the group can plant a symlink in it, for example an image name that points at a private file. cveta2's own writes into a folder, its copies between folders, its removals and its reads of annotation entries therefore never follow a symlink strictly below the folder root. Each level and the file itself are looked at without following links, files are opened with `O_NOFOLLOW`, and where the platform has directory descriptors a write walks the levels by descriptor, so a level swapped for a link while the write runs is refused too. A linked level or file is an error of that one path: the folder stays in use with one warning. `image_path` never names a linked file. The folder root itself may be a symlink, because a team may configure a symlinked mount path, and `image_path` keeps the configured spelling so the same folder gives the same path on every machine. The `upload` and `convert` searches read the folders as ordinary search directories.

### Images

Presence is an existence check in every folder. An image present in every folder is skipped. An image present in some is copied from the first folder that can be read into the folders lacking it, without contacting S3. An image present in none is downloaded once and written to every writable folder. `DownloadStats.copied` counts the second case on its own, so `downloaded + cached + copied + failed == total`. An image counts as failed when no folder holds it after the run; when no folder is writable, an absent image fails without an S3 request. `fetch --images-dir` and `s3_sync(target_dir=)` replace the folders for one run. [Folder availability, guarded writes and symlinks](../../tests/test_cache_folders.py) · [Annotation entries in the folders](../../tests/test_folder_task_cache.py) · [Image transfers into the folders](../../tests/test_image_downloader.py)
