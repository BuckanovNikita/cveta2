# Keep a noninteractive Python API behind stable public names

Pinned source references use `BuckanovNikita/cveta2@8bf1e29ad4176e47419c87797b554315798051b3`.

## Calling the public API

CLI callers can select inputs interactively and receive an exit status. Python callers supply choices explicitly and receive typed results or exceptions. Public exports preserve object identity and historical pickle names. Importing an inner module can proceed without initializing a storage or CVAT SDK. Package exports (`cveta2/__init__.py`) · Compatibility tests (`tests/test_api_compatibility.py`) · Import isolation (`tests/test_architecture.py`)

On 2026-12-03 the owner removed the personal cache settings without a deprecation period. They were `ImageCacheConfig` (with `get_cache_dir` and `set_cache_dir`) and `images_cache_dir_from` in `cveta2.config`, and the `images_root` and `tasks_root` fields of `CacheConfig` and `CacheProjectSettings`. No configuration file, environment variable or CLI flag could give them a value; only a model built by hand in Python could. Both models now refuse an unknown keyword in the constructor, `model_validate` and attribute assignment, and `CacheConfig.save` refuses one in a raw mapping assigned into `projects`; pydantic's unvalidated `model_copy(update=)` and `model_construct` do not check keywords. Image cache locations come from the global `cache_folders` (`resolve_images_cache_dirs`); a caller that needs an explicit annotation-cache root passes it to `get_task_cache_dir(root=)`.

On 2026-12-03 the owner made annotation promotion (ADR 0006) the default of the public calls. `cveta2.fetch` and `ManagedDataset.init`, `update` and `update_from` take `skip_validation=True` by default and can change CVAT job stages; `skip_validation=False` keeps these calls read-only in CVAT. On the command line only `--no-skip-validation` exists, on `fetch`, `dataset init` and `dataset update`. The former `--skip-validation` flag was removed without a deprecation period, so a script that still passes it is refused by the argument parser.

## Reusing a CVAT connection

`Connection` supplies settings or an existing client. A context-managed `CvatClient` can query projects, tasks and labels, write tasks, retrieve images or read task annotations without writing CSVs. Job and frame metadata identify the positions attached to each record. Connection cases (`tests/test_api_connection.py`) · Client contract (`docs/python-api.md`) · Client operations (`tests/test_client_ops_fetch.py`)

## Recovering from transport failures

A configured request timeout bounds CVAT calls. Retryable reads can be repeated. After an ambiguous write failure the caller can reconcile remote state before repeating the operation. S3 transfer results count failed objects, and CLI dispatch translates supported SDK errors. CVAT and S3 retry cases (`tests/test_retry_policy.py`) · Request timeout cases (`tests/test_request_timeout.py`)

## Operations on an open client

Use `list_organizations` and `set_organization` to select the scope. Project and task reads expose IDs, names, sizes and labels. `count_label_usage` counts uses, while `label_usage` also identifies tasks whose usage could not be inspected. `list_new_completed_tasks` compares live tasks with the supplied baseline. Shape counts let callers inspect the effect of dropping one label or deleting a task. `set_task_jobs_status` changes the requested stage or state for each job, and `complete_task` selects acceptance/completed. Client reads (`cveta2/application/client/read.py`) · Task edits (`cveta2/application/client/task_ops.py`) · Task operation examples (`tests/test_api_task_ops.py`)

For per-task reads, `prepare_fetch` returns a `FetchContext` containing selected tasks and label and attribute mappings. `fetch_one_task` returns a `TaskAnnotations` value or skips the task: always a task without data, and a task CVAT answers with a 5xx error unless the configured error policy raises. This path produces no CSV. Image download and project synchronization return transfer statistics. Client fetch (`cveta2/application/client/fetch.py`) · Task result examples (`tests/test_client_ops_fetch.py`) · Image transfer examples (`tests/test_client_ops_images.py`)
