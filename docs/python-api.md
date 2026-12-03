# Python API

Пакет `cveta2` можно вызывать из Python вместо командной строки: у команд для работы с данными есть функции с тем же поведением. Сигнатура, исключения и пример каждой такой функции приведены в разделе «Из Python» на странице её команды, а здесь собрано то, у чего своей команды нет: подключение к CVAT, класс `CvatClient`, исключения, типы данных, функции без команды и общие части класса `ManagedDataset`.

Публичные имена импортируйте из `cveta2`, их список лежит в `cveta2.__all__`. CVAT SDK, ClearML и pandas загружаются при первом обращении к имени, которому они нужны.

## Где описана каждая функция

| Команда | Функции и классы | Где описаны |
| --- | --- | --- |
| `cveta2 fetch` | `fetch` | [fetch.md](commands/fetch.md#из-python) |
| `cveta2 fetch-task` | `fetch_task` | [fetch-task.md](commands/fetch-task.md#из-python) |
| `cveta2 s3-sync` | `s3_sync` | [s3-sync.md](commands/s3-sync.md#из-python) |
| `cveta2 upload` | `upload`, `UploadResult` | [upload.md](commands/upload.md#из-python) |
| `cveta2 merge` | `merge` | [merge.md](commands/merge.md#из-python) |
| `cveta2 ignore` | `ignore`, `IgnoredTask` | [ignore.md](commands/ignore.md#из-python) |
| `cveta2 labels` | `get_labels`, `update_labels` | [labels.md](commands/labels.md#из-python) |
| `cveta2 task` | `task_mark_deleted`, `task_drop_label`, `task_delete`, `task_set_status` | [task.md](commands/task.md#из-python) |
| `cveta2 convert` | `convert_to_yolo`, `convert_to_coco`, `convert_from_yolo` | [convert.md](commands/convert.md#из-python) |
| `cveta2 whats-new` | `whats_new`, `WhatsNewResult` | [whats-new.md](commands/whats-new.md#из-python) |
| `cveta2 verify` | `verify`, `verify_dataframe`, `prepare_dataset`, `PrepareOptions`, `PreparedDataset`, `MissingDecisions` | [verify.md](commands/verify.md#из-python) |
| `cveta2 upload-dataset` | `upload_dataset`, `Publication` | [upload-dataset.md](commands/upload-dataset.md#из-python) |
| `cveta2 dataset` | `ManagedDataset` | [dataset.md](commands/dataset.md) и раздел [Управляемый датасет](#управляемый-датасет) ниже |

У `cveta2 setup` и `cveta2 doctor` функций нет. Личный файл создаёт и обновляет только мастер `cveta2 setup`.

## Подключение к CVAT

Каждая функция `cveta2`, которая обращается к CVAT, принимает необязательный аргумент `connection=` типа `cveta2.Connection`. У методов `ManagedDataset` такого аргумента нет: они подключаются к CVAT по конфигурации, как команды.

### Connection

`Connection` — неизменяемый dataclass, все поля которого необязательны. Пароль в `repr()` не попадает.

| Поле | Тип | Что задаёт |
| --- | --- | --- |
| `host` | `str \| None` | Адрес CVAT, например `https://cvat.example`. Нужен, только если [общая конфигурация](../GLOSSARY.md#configuration) не выбрана. |
| `username` | `str \| None` | Логин CVAT. |
| `password` | `str \| None` | Пароль CVAT. |
| `organization` | `str \| None` | Организация CVAT, например `example-org`. Пустая строка `""` выбирает личное пространство. |
| `config_path` | `Path \| None` | Путь к личному файлу вместо `CVETA2_CONFIG` и пути по умолчанию. |
| `client` | `CvatClient \| None` | Открытый клиент: функция работает через него и нового соединения не открывает. |

### Откуда берутся настройки

Функции читают те же файлы и переменные окружения, что и команды; как выбираются файлы, описано в [руководстве по конфигурации](configuration.md#где-cveta2-ищет-файлы). Для Python важно следующее:

- Адрес CVAT и организация берутся из общей конфигурации. Общий файл выбирается через `CVETA2_GLOBAL_CONFIG` или ключ `global_config` [личной конфигурации](../GLOSSARY.md#configuration), а поля для него у `Connection` нет.
- Если общий файл выбран, `Connection` не может его переопределить: другой `host` даёт `Cveta2Error` с текстом `Explicit host cannot override shared CVAT identity` (косая черта в конце адреса отличием не считается).
- Другая `organization` даёт `Cveta2Error` с текстом `Explicit organization cannot override shared CVAT identity`. Если в общем файле организация задана, это относится и к `organization=""`.
- Если общий файл не выбран, передайте адрес в `Connection(host=…)`, иначе функция выбросит `MissingHostError` с текстом `Хост CVAT не настроен. Передайте host= или задайте cvat.host в конфигурации.`
- Логин и пароль берутся сначала из `Connection`, затем из непустых `CVAT_USERNAME` и `CVAT_PASSWORD`, затем из личного файла. Значения из личного файла подходят только к серверу общего файла из `global_config`: если выбран общий файл с другим адресом CVAT, функция их не использует. Если логина и пароля нет нигде, функция выбрасывает `MissingCredentialsError` с текстом `Учётные данные CVAT не настроены. Задайте CVAT_USERNAME и CVAT_PASSWORD или запустите cveta2 setup.`

Если личный файл остался в прежнем формате, функция выбрасывает исключение (подкласс `Cveta2Error`) с текстом `Personal configuration needs an upgrade. Run cveta2 setup.` и сам файл не меняет. Запустите `cveta2 setup` в терминале, см. [cveta2 setup](commands/setup.md#обновление-личного-файла-прежней-версии).

Функции не меняют содержимое личного файла, но если файл с паролем принадлежит вам и доступен группе или другим пользователям, функция ставит ему права `0600` и пишет предупреждение `Права файла с паролем <путь> ограничены до 0600.`

### Пример: подключённая общая конфигурация

Пример рассчитан на общий файл с ключом `cache_folders`: изображения попадают в [общие каталоги кэша](../GLOSSARY.md#images-and-caches). Если ключа нет, передайте `images_dir=` или `download_images=False`.

```python
import cveta2

result = cveta2.fetch("Retail shelves", "output/fetch")
print(len(result.dataset), len(result.obsolete), len(result.in_progress))
```

Как и команда `cveta2 fetch`, функция кладёт рядом с CSV [черновик `dataset.yaml`](../GLOSSARY.md#fetch-and-partition) с [настройками публикации](../GLOSSARY.md#configuration) проекта из общего файла. Предупреждения о пробелах в черновике `dataset.yaml` и о покрытии классов уходят в журнал и исключений не вызывают. По умолчанию вызов, как и команда, меняет job в CVAT: он [принимает готовую разметку](commands/fetch.md#принятие-готовой-разметки), а с `skip_validation=False` только читает проект. Подробнее — в [fetch.md](commands/fetch.md).

### Пример: один клиент на несколько вызовов

Без `client` каждая функция открывает своё соединение с CVAT и закрывает его в конце. Чтобы не входить в CVAT при каждом вызове, откройте `CvatClient` сами и передайте его через `Connection(client=...)`:

```python
import cveta2

cfg = cveta2.CvatConfig.load()
with cveta2.CvatClient(cfg) as client:
    conn = cveta2.Connection(client=client)
    project_id = client.resolve_project_id("Retail shelves")
    labels = cveta2.get_labels(project_id, connection=conn)
    rows = cveta2.fetch_task([15], "output/task", download_images=False, connection=conn)
    news = cveta2.whats_new(project_id, "output/fetch/dataset.csv", connection=conn)
```

Переданный клиент функция не открывает и не закрывает: он должен быть уже открыт (`with CvatClient(...) as client:`) или создан с `api=`, иначе функция выбрасывает `Cveta2Error`:

```text
Переданный client не готов к работе: войдите в его контекст (with CvatClient(cfg) as client: ...) или создайте его с фейковым api=.
```

Если общий файл выбран, адрес клиента и его текущая организация должны совпадать с общим файлом, иначе функция выбрасывает `Cveta2Error` с текстом `Injected client conflicts with shared CVAT identity`. Проект с префиксом `ORG/` или `/` переключает текущую организацию клиента и назад её не возвращает, так что следующий вызов с этим клиентом остановится на этой ошибке. Возвращайте организацию сами: `client.set_organization(client.default_organization)`.

`config_path` из того же `Connection` по-прежнему выбирает личный файл. Через него функция находит общую конфигурацию: общие каталоги кэша, [список игнорируемых задач](../GLOSSARY.md#fetch-and-partition) и [описания проектов](../GLOSSARY.md#configuration).

### Как указать проект

Аргумент `project` во всех функциях принимает ID (`123`), имя (`"Retail shelves"`) или `"ORG/PROJECT"`. Префикс `ORG/` переключает организацию сессии, а `"/PROJECT"` выбирает личное пространство. Если соединение открыла сама функция, переключение действует только в этом вызове, а клиент, переданный через `Connection(client=…)`, так и остаётся в этой организации (см. выше). Имя сравнивается без учёта регистра. Если проекта с таким именем нет, функция выбрасывает `ProjectNotFoundError`, а если имя совпадает у нескольких проектов — `Cveta2Error` с текстом `Имя проекта 'Retail shelves' неоднозначно: id=[123, 456]. Укажите числовой ID проекта.`

## API никогда не спрашивает

Функции пакета ничего не спрашивают в терминале: там, где команде CLI нужен ответ пользователя, в Python его заменяет аргумент или исключение.

| Что спрашивает CLI | Что происходит в Python |
| --- | --- |
| Логин и пароль | `MissingCredentialsError`. |
| Каталог для изображений | Аргумент `images_dir=` или `download_images=False`. С [общими каталогами кэша](#общие-каталоги-кэша) аргумент не нужен: изображения попадают в них. Без `images_dir=`, `download_images=False` и общих каталогов кэша функция выбрасывает `Cveta2Error`. |
| Проект или задачи из списка | Аргументы `project` и `tasks`. Не найден проект: `ProjectNotFoundError`. Не найдена задача: `TaskNotFoundError`. `fetch_task` без `project` определяет проект по первому числовому ID задачи, а если числовых ID нет, выбрасывает `Cveta2Error`. |
| Решения при [подготовке каталога](../GLOSSARY.md#preparation-and-publication): проект ClearML, имя датасета, API классов, каталоги изображений | Поля `PrepareOptions` или черновик `dataset.yaml` из `fetch`. Если решения не хватает, функция выбрасывает `MissingDecisions`. См. [verify.md](commands/verify.md#из-python). |
| Подтверждение удаления [меток проекта](../GLOSSARY.md#cvat-annotations), [shape](../GLOSSARY.md#cvat-annotations) или задачи | Подтверждения нет: `update_labels(delete=...)`, `task_drop_label`, `task_delete` и методы `CvatClient` сразу выполняют действие. |

`InteractiveModeRequiredError` выбрасывает только CLI: так бывает, когда команде нужен ответ, а интерактивный режим выключен (`CVETA2_NO_INTERACTIVE=true`) или стандартный ввод — не терминал.

Функции пишут журнал и полосы прогресса в stderr.

## Общие каталоги кэша

Если общая конфигурация задаёт общие каталоги кэша (ключ `cache_folders`), функции работают с ними так же, как команды. Раскладка каталогов и правила доступности — в [images-and-cache.md](images-and-cache.md#общие-каталоги-кэша).

| Функция | Как она использует общие каталоги кэша |
| --- | --- |
| `fetch`, `fetch_task` | Без `images_dir` изображения попадают в каталог проекта `<каталог>/images/<организация>/<имя проекта>.<ID>/` каждого общего каталога кэша, доступного для записи. `images_dir=` заменяет общие каталоги на один вызов. Записи [кэша аннотаций](../GLOSSARY.md#images-and-caches) хранятся в общих каталогах. |
| `s3_sync(project, target_dir=None, *, root=None, connection=None)` | Без `target_dir` файлы попадают в каталог проекта каждого общего каталога кэша, доступного для записи, а с `target_dir` — только в него. Без `target_dir` и без `cache_folders` функция выбрасывает `Cveta2Error` с текстом `s3_sync: передайте target_dir= или задайте cache_folders в общей конфигурации.` Если ни в один общий каталог кэша нельзя записать, текст ошибки: `No shared cache folder in cache_folders can be written; check permissions and free space: cveta2 doctor`. |
| `upload` | Изображения ищутся в `image_dirs`, затем в общих каталогах кэша. См. [upload.md](commands/upload.md). |
| `upload`, `task_set_status`, `task_delete`, `task_drop_label`, `task_mark_deleted` | До первого изменения в CVAT проверяют общие каталоги кэша. Если ни один нельзя прочитать, функция выбрасывает `Cveta2Error` с текстом `No shared cache folder in cache_folders can be read; check that the disks are mounted: cveta2 doctor`. |
| `fetch`, `ManagedDataset.init`, `ManagedDataset.update`, `ManagedDataset.update_from` | По умолчанию (`skip_validation=True`) [принимают готовую разметку](commands/fetch.md#принятие-готовой-разметки), то есть меняют job в CVAT. Ту же проверку общих каталогов кэша они делают до первого изменения и только когда нашлась задача, готовую разметку которой нужно принять. С `skip_validation=False` они CVAT не меняют. |
| `cveta2.config.resolve_images_cache_dir(project_name, config_path=None, project_id=None, *, organization=None)` | Возвращает каталог проекта в первом общем каталоге кэша, даже если его ещё нет на диске. С общими каталогами кэша нужен `project_id`, без него функция выбрасывает `Cveta2Error`. `organization=None` — организация общего файла, `organization=""` — личное пространство. Без общих каталогов кэша возвращает `None`. |
| `cveta2.config.resolve_images_cache_dirs(...)` | Те же аргументы. Возвращает `list[Path]`: каталог проекта в каждом общем каталоге кэша, который сейчас доступен для чтения, в порядке списка. Без общих каталогов кэша возвращает пустой список. |

`s3_sync` возвращает `DownloadStats` с полями `downloaded`, `cached`, `copied`, `failed` и `total`. `copied` — файлы, которые уже были в одном общем каталоге кэша и скопированы в остальные без обращения к S3.

Ошибки о недоступных общих каталогах кэша — подкласс `Cveta2Error`, который не экспортируется из `cveta2`. Ловите его как `cveta2.Cveta2Error`.

## CvatClient

`cveta2.CvatClient` — клиент CVAT, через который идут все обращения пакета к CVAT.

```python
CvatClient(cfg: CvatConfig | None = None, client_factory=None, *, api: CvatApiPort | None = None)
```

- `cfg` — настройки подключения. Без него клиент вызывает `CvatConfig.load()`.
- `api` — своя реализация `CvatApiPort` вместо настоящего CVAT, например для тестов. С `api=` клиент готов к работе без `with`.
- `client_factory` — служебный параметр, обычно его не передают.

Соединение открывается при входе в `with` и закрывается при выходе. При входе же проверяются логин и пароль: если их нет, клиент выбрасывает `MissingCredentialsError`. Метод, которому нужен CVAT, вне `with` выбрасывает `RuntimeError`:

```text
list_projects() requires a context manager. Use: with CvatClient(cfg) as client: ...
```

### Свойства

| Свойство | Что возвращает |
| --- | --- |
| `host` | Адрес CVAT из настроек. |
| `organization` | Текущая организация сессии; `None` — личное пространство. |
| `default_organization` | Организация из настроек. |
| `is_ready` | `True`, если клиент открыт (`with`) или создан с `api=`. |
| `api` | Объект `CvatApiPort`, через который идут запросы. |

### Методы чтения

| Метод | Что делает |
| --- | --- |
| `list_organizations()` | Организации, в которых состоит пользователь. |
| `set_organization(org)` | Направляет следующие запросы в организацию `org`; `None` — личное пространство. |
| `list_projects()` | Все доступные проекты, список `ProjectInfo`. |
| `get_project(project_id)` | Один проект, `ProjectInfo`. |
| `resolve_project_id(project_spec)` | ID проекта по ID или имени. Число или строка из цифр возвращается как ID без запроса. |
| `find_project_by_name(name)` | `ProjectInfo` по имени без учёта регистра. Нет проекта: `ProjectNotFoundError`. Несколько: `Cveta2Error`. |
| `list_project_tasks(project_id)` | Задачи проекта, список `TaskInfo`. |
| `get_task(task_id)` | Одна задача, `TaskInfo`. |
| `get_task_size(task_id)` | Число [кадров](../GLOSSARY.md#cvat-annotations) задачи. |
| `get_project_labels(project_id)` | Метки проекта, список `LabelInfo`. |
| `count_label_usage(project_id)` | Словарь «ID метки → число shape, tag и track» по всем задачам. Задачи, которые не удалось прочитать, пропускаются с предупреждением в журнале. |
| `label_usage(project_id)` | Объект с полями `counts` (тот же словарь), `skipped_task_ids` (ID задач, которые не удалось прочитать) и свойством `complete` (`True`, если прочитаны все задачи). |
| `list_new_completed_tasks(project_id, cutoff, known_task_ids)` | Задачи проекта со статусом CVAT `completed`, ID которых нет в `known_task_ids`, по возрастанию ID. `cutoff` на отбор не влияет. |
| `count_task_shapes(task_id)` | Число shape в задаче. |
| `count_task_label_shapes(task_id, label)` | Число shape метки `label` в задаче. Если такой метки в задаче нет, метод выбрасывает `Cveta2Error`. |

### Методы изменения задач

Эти методы ничего не спрашивают и сразу меняют данные в CVAT.

| Метод | Что делает |
| --- | --- |
| `set_task_jobs_status(task_id, *, stage=None, state=None)` | Ставит stage и/или state всем [job](../GLOSSARY.md#cvat-annotations) задачи и возвращает число job. Без `stage` и `state` выбрасывает `Cveta2Error`. |
| `complete_task(task_id)` | Ставит всем job stage `acceptance` и state `completed`. Возвращает число job. |
| `delete_task(task_id)` | Удаляет задачу навсегда, вместе с данными и job. |
| `drop_label_annotations(task_id, label)` | Удаляет из задачи все shape метки `label` и возвращает число удалённых. Если такой метки в задаче нет, метод выбрасывает `Cveta2Error`. |
| `mark_frames_deleted(task_id, image_names)` | Помечает удалёнными кадры с этими именами изображений. Имена, которых нет в задаче, метод пропускает с предупреждением. Возвращает число кадров, которые стали удалёнными. |
| `mark_frames_deleted_by_ids(task_id, frame_ids)` | Помечает удалёнными кадры с этими номерами. Номера вне задачи метод пропускает с предупреждением. Возвращает число кадров, которые стали удалёнными. |

Для тех же действий есть функции `task_set_status`, `task_delete`, `task_drop_label` и `task_mark_deleted`, см. [task.md](commands/task.md).

### Выгрузка через клиент

`prepare_fetch(project_id, *, completed_only=False, ignore_task_ids=None, silent_task_ids=None, task_selector=None, project_name="")` читает список задач и метки проекта, применяет фильтры и возвращает `FetchContext`. Затем `CvatClient.fetch_one_task(client.api, task, ctx)` выгружает одну задачу и возвращает `TaskAnnotations` или `None`, если задача пропущена: это [задача без данных](../GLOSSARY.md#fetch-and-partition) либо ответ CVAT с ошибкой 5xx при выключенном `raise_on_failure`. При такой выгрузке CSV не пишутся, кэш аннотаций не используется и строки не делятся на файлы. Обычно удобнее `cveta2.fetch` и `cveta2.fetch_task`.

| Поле `FetchContext` | Значение |
| --- | --- |
| `tasks` | Задачи, отобранные для выгрузки, список `TaskInfo`. |
| `label_names` | Словарь «ID метки → имя». |
| `attr_names` | Словарь «ID атрибута → имя». |
| `host` | Адрес CVAT. |
| `project_name` | Имя проекта. |
| `raise_on_failure` | Прерывать ли выгрузку на первой ошибке 5xx (переменная `CVETA2_RAISE_ON_FAILURE`). |
| `all_task_ids` | ID всех задач проекта до фильтров, или `None`, если задачи выбирались по одной. |

У `CvatClient` есть и другие методы: изменение меток проекта, создание задач, загрузка аннотаций и issue, скачивание изображений из S3. Для своих скриптов используйте функции `cveta2.update_labels`, `cveta2.upload`, `cveta2.fetch` и `cveta2.s3_sync`.

### CvatConfig

`cveta2.CvatConfig` — настройки подключения, которые принимает `CvatClient`.

| Поле | Тип | Значение |
| --- | --- | --- |
| `host` | `str` | Адрес CVAT без `/` в конце. |
| `organization` | `str \| None` | Организация; пустая строка превращается в `None`. |
| `username` | `str \| None` | Логин. |
| `password` | `str \| None` | Пароль. |
| `request_timeout` | `float \| None` | Таймаут запросов, секунды. |

| Метод | Что делает |
| --- | --- |
| `CvatConfig.load(config_path=None, *, project_path=None)` | Собирает настройки одного запуска. Адрес и организация берутся из выбранного общего файла, логин и пароль — из личного файла, затем их заменяют `CVAT_USERNAME`, `CVAT_PASSWORD` и `CVETA2_DATA_TIMEOUT`. `project_path` задаёт общий файл явно. Без общего файла `host` пуст. |
| `CvatConfig.from_file(path)` | Только логин и пароль из личного файла. Адреса в личном файле нет. Нет файла — пустые настройки. |
| `CvatConfig.from_env()` | Только `CVAT_USERNAME`, `CVAT_PASSWORD` и `CVETA2_DATA_TIMEOUT`. |
| `cfg.merge(other)` | Новые настройки: непустые значения `other` заменяют значения `cfg`. |
| `cfg.require_credentials()` | Возвращает `cfg`, если есть логин и пароль, иначе выбрасывает `MissingCredentialsError`. |
| `cfg.save_to_file(path)` | Ничего не пишет. Выбрасывает `Cveta2Error` с текстом `To update credentials in <путь>, run cveta2 setup.` |

`load` и `from_file` на личном файле прежнего формата выбрасывают то же исключение `Personal configuration needs an upgrade. Run cveta2 setup.`

### CvatApiPort

`cveta2.CvatApiPort` — протокол (`typing.Protocol`) со всеми запросами к CVAT, которые делает `CvatClient`. Своя реализация передаётся как `CvatClient(api=...)`, например чтобы проверить скрипт без сервера.

## Исключения и предупреждения

Все исключения пакета наследуют `cveta2.Cveta2Error`, поэтому для ошибок CVAT, конфигурации и данных достаточно `except cveta2.Cveta2Error`. Неверный вызов даёт обычные исключения Python: например, `RuntimeError` от метода `CvatClient` вне `with` или `KeyError` от `partition_annotations_df` без нужных столбцов.

| Класс | Родитель | Когда возникает | Что содержит |
| --- | --- | --- | --- |
| `Cveta2Error` | `Exception` | Базовый класс. Пакет выбрасывает его напрямую при неверных аргументах, конфликте с общей конфигурацией, неоднозначном имени проекта и других ошибках без отдельного класса. | Текст сообщения. |
| `CvatApiError` | `Cveta2Error` | CVAT вернул ошибку, или запрос не удался после всех повторов. | `status_code`, `retry_after`, `diagnostics`. |
| `ProjectNotFoundError` | `Cveta2Error` | Проекта с таким именем нет. | Текст сообщения. |
| `TaskNotFoundError` | `Cveta2Error` | Задача не найдена по ID или имени. | Текст сообщения. |
| `TaskDataNotUploadedError` | `CvatApiError` | В задаче CVAT ещё нет загруженных данных: CVAT ответил `400 Data is not uploaded for the task yet`. Выгрузки такую задачу пропускают, а другие операции, которые читают её данные или аннотации, выбрасывают это исключение. | `status_code` (400), `diagnostics`. |
| `MissingCredentialsError` | `Cveta2Error` | Нет логина или пароля CVAT. | Текст с подсказкой, где их задать. |
| `MissingHostError` | `Cveta2Error` | Общая конфигурация не выбрана, и `Connection(host=…)` не передан. | Текст с подсказкой. |
| `InteractiveModeRequiredError` | `Cveta2Error` | Только в CLI: нужен ответ пользователя, а интерактивный режим выключен или стандартный ввод — не терминал. | Текст с подсказкой, какой флаг или переменную использовать. |
| `LabelsMismatchError` | `Cveta2Error` | Метки из CSV не найдены в проекте. | `unknown_labels`, `available_labels`. |
| `DatasetInputError` | `Cveta2Error`, `ValueError` | CSV нельзя прочитать как таблицу, [профиль проверки](../GLOSSARY.md#verification) неизвестен, очистку нельзя выполнить или отчёт нельзя записать. См. [verify.md](commands/verify.md#из-python). | Текст сообщения. |
| `MissingDecisions` | `Cveta2Error` через неэкспортируемый `UploadError` | Подготовке каталога не хватает решений. | `decisions`: кортеж с полями `kind` (`project`, `dataset_name`, `api_url`, `local_roots`), `message`, `choices`. |
| `DatasetWarning` | `UserWarning` | Не исключение, а предупреждение модуля `warnings`: проверка датасета вернула находку с `severity="warning"` или отклонила строки. Выдаётся при `ValidationOptions(emit_warnings=True)` — это значение по умолчанию. | Текст предупреждения. |

Ошибки конфигурации и [управляемого датасета](../GLOSSARY.md#managed-datasets) — подклассы `Cveta2Error`, которые из `cveta2` не экспортируются, поэтому ловите их как `cveta2.Cveta2Error`.

### Подробности CvatApiError

| Атрибут | Значение |
| --- | --- |
| `status_code` | HTTP-код ответа; `0`, если кода нет (например, сеть недоступна). |
| `retry_after` | Значение заголовка `Retry-After` в секундах или `None`. Это только подсказка, сколько подождать: по ней нельзя понять, применил ли CVAT неудавшуюся запись. |
| `diagnostics` | `CvatRequestDiagnostics` или `None`. |

Поля `diagnostics`:

| Поле | Значение |
| --- | --- |
| `operation` | Имя операции клиента, например `get_project_labels`. |
| `method` | HTTP-метод. |
| `endpoint` | Адрес запроса. |
| `resource_ids` | Пары «имя → ID», например `(("project_id", 123),)`. |
| `timestamp_utc` | Время ошибки, UTC. |
| `status_code` | HTTP-код. |
| `request_ids` | Пары «заголовок → ID запроса», например `X-Request-Id`. |
| `response_summary` | Краткий текст ответа CVAT. |

Если `diagnostics` не `None`, текст исключения собирается из этих полей по шаблону:

```text
CVAT: операция <операция>, <метод> <адрес>; HTTP <код>; UTC <время>; <ID ресурсов>; <ID запросов>; <ответ CVAT>. Проверьте логи backend CVAT по времени и ID запроса.
```

Пустые ID ресурсов, ID запросов и ответ CVAT пропускаются, а если HTTP-кода нет, на его месте стоит `неизвестен`. Перед шаблоном может стоять пояснение, например `Не удалось подключиться к CVAT (<адрес>):` или `Сетевая ошибка при обращении к CVAT:`. У `TaskDataNotUploadedError` текст свой: `В задаче CVAT #<ID задачи> ещё нет загруженных данных`. Для кодов 502, 503 и 504 конец другой: `Проверьте proxy/ingress и доступность backend; источник сбоя по одному статусу не установлен.` По времени и ID запроса администратор CVAT сможет найти запрос в журнале сервера.

```python
import cveta2

try:
    cveta2.get_labels(123)
except cveta2.CvatApiError as error:
    print(error.status_code)
    if error.diagnostics is not None:
        print(error.diagnostics.endpoint, error.diagnostics.request_ids)
```

## Типы данных

### Записи аннотаций

`fetch_task` возвращает таблицу pandas, `fetch` — `PartitionResult` с такими таблицами. Столбцы у них — `cveta2.CSV_COLUMNS` в том же порядке, а каждая строка — одна запись одного из типов ниже. Что значит каждый столбец, описано в [dataset-format.md](dataset-format.md#столбцы-csv).

| Имя | Что это |
| --- | --- |
| `CSV_COLUMNS` | Кортеж имён столбцов CSV по порядку. |
| `BBoxAnnotation` | Один bbox; `instance_shape="box"`. Содержит все столбцы `CSV_COLUMNS`. |
| `ImageWithoutAnnotations` | [Изображение без аннотаций](../GLOSSARY.md#merge-and-detection-formats); `instance_shape="none"`. Полей bbox нет. |
| `DeletedImage` | [Удалённое изображение](../GLOSSARY.md#fetch-and-partition); `instance_shape="deleted"`. Попадает в `deleted.csv`. |
| `AnnotationRecord` | Тип-объединение `BBoxAnnotation \| ImageWithoutAnnotations`, вариант выбирается по `instance_shape`. |
| `ProjectAnnotations` | `annotations` (список `AnnotationRecord`) и `deleted_images` (список `DeletedImage`). Метод `to_csv_rows()` даёт словари с ключами `CSV_COLUMNS` для записей `annotations`. |
| `TaskAnnotations` | `ProjectAnnotations` одной задачи плюс `task_id`, `task_name`, `issues_complete`. `TaskAnnotations.merge(list)` объединяет результаты задач в один `ProjectAnnotations`. |

У каждой записи есть метод `to_csv_row()`: словарь с ключами `CSV_COLUMNS`. У `BBoxAnnotation` поле `attributes` в этом словаре — строка JSON.

### Проекты, задачи, метки

| Тип | Поля |
| --- | --- |
| `ProjectInfo` | `id`, `name`. |
| `TaskInfo` | `id`, `name`, `status` (статус задачи в CVAT, например `annotation` или `completed`), `subset`, `updated_date`, `project_id`. |
| `LabelInfo` | `id`, `name`, `color`, `attributes` (список `LabelAttributeInfo`), `type`, `svg`, `sublabels`, `project_id`, `task_id`, `parent_id`, `has_parent`. |
| `LabelAttributeInfo` | `id`, `name`, `mutable`, `input_type`, `default_value`, `values`. |
| `IgnoredTask` | Запись списка игнорируемых задач: `id`, `name`, `description`, `silent`. |

### Значения job и split

| Имя | Значение |
| --- | --- |
| `JobStage` | Тип: `"annotation"`, `"validation"`, `"acceptance"`. |
| `JOB_STAGES` | Кортеж `("annotation", "validation", "acceptance")`. |
| `JobState` | Тип: `"new"`, `"in progress"`, `"completed"`, `"rejected"`. |
| `JOB_STATES` | Кортеж `("new", "in progress", "completed", "rejected")`. |
| `Split` | Тип [split](../GLOSSARY.md#merge-and-detection-formats): `"train"`, `"val"`, `"test"`. |

### Результаты функций

| Тип | Кто возвращает | Поля |
| --- | --- | --- |
| `PartitionResult` | `fetch`, `partition_annotations_df` | См. [partition_annotations_df](#partition_annotations_df). |
| `UploadResult` | `upload` | `task_id`, `task_name`, `url`, `images`, `deleted`, `annotations`, `issues`. См. [upload.md](commands/upload.md#из-python). |
| `WhatsNewResult` | `whats_new` | `tasks` (список `TaskInfo`) и `cutoff`. См. [whats-new.md](commands/whats-new.md#из-python). |
| `ValidationResult` | `verify`, `verify_dataframe` | См. [ValidationResult](#validationresult). |
| `PreparedDataset` | `prepare_dataset` | `directory`, `ready`, `validation`, `metadata`, `tasks`, `blockers`, `pending`, `changes`, `mark_changes`, `dropped_local_roots`, `split_prefilled`, `parent`. См. [verify.md](commands/verify.md#из-python). |
| `Publication` | `upload_dataset`, `ManagedDataset.publish` | `dataset_id`, `version`. |

### Параметры проверки

| Тип | Значение |
| --- | --- |
| `Profile` | Профиль проверки: `"cveta2"` или `"clearml-yolo"`. |
| `ValidationOptions` | Параметры проверки: `iou_threshold=0.99`, `check_images=False`, `image_root=None`, `base_dir=None`, `emit_warnings=True`. См. [verify.md](commands/verify.md#из-python). |
| `Issue` | Одна находка проверки: `code`, `message`, `severity` (`"error"` или `"warning"`), `row_position` (номер строки входа с нуля), `columns`, `related_rows`, `iou`. |
| `PrepareOptions` | Параметры подготовки каталога. См. [verify.md](commands/verify.md#из-python). |

#### ValidationResult

| Поле или метод | Значение |
| --- | --- |
| `profile` | Профиль, по которому шла проверка. |
| `clean` | Предлагаемые строки после удаления отклонённых и исправлений (DataFrame). |
| `broken` | [Отклонённые строки](../GLOSSARY.md#verification) без изменений (DataFrame). |
| `clean_row_positions`, `broken_row_positions` | Номера исходных строк с нуля. |
| `issues` | Все находки, кортеж `Issue`. |
| `input_row_count` | Число строк на входе. |
| `input_image_count`, `clean_image_count` | Число изображений на входе и в `clean`. |
| `checked_checks`, `skipped_checks` | Какие проверки выполнены и какие пропущены. |
| `structural_errors` | `True`, если таблица целиком не подходит, например нет обязательных столбцов. |
| `repaired_cells` | Исправленные ячейки: номер строки → словарь «столбец → новое значение». |
| `is_valid` | `True`, если нет ни отклонённых строк, ни структурных ошибок. |
| `repairs` | Находки, которые предлагают исправление, а не отклоняют строку: `bbox_clipped` и `class_canonicalized`. |
| `requires_cleanup` | `True`, если есть отклонённые строки или исправления, которые нужно подтвердить. |
| `warnings` | Находки с `severity="warning"`. |
| `reasons_for(row_position)` | Все находки для одной исходной строки. |

## Функции без отдельной команды

### verify_dataframe

Проверяет таблицу в памяти и ничего не пишет на диск. Сигнатура и параметры — в [verify.md](commands/verify.md#из-python).

```python
import pandas as pd
import cveta2

frame = pd.read_csv("output/fetch/dataset.csv")
result = cveta2.verify_dataframe(frame, options=cveta2.ValidationOptions(emit_warnings=False))
print(result.is_valid, result.requires_cleanup, len(result.clean), len(result.broken))
```

### schema_for

```python
cveta2.schema_for(profile: Profile) -> pandera.pandas.DataFrameSchema
```

Возвращает схему pandera для профиля проверки. Типы она не приводит и лишние столбцы не удаляет. Обязательные столбцы:

| Профиль | Обязательные столбцы |
| --- | --- |
| `cveta2` | `image_name`, `image_width`, `image_height`, `instance_shape`, `instance_label`, `bbox_x_tl`, `bbox_y_tl`, `bbox_x_br`, `bbox_y_br` |
| `clearml-yolo` | `image_name`, `image_path`, `instance_label`, `bbox_x_tl`, `bbox_y_tl`, `bbox_x_br`, `bbox_y_br`, `split` |

```python
import cveta2

schema = cveta2.schema_for("clearml-yolo")
required = [name for name, column in schema.columns.items() if column.required]
```

Схема проверяет столбцы, значения ячеек и правила одной строки: например, у bbox есть метка и четыре координаты. Проверки между строками (дубликаты, IoU) и выход bbox за границы изображения остаются за `verify` и `verify_dataframe`.

### partition_annotations_df

```python
cveta2.partition_annotations_df(df: pd.DataFrame, deleted_images: list[DeletedImage]) -> PartitionResult
```

Делит таблицу аннотаций на [файлы полной выгрузки](../GLOSSARY.md#fetch-and-partition) так же, как `fetch`, но ничего не пишет на диск и не обращается к CVAT. В `df` обязательны столбцы `image_name`, `task_id`, `job_stage` и `job_state`; правила разбиения — в [dataset-format.md](dataset-format.md#как-строка-попадает-в-файл).

| Поле `PartitionResult` | Значение |
| --- | --- |
| `dataset` | Строки `dataset.csv`, DataFrame. |
| `obsolete` | [Устаревшие аннотации](../GLOSSARY.md#fetch-and-partition), DataFrame. |
| `in_progress` | Строки [в работе](../GLOSSARY.md#fetch-and-partition), DataFrame. |
| `deleted_images` | Удалённые изображения, список `DeletedImage`. |
| `pending_deletions` | [Отложенные удаления](../GLOSSARY.md#fetch-and-partition), список `DeletedImage`. |
| `reopened_deletions` | [Переоткрытые удаления](../GLOSSARY.md#fetch-and-partition), список `DeletedImage`. |

При записи `in_progress.csv` команда `fetch` добавляет к `in_progress` строки из `pending_deletions` и `reopened_deletions`.

Пример: заново разбить строки, выгруженные `fetch_task`.

```python
import cveta2

rows = cveta2.fetch_task([15, 20], "output/tasks", project="Retail shelves", download_images=False)
parts = cveta2.partition_annotations_df(rows, [])
print(len(parts.dataset), len(parts.obsolete), len(parts.in_progress))
```

Здесь список удалённых изображений пустой: `fetch_task` возвращает только строки аннотаций, а удалённые изображения пишет в `deleted.csv`. Поэтому такое разбиение не учитывает удаления: удалённое изображение остаётся в `dataset`. Если удаления важны, используйте `cveta2.fetch`: он учитывает их сам и возвращает готовый `PartitionResult`.

## Управляемый датасет

Класс `cveta2.ManagedDataset` работает с каталогом управляемого датасета. Методы, у которых есть подкоманда `cveta2 dataset`, описаны на её странице:

| Метод | Что делает | Где описан |
| --- | --- | --- |
| `ManagedDataset.init(directory, *, reference, api_url, sources, raw=False, save_tasks=False, skip_validation=True)` | Выгружает [источники](../GLOSSARY.md#managed-datasets) в новый [черновик управляемого датасета](../GLOSSARY.md#managed-datasets). | [dataset init](commands/dataset.md#из-python) |
| `ManagedDataset.get(reference=None, *, version_id=None, output=None)` | Скачивает финализированную версию ClearML в [рабочую копию](../GLOSSARY.md#managed-datasets). | [dataset get](commands/dataset.md#из-python-1) |
| `dataset.update(*, output=None, raw=False, save_tasks=False, skip_validation=True)` | Пишет новый черновик из этого каталога и свежих источников. | [dataset update](commands/dataset.md#из-python-2) |
| `ManagedDataset.update_from(reference=None, *, version_id=None, output=None, raw=False, save_tasks=False, skip_validation=True)` | Пишет новый черновик из версии ClearML и свежих источников. | [dataset update](commands/dataset.md#из-python-2) |
| `dataset.verify(*, for_publish=False, output=None, force_resplit=False)` | Без `for_publish` делает [локальную проверку](../GLOSSARY.md#managed-datasets), с `for_publish=True` пишет [каталог проверки](../GLOSSARY.md#managed-datasets). | [dataset verify](commands/dataset.md#из-python-3) |
| `dataset.publish(*, force_resplit=False)` | Проверяет черновик и публикует его как новую версию ClearML. | [dataset publish](commands/dataset.md#из-python-4) |

Здесь `dataset` — объект `ManagedDataset`. `init`, `update` и `update_from` по умолчанию меняют job в CVAT: они [принимают готовую разметку](commands/fetch.md#принятие-готовой-разметки), а с `skip_validation=False` только читают CVAT. Ниже описаны части класса, у которых нет подкоманды.

### Открыть каталог

```python
ManagedDataset.open(directory: str | Path) -> ManagedDataset
```

`open` раскрывает `~`, делает путь абсолютным и читает `dataset.yaml`. Файл должен быть корректным определением управляемого датасета, иначе метод выбрасывает `ManagedDatasetError`; если `dataset.yaml` нет, текст ошибки такой: `<каталог>/dataset.yaml: required payload file is missing.` Остальные файлы `open` не читает, сеть ему не нужна.

Объект неизменяемый, его поле `directory` содержит абсолютный путь `Path` к каталогу.

Создавайте объект через `open`: конструктор `ManagedDataset(directory)` каталог не проверяет и строку в `Path` не превращает, так что со строкой `metadata` и `verify()` завершаются ошибкой `TypeError`.

### Определение датасета: metadata и parse_yaml

Свойство `metadata` при каждом обращении заново читает текущий `dataset.yaml` и возвращает определение датасета, поэтому правки файла после `open` видны сразу. Если файла нет или он некорректен, свойство выбрасывает `ManagedDatasetError`.

`ManagedDataset.parse_yaml(text)` разбирает уже прочитанный текст `str` или UTF-8 байты `bytes` по тем же правилам и ничего не читает с диска. Ошибка разбора тоже даёт `ManagedDatasetError`, например `Invalid managed file dataset.yaml: clearml: Field required; …` или `Cannot parse dataset.yaml: Duplicate YAML key: 'a' (line 2)`.

Оба способа возвращают неизменяемый объект с полями:

| Поле | Значение |
| --- | --- |
| `format` | Всегда `"cveta2-managed"`. |
| `schema_version` | Версия формата, `2`. С `1` разбор выбрасывает `ManagedDatasetError`, в тексте которого есть `the retired tasks.yaml layout is no longer read; create the dataset again with cveta2 dataset init`. |
| `clearml` | Назначение в ClearML: `project`, `dataset` и `output_uri` (`None`, если не задан). |
| `api_url` | Адрес API [реестра классов](../GLOSSARY.md#classes). |
| `sources` | Список источников в [порядке источников](../GLOSSARY.md#managed-datasets). У проекта CVAT поля `type="cvat-project"` и `project_id`, у CSV в S3 — `type="s3-csv"` и `uri`. |
| `images` | Блок `images`: `local_root` и `s3_root`, списки строк. |

Формат самого файла описан в [dataset-format.md](dataset-format.md#datasetyaml-1).

### Ход операции: observe_progress

```python
ManagedDataset.observe_progress(observer=<вывод в stderr>, *, interval: float = 10.0)
```

Это контекстный менеджер: внутри блока `with` все операции управляемого датасета отдают события прогресса функции `observer`, а не пишут их в stderr. Это касается методов `ManagedDataset` в этом же потоке и этапов загрузки результатов проверки в `cveta2.upload`. После выхода из блока события снова идут в stderr.

Поля события:

| Поле | Значение |
| --- | --- |
| `stage` | Имя этапа, например `Чтение dataset.yaml` или `Проверка управляемого датасета`. Этапы бывают вложенными. |
| `status` | Состояние этапа: `started`, `waiting`, `finished`, `failed` или `interrupted`, а для счётчика также `advanced`. |
| `elapsed` | Время с начала этого этапа в секундах, `float`. |
| `completed` | Число обработанных элементов этапа. |
| `total` | Размер группы или `None`, если он неизвестен. |

Когда приходят события:

- `started` — этап начался; `elapsed` около `0`.
- `waiting` — этап ещё идёт. Событие приходит каждые `interval` секунд и только для самого внутреннего текущего этапа. Фоновый поток вызывает `observer` с этим событием, поэтому `observer` не должен зависеть от потока, в котором его создали.
- `advanced` — обработан очередной элемент группы.
- `finished` — этап закончился без ошибки.
- `failed` — этап закончился исключением, но оно не всегда доходит до вашего кода: например, `verify()` возвращает отсутствующий файл в `blockers`.
- `interrupted` — этап прервали `KeyboardInterrupt` или `SystemExit`.

`interval` должен быть больше нуля, иначе блок выбрасывает `ValueError` с текстом `Progress interval must be positive`. Без блока операции пишут в stderr строки вида `Чтение dataset.yaml · finished (0.0s)`, а для этапа со счётчиком — `Чтение проекта 7 · 3/3 · finished (0.4s)`. По этим этапам видно, сколько задач `update` и `update_from` прочитали из CVAT (`Чтение проекта 7`), а сколько оставили без чтения (`Задачи проекта 7 без повторного чтения`): в событии `finished` это поля `completed` и `total`. Скачанный CSV из S3 приходит этапом `Чтение CSV s3://…` со счётчиком `1/1`, нескачанные — этапом `CSV без повторного чтения`. Если источник читается целиком, имя этапа заканчивается причиной, например `Чтение проекта 7 · нет архива источника`; причины перечислены в [commands/dataset.md](commands/dataset.md#что-update-берёт-из-входного-каталога-и-что-читает-заново).

### Результат локальной проверки

`dataset.verify()` без `for_publish` возвращает `ManagedVerificationResult`. Метод читает только файлы каталога, сеть ему не нужна.

| Поле | Значение |
| --- | --- |
| `ready` | `True`, если `blockers` пуст. |
| `blockers` | Кортеж строк: найденные [blocker](../GLOSSARY.md#verification). Например, нет файла или архива, источники в `dataset.yaml` и `snapshot.yaml` расходятся, `dataset.csv` не прошёл проверку. |
| `findings` | Кортеж `cveta2.Issue`: находки проверки `dataset.csv`. Находка с `severity="error"` добавляет blocker `dataset.csv failed offline validation.` |
| `row_count` | Число строк `dataset.csv`; `0`, если файлы не прочитаны. |
| `archive_count` | Число прочитанных архивов `extended/`, включая архивы источников `extended/sources/source_<N>.csv.tar.gz`. |

Если файла нет или он повреждён, метод не выбрасывает исключение, а возвращает blocker в `blockers`. С `output` или `force_resplit`, но без `for_publish` метод выбрасывает `ManagedDatasetError` с текстом `Review output and force_resplit require for_publish=True.`

### Результат проверки перед публикацией

`dataset.verify(for_publish=True)` возвращает `ManagedPublicationPreview`. Что метод читает и пишет, описано в [dataset verify](commands/dataset.md#проверка-перед-публикацией).

| Поле | Значение |
| --- | --- |
| `ready` | `True`, если [предпросмотр публикации](../GLOSSARY.md#managed-datasets) записан и `blockers` пуст. |
| `blockers` | Кортеж строк: найденные blocker. Метод возвращает их, а не выбрасывает. |
| `report_path` | Путь к `report.json` в каталоге проверки. |
| `errors_csv` | Путь к `errors.csv` в каталоге проверки. |
| `preview_directory` | Путь к предпросмотру публикации `preview/` или `None`, если черновик не готов. |
| `destination` | Назначение в ClearML (`project`, `dataset`, `output_uri`) или `None`. |
| `expected_parent` | ID версии [expected parent](../GLOSSARY.md#managed-datasets) или `None`. |
| `payload_names` | Кортеж путей файлов, которые попадут в версию. |
| `changes` | Изменения относительно родителя, см. ниже. |
| `validation` | `ValidationResult` проверки строк или `None`, если проверка строк не началась. |
| `autofixes` | Число исправлений, то же, что `changes.autofixes`. |

Поля `changes`, каждое — кортеж, кроме `autofixes`:

| Поле | Значение |
| --- | --- |
| `added_images` | Имена изображений, которых нет в родителе. Без родителя — все изображения. |
| `removed_images` | Имена изображений родителя, которых больше нет. |
| `split_changes` | Тройки «имя изображения, split в родителе, новый split». |
| `missing_split_images` | Изображения с пустым `split`. |
| `quarantined_images` | Изображения черновика, все строки которых проверка убрала. |
| `autofixes` | Число исправлений, целое. |

### Исключения управляемого датасета

- `ManagedDatasetError` из `cveta2.domain.managed.metadata` — файлы каталога нельзя прочитать или разобрать, или аргументы метода несовместимы. Подкласс `Cveta2Error`.
- `ManagedPublicationError` из `cveta2.domain.managed.publication` — подкласс `ManagedDatasetError`, его выбрасывает `publish`. Поле `result` описано в [dataset publish](commands/dataset.md#из-python-4).
- Операции, которые обращаются к CVAT, S3 и ClearML, выбрасывают и другие подклассы `Cveta2Error`, например `CvatApiError` и ошибки конфигурации.
- `observe_progress` с `interval <= 0` выбрасывает `ValueError`, а не `Cveta2Error`.

Оба класса из `cveta2` не экспортируются, поэтому ловите их как `cveta2.Cveta2Error`.

### Пример: проверить каталог без сети

Пример читает каталог `./defects` с файлами управляемого датасета (например, рабочую копию из `cveta2 dataset get`), собирает события прогресса в список и печатает определение датасета и результат локальной проверки.

```python
from cveta2 import Cveta2Error, ManagedDataset

events = []


def record(event):
    if event.status != "waiting":
        events.append((event.stage, event.status, round(event.elapsed, 1)))


try:
    with ManagedDataset.observe_progress(record):
        dataset = ManagedDataset.open("./defects")
        metadata = dataset.metadata
        result = dataset.verify()
except Cveta2Error as error:
    raise SystemExit(f"Каталог не открыт: {error}")

print(dataset.directory.name)
print(metadata.clearml.project, metadata.clearml.dataset)
print([source.type for source in metadata.sources])
print(result.ready, result.row_count, result.archive_count)
for blocker in result.blockers:
    print("blocker:", blocker)
for finding in result.findings:
    print(finding.severity, finding.code, finding.row_position, finding.message)
print(len(events), events[0], events[-1])
```

Вывод для рабочей копии с двумя строками `dataset.csv` и пятью архивами (`obsolete`, `in_progress`, `deleted` и два архива источников):

```text
defects
Quality/Steel defects
['cvat-project', 's3-csv']
True 2 5
37 ('Открытие каталога датасета', 'started', 0.0) ('Проверка управляемого датасета', 'finished', 0.1)
```

Время этапов у вас будет другим. В stderr пример ничего не пишет: все события получает `record`. Если в том же каталоге у одного изображения пустой `split`, вывод проверки будет другим:

```text
False 2 5
blocker: dataset.csv failed offline validation.
error pending_split 1 Assign a train, val or test split before publication.
```

Метки `dataset.csv` локальная проверка сверяет с `classes.yaml`: нарушения приходят в `findings` с кодами `forbidden_class`, `ambiguous_class`, `unknown_class` и `missing_class`.
