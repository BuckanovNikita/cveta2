# Make CVAT task creation resumable and scope edits to the selected CVAT entity

Pinned source references use `BuckanovNikita/cveta2@8bf1e29ad4176e47419c87797b554315798051b3`.

## Frame selection

An upload label selects an entire image and all its annotations. The caller can exclude in-progress images. Validate that the target project has every label of the selected frames before writing the task. The ordered inputs and options identify the upload manifest. Selection cases (`tests/test_upload_selection.py`) · Label validation (`tests/test_upload_label_validation.py`) · Upload manifest (`tests/test_upload_manifest.py`)

## Resuming writes

`upload --resume` uses the saved task ID, server filenames and progress checkpoints. For review issues, reconcile the frame, position and comment with existing issues before creating another. `--mark-all-deleted` changes frame state. `--complete` sets every job to acceptance/completed. Python returns the task identity and counts. Upload API (`tests/test_api_upload.py`) · Resume after a write (`tests/integration/test_review_remediation.py`) · Issue matching examples (`tests/test_issues.py`)

## Project and task edits

Project label operations add, rename, recolor or delete labels. Interactive deletion checks usage and whether every task could be inspected. Python accepts explicit label IDs. Within a task, marking a frame deleted retains the task, dropping a label removes its shapes, deleting the task removes it, and changing status updates the supplied fields on every job. Interactive label operations (`tests/test_labels.py`) · Task writes through Python (`tests/test_api_task_ops.py`)
