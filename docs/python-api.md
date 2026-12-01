# Python API

Пакет `cveta2` можно использовать из Python вместо командной строки. У каждой команды для работы с данными есть функция с тем же поведением. Её сигнатура и пример описаны в разделе «Из Python» на странице команды. Эта страница описывает общее для всех функций: подключение к CVAT, класс `CvatClient`, исключения, типы данных и функции, у которых нет своей команды.

Импортируйте публичные имена из `cveta2`. Список экспортов доступен в `cveta2.__all__`. CVAT SDK, ClearML и pandas загружаются при первом обращении к имени, которому они нужны.

## Подключение к CVAT

Каждая функция, которая обращается к CVAT, принимает необязательный аргумент `connection=` типа `cveta2.Connection`.

### Connection

`Connection` — неизменяемый dataclass. Все поля необязательные.

| Поле | Тип | Что задаёт |
|---|---|---|
| `host` | `str \| None` | Адрес CVAT, например `https://cvat.example.com`. |
| `username` | `str \| None` | Логин CVAT. |
| `password` | `str \| None` | Пароль CVAT. |
| `organization` | `str \| None` | Организация CVAT, например `my-team`. Пустая строка `""` — организация не выбрана: видны все проекты, доступные пользователю в CVAT; проект личного пространства выбирает `"/PROJECT"`. |
| `config_path` | `Path \| None` | Путь к файлу личной конфигурации. Без него используется файл по умолчанию или `CVETA2_CONFIG`. |
| `client` | `CvatClient \| None` | Уже открытый клиент. Если он задан, функция работает через него и не открывает новое соединение. |

### Откуда берутся настройки

Сервер, организация, описание проекта и настройки публикации берутся из выбранного общего файла. При подключённой общей конфигурации явно заданные адрес и организация в `Connection` должны с ней совпадать. Для готового `Connection.client` действуют те же правила. Префикс `ORG/` в имени проекта выбирает рабочее пространство для конкретной операции.

Логин и пароль берутся из `Connection`, затем из `CVAT_USERNAME` и `CVAT_PASSWORD`, затем из личного файла. Для выбора другого личного файла передайте `config_path=…` или задайте `CVETA2_CONFIG`. Источники пути к общему файлу описаны в [руководстве по конфигурации](configuration.md).

Если конфигурация нужна операции, а личный файл остался в старом формате, API сообщает об этом исключением `Cveta2Error`. Запустите `cveta2 setup` в терминале для переноса. До переноса исходный файл сохраняется без изменений.

### Пример: подключённая общая конфигурация

```python
import cveta2

result = cveta2.fetch("Retail shelves", "output/fetch")
print(len(result.dataset), len(result.obsolete), len(result.in_progress))
```

Как и команда `cveta2 fetch`, `cveta2.fetch` использует настройки публикации из общего файла и пишет рядом с CSV черновик `dataset.yaml` и печатает предупреждения о его пробелах и о покрытии классов; исключений они не вызывают (см. `docs/commands/fetch.md`).

### Пример: один клиент на несколько вызовов

Без `client` каждая функция открывает своё соединение с CVAT и закрывает его в конце. Чтобы не входить в CVAT заново на каждый вызов, откройте `CvatClient` сами и передайте его через `Connection(client=...)`:

```python
import cveta2

cfg = cveta2.CvatConfig.load()
with cveta2.CvatClient(cfg) as client:
    conn = cveta2.Connection(client=client)
    project_id = client.resolve_project_id("Retail shelves")
    labels = cveta2.get_labels(project_id, connection=conn)
    rows = cveta2.fetch_task([456], "output/task", download_images=False, connection=conn)
    news = cveta2.whats_new(project_id, "output/fetch/dataset.csv", connection=conn)
```

Функция не открывает и не закрывает переданный клиент. Он должен быть открыт (`with CvatClient(...) as client:`). Если передать клиент, который не открыт, функция вызывает `Cveta2Error`:

```text
Переданный client не готов к работе: войдите в его контекст (with CvatClient(cfg) as client: ...) или создайте его с фейковым api=.
```

`config_path` из того же `Connection` по-прежнему используется для чтения конфигурации (кэш изображений, общие каталоги кэша, список игнорируемых задач и так далее).

### Как указать проект

Аргумент `project` во всех функциях принимает ID (`123`), имя (`"Retail shelves"`) или `"ORG/PROJECT"`. Префикс организации заменяет организацию из настроек. `"/PROJECT"` выбирает личное пространство. Имя сравнивается без учёта регистра. Если имя совпадает у нескольких проектов, функция вызывает `Cveta2Error` и просит указать числовой ID.

## API никогда не спрашивает

Функции пакета не задают вопросов в терминале. Если команде CLI нужен ответ пользователя, в Python его заменяет аргумент или исключение:

| Что спрашивает CLI | Что происходит в Python |
|---|---|
| Адрес CVAT | При подключённой общей конфигурации берётся её адрес. Без общей конфигурации можно передать `Connection(host=…)`. |
| Логин и пароль | `MissingCredentialsError`. |
| Каталог для изображений | Аргумент `images_dir=` или `download_images=False`. Если ни того, ни другого нет и кэш изображений не настроен, `Cveta2Error`. С [общими каталогами кэша](#общие-каталоги-кэша) аргумент не нужен: изображения попадают в них. |
| Проект или задачи (task) из списка | Аргументы `project` и `tasks`. Не найден проект: `ProjectNotFoundError`. Не найдена задача: `TaskNotFoundError`. Исключение: `fetch_task` без `project` определяет проект по первому числовому ID задачи, и если такой задачи нет, вызывает `CvatApiError`. |
| Решения при подготовке датасета (проект ClearML, имя датасета, API классов, корни изображений) | Поля `PrepareOptions` или черновик `dataset.yaml` из `fetch`. Если решения не хватает, `MissingDecisions` со списком недостающих решений. О классах ничего не спрашивается. См. `docs/commands/verify.md`. |
| Подтверждение удаления меток проекта или задачи | Подтверждения нет: `update_labels(delete=...)`, `task_delete` и методы `CvatClient` сразу выполняют действие. |

`InteractiveModeRequiredError` вызывает только CLI. Это происходит, когда команде нужен ответ пользователя, а интерактивный режим выключен (`CVETA2_NO_INTERACTIVE=true`) или стандартный ввод закрыт или не является терминалом. Функции Python его не вызывают.

Функции пишут журнал (сообщения от DEBUG и выше, полосы прогресса) в stderr.

## Общие каталоги кэша

Если общая конфигурация задаёт общие каталоги кэша (shared cache folder, ключ `cache_folders`), функции работают с ними так же, как команды. Раскладка каталогов, правила заполнения и доступности описаны на странице `docs/images-and-cache.md`.

| Функция | Что меняется с общими каталогами кэша |
|---|---|
| `fetch`, `fetch_task` | Без `images_dir` изображения попадают в каталог проекта `<каталог>/images/<организация>/<имя проекта>.<ID>/` каждого общего каталога кэша, а `image_path` называет файл в первом по списку каталоге, где он есть. `images_dir=` заменяет общие каталоги на один вызов: изображения скачиваются только в него. `download_images=False` работает как раньше. Записи кэша аннотаций хранятся в общих каталогах. |
| `s3_sync(project, target_dir=None, *, root=None, connection=None)` | `target_dir` стал необязательным. Без него файлы попадают в каталог проекта каждого общего каталога кэша; с ним — только в `target_dir`, общие каталоги не используются. Без `target_dir` и без `cache_folders` функция вызывает `Cveta2Error` с текстом `s3_sync: передайте target_dir= или задайте cache_folders в общей конфигурации.` Если записать нельзя ни в один общий каталог кэша — `Cveta2Error` с текстом `No shared cache folder in cache_folders can be written; check permissions and free space: cveta2 doctor`. См. `docs/commands/s3-sync.md`. |
| `upload` | Изображения ищутся в `image_dirs`, затем в каталоге проекта каждого общего каталога кэша, доступного для чтения. См. `docs/commands/upload.md`. |
| `upload`, `task_set_status`, `task_delete`, `task_drop_label`, `task_mark_deleted`, `fetch(skip_validation=True)` | До первого изменения в CVAT проверяют общие каталоги кэша. Если ни один нельзя прочитать — `Cveta2Error` с текстом `No shared cache folder in cache_folders can be read; check that the disks are mounted: cveta2 doctor`. |
| `cveta2.config.resolve_images_cache_dir(project_name, config_path=None, project_id=None, *, organization=None)` | Возвращает каталог проекта в первом каталоге списка, даже если его ещё нет на диске. Нужен `project_id`: без него `Cveta2Error`. `organization=None` — организация общего файла, `organization=""` — личное пространство. Без общих каталогов кэша возвращает `None`. |
| `cveta2.config.resolve_images_cache_dirs(...)` | Те же аргументы; возвращает `list[Path]`: каталог проекта в каждом общем каталоге кэша, который сейчас доступен для чтения, в порядке списка. Без общих каталогов кэша список пуст. См. `docs/images-and-cache.md`. |

`s3_sync` возвращает `DownloadStats` с полями `downloaded`, `cached`, `copied`, `failed` и `total`. `copied` — файлы, которые уже были в одном общем каталоге кэша и скопированы в остальные без обращения к S3; без общих каталогов кэша это `0`. Всегда `downloaded + cached + copied + failed == total`.

Ошибки о недоступных общих каталогах кэша — подкласс `Cveta2Error`, который не экспортируется из `cveta2`: ловите его как `cveta2.Cveta2Error`.

Функции Python API оставляют личный файл без изменений. Явный `images_dir` относится только к текущему вызову.

## CvatClient

`cveta2.CvatClient` — клиент CVAT, через который работают все функции.

```python
CvatClient(cfg: CvatConfig | None = None, client_factory=None, *, api: CvatApiPort | None = None)
```

- `cfg` — настройки подключения. Без него вызывается `CvatConfig.load()`.
- `api` — своя реализация `CvatApiPort` вместо настоящего CVAT, например для тестов. С `api=` клиент готов к работе без `with`.
- `client_factory` — служебный параметр, обычно его не передают.

Соединение открывается при входе в `with` и закрывается при выходе. Логин и пароль проверяются при входе: если их нет, `MissingCredentialsError`. Вызов метода, которому нужен CVAT, вне `with` даёт `RuntimeError`:

```text
list_projects() requires a context manager. Use: with CvatClient(cfg) as client: ...
```

### Свойства

| Свойство | Что возвращает |
|---|---|
| `host` | Адрес CVAT из настроек. |
| `organization` | Текущая организация сессии; `None` — личное пространство. |
| `default_organization` | Организация из настроек. |
| `is_ready` | `True`, если клиент открыт (`with`) или создан с `api=`. |
| `api` | Объект `CvatApiPort`, через который идут запросы. |

### Методы чтения

| Метод | Что делает |
|---|---|
| `list_organizations()` | Организации, в которых состоит пользователь. |
| `set_organization(org)` | Направляет следующие запросы в организацию `org`; `None` — личное пространство. |
| `list_projects()` | Все доступные проекты, список `ProjectInfo`. |
| `get_project(project_id)` | Один проект, `ProjectInfo`. |
| `resolve_project_id(project_spec)` | ID проекта по ID или имени. Число или строка из цифр возвращается как ID без запроса. |
| `find_project_by_name(name)` | `ProjectInfo` по имени без учёта регистра. Нет проекта: `ProjectNotFoundError`. Несколько: `Cveta2Error`. |
| `list_project_tasks(project_id)` | Задачи проекта, список `TaskInfo`. |
| `get_task(task_id)` | Одна задача, `TaskInfo`. |
| `get_task_size(task_id)` | Число кадров задачи. |
| `get_project_labels(project_id)` | Метки проекта, список `LabelInfo`. |
| `count_label_usage(project_id)` | Словарь «ID метки → число аннотаций» по всем задачам. Задачи, которые не удалось прочитать, пропускаются с предупреждением в журнале. |
| `label_usage(project_id)` | Объект с полями `counts` (тот же словарь), `skipped_task_ids` (ID задач, которые не удалось прочитать) и свойством `complete` (`True`, если прочитаны все задачи). |
| `list_new_completed_tasks(project_id, cutoff, known_task_ids)` | Задачи проекта со статусом CVAT `completed`, ID которых нет в `known_task_ids`, по возрастанию ID. `cutoff` на отбор не влияет. |
| `count_task_shapes(task_id)` | Число bbox и других фигур в задаче. |
| `count_task_label_shapes(task_id, label)` | Число фигур метки `label` в задаче. |

### Методы изменения задач

Эти методы ничего не спрашивают и сразу меняют данные в CVAT.

| Метод | Что делает |
|---|---|
| `set_task_jobs_status(task_id, *, stage=None, state=None)` | Ставит stage и/или state всем job задачи. Возвращает число job. Без `stage` и `state` — `Cveta2Error`. |
| `complete_task(task_id)` | Ставит всем job stage `acceptance` и state `completed`. Возвращает число job. |
| `delete_task(task_id)` | Удаляет задачу навсегда, вместе с данными и job. |
| `drop_label_annotations(task_id, label)` | Удаляет из задачи все фигуры метки `label`. Возвращает число удалённых. |

Для тех же действий есть функции `task_set_status`, `task_delete`, `task_drop_label`, `task_mark_deleted` (см. `docs/commands/task.md`).

### Выгрузка через клиент

`prepare_fetch(project_id, *, completed_only=False, ignore_task_ids=None, silent_task_ids=None, task_selector=None, project_name="")` читает список задач и метки проекта, применяет фильтры и возвращает `FetchContext`. Затем `CvatClient.fetch_one_task(client.api, task, ctx)` выгружает одну задачу и возвращает `TaskAnnotations`, или `None`, если задача пропущена: это задача без данных или CVAT ответил ошибкой 5xx, а `raise_on_failure` выключен. Это низкоуровневый путь: он не пишет CSV, не использует кэш аннотаций и не делит строки на файлы. Обычно удобнее `cveta2.fetch` и `cveta2.fetch_task`.

| Поле `FetchContext` | Значение |
|---|---|
| `tasks` | Задачи, отобранные для выгрузки, список `TaskInfo`. |
| `label_names` | Словарь «ID метки → имя». |
| `attr_names` | Словарь «ID атрибута → имя». |
| `host` | Адрес CVAT. |
| `project_name` | Имя проекта. |
| `raise_on_failure` | Прерывать ли выгрузку на первой ошибке 5xx (переменная `CVETA2_RAISE_ON_FAILURE`). |
| `all_task_ids` | ID всех задач проекта до фильтров, или `None`, если задачи выбирались по одной. |

У `CvatClient` есть и другие методы (создание задач, загрузка аннотаций и изображений). Их используют команды `upload` и `s3-sync`. Для своих скриптов используйте функции `cveta2.upload` и `cveta2.s3_sync`.

### CvatConfig

`cveta2.CvatConfig` — настройки подключения, которые принимает `CvatClient`.

| Поле | Тип | Значение |
|---|---|---|
| `host` | `str` | Адрес CVAT, без `/` в конце. |
| `organization` | `str \| None` | Организация; пустая строка превращается в `None`. |
| `username` | `str \| None` | Логин. |
| `password` | `str \| None` | Пароль. |
| `request_timeout` | `float \| None` | Тайм-аут запросов, секунды. В `from_env()` берётся из `CVETA2_DATA_TIMEOUT`. |

| Метод | Что делает |
|---|---|
| `CvatConfig.load(config_path=None, *, project_path=None)` | Собирает настройки из встроенных значений, личной конфигурации и переменных окружения (по возрастанию приоритета) с учётом общей конфигурации. `project_path` задаёт файл общей конфигурации явно (см. `docs/configuration.md`). |
| `CvatConfig.from_file(path)` | Только секция `cvat` файла. Нет файла — пустые настройки. |
| `CvatConfig.from_env()` | Только переменные окружения. |
| `cfg.merge(other)` | Новые настройки: непустые значения `other` заменяют значения `cfg`. |
| `cfg.require_credentials()` | Возвращает `cfg`, если есть логин и пароль, иначе `MissingCredentialsError`. |
| `cfg.save_to_file(path)` | Вызывает `ConfigurationError` с подсказкой запустить `cveta2 setup` для сохранения учётных данных. |

### CvatApiPort

`cveta2.CvatApiPort` — протокол (`typing.Protocol`) со всеми запросами к CVAT, которые делает `CvatClient`. Своя реализация передаётся как `CvatClient(api=...)`, например чтобы проверить скрипт без сервера.

## Исключения и предупреждения

Все исключения пакета наследуют `cveta2.Cveta2Error`. Чтобы поймать любую ошибку cveta2, достаточно `except cveta2.Cveta2Error`.

| Класс | Родитель | Когда возникает | Что содержит |
|---|---|---|---|
| `Cveta2Error` | `Exception` | Базовый класс. Сам вызывается при неверных аргументах, конфликте с общей конфигурацией, неоднозначном имени проекта или задачи и других ошибках без отдельного класса. | Текст сообщения. |
| `CvatApiError` | `Cveta2Error` | CVAT вернул ошибку, или запрос не удался после всех повторов. | `status_code`, `retry_after`, `diagnostics` (см. ниже). |
| `ProjectNotFoundError` | `Cveta2Error` | Проекта с таким именем нет. Несуществующий числовой ID обычно даёт `CvatApiError` с кодом 404. | Текст сообщения. |
| `TaskNotFoundError` | `Cveta2Error` | Задача не найдена по ID или имени. | Текст сообщения со списком доступных задач. |
| `TaskDataNotUploadedError` | `CvatApiError` | В задаче CVAT ещё нет загруженных данных (CVAT ответил `400 Data is not uploaded for the task yet`); сообщение называет ID задачи. Выгрузки такую задачу пропускают; исключение возникает в операциях, которым нужны кадры задачи, например при пометке кадров удалёнными. `fetch_task`, в котором данных нет ни в одной задаче, бросает `Cveta2Error`. | `status_code` (400), `diagnostics`. |
| `MissingCredentialsError` | `Cveta2Error` | Нет логина или пароля CVAT. | Текст с подсказкой, где их задать. |
| `MissingHostError` | `Cveta2Error` | Для подключения не указан адрес CVAT. Проверьте выбранный общий файл. | Текст с подсказкой. |
| `InteractiveModeRequiredError` | `Cveta2Error` | Только в CLI: нужен ответ пользователя, а интерактивный режим выключен или стандартный ввод не является терминалом. | Текст с подсказкой, какой флаг или переменную использовать. |
| `LabelsMismatchError` | `Cveta2Error` | Метки из CSV не найдены в проекте. | `unknown_labels`, `available_labels`. |
| `DatasetInputError` | `Cveta2Error`, `ValueError` | CSV нельзя прочитать как таблицу, профиль проверки неизвестен, каталог отчёта нельзя создать, или `verify` получил `clean=True` без `output_dir` либо для CSV со структурной ошибкой (см. `docs/commands/verify.md`). | Текст сообщения. |
| `MissingDecisions` | `Cveta2Error` (через внутренний класс `UploadError`) | Подготовке датасета не хватает решений. | `decisions`: кортеж с полями `kind` (`project`, `dataset_name`, `api_url`, `local_roots`), `message`, `choices`. |
| `DatasetWarning` | `UserWarning` | Не исключение, а предупреждение модуля `warnings`: проверка датасета нашла проблему, которую можно исправить, или отклонила строки. Выдаётся при `ValidationOptions(emit_warnings=True)` (по умолчанию). | Текст предупреждения. |

### Подробности CvatApiError

| Атрибут | Значение |
|---|---|
| `status_code` | HTTP-код ответа; `0`, если кода нет (например, сеть недоступна). |
| `retry_after` | Значение заголовка `Retry-After` в секундах или `None`. Это только подсказка о паузе. Она не доказывает, что неудавшаяся запись не была применена. |
| `diagnostics` | `CvatRequestDiagnostics` или `None`. |

Поля `diagnostics`:

| Поле | Значение |
|---|---|
| `operation` | Имя операции клиента, например `get_project_labels`. |
| `method` | HTTP-метод. |
| `endpoint` | Адрес запроса. |
| `resource_ids` | Пары «имя → ID», например `(("project_id", 123),)`. |
| `timestamp_utc` | Время ошибки, UTC. |
| `status_code` | HTTP-код. |
| `request_ids` | Пары «заголовок → ID запроса», например `X-Request-Id`. |
| `response_summary` | Краткий текст ответа CVAT. |

Текст исключения собран из этих полей. Пример для несуществующего проекта:

```text
CVAT: операция get_project_labels, GET https://cvat.example.com/api/projects/999999; HTTP 404; UTC 2026-01-01T12:00:00+00:00; project_id=999999; X-Request-Id=<id>; detail: No Project matches the given query.. Проверьте логи backend CVAT по времени и ID запроса.
```

Время и ID запроса помогают администратору CVAT найти запрос в журнале сервера.

```python
import cveta2

try:
    cveta2.get_labels(999999)
except cveta2.CvatApiError as error:
    print(error.status_code)
    if error.diagnostics is not None:
        print(error.diagnostics.endpoint, error.diagnostics.request_ids)
```

## Типы данных

### Записи аннотаций

`fetch` и `fetch_task` возвращают таблицы pandas. Их столбцы — `cveta2.CSV_COLUMNS`, в том же порядке. Каждая строка — одна запись одного из типов ниже. Значение каждого столбца описано на странице `docs/dataset-format.md`.

| Имя | Что это |
|---|---|
| `CSV_COLUMNS` | Кортеж имён столбцов CSV, по порядку. |
| `BBoxAnnotation` | Один bbox; `instance_shape="box"`. Содержит все столбцы `CSV_COLUMNS`. |
| `ImageWithoutAnnotations` | Изображение без аннотаций; `instance_shape="none"`. Поля bbox отсутствуют. |
| `DeletedImage` | Удалённое изображение; `instance_shape="deleted"`. Попадает в `deleted.csv`. |
| `AnnotationRecord` | Тип-объединение `BBoxAnnotation \| ImageWithoutAnnotations`, вариант выбирается по `instance_shape`. |
| `ProjectAnnotations` | `annotations` (список `AnnotationRecord`) и `deleted_images` (список `DeletedImage`). Метод `to_csv_rows()` даёт словари с ключами `CSV_COLUMNS` для записей `annotations`. |
| `TaskAnnotations` | `ProjectAnnotations` одной задачи плюс `task_id`, `task_name`, `issues_complete`. `TaskAnnotations.merge(list)` объединяет результаты задач в один `ProjectAnnotations`. |

У каждой записи есть метод `to_csv_row()`: словарь с ключами `CSV_COLUMNS`. У `BBoxAnnotation` поле `attributes` в этом словаре — строка JSON.

### Проекты, задачи, метки

| Тип | Поля |
|---|---|
| `ProjectInfo` | `id`, `name`. |
| `TaskInfo` | `id`, `name`, `status` (статус задачи в CVAT, например `annotation` или `completed`), `subset`, `updated_date`, `project_id`. |
| `LabelInfo` | `id`, `name`, `color`, `attributes` (список `LabelAttributeInfo`), `type`, `svg`, `sublabels`, `project_id`, `task_id`, `parent_id`, `has_parent`. |
| `LabelAttributeInfo` | `id`, `name`, `mutable`, `input_type`, `default_value`, `values`. |
| `IgnoredTask` | Запись списка игнорируемых задач: `id`, `name`, `description`, `silent`. |

### Значения job и split

| Имя | Значение |
|---|---|
| `JobStage` | Тип: `"annotation"`, `"validation"`, `"acceptance"`. |
| `JOB_STAGES` | Кортеж `("annotation", "validation", "acceptance")`. |
| `JobState` | Тип: `"new"`, `"in progress"`, `"completed"`, `"rejected"`. |
| `JOB_STATES` | Кортеж `("new", "in progress", "completed", "rejected")`. |
| `Split` | Тип split: `"train"`, `"val"`, `"test"`. |

### Результаты функций

| Тип | Кто возвращает | Поля |
|---|---|---|
| `PartitionResult` | `fetch`, `partition_annotations_df` | См. [ниже](#partition_annotations_df). |
| `UploadResult` | `upload` | `task_id`, `task_name`, `url`, `images`, `deleted`, `annotations`, `issues`. См. `docs/commands/upload.md`. |
| `WhatsNewResult` | `whats_new` | `tasks` (список `TaskInfo`), `cutoff` (наибольший ID завершённой задачи в `dataset.csv`; если завершённых нет, наибольший ID вообще). См. `docs/commands/whats-new.md`. |
| `ValidationResult` | `verify`, `verify_dataframe` | См. [ниже](#validationresult). |
| `PreparedDataset` | `prepare_dataset` | `directory`, `ready`, `validation`, `metadata`, `tasks`, `blockers`, `pending`, `changes`, `mark_changes`, `dropped_local_roots`, `split_prefilled`, `parent`. См. `docs/commands/verify.md`. |
| `Publication` | `upload_dataset` | `dataset_id`, `version`. |

### Параметры проверки

| Тип | Значение |
|---|---|
| `Profile` | Профиль проверки: `"cveta2"` или `"clearml-yolo"`. |
| `ValidationOptions` | Параметры проверки: `iou_threshold=0.99`, `check_images=False`, `image_root=None`, `base_dir=None`, `emit_warnings=True`. Неизвестное поле — ошибка. Подробнее: `docs/commands/verify.md`. |
| `Issue` | Одна находка проверки: `code`, `message`, `severity` (`"error"` или `"warning"`), `row_position` (номер строки входа с нуля), `columns`, `related_rows`, `iou`. |
| `PrepareOptions` | Параметры подготовки датасета. Подробнее: `docs/commands/verify.md`. |

#### ValidationResult

| Поле или метод | Значение |
|---|---|
| `profile` | Профиль, по которому шла проверка. |
| `clean` | Предлагаемые строки после удаления отклонённых и исправлений (DataFrame). |
| `broken` | Отклонённые строки без изменений (DataFrame). |
| `clean_row_positions`, `broken_row_positions` | Номера исходных строк с нуля. |
| `issues` | Все находки, кортеж `Issue`. |
| `input_row_count` | Число строк на входе. |
| `input_image_count`, `clean_image_count` | Число изображений на входе и в `clean`. |
| `checked_checks`, `skipped_checks` | Какие проверки выполнены и какие пропущены. |
| `structural_errors` | `True`, если таблица целиком не подходит (например, нет обязательных столбцов). |
| `is_valid` | `True`, если нет ни отклонённых строк, ни структурных ошибок. |
| `repairs` | Находки, которые предлагают исправление, а не отклоняют строку: `bbox_clipped` и `class_canonicalized`. |
| `requires_cleanup` | `True`, если есть отклонённые строки или исправления (`repairs`), которые нужно подтвердить. |
| `warnings` | Находки с `severity="warning"`. |
| `reasons_for(row_position)` | Все находки для одной исходной строки. |

## Функции без отдельной команды

### verify_dataframe

Проверяет таблицу в памяти, ничего не пишет на диск. Сигнатура и параметры — на странице `docs/commands/verify.md`.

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

Возвращает схему pandera для профиля проверки. Схема не приводит типы и не удаляет лишние столбцы. Обязательные столбцы:

| Профиль | Обязательные столбцы |
|---|---|
| `cveta2` | `image_name`, `image_width`, `image_height`, `instance_shape`, `instance_label`, `bbox_x_tl`, `bbox_y_tl`, `bbox_x_br`, `bbox_y_br` |
| `clearml-yolo` | `image_name`, `image_path`, `instance_label`, `bbox_x_tl`, `bbox_y_tl`, `bbox_x_br`, `bbox_y_br`, `split` |

```python
import cveta2

schema = cveta2.schema_for("clearml-yolo")
required = [name for name, column in schema.columns.items() if column.required]
```

Схема описывает только столбцы и значения отдельных ячеек. Полную проверку (дубликаты, IoU, границы изображения) делают `verify` и `verify_dataframe`.

### partition_annotations_df

```python
cveta2.partition_annotations_df(df: pd.DataFrame, deleted_images: list[DeletedImage]) -> PartitionResult
```

Делит таблицу аннотаций на части так же, как полная выгрузка. В `df` обязательны столбцы `image_name`, `task_id`, `job_stage`, `job_state`. Правила разбиения описаны на странице `docs/dataset-format.md`. Функция ничего не пишет на диск и не обращается к CVAT.

| Поле `PartitionResult` | Значение |
|---|---|
| `dataset` | Строки датасета (dataset, `dataset.csv`), DataFrame. |
| `obsolete` | Устаревшие аннотации, DataFrame. |
| `in_progress` | Строки в работе, DataFrame. |
| `deleted_images` | Удалённые изображения, список `DeletedImage`. |
| `pending_deletions` | Отложенные удаления, список `DeletedImage`. |
| `reopened_deletions` | Переоткрытые удаления, список `DeletedImage`. |

При записи `in_progress.csv` команда `fetch` добавляет к `in_progress` строки из `pending_deletions` и `reopened_deletions`.

Пример: заново разбить строки, выгруженные `fetch_task`.

```python
import cveta2

rows = cveta2.fetch_task([456, 457], "output/tasks", project="Retail shelves", download_images=False)
parts = cveta2.partition_annotations_df(rows, [])
print(len(parts.dataset), len(parts.obsolete), len(parts.in_progress))
```

Здесь список удалённых изображений пустой: `fetch_task` возвращает только строки аннотаций, а удалённые изображения пишет в `deleted.csv`. Такое разбиение не учитывает удаления, поэтому результат может отличаться от полной выгрузки: удалённое изображение остаётся в `dataset`. Если удаления важны, используйте `cveta2.fetch`: он учитывает их сам и возвращает готовый `PartitionResult`.

## Управляемый датасет

`ManagedDataset.init` выгружает источники в новый каталог. Передавайте источники в том же порядке, в котором они должны использоваться при совпадении `image_name` у CSV без ID задачи.

```python
from cveta2 import ManagedDataset

draft = ManagedDataset.init(
    "./first",
    reference="Quality/Steel/defects",
    api_url="https://registry.example/classes",
    sources=["cvat:123", "s3://example-bucket/annotations/extra.csv"],
    save_tasks=True,
)
print(draft.directory / "dataset.csv")
```

Чтобы получить рабочую копию опубликованной версии, передайте ссылку на набор или точный `version_id`. Файлы копии можно редактировать независимо от ClearML и его локального кэша.

```python
from cveta2 import ManagedDataset

checkout = ManagedDataset.get("Quality/Steel/defects", output="./defects")
# Или ManagedDataset.get(version_id="VERSION_ID", output="./older-defects")
print(checkout.directory)
```

Откройте скачанный каталог на любой машине и проверьте согласованность его файлов без сети.

```python
from cveta2 import ManagedDataset

dataset = ManagedDataset.open("./defects")
metadata = dataset.metadata
print(metadata.clearml.project, metadata.clearml.dataset)
result = dataset.verify()
for finding in result.findings:
    print(finding.message)
for blocker in result.blockers:
    print(blocker)
```

Свойство `metadata` при каждом обращении читает текущий `dataset.yaml`. Чтобы разобрать уже прочитанный текст или UTF-8 байты в памяти, передайте их в `ManagedDataset.parse_yaml`. Для локального чтения и проверки версии подключение к сервисам не требуется.

Чтобы передать сведения о ходе операции в свой журнал, оберните вызов в `with ManagedDataset.observe_progress(observer):`. Функция `observer` получает этап `event.stage`, состояние `event.status` и время этапа в секундах `event.elapsed`.

Обновить рабочую копию, проверить её относительно текущего реестра и опубликовать подготовленную разметку можно из того же объекта:

```python
draft = dataset.update(output="./next")
review = draft.verify(for_publish=True, output="./next-review")
print(review.report_path, review.errors_csv)
if review.ready and not review.changes.quarantined_images:
    version = draft.publish()
    print(version.dataset_id, version.version)
```

Для обновления непосредственно из ClearML используйте `ManagedDataset.update_from("Quality/Steel/defects", output="./next")`. Отчёт и таблицу замечаний можно изучить до публикации.
