# cveta2

cveta2 выгружает разметку CVAT в CSV, собирает изображения из S3 в [общие каталоги кэша](GLOSSARY.md#images-and-caches) и переводит датасет в YOLO или COCO. Из CSV можно создать задачу CVAT для повторной разметки, а из выгрузки — подготовить и опубликовать версию датасета в ClearML. [Управляемый датасет](GLOSSARY.md#managed-datasets) собирает разметку из нескольких проектов CVAT и CSV в S3 и публикует её версиями.

## Установка

Нужен Python 3.12 или 3.13. Пакет лежит на [PyPI](https://pypi.org/project/cveta2/), добавьте его в свой проект:

```bash
uv add cveta2
```

Без uv подойдёт `pip install cveta2`. В окружении проекта появляются и команда `cveta2`, и Python API. Обновить пакет до свежей версии можно командой `uv sync --upgrade-package cveta2`.

Если cveta2 уже стоит из Git-репозитория, сначала уберите эту запись командой `uv remove cveta2`, затем добавьте пакет заново.

## Первая выгрузка

Попросите путь к файлу [общей конфигурации](GLOSSARY.md#configuration) у того, кто её ведёт: в этом файле записаны сервер CVAT, организация, общие каталоги кэша и [описания проектов](GLOSSARY.md#configuration). Подключите диски с общими каталогами кэша и запустите в терминале:

```bash
cveta2 setup
cveta2 fetch -p "Retail shelves" -o output/
```

Мастер `cveta2 setup` спрашивает путь к общему файлу, логин и пароль CVAT, затем проверяет вход в CVAT и каждый каталог из `cache_folders`. Чтобы сохранить настройки, хватит одного каталога, в котором можно создать, прочитать и удалить файл. [Личную конфигурацию](GLOSSARY.md#configuration) мастер записывает по умолчанию в `~/.config/cveta2/config.yaml`. Подробнее — в [cveta2 setup](docs/commands/setup.md).

`cveta2 fetch` пишет в `output/` четыре CSV. Для обучения нужен `dataset.csv` с актуальной разметкой [завершённых задач](GLOSSARY.md#fetch-and-partition), а в `obsolete.csv`, `in_progress.csv` и `deleted.csv` лежат [устаревшие аннотации](GLOSSARY.md#fetch-and-partition), строки [в работе](GLOSSARY.md#fetch-and-partition) и [удалённые изображения](GLOSSARY.md#fetch-and-partition) (правила разбиения — в [формате данных](docs/dataset-format.md#файлы-полной-выгрузки)). Рядом команда кладёт [черновик `dataset.yaml`](GLOSSARY.md#fetch-and-partition) с путями к изображениям, а если в общем файле заданы [настройки публикации](GLOSSARY.md#configuration) проекта, то и с ними. Сами изображения попадают в общие каталоги кэша. Столбец `split` в `dataset.csv` пустой: [split](GLOSSARY.md#merge-and-detection-formats) назначьте сами перед обучением, пример есть в [сценариях работы](docs/workflows.md#1-первая-выгрузка-и-данные-для-обучения).

По умолчанию `cveta2 fetch` ещё и меняет job в CVAT. Если все job задачи в state `completed`, но ещё стоят на stage `annotation`, команда [принимает её готовую разметку](docs/commands/fetch.md#принятие-готовой-разметки): переводит job на stage `acceptance`, и обратно их не возвращает. Чтобы только прочитать проект, добавьте `--no-skip-validation`.

Если у вас остался личный файл прежней версии cveta2, `cveta2 fetch` и другие команды, которые читают конфигурацию, останавливаются с сообщением `Personal configuration needs an upgrade. Run cveta2 setup.` Запустите тот же мастер: он переведёт файл в новый формат, а исходный сохранит в резервную копию. Порядок действий — в [сценарии обновления](docs/workflows.md#5-обновление-со-старой-версии-cveta2). Если общего файла ещё нет, подготовьте его по [примеру](docs/configuration.md#пример-общего-файла) и заранее создайте общие каталоги кэша.

## Какие команды для какой задачи

Команды сгруппированы по задачам, стрелка ведёт к обычному следующему шагу.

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

`dataset init` выгружает [источники](GLOSSARY.md#managed-datasets) в [черновик управляемого датасета](GLOSSARY.md#managed-datasets). `dataset update` пишет новый черновик, не меняя входной каталог, а `dataset get` скачивает [рабочую копию](GLOSSARY.md#managed-datasets) финализированной версии ClearML.

Полный список команд показывает `cveta2 --help`.

## Где искать подробности

| Задача | Страница |
| --- | --- |
| Обучить модель на выгрузке, обновить датасет с сохранением split, вернуть предразметку в CVAT, опубликовать выгрузку, перейти со старой версии cveta2 | [Сценарии работы](docs/workflows.md) |
| Собрать управляемый датасет из нескольких источников, опубликовать первую и следующую версию, проверить разметку через CVAT | [Управляемый датасет](docs/managed-workflow.md) |
| Узнать флаги, файлы и ошибки подкоманд `cveta2 dataset` | [cveta2 dataset](docs/commands/dataset.md) |
| Настроить общий и личный файл, переменные окружения, работу без терминала | [Конфигурация](docs/configuration.md) |
| Понять, где лежат изображения и [кэш аннотаций](GLOSSARY.md#images-and-caches), проверить общие каталоги кэша | [Кэш изображений и аннотаций](docs/images-and-cache.md) |
| Прочитать CSV, черновик `dataset.yaml` или файлы [подготовленного датасета](GLOSSARY.md#preparation-and-publication) и управляемого датасета | [Формат данных](docs/dataset-format.md) |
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
| [labels](docs/commands/labels.md) | Показывает и меняет [метки проекта](GLOSSARY.md#cvat-annotations). |
| [task](docs/commands/task.md) | Меняет задачу: удалённые [кадры](GLOSSARY.md#cvat-annotations), [shape](GLOSSARY.md#cvat-annotations) одной метки, статус, удаление. |
| [ignore](docs/commands/ignore.md) | Ведёт [список игнорируемых задач](GLOSSARY.md#fetch-and-partition). |
| [verify](docs/commands/verify.md) | Проверяет CSV или готовит каталог выгрузки к публикации. |
| [upload-dataset](docs/commands/upload-dataset.md) | Публикует подготовленный датасет в ClearML. |
| [dataset](docs/commands/dataset.md) | Ведёт управляемый датасет: `init`, `get`, `update`, `verify`, `publish`. |
