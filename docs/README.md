# Документация cveta2

## С чего начать

- [README](../README.md) — что такое cveta2, установка, быстрый старт.
- [Сценарии работы](workflows.md) — первая выгрузка, обновление датасета, предразметка, публикация ([publication](../GLOSSARY.md)) в ClearML.
- [Конфигурация](configuration.md) — личная ([personal configuration](../GLOSSARY.md)) и общая ([global configuration](../GLOSSARY.md)) конфигурация в YAML, переменные окружения, неинтерактивный режим.

## Команды

Настройка:

- [setup](commands/setup.md) — логин и пароль CVAT, подключение общей конфигурации, кэш изображений и аннотаций ([image cache](../GLOSSARY.md), [annotation cache](../GLOSSARY.md)), настройки публикации ([publication settings](../GLOSSARY.md)). Если общая конфигурация задаёт [общие каталоги кэша](images-and-cache.md#общие-каталоги-кэша), личные пути кэша не задаются.
- [doctor](commands/doctor.md) — проверка конфигурации, ключей S3, подключения ClearML и прав на кэш.

Выгрузка из CVAT:

- [fetch](commands/fetch.md) — полная выгрузка ([full fetch](../GLOSSARY.md)) проекта в четыре CSV-файла.
- [fetch-task](commands/fetch-task.md) — выгрузка задач ([task fetch](../GLOSSARY.md)): только выбранные задачи (task).
- [whats-new](commands/whats-new.md) — завершённые задачи ([completed task](../GLOSSARY.md)), которых нет в прошлой выгрузке.
- [s3-sync](commands/s3-sync.md) — скачать в кэш изображений все файлы S3-хранилища проекта или только его корня синхронизации ([sync root](../GLOSSARY.md)), если он задан.

Работа с CSV:

- [merge](commands/merge.md) — объединить старый и новый датасет с сохранением [split](../GLOSSARY.md).
- [convert](commands/convert.md) — CSV в YOLO и COCO, YOLO в CSV.

Изменения в CVAT:

- [upload](commands/upload.md) — создать задачу из CSV.
- [labels](commands/labels.md) — посмотреть и изменить метки проекта ([project label](../GLOSSARY.md)).
- [ignore](commands/ignore.md) — список игнорируемых задач ([ignore list](../GLOSSARY.md)): их выгрузка пропускает.
- [task](commands/task.md) — пометить кадры ([frame](../GLOSSARY.md)) удалёнными, удалить аннотации метки или задачу, сменить stage и state.

Проверка и публикация в ClearML:

- [verify](commands/verify.md) — проверка CSV и подготовка каталога ([bundle preparation](../GLOSSARY.md)) выгрузки: подготовленный датасет ([prepared bundle](../GLOSSARY.md)).
- [upload-dataset](commands/upload-dataset.md) — публикация датасета, подготовленного `verify <каталог>`.
- [dataset](commands/dataset.md) — управляемые датасеты ([managed dataset](../GLOSSARY.md)): список, описание и версии, выгрузка, подготовка, замечания, публикация, сравнение двух датасетов.

## Справочник

- [Архитектурные решения продукта](adr/) — решения о поведении команд и Python API; ссылки на код в них закреплены на ревизии `8bf1e29`.
  - [0001. Validate the current files at publication](adr/0001-validate-current-files-no-hash-lock.md)
  - [0002. Preserve the user’s published split for each image](adr/0002-the-split-belongs-to-the-user.md)
  - [0003. Limit local overrides to publication settings](adr/0003-local-overrides-are-opt-in-and-publication-only.md)
  - [0004. Identify invalid input by location and refuse ambiguous URL credentials](adr/0004-error-texts-never-echo-input-values.md)
  - [0005. Keep personal credentials and cache paths separate from team project definitions](adr/0005-configuration-and-project-selection.md)
  - [0006. Use completed CVAT results to decide which image annotations are current](adr/0006-fetch-and-partition.md)
  - [0007. Use separate identities for annotation reuse and image transfers](adr/0007-image-and-annotation-caches.md)
  - [0008. Make CVAT task creation resumable and scope edits to the selected CVAT entity](adr/0008-cvat-task-creation-and-edits.md)
  - [0009. Merge whole images and convert detection coordinates at format boundaries](adr/0009-csv-merge-and-detection-formats.md)
  - [0010. Keep verification evidence alongside an editable publication payload](adr/0010-verification-and-bundle-publication.md)
  - [0011. Carry source evidence and image identity through a managed lineage](adr/0011-managed-lineage-and-feedback.md)
  - [0012. Keep a noninteractive Python API behind stable public names](adr/0012-public-python-and-cli-boundaries.md)
- [Формат данных](dataset-format.md) — столбцы CSV, файлы полной выгрузки ([partition outputs](../GLOSSARY.md)), каталог подготовленного датасета.
- [Управляемый датасет: полный цикл и файлы](managed-dataset-flow.md) — десять шагов от записи в общей конфигурации до второй версии в ClearML; каталоги и файлы, которые читает и пишет каждый шаг.
- [Кэш изображений и аннотаций](images-and-cache.md) — кэш изображений, кэш аннотаций (локально и в S3), общие каталоги кэша команды ([shared cache folder](../GLOSSARY.md)), манифест загрузки ([upload manifest](../GLOSSARY.md)).
- [Python API](python-api.md) — `Connection`, `CvatClient`, исключения, функции без отдельной команды.
- [Глоссарий продукта](../GLOSSARY.md) — термины разметки, подготовки и публикации датасетов с русскими названиями.
