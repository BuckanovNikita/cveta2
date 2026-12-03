# Identify invalid input by location and refuse ambiguous URL credentials

Pinned source references use `BuckanovNikita/cveta2@8bf1e29ad4176e47419c87797b554315798051b3`.

A configuration or dataset diagnostic may be pasted into a shared issue. Identify the field, path, line, column or row. A YAML syntax error should omit the source line, and diagnostics for an external exception should identify its class. A regression check must establish that the offending value is absent from the output.

## URL credentials

Configuration, command-line flags and dataset metadata can all carry URLs. A password can contain an unescaped slash, causing a conventional URL parser to stop reading the authority early. The credential check therefore also detects a colon before the last `@`. It can reject a legitimate URL such as `https://host:8080/a@b`. The cost of renaming such a path was accepted to keep credentials out of logs and published metadata. review interfaces tests (`tests/test_review_interfaces.py`)

## Observed exception at the snapshot

Some remain; see below. Warnings for an invalid `CVETA2_DATA_TIMEOUT`, `CVETA2_S3_WORKERS`, `CVETA2_CVAT_WORKERS` or `CVETA2_RETRY_ATTEMPTS` name only the variable and omit the supplied value. [Timeout diagnostic discrepancy](https://linear.app/sip-ds-team/issue/SIP-342/reconcile-timeout-diagnostics-with-the-input-redaction-adr)

Bundle S3 path errors (`s3_image_path` cells and `images.s3_root` entries) and the managed `task_id` error identify the row or entry and omit the value. These diagnostics still print the rejected value: a non-absolute or unresolvable `image_path`, an unusable local root (`cveta2/adapters/files/bundle_paths.py`, `cveta2/domain/bundle/validation.py`), and an invalid `task_id` in fetch evidence (`cveta2/domain/bundle/tasks.py`). A preparation test requires the relative `image_path` in the message, so removing these is a separate decision.
