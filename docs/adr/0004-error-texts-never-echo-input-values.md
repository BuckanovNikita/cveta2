# Name the location of a value that can hold a secret

Pinned source references use `BuckanovNikita/cveta2@8bf1e29ad4176e47419c87797b554315798051b3`.

Configuration and dataset diagnostics get pasted into shared issues. A diagnostic therefore never prints a value that can hold a secret: a URL, an S3 URL, anything with URL userinfo, a token, or free text in a field meant for something else (a cell refused as a task ID is such text). It names the field, path, line, column, row or entry instead. A diagnostic may print a local filesystem path, because the path finds the row faster than a row number and carries no secret. A value meant to be a local path counts as URL-shaped when it contains `://`, even in an absolute path, or when it has URL userinfo and either is not an absolute path or starts with two slashes or two backslashes, as a network-path reference does (see below). A local root is refused as a URL on a narrower test: it contains `://`, or it starts with two slashes or two backslashes and has URL userinfo. A URL-shaped value, or one that is not a string, is named by its location. A YAML syntax error omits the source line. A diagnostic for an external exception should name the exception's class rather than repeat its text. An OS error about a local file may be repeated, because it carries only the local path. When a value can hold a secret, the regression check must show that the value is absent from the output.

## URL credentials

Configuration, command-line flags and dataset metadata can all carry URLs. A password can contain an unescaped slash, and a conventional URL parser then stops reading the authority early. The credential check therefore also detects a colon before the last `@`. This can reject a legitimate URL such as `https://host:8080/a@b`. We accepted the cost of renaming such a path to keep credentials out of logs and published metadata. review interfaces tests (`tests/test_review_interfaces.py`)

For a value meant to be a local path, an absolute path that does not start with two slashes is never judged by this check, so a directory such as `/data/team:a@b` stays usable. bundle path tests (`tests/bundle/test_paths.py`)

## What holds now

- **Environment variables.** Warnings for an invalid `CVETA2_DATA_TIMEOUT`, `CVETA2_S3_WORKERS`, `CVETA2_CVAT_WORKERS` or `CVETA2_RETRY_ATTEMPTS` name only the variable and omit the supplied value. [Timeout diagnostic discrepancy](https://linear.app/sip-ds-team/issue/SIP-342/reconcile-timeout-diagnostics-with-the-input-redaction-adr)
- **Bundle S3 paths and task IDs.** These errors omit the value:
  - bundle S3 path errors name the `s3_image_path` row or the `images.s3_root` entry;
  - the managed `task_id` error names its source and row;
  - the fetch-evidence `task_id` error names the source file and row.
- **Local image paths.**
  - At preparation and publication, an `image_path` error may print a relative, empty or absolute local path. A URL-shaped cell, or one that is not a string, is named `image_path, row N`. It is refused before the missing-files and outside-roots lists, so neither prints it (`cveta2/domain/bundle/models.py`).
  - With `verify --check-images`, a finding for an image whose path comes from a URL-shaped cell, or from a URL-shaped `--image-root` for an empty cell, names only the exception's class when the image cannot be resolved, found or read. The finding carries the row (`cveta2/adapters/files/media.py`).
- **Local roots.**
  - A local root that is a URL (`://`, or a network path with userinfo) is refused before any file access, because an OS error would print it.
  - The refusal names the entry: `--local-root entry N`, `draft images.local_root entry N`, or `images.local_root entry N` at publication.
  - A published parent cannot be corrected. Such a root there is therefore left out, with a warning that names the entry, and is not listed in `dropped_local_roots`.
  - Other local-root errors, the skipped-root warning and `dropped_local_roots` may print the local path.

Accepted limits:

- A path field cannot tell a relative path from free text. A cell in `image_path` or `images.local_root` that is not URL-shaped is treated as a path and printed, so text such as `my secret token` appears in the error.
- By owner decision on 2026-12-03, a relative or `~` local root with `@` is a directory, not a URL, so `photos@2024` stays usable. A root typed as `user:pass@host/dir` is therefore accepted as a path and may be printed by local-root errors and the skipped-root warning. An `image_path` cell of that shape is still named by its row.
- The URL shape over-detects. A root or `image_path` spelled with `://`, or starting with two slashes and holding URL userinfo (`//team:a@b/x`), is refused even when the directory or file exists; it must be spelled without the doubled slash.

Known diagnostics that still print a URL, against this rule:

- A refused `api_url` or `output_uri` preparation option is shown with its userinfo replaced by `***`. Its host, path and query are still printed (`cveta2/application/use_cases/dataset_bundle.py`).
- The standalone bundle publication class-registry mismatch (`upload-dataset`) names the registry `api_url`. Managed publication makes no registry call and prints no such text. That URL has been checked for userinfo but may carry a query.
- S3 root checks at publication name the root: `S3 root prefix does not exist or is empty`, `S3 listing unavailable for …` and `Cannot access S3 root …` (`cveta2/adapters/clearml/bundle.py`). By then the bundle S3 path checks have refused a root with userinfo. The output bucket is checked as `s3://<bucket>`.
- ClearML and S3 adapter errors append the SDK exception's text as the SDK gives it, not its class, and that text can name an endpoint or bucket URL. The ClearML wrapper `_sdk_errors` (`cveta2/adapters/clearml/bundle.py`) wraps the ClearML dataset calls, for example `Cannot retrieve the latest finalized ClearML dataset; … (…)`. The S3 wrapper `s3_failures_as_errors` (`cveta2/adapters/s3/errors.py`) gives `Ошибка S3 (…): …`. CVAT API errors during fetch append the transport text, which names the CVAT endpoint without userinfo and keeps only numeric query values (`cveta2/adapters/cvat/diagnostics.py`, `cveta2/application/client/shared.py`, `cveta2/application/client/fetch.py`).

Cells printed without checking them, as their column's content: `verify` records the `image_name` values of rejected rows, and class errors name the class name or alias (`cveta2/interfaces/commands/verification.py`, `cveta2/domain/bundle/classes.py`).
