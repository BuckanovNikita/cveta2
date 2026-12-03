# Use completed CVAT results to decide which image annotations are current

Pinned source references use `BuckanovNikita/cveta2@8bf1e29ad4176e47419c87797b554315798051b3`.

## Current result per image

Use the latest completed result for each image. Completion requires every job in a task to be at acceptance/completed. Older completed rows go to obsolete. A newer unfinished live frame can reopen a completed deletion. An unfinished deletion stays pending unless the image's completed result is newer or the image is already deleted. Those distinctions determine which rows belong in the dataset, in-progress and deletion outputs. Partition cases (`tests/test_partition.py`) · Glossary and partition definitions (`GLOSSARY.md`)

## Full fetch and task fetch

A full fetch writes four partition outputs and a dataset draft. `--raw` adds all records including deletions, and `--save-tasks` preserves individual task tables. A task fetch selects tasks by ID or name and writes dataset and deletion tables. Empty frames survive extraction. Rectangles retain their pixel bounds, usable polygons become enclosing boxes, and CVAT issues can contribute frame or box review information. Public fetch examples (`tests/test_api_fetch.py`) · Polygon extraction (`tests/test_polygon_fetch.py`) · Review issues (`tests/test_issues.py`)

## Task selection and writes

The ignore list excludes task IDs. A silent entry suppresses its notice. `--completed-only` filters by CVAT task status. Since 2026-12-03 a full fetch promotes eligible completed annotation jobs to acceptance before reading them by default, under the rule in the next paragraph; before that date promotion was the opt-in `--skip-validation`. A task without data contributes no cached rows, even in strict mode. A task-level server failure can yield a partial result or abort a strict fetch. Task filtering (`cveta2/application/client/fetch.py`) · Skip-validation behavior (`tests/test_fetch_skip_validation.py`)

Annotation promotion, as decided on 2026-12-03, is the default of a full fetch and of `dataset init` and `dataset update`, because the owner wants finished annotation to count without a manual stage change in CVAT. `--no-skip-validation`, or `skip_validation=False` in Python, opts out, and a task fetch never promotes. A task is promoted when it is not ignored, has at least one job at stage `annotation`, and every one of its jobs, Ground Truth and consensus included, is `completed` at stage `annotation` or `acceptance`: its `annotation`-stage jobs move to `acceptance` with state `completed`. Promotion has no rollback, so each moved job is logged with its task as soon as it moves. A failed change stops the command before it writes any output, and the jobs already moved stay moved. A job-list read that is still rate-limited after the retries also stops the command, even when nothing would have been promoted, because rate limiting must never skip a task. Any other failed job-list read leaves that task unpromoted: `fetch` warns and goes on to its own read of the task, which applies its error policy, and the managed commands stop, as their inventory would. ADR 0007 owns the cache checks that precede a change, ADR 0012 the Python defaults and the removal of the old flag, and ADR 0017 the order of a managed fetch.

## What counts as new

`whats-new` compares completed task IDs with the IDs represented in the fetched CSV and its eligible siblings. An unknown ID below the cutoff still qualifies. Project-wide label edits can change timestamps on every task, so update time cannot establish which tasks are new. Known-task selection (`cveta2/application/client/read.py:67`) · What’s-new examples (`tests/test_whats_new.py`)

A task whose jobs are all completed at stage `annotation` does not have CVAT status `completed`, so `whats-new` does not list it. Since 2026-12-03 the next default full fetch or managed update promotes it (see Task selection and writes).

## Partitioning an existing DataFrame

A Python caller can pass an annotation DataFrame and a list of `DeletedImage` records to `cveta2.partition_annotations_df`. Its `PartitionResult` contains the dataset, obsolete and in-progress DataFrames and the deleted, pending-deletion and reopened-deletion lists. For example, a newer unfinished task holding a previously deleted image live moves its completed deletion into `reopened_deletions`. The caller receives these results in memory. Partition function (`cveta2/domain/partition.py:299-330`) · Reopening and row-membership examples (`tests/test_partition.py:279-304`)
