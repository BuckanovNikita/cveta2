# cveta2 product glossary

Use these English and Russian terms for CVAT annotation, dataset preparation and ClearML publication. For build, test and release terminology, see `docs/adr/engineering/glossary.md`.

## Language

### CVAT annotations

**Job**:
The unit of work in a CVAT task that has its own stage and state. A task can contain several jobs, so one completed job alone cannot establish task completion.
_Russian_: job
_Avoid_: задание

**Frame**:
One image position in a CVAT task. A frame number is local to the task, so the same image can have a different frame number in another task.
_Russian_: кадр

**Project label**:
A CVAT project's annotation category, with an ID and a name. Renaming the label preserves its ID and existing annotations.
_Russian_: метка проекта

**Shape**:
One CVAT annotation object drawn on one frame, such as a rectangle or a polygon, as opposed to a tag or a track. A fetch keeps only rectangle and polygon shapes, a polygon as its bounding box, and `task drop-label` deletes only shapes.
_Russian_: shape
_Avoid_: object, figure, фигура

### Fetch and partition

**Completed task**:
A CVAT task with at least one job and every job at stage `acceptance` with state `completed`. For managed datasets, only regular annotation jobs count toward this definition. Only completed tasks decide which annotation of an image is current.
_Russian_: завершённая задача
_Avoid_: finished task, accepted task, closed task

**Full fetch**:
A `fetch` of every task in a project except ignored tasks (with `--completed-only`, only tasks with status `completed`), partitioned into the four partition outputs.
_Russian_: полная выгрузка
_Avoid_: project export, full export

**Annotation promotion**:
Moving the `annotation`-stage jobs of a task to stage `acceptance` with state `completed` when every job of the task, Ground Truth and consensus included, is `completed` at stage `annotation` or `acceptance`. A full fetch, `dataset init` and `dataset update` promote by default before they read a project, and `--no-skip-validation` (`skip_validation=False` in Python) opts out. Ignored tasks are never promoted. Promotion counts every job, while managed completion counts only regular annotation jobs. Promotion has no rollback.
_Russian_: принятие готовой разметки
_Avoid_: auto-accept, accepting tasks, skipping validation

**Task fetch**:
A fetch of selected tasks by ID or name. Its main outputs are `dataset.csv` and `deleted.csv`, with optional per-task tables.
_Russian_: выгрузка задач
_Avoid_: partial fetch, single-task export

**Raw output**:
The `raw.csv` written by `fetch --raw`: every record, deletions included, without partitioning.
_Russian_: сырой CSV
_Avoid_: unpartitioned dataset

**Partition outputs**:
The four CSV files a full fetch writes: `dataset.csv`, `obsolete.csv`, `in_progress.csv` and `deleted.csv`.
_Russian_: файлы полной выгрузки
_Avoid_: splits (that word is reserved for train/val/test)

**Dataset draft**:
The `dataset.yaml` a full fetch writes next to the partition outputs: the ClearML destination, output URI, class API, excluded class numbers and image roots known from the project's publication settings, its CVAT cloud storage and the fetch's image directory, each key optional; `verify` reads it instead of the configuration.
_Russian_: черновик `dataset.yaml`
_Avoid_: template, stub config, managed draft (the directory of a managed dataset), bare «черновик» without the file name

**Dataset (partition)**:
The rows of the latest completed task of each image that is neither deleted nor reopened; the file `dataset.csv`.
_Russian_: датасет (`dataset.csv`)
_Avoid_: набор данных, final annotations

**Obsolete**:
Rows of completed tasks that a newer completed result for the same image superseded, all rows of deleted images, and the completed rows of a reopened image other than those carried to `in_progress.csv`; the file `obsolete.csv`.
_Russian_: устаревшие аннотации (`obsolete.csv`)
_Avoid_: stale, outdated, old annotations

**In progress**:
Rows of unfinished tasks for images that are not deleted, the rows of a reopened image's newest completed task that holds it as a live frame, plus pending deletions and reopened-deletion markers; the file `in_progress.csv`.
_Russian_: в работе (`in_progress.csv`)
_Avoid_: unfinished annotations, pending annotations

**Deleted image**:
An image whose latest completed result is a deletion and that no newer unfinished task reopened; listed in `deleted.csv`.
_Russian_: удалённое изображение (`deleted.csv`)
_Avoid_: removed image, dropped frame

**Pending deletion**:
A deletion made by an unfinished task of an image that is not deleted, when the task is newer than the image's completed result or the image has none; it decides nothing until its task completes.
_Russian_: отложенное удаление
_Avoid_: unconfirmed deletion, draft deletion

**Reopened deletion**:
The completed deletion record of an image that a newer unfinished task holds as a live frame again; it is written to `in_progress.csv` with `task_completed=True` and the image is in no deleted list.
_Russian_: переоткрытое удаление
_Avoid_: restored image, undeleted image

**Ignore list**:
The per-project list of task IDs that are excluded from fetch output, each with a cached name, an optional reason and an optional `silent` flag that suppresses the per-task warning.
_Russian_: список игнорируемых задач
_Avoid_: blacklist, excluded tasks, skip list

**Task without data**:
A CVAT task to which no data has been uploaded yet; CVAT answers reads of its data with `400 Data is not uploaded for the task yet`. `fetch` and `fetch-task` skip it with a notice, and `dataset init` and `dataset update` record it as `no-data` in the fetch snapshot: it contributes no rows, is never cached, and is read normally once its data is uploaded. A task fetch whose every selected task is without data fails instead.
_Russian_: задача без данных
_Avoid_: empty task (an empty task has data but no annotations)

**What's-new baseline**:
The set of task IDs already accounted for by a fetched dataset and its available sibling tables, together with a cutoff ID for reporting. A task with CVAT status `completed` is new when its ID is absent from the set, even below the cutoff.
_Russian_: baseline
_Avoid_: diff base, checkpoint, точка отсчёта

### Configuration

**Personal configuration**:
The private, versioned YAML file written by verified setup. It stores the global file reference and the CVAT username and password. `CVETA2_CONFIG` selects its path, defaulting to `~/.config/cveta2/config.yaml`.
_Russian_: личная конфигурация
_Avoid_: user config, local config, settings file

**Global configuration**:
The single authoritative YAML file of a team's CVAT server, projects and publication settings, selected by an explicit API path, `CVETA2_GLOBAL_CONFIG` or the saved `global_config` reference. Its only local paths are the ordered shared cache folders.
_Russian_: общая конфигурация
_Avoid_: shared configuration (former name), project config (in prose), team config

**Project definition**:
A CVAT project's entry in the global configuration: its CVAT ID, sync root, ignored prefix, task-cache location, ignore list and optional publication settings.
_Russian_: описание проекта
_Avoid_: project settings

**Publication settings**:
The optional `publication` block of a project definition: the ClearML destination (`clearml.project`, `clearml.dataset`, optional `clearml.output_uri`), the class API (`api_url`), excluded classes (`empty_classes`) and S3 image roots (`s3_roots`) that a full fetch of that project copies into its dataset draft.
_Russian_: настройки публикации
_Avoid_: release settings, ClearML config

**ClearML destination**:
The ClearML project and dataset name in which a publication creates its version, with an optional `output_uri` that is passed to ClearML as the storage of the version files. It is the `clearml` block of publication settings, of a dataset draft (where each key is optional), of a prepared bundle's `dataset.yaml` and of a managed `dataset.yaml`.
_Russian_: назначение в ClearML
_Avoid_: target, ClearML path

**Configuration attachment**:
The link from a personal configuration to one global configuration, saved as its `global_config` path. `cveta2 setup` saves it only after it has opened the CVAT workspace with the credentials it saves and written, read and deleted a test file in at least one shared cache folder.
_Russian_: подключение к общей конфигурации
_Avoid_: registration, binding

### Images and caches

**Image cache**:
The local copies of project images under each shared cache folder. An explicit image directory selects the destination for one fetch.
_Russian_: кэш изображений
_Avoid_: image folder, local mirror, download dir

**Annotation cache**:
Stored annotations of completed CVAT jobs, one entry per job (or one per task whose jobs cannot be separated) plus the task's frame metadata and issues, reused while the task's update time and each covered job's identity, frame range, stage, state and update time are unchanged; kept locally and, when the project has CVAT cloud storage or `task_cache_s3` names a full `s3://` location, in S3 (`docs/images-and-cache.md`). With shared cache folders, it lives in every folder (see Shared cache folder).
_Russian_: кэш аннотаций
_Avoid_: task cache (in prose), fetch cache

**Shared cache folder**:
A team directory listed in the global configuration's `cache_folders` that holds both the image cache (`images/<organization>/<CVAT project name>.<CVAT ID>/`) and the annotation cache (`task_annotations/v<cache schema version>/project_<CVAT ID>/`); when several are listed, every command that downloads images or reads or writes the annotation cache keeps all of them filled with the same files, reads the first that has a file and fills the others (`docs/images-and-cache.md`). The publication check keeps every writable folder filled with the dataset's images.
_Russian_: общий каталог кэша
_Avoid_: mirror, local mirror, cache mirror, shared configuration

**Sync root**:
The `s3://bucket/prefix` (or bare prefix within the project bucket) from which `fetch`, `fetch-task` and `s3-sync` take images into the image cache in place of the project's cloud storage location; when none is set, the project's cloud storage bucket and prefix are used.
_Russian_: sync root
_Avoid_: S3 root, bucket path, корень синхронизации

**Ignored prefix**:
The leading part of S3 keys that is stripped when an image is saved locally; the rest of the key keeps its subfolders.
_Russian_: префикс `ignored_prefix`
_Avoid_: strip prefix, base prefix, отбрасываемый префикс

**Current-name directory**:
The image cache directory of a CVAT project named with the project's current CVAT name, `images/<organization>/<current project name>.<CVAT ID>/` in each shared cache folder. A project renamed in CVAT keeps its old directory beside the new one; a sync writes only into the current-name directory.
_Russian_: каталог проекта с текущим именем
_Avoid_: new directory, project mirror

**Syncable project**:
A declared CVAT project the publication check can sync: a CVAT session opened, the server and organization match the snapshot, and the project and its cloud storage were read (`PublicationImageCache.syncable`).
_Russian_: code term, not named in user guides

**Claim**:
A pair of a declared CVAT project and a file name below its current-name directory, naming a file that a sync of that project could create and that the publication check would then use for a row: by the row's S3 key, or by an `image_path` below one of the project's directories. The publication check syncs when a writable shared cache folder lacks a file claimed for a syncable project.
_Russian_: code term, not named in user guides

**Image roots**:
The `images` block of a `dataset.yaml`: local directories (`local_root`) and S3 prefixes (`s3_root`) that hold the dataset's images, as two independent lists. Bundle preparation and `upload-dataset` require every `image_path` to lie under a local root and every filled `s3_image_path` under an S3 root. In a managed `dataset.yaml` every local root must be an absolute path; `dataset init`, `dataset update` and publication fill the list with the image-cache project directories that hold the dataset's images.
_Russian_: блок `images` (`local_root`, `s3_root`); для локальных каталогов — каталоги изображений
_Avoid_: image folders, base paths, корни изображений

### Task creation

**Upload manifest**:
The saved record of one unfinished `upload` (dataset, target project, task name, frame order, server file names and progress checkpoints) that lets an interrupted upload resume without creating a second task.
_Russian_: манифест загрузки
_Avoid_: upload state, upload log, journal

**Upload resume**:
A rerun of the same `upload` with `--resume` that continues from its upload manifest instead of starting over.
_Russian_: возобновление загрузки
_Avoid_: retry, restart

**Upload fingerprint**:
The hash of everything that changes what an `upload` does (frames in order, deleted frames, labels, annotation rows, task name, `upload` settings, `--complete` and `--mark-all-deleted`); it names the upload manifest file, so a resume finds its manifest only when all of these are the same.
_Russian_: fingerprint загрузки
_Avoid_: upload ID, checksum, отпечаток загрузки

### Merge and detection formats

**Merge conflict**:
An image name present in both input CSVs. All annotation rows for that image come from the winning input.
_Russian_: конфликт при объединении

**Negative image**:
A retained training image with no annotated object. In a cveta2 detection CSV it can be represented by a row with `instance_shape=none`, and in a YOLO dataset by an empty label file.
_Russian_: изображение без аннотаций

**Class index**:
The number assigned to a label in a detection export. YOLO and COCO export build the mapping from the input CSV's box labels across all splits. The class registry has its own numbering.
_Russian_: индекс класса

**Split**:
An image's assignment to the training (`train`), validation (`val`) or test (`test`) subset of a dataset.
_Russian_: split
_Avoid_: выборка

### Verification

**Verification profile**:
The rule set `verify` applies to a CSV: `cveta2` or `clearml-yolo`.
_Russian_: профиль проверки
_Avoid_: mode, schema, preset

**Image quarantine**:
Rejection of an entire image group when a malformed record makes its remaining rows unreliable. In the cveta2 profile the group is scoped by image name and task ID when available; bundle preparation and managed publication scope it by image name alone.
_Russian_: quarantine изображения
_Avoid_: отклонение всей группы строк изображения

**Quarantined image**:
An image named in the managed `dataset.csv` that publication leaves out of the cleaned `dataset.csv` because verification rejected its rows. It does not block publication on its own; `report.json` lists it under `changes.quarantined_images`.
_Russian_: изображение на проверку
_Avoid_: broken image, rejected image

**Broken rows**:
Input rows that verification rejects, kept unchanged with their reasons; written to `broken.csv` by the CSV check with `--output-dir` (bundle preparation writes every row of an affected image to `broken-images.csv`).
_Russian_: отклонённые строки (`broken.csv`)
_Avoid_: bad rows, invalid rows, errors

**Verification report**:
The `report.json` that verification writes next to `broken.csv`, and that a prepared bundle keeps.
_Russian_: отчёт проверки (`report.json`)
_Avoid_: log, summary

**Clean CSV**:
The proposed rows after rejected rows are removed and repairs applied (box clipping in the `clearml-yolo` profile; bundle preparation also rewrites aliases to canonical class names); written as `clean.csv` only when cleanup is explicitly accepted.
_Russian_: очищенный CSV (`clean.csv`)
_Avoid_: fixed CSV, valid CSV

**Cleanup acceptance**:
Consent to drop broken rows and apply repairs. Bundle preparation (`verify <directory>`) accepts cleanup by default, and `--no-clean` opts out. The CSV check (`verify <file>`) keeps it opt-in with `--clean`. Without it, a result that needs cleanup is not ready.
_Russian_: подтверждение очистки
_Avoid_: auto-fix

**Blocker**:
A condition that stops a preparation from writing its payload (`ready: false`), listed under `blockers` in `report.json`. In bundle preparation: structural CSV errors, no valid image, needed cleanup with `--no-clean`, a non-excluded class without a bbox, or failure to derive the task manifest; split conditions that publication will enforce later are listed under `pending`.
_Russian_: blocker
_Avoid_: blocking error, fatal issue, блокирующее условие, блокер

### Classes

**Class registry**:
The list of classes served by the class API (`api_url`), each with a number, name, threshold and optional flags (a missing flag reads as false).
_Russian_: реестр классов
_Avoid_: label map, class list, taxonomy

**Class API**:
The HTTP or HTTPS address (`api_url`, `--api-url`) that serves the class registry. A URL with a login or password in it is refused.
_Russian_: API классов
_Avoid_: registry URL, classes endpoint, URL реестра классов

**Class identity**:
A class's registry number (`prod_id`), which stays stable while its name changes; old names are kept as aliases.
_Russian_: номер класса (`prod_id`)
_Avoid_: class ID (CVAT label id), label id

**Canonical class name**:
The current registry name of a class, to which aliases in the CSV are rewritten.
_Russian_: каноническое имя класса
_Avoid_: main name

**Empty class**:
A class marked as excluded from training; a row with it is rejected (`empty_class`) together with every other row of its image.
_Russian_: исключённый класс
_Avoid_: empty label, negative class, background

### Managed datasets

**Managed dataset**:
A dataset whose `dataset.yaml` has `format: cveta2-managed` and lists its ordered sources, ClearML destination (`clearml`), class API (`api_url`) and image roots (`images`). The `cveta2 dataset` subcommands and the Python class `ManagedDataset` fetch, update, check and publish it.
_Russian_: управляемый датасет

**Source**:
One entry of `sources` in a managed `dataset.yaml`: a CVAT project (`--source cvat:ID`, `type: cvat-project`) or one exact S3 CSV object (`--source s3://bucket/key.csv`, `type: s3-csv`). The same project or object can appear only once.
_Russian_: источник
_Avoid_: input, origin

**Source order**:
The order of the `--source` flags, kept in `sources`. It breaks ties between candidates with the same task ID, and `dataset verify` requires the same order in `dataset.yaml` and `snapshot.yaml`.
_Russian_: порядок источников

**Image winner**:
The one candidate that supplies every row of an image in the `dataset.csv` that `dataset init` writes; a candidate is all rows of one image name from one source and one task. The highest task ID wins, then the earlier source; a CSV row without `task_id` counts as task 0, a CVAT task is a candidate only when it was read and is a completed task, and a winning deletion leaves the image out of that file. `dataset update` chooses the winners again: it keeps an image's rows from its input `dataset.csv`, review edits and removal included, while the same winner still wins unchanged, and keeps an image that has no winner now and had none before, such as one added by hand. `docs/commands/dataset.md` gives the full rule.
_Russian_: выбранная разметка изображения
_Avoid_: merge conflict (reserved for `merge`), priority source

**Fetch snapshot**:
The `snapshot.yaml` and `tasks.csv` of a managed directory, read as one: the state of each source at fetch time. `snapshot.yaml` holds, for a CVAT project, its server, organization and ignored task IDs and, for an S3 CSV, its version ID and ETag, as far as S3 returns them, together with the expected parent and the list of extended tables. The task inventory holds the tasks. `dataset update` compares the fetch snapshot with the current sources to decide what to read again and which images keep their reviewed rows.
_Russian_: снимок источников
_Avoid_: task manifest (the `tasks.yaml` of a prepared bundle)

**Snapshot metadata**:
The `snapshot.yaml` of a managed directory, which `dataset init` and `dataset update` generate: the observation time, the expected parent, the observed state of each source and the list of extended tables. It is not edited by hand.
_Russian_: `snapshot.yaml`
_Avoid_: task manifest (the `tasks.yaml` of a prepared bundle)

**Task inventory**:
The generated `tasks.csv` of a managed directory, the task and job records: one row per job of every task seen in a CVAT project source, with the task's status, update time and read outcome (`read`, `ignored` or `no-data`) and the job's type, frame range, stage, state and update time; a task without jobs keeps one row. `docs/dataset-format.md` describes the columns.
_Russian_: `tasks.csv`
_Avoid_: task manifest (the `tasks.yaml` of a prepared bundle), список задач

**Saved classes**:
The `classes.yaml` of a managed directory: one entry per class registry number, with the complete class API record (`api`), the saved registry history (`retired`, `old_names`) and the class expectation `is_empty`. `dataset init` writes an entry for every record of the class registry. `dataset update` is the only other command that reads the class API: it replaces the `api` record of each number and keeps the reviewer's `is_empty`. Verification and publication read only this file, and a published version carries it as reviewed.
_Russian_: `classes.yaml`
_Avoid_: frozen classes (the retired `classes` block of a managed `dataset.yaml`), class map

**Class expectation**:
The `is_empty` field of one entry of the saved classes, owned by the reviewer: `false` requires at least one box of that class in the published dataset, `true` allows none. `dataset init` writes `false` for every registry number, so the reviewer sets `true` for each class that is meant to be absent before the first publication. Nothing computes it from the rows and autofix never changes it.
_Russian_: `is_empty` в `classes.yaml`
_Avoid_: empty class (a class excluded by bundle preparation), class confirmation

**Saved registry history**:
The `retired` flag and `old_names` list of one entry of the saved classes, which `dataset update` writes. A renamed number gets its previous name in `old_names`. A number that leaves the class API is kept with `retired: true` and `is_empty: true`; if the API returns it again, update stops until the reviewer sets `retired: false` or removes the entry. Box labels resolve to a class by the exact current name of an active entry first, then by `old_names` and the last name of retired entries; several matches leave the label ambiguous.
_Russian_: `retired` и `old_names` в `classes.yaml`
_Avoid_: alias list, deleted class

**Class finding**:
A result of checking box labels against the saved classes in verification and publication: `forbidden_class` (a box of an `is_empty: true` class), `ambiguous_class` and `unknown_class` (a label that matches several classes or none) are row findings that send the whole image to `errors.csv`; `missing_class` is a dataset-level finding for an `is_empty: false` class with no valid box left. A forbidden box or a missing class blocks the ClearML version.
_Russian_: `forbidden_class`, `ambiguous_class`, `unknown_class`, `missing_class`
_Avoid_: `class_presence_mismatch` (retired code)

**Managed draft**:
The new directory that `dataset init` or `dataset update` writes: `dataset.yaml`, the fetch snapshot (`snapshot.yaml` and `tasks.csv`), the saved classes `classes.yaml`, `dataset.csv`, the extended tables and, after `dataset update` with at least one known split, the known splits. `dataset update` writes a new draft (by default `./<dataset name>`) and leaves its input directory unchanged.
_Russian_: черновик управляемого датасета
_Avoid_: dataset draft (the `dataset.yaml` of a full fetch)

**Working copy**:
The directory that `dataset get` fills with every file of one finalized ClearML version, chosen by reference (the latest finalized version) or by `--from-version`, plus its bookkeeping under `.cveta2/`. Its files are writable copies; `dataset update` and `dataset publish` accept it, and the checkout receipt gives its expected parent.
_Russian_: рабочая копия
_Avoid_: checkout (in prose), clone, download

**Checkout receipt**:
The file `.cveta2/checkout.yaml` that `dataset get` writes into a working copy: the ClearML version ID, project and dataset name.
_Russian_: `.cveta2/checkout.yaml`
_Avoid_: квитанция версии

**Known splits**:
The file `.cveta2/splits.yaml`, which maps image names to the splits seen in earlier versions and drafts. `dataset get` and `dataset update` write it when at least one split is known, and `dataset update` fills the `split` of a freshly fetched image from it and from the filled `split` cells of the input `dataset.csv`, which take precedence.
_Russian_: `.cveta2/splits.yaml`
_Avoid_: известные split

**Extended tables**:
The `extended/*.csv.tar.gz` archives of a managed directory, each holding one CSV: `obsolete`, `in_progress` and `deleted` always, `raw` with `--raw`, `.tasks/task_<ID>` with `--save-tasks` for each read CVAT task that has rows other than deletion records, and the source archives `extended/sources/source_<N>.csv.tar.gz`. Only CVAT project sources add rows to the archives outside `extended/sources/`, and those archives' header is exactly the standalone fetch columns. A source archive holds what cveta2 read from the source at zero-based position N of `sources`: for a CVAT project every row of each task with outcome `read`, deletion records included; for an S3 CSV every row of the object, with the object's own columns. `dataset init` writes one per source, and `dataset update` writes them again or carries them over when nothing changed; it takes unchanged tasks and S3 objects from them instead of reading them again. A directory whose `snapshot.yaml` lists no source archives stays valid.
_Russian_: архивы `extended/`; архивы источников for `extended/sources/`
_Avoid_: partition outputs (the CSV files of a full fetch), расширенные таблицы

**Expected parent**:
The finalized ClearML version a managed directory builds on: the version ID in the checkout receipt of a working copy, otherwise `expected_parent` in `snapshot.yaml` (`null` after `dataset init`). Publication requires it to be still the latest finalized version of the destination, and the new version becomes its child.
_Russian_: expected parent (`expected_parent`)
_Avoid_: pinned parent, base version, ожидаемая родительская версия

**Local check**:
`dataset verify` without `--for-publish`, which suits a working copy or a publication preview. It reads only the files of the managed directory and fails on a missing or broken file or archive, different sources in `dataset.yaml` and `snapshot.yaml`, a class finding against the saved classes, or an error in `dataset.csv` such as an empty `split`.
_Russian_: локальная проверка

**Publication check**:
`dataset verify --for-publish`, which checks the current files of a managed directory against the expected parent, saved classes and image headers, and writes the review directory. The check syncs the image caches of its declared CVAT projects into shared cache folders when a writable shared cache folder lacks an image of the dataset or an image can only be resolved with the S3 listing; otherwise it makes no S3 request. `dataset publish` runs the same check before it creates a version.
_Russian_: проверка перед публикацией
_Avoid_: dry run, pre-flight

**Review directory**:
The directory that `dataset verify --for-publish` writes: `--output`, or by default `<directory>-review` next to the managed directory. It holds `report.json`, the review CSV `errors.csv` and, when nothing blocks publication, the publication preview; a rerun replaces it.
_Russian_: каталог проверки
_Avoid_: output directory, report folder

**Publication preview**:
The `preview/` subdirectory of a review directory: the exact files a publication would upload, with the cleaned `dataset.csv` and `dataset.yaml`, `classes.yaml`, `snapshot.yaml` and `tasks.csv` as they are in the managed directory, with image roots filled in `dataset.yaml`. `dataset publish` builds its own preview again and does not read this one.
_Russian_: предпросмотр публикации
_Avoid_: staging, dry run

**Review CSV**:
The `errors.csv` that `dataset verify --for-publish` writes into the review directory and `dataset publish` into the managed directory: every bbox inside the frame of each image with a placed error finding, plus `issue_state=new` and `issue_text` on the bbox row of each finding or, when no bbox row matches, on an added row that places the finding on the image. `cveta2 upload` turns those rows into CVAT issues; a finding that cannot be placed is listed in `report.json` under `unplaced_review_findings`.
_Russian_: `errors.csv`
_Avoid_: broken rows (`broken.csv` of `verify`), error log, CSV для проверки in prose (the CLI prints it as a label)

**Pending publication record**:
The file `.cveta2/publication-pending.json` that `dataset publish` writes before it asks ClearML to create a version: destination, expected parent, the SHA-256 of each file and, once ClearML returns it, the new version ID. A rerun checks that version instead of creating another and finishes it when it is not finalized and the files still match the recorded SHA-256 values, stops when the ID was never recorded, and removes the file after success.
_Russian_: `.cveta2/publication-pending.json`
_Avoid_: lock, journal, запись о незавершённой публикации

### Preparation and publication

**Prepared bundle**:
A preparation directory containing source evidence and diagnostics. When preparation succeeds it also contains the editable publication payload: `dataset.csv`, `dataset.yaml` and `tasks.yaml`. See `docs/dataset-format.md` for the bundle contents.
_Russian_: подготовленный датасет
_Avoid_: prepared set, release candidate, package

**Bundle preparation**:
Preparation of a prepared bundle from a full fetch directory with `verify <directory>`, taking the destination, class API, excluded classes and image roots from flags, the dataset draft and the parent dataset, with cleanup accepted by default; published with `upload-dataset`.
_Russian_: подготовка каталога
_Avoid_: standalone preparation, ad hoc preparation

**Task manifest**:
The `tasks.yaml` of a prepared bundle: the task IDs included in the clean annotations and the completed tasks fully superseded by newer ones.
_Russian_: список задач датасета (`tasks.yaml`)
_Avoid_: task list file, fetch snapshot, task inventory (the `tasks.csv` of a managed directory)

**Pending split**:
An image assignment that still needs a split before publication. Bundle preparation can write a payload while the assignment is pending; in a managed dataset an empty `split` cell is pending and blocks the publication preview.
_Russian_: незаполненный split

**Stable split**:
An image’s published split, carried into later versions unless the user explicitly resplits it. Bundle preparation identifies the image by name; in a managed dataset `dataset update` takes it from the filled `split` cells of its input `dataset.csv` and from the known splits, and publication refuses a changed published split without `--force-resplit`.
_Russian_: стабильный split
_Avoid_: random split, rebalancing, split policy

**Parent dataset**:
The latest finalized ClearML version under the same project and dataset name, which a new preparation builds on and which must not change before publication.
_Russian_: родительский датасет
_Avoid_: base dataset, previous version (in prose)

**Publication**:
The upload of a prepared bundle with `upload-dataset`, or of a managed directory with `dataset publish`, as a new finalized ClearML dataset version. `upload-dataset` validates the directory’s current files and publishes four files. If a parent dataset exists, the new version is its child.
_Russian_: публикация
_Avoid_: release, push, upload (reserved for CVAT task creation)
