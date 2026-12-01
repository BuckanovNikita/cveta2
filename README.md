# cveta2

cveta2 выгружает разметку CVAT в CSV, собирает изображения из S3 в общие каталоги кэша ([Shared cache folder](GLOSSARY.md#images-and-caches)) и переводит датасет в YOLO или COCO. Из CSV можно создать задачу CVAT для повторной разметки. Из выгрузки можно подготовить и опубликовать версию датасета в ClearML. Управляемый датасет ([Managed dataset](GLOSSARY.md#managed-datasets)) собирает разметку из нескольких проектов CVAT и CSV в S3 и публикует её версиями.

## Установка

Нужен Python 3.12 или 3.13 и доступ на чтение к Git-репозиторию cveta2. Зависимость `detection-dataset-contract` ставится из своего Git-репозитория на GitHub по HTTPS, поэтому нужен и доступ к GitHub.

Чтобы поставить команду `cveta2` в отдельное окружение, выполните:

```bash
uv tool install --python 3.12 'git+ssh://git@<host>/<org>/cveta2@vX.Y.Z'
```

Подставьте адрес репозитория и тег версии вида `vX.Y.Z`.

Чтобы вызывать cveta2 из Python, добавьте тот же пакет в свой проект:

```bash
uv add 'git+ssh://git@<host>/<org>/cveta2@vX.Y.Z'
```

## Первая выгрузка

Попросите путь к общей конфигурации ([Global configuration](GLOSSARY.md#configuration)) у того, кто её ведёт. В этом файле записаны сервер CVAT, организация, общие каталоги кэша и описания проектов ([Project definition](GLOSSARY.md#configuration)). Подключите диски с общими каталогами кэша.

Затем выполните в терминале:

```bash
cveta2 setup
cveta2 fetch -p "Retail shelves" -o output/
```

Мастер `cveta2 setup` спрашивает путь к общему файлу, логин и пароль CVAT. Он проверяет вход в CVAT и каждый каталог из `cache_folders`. Для сохранения достаточно одного каталога, в котором можно создать, прочитать и удалить файл. Мастер записывает личную конфигурацию ([Personal configuration](GLOSSARY.md#configuration)) по умолчанию в `~/.config/cveta2/config.yaml`. Подробнее — [cveta2 setup](docs/commands/setup.md).

`cveta2 fetch` пишет в `output/` четыре CSV. Для обучения нужен `dataset.csv`: в нём актуальная разметка завершённых задач ([Completed task](GLOSSARY.md#fetch-and-partition)). В `obsolete.csv`, `in_progress.csv` и `deleted.csv` лежат устаревшие аннотации ([Obsolete](GLOSSARY.md#fetch-and-partition)), строки в работе ([In progress](GLOSSARY.md#fetch-and-partition)) и удалённые изображения ([Deleted image](GLOSSARY.md#fetch-and-partition)). Правила описаны в [формате данных](docs/dataset-format.md#файлы-полной-выгрузки). Рядом команда пишет черновик `dataset.yaml` ([Dataset draft](GLOSSARY.md#fetch-and-partition)). В нём записаны пути к изображениям. Если в общем файле заданы настройки публикации проекта ([Publication settings](GLOSSARY.md#configuration)), черновик `dataset.yaml` содержит и их. Изображения она сохраняет в общие каталоги кэша. Столбец `split` ([Split](GLOSSARY.md#merge-and-detection-formats)) в `dataset.csv` пустой: назначьте его сами перед обучением. Пример есть в [сценариях работы](docs/workflows.md#1-первая-выгрузка-и-данные-для-обучения).

Если у вас остался личный файл прежней версии cveta2, `cveta2 fetch` останавливается с сообщением `Personal configuration needs an upgrade. Run cveta2 setup.`. Так же останавливаются другие команды, которые читают конфигурацию. Запустите тот же мастер. Он переведёт файл в новый формат и сохранит исходный файл в резервную копию. Порядок действий описан в [сценарии обновления](docs/workflows.md#5-обновление-со-старой-версии-cveta2). Если общего файла ещё нет, подготовьте его по [примеру](docs/configuration.md#пример-общего-файла) и заранее создайте общие каталоги кэша.

## Какие команды для какой задачи

Схема группирует команды по задачам. Стрелка показывает обычный следующий шаг.

```mermaid
flowchart TD
    SU["setup:<br/>подключить общую конфигурацию"] --> FE["fetch:<br/>выгрузить проект в четыре CSV"]
    SU --> FT["fetch-task:<br/>выгрузить выбранные задачи"]
    SU --> DI["dataset init:<br/>выгрузить источники в черновик"]
    FE --> CO["convert:<br/>YOLO или COCO для обучения"]
    FT --> CO
    FE --> VE["verify каталога:<br/>подготовить датасет"]
    VE --> UD["upload-dataset:<br/>опубликовать в ClearML"]
    CO -- "from-yolo" --> UP["upload:<br/>создать задачу в CVAT из CSV"]
    DI --> DV["dataset verify for-publish:<br/>проверить перед публикацией"]
    DV -- "errors.csv" --> UP
    DV --> DP["dataset publish:<br/>новая версия в ClearML"]
    DP --> DG["dataset get:<br/>рабочая копия версии"]
    DG --> DU["dataset update:<br/>черновик следующей версии"]
    DU --> DV
    MT["Обслуживание:<br/>s3-sync, doctor, ignore, labels,<br/>task, merge, whats-new"]
```

`dataset init` выгружает источники ([Source](GLOSSARY.md#managed-datasets)) в черновик управляемого датасета ([Managed draft](GLOSSARY.md#managed-datasets)). `dataset update` пишет новый черновик и не меняет входной каталог. `dataset get` скачивает рабочую копию ([Working copy](GLOSSARY.md#managed-datasets)) финализированной версии ClearML.

Полный список команд показывает `cveta2 --help`.

## Где искать подробности

| Задача | Страница |
| --- | --- |
| Обучить модель на выгрузке, обновить датасет с сохранением split, вернуть предразметку в CVAT, опубликовать выгрузку, перейти со старой версии cveta2 | [Сценарии работы](docs/workflows.md) |
| Собрать управляемый датасет из нескольких источников, опубликовать первую и следующую версию, проверить разметку через CVAT | [Управляемый датасет](docs/managed-workflow.md) |
| Узнать флаги, файлы и ошибки подкоманд `cveta2 dataset` | [cveta2 dataset](docs/commands/dataset.md) |
| Настроить общий и личный файл, переменные окружения, работу без терминала | [Конфигурация](docs/configuration.md) |
| Понять, где лежат изображения и кэш аннотаций ([Annotation cache](GLOSSARY.md#images-and-caches)), проверить общие каталоги кэша | [Кэш изображений и аннотаций](docs/images-and-cache.md) |
| Прочитать CSV, черновик `dataset.yaml` или файлы подготовленного датасета ([Prepared bundle](GLOSSARY.md#preparation-and-publication)) и управляемого датасета | [Формат данных](docs/dataset-format.md) |
| Вызвать операции из Python, переиспользовать клиент, обработать исключение | [Python API](docs/python-api.md) |
| Уточнить термин CVAT или cveta2 | [Глоссарий](GLOSSARY.md) |

У каждой команды есть своя страница с примерами, результатом и разбором ошибок:

| Команда | Что делает |
| --- | --- |
| [setup](docs/commands/setup.md) | Подключает личную конфигурацию к общей и проверяет доступ. |
| [doctor](docs/commands/doctor.md) | Проверяет конфигурацию, ключи S3, ClearML и права в кэше. |
| [fetch](docs/commands/fetch.md) | Выгружает все задачи проекта, кроме игнорируемых, в четыре CSV. |
| [fetch-task](docs/commands/fetch-task.md) | Выгружает выбранные задачи в `dataset.csv` и `deleted.csv`. |
| [s3-sync](docs/commands/s3-sync.md) | Копирует изображения проекта из S3 в общие каталоги кэша. |
| [whats-new](docs/commands/whats-new.md) | Показывает задачи со статусом `completed`, которых нет в выгрузке. |
| [merge](docs/commands/merge.md) | Объединяет два CSV датасета. |
| [convert](docs/commands/convert.md) | Переводит CSV в YOLO или COCO и YOLO в CSV. |
| [upload](docs/commands/upload.md) | Создаёт задачу CVAT из CSV. |
| [labels](docs/commands/labels.md) | Показывает и меняет метки проекта ([Project label](GLOSSARY.md#cvat-annotations)). |
| [task](docs/commands/task.md) | Меняет задачу: удалённые кадры ([Frame](GLOSSARY.md#cvat-annotations)), фигуры ([Shape](GLOSSARY.md#cvat-annotations)) метки, статус, удаление. |
| [ignore](docs/commands/ignore.md) | Ведёт список игнорируемых задач ([Ignore list](GLOSSARY.md#fetch-and-partition)). |
| [verify](docs/commands/verify.md) | Проверяет CSV или готовит каталог выгрузки к публикации. |
| [upload-dataset](docs/commands/upload-dataset.md) | Публикует подготовленный датасет в ClearML. |
| [dataset](docs/commands/dataset.md) | Ведёт управляемый датасет: `init`, `get`, `update`, `verify`, `publish`. |
