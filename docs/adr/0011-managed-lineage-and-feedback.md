# Carry source evidence and image identity through a managed lineage

Pinned source references use `BuckanovNikita/cveta2@8bf1e29ad4176e47419c87797b554315798051b3`.

## Fetching sources

The global definition names sources and a ClearML destination. Discovery can list definitions, inspect a definition or list its finalized versions. A managed fetch snapshots CVAT project tasks and exact S3 CSV objects. A changed source can be reread independently when the remaining source evidence still supports reuse. Definition and version operations (`cveta2/interfaces/managed_datasets.py`) · Mixed-source and incremental fetch cases (`tests/test_managed_sources.py`)

## Preparing a version

Use the transformed CSV with the source snapshot. Identical image content across sources keeps the rows of one source: the highest task ID wins, as in `merge --by-task`, because task IDs grow and the later annotation is the current one; a source with a task ID beats one without; when no source has a task ID, the first listed source wins. Source order is the only policy, so no per-image review list has to be kept in the global configuration. A renamed image keeps its published split by content. New splits can remain pending. Starting a managed lineage over non-managed history requires an explicit first version. Preparation checks the latest ClearML parent against the source snapshot. It warns about source definition differences. Preparation checks (`cveta2/application/use_cases/managed_preparation.py:240-254`) Managed policies (`tests/test_managed_policies.py`) · Lineage and stale-source examples (`tests/test_managed_workflow.py`)

## Comparing, reporting and publishing

`dataset diff` compares row multisets and summarizes images, classes and splits for local or published inputs. `report-errors` and `publish` check the CVAT server, the current parent and tasks completed since fetch. Other changes can warn and suppress feedback for affected tasks. Freshness checks (`cveta2/application/use_cases/managed_publication.py:140-190`) `report-errors` traces findings to CVAT frames, including findings from blocked preparations. Persist a receipt before delivery and reconcile it with remote issues on retry. Publication validates the current files and rebuilds the bookkeeping, delivers eligible feedback, rechecks the sources and parent, and finalizes `dataset.csv`, `dataset.yaml` and `tasks.yaml`. The task manifest carries the source snapshot. Publication sequence (`cveta2/application/use_cases/managed_publication.py:309-373`) A forced resplit changes an inherited assignment, but identical content must still share one split within the version. Diff contract (`docs/commands/dataset.md:599`) · Feedback delivery (`tests/test_managed_feedback.py`) · Publication cases (`tests/test_managed_workflow.py`)
