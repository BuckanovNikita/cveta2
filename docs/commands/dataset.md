# cveta2 dataset

`cveta2 dataset` ведёт [управляемый датасет](../../GLOSSARY.md#managed-datasets) от первой выгрузки до версии в ClearML: разметка из проектов CVAT и CSV в S3 собирается в локальный каталог, вы правите его файлы, проверяете их и публикуете новую версию. Для этого цикла есть пять подкоманд: `init`, `get`, `update`, `verify` и `publish`.

Какие каталоги создаёт каждая подкоманда и что она читает:

```mermaid
flowchart LR
    S["Источники:<br/>проекты CVAT и CSV в S3"] -- "init" --> D["Черновик"]
    V["Финализированная версия ClearML"] -- "get" --> W["Рабочая копия"]
    W -- "update" --> D
    V -- "update по ссылке" --> D
    D -- "update" --> D2["Новый черновик"]
    D -- "verify for-publish" --> R["Каталог проверки:<br/>report.json, errors.csv, preview"]
    D -- "publish" --> N["Новая версия ClearML"]
    W -- "verify" --> L["Локальная проверка без сети"]
```

`init` и `update` создают [черновик](../../GLOSSARY.md#managed-datasets), а `get` — [рабочую копию](../../GLOSSARY.md#managed-datasets). Свой входной каталог не меняет ни одна подкоманда, кроме `publish`: она записывает в черновик результат публикации. Состав файлов описан в разделе [«Управляемый датасет»](../dataset-format.md#управляемый-датасет), полные сценарии с первой и следующей версией — в [managed-workflow.md](../managed-workflow.md).

## Примеры

```bash
cveta2 dataset init ./first \
  --clearml-project Quality/Steel --dataset-name defects \
  --api-url https://registry.example/classes \
  --source cvat:123 --source cvat:456 --source s3://example-bucket/annotations/extra.csv
```

Три [источника](../../GLOSSARY.md#managed-datasets) выгружаются в новый каталог `./first`, а столбец `split` в `./first/dataset.csv` остаётся пустым. Заполните его значениями `train`, `val` или `test` и запустите:

```bash
cveta2 dataset verify ./first --for-publish
cveta2 dataset publish ./first
```

Первая команда проверяет черновик и складывает результат в [каталог проверки](../../GLOSSARY.md#managed-datasets) `./first-review`. Вторая ещё раз проверяет черновик и публикует его как новую версию `Quality/Steel/defects`.

```bash
cveta2 dataset get Quality/Steel/defects
cveta2 dataset update --from-dir ./defects --output ./next
```

Первая команда скачивает последнюю финализированную версию в `./defects`, вторая заново читает источники и пишет черновик следующей версии в `./next`. Правки из `./defects` переходят в `./next`, если [выбранная разметка изображения](../../GLOSSARY.md#managed-datasets) осталась прежней; подробное правило — в разделе [«Что `update` берёт из входного каталога и что читает заново»](#что-update-берёт-из-входного-каталога-и-что-читает-заново).

## Общие правила вывода

Все подкоманды пишут сообщения в stderr, в stdout сам cveta2 ничего не пишет. `verify --for-publish` и `publish` перенаправляют в stderr и вывод ClearML SDK, а `get` и `update` по ссылке — нет.

Каждый этап печатает строку, когда начинается и когда заканчивается:

```text
Чтение реестра классов · started (0.0s)
Чтение реестра классов · finished (0.4s)
```

Пока команда работает, каждые 10 секунд для текущего этапа появляется строка со статусом `waiting` и временем с начала этапа; в терминале эта строка перезаписывается на месте. Этап с ошибкой заканчивается статусом `failed`, прерванный — статусом `interrupted`. Между этими строками могут появляться строки журнала уровня `DEBUG`. В примерах ниже строки `started` и `finished` опущены.

Коды завершения общие для всех подкоманд:

| Код | Когда |
| --- | --- |
| `0` | Подкоманда выполнена. |
| `1` | Подкоманда остановилась с сообщением. Сообщение cveta2 выводится как есть, ошибка файловой системы — как `Ошибка ввода-вывода: <класс>: <текст>`, ошибка в файлах конфигурации — как `Некорректная конфигурация: <поле>: <правило>. Проверьте YAML и переменные окружения.` |
| `2` | Неверные аргументы. argparse печатает строку `usage` и причину. |

Ни одна подкоманда `cveta2 dataset` ничего не спрашивает в терминале, поэтому раздела об интерактивном режиме на этой странице нет.

## init

`cveta2 dataset init` выгружает источники в новый черновик. Используйте её, когда в ClearML ещё нет ни одной версии датасета.

### Примеры

```bash
cveta2 dataset init ./first \
  --clearml-project Quality/Steel --dataset-name defects \
  --api-url https://registry.example/classes \
  --source cvat:123 --source cvat:456
```

Задачи двух проектов CVAT выгружаются в `./first`, но в `dataset.csv` попадает разметка только [завершённых задач](../../GLOSSARY.md#fetch-and-partition).

```bash
cveta2 dataset init ./first \
  --clearml-project Quality/Steel --dataset-name defects \
  --api-url https://registry.example/classes \
  --source cvat:123 --source s3://example-bucket/annotations/extra.csv \
  --raw --save-tasks
```

Здесь источники — проект CVAT и CSV из S3. С флагом `--raw` все строки CVAT сохраняются в `extended/raw.csv.tar.gz`, а `--save-tasks` сохраняет отдельную таблицу для каждой задачи.

### Синтаксис и аргументы

```text
cveta2 dataset init [-h] --clearml-project CLEARML_PROJECT
                    --dataset-name DATASET_NAME --api-url API_URL
                    --source SOURCE [--raw] [--save-tasks]
                    directory
```

| Аргумент | По умолчанию | Описание |
| --- | --- | --- |
| `directory` | обязателен | Каталог нового черновика. Он не должен существовать, даже пустым. |
| `--clearml-project CLEARML_PROJECT` | обязателен | Проект ClearML для будущих версий. Подпроекты разделяются `/`, например `Quality/Steel`. |
| `--dataset-name DATASET_NAME` | обязателен | Имя датасета в ClearML. Имя не может содержать `/` или `\`. |
| `--api-url API_URL` | обязателен | [API классов](../../GLOSSARY.md#classes): URL, по которому команда читает [реестр классов](../../GLOSSARY.md#classes). Только HTTP или HTTPS, без логина и пароля в URL. |
| `--source SOURCE` | обязателен | Источник: `cvat:<ID проекта>` или точный объект `s3://bucket/key.csv`. Флаг повторяется для каждого источника, и порядок флагов задаёт [порядок источников](../../GLOSSARY.md#managed-datasets). Один и тот же источник можно указать только один раз. |
| `--raw` | выключен | Сохранить все строки источников CVAT, включая удаления, в `extended/raw.csv.tar.gz`. Следующий `update` берёт из этого архива неизменённые задачи и не читает их из CVAT. |
| `--save-tasks` | выключен | Сохранить строки разметки каждой задачи CVAT в `extended/.tasks/task_<ID>.csv.tar.gz`. Задача без строк разметки архива не получает. |

### Как это работает

1. Команда без сети проверяет аргументы: имя датасета, ссылку `<проект>/<имя>`, адрес API классов и каждый `--source`.
2. Убеждается, что каталога `directory` нет.
3. Читает реестр классов по `--api-url`.
4. Обходит источники в порядке флагов `--source`.
   - Проект CVAT: команда читает список задач и jobs. Задачи из [списка игнорируемых задач](../../GLOSSARY.md#fetch-and-partition) (он описан в [ignore.md](ignore.md)) отмечаются как `ignored`, [задачи без данных](../../GLOSSARY.md#fetch-and-partition) — как `no-data`, и ни те ни другие не читаются. Каждую остальную задачу команда выгружает целиком, а после выгрузки сверяет время изменения задачи и её jobs с прочитанным ранее. При ошибке 5xx от CVAT команда останавливается, а не пропускает задачу, и переменная `CVETA2_RAISE_ON_FAILURE` на это не влияет. `dataset update` действует так же.
   - CSV в S3: команда запрашивает версию объекта или ETag (S3 HEAD) и затем читает именно эту версию объекта.
5. Строки каждого проекта CVAT делятся на три таблицы, как в `cveta2 fetch`: [устаревшие аннотации](../../GLOSSARY.md#fetch-and-partition), строки [в работе](../../GLOSSARY.md#fetch-and-partition) и [удалённые изображения](../../GLOSSARY.md#fetch-and-partition). Строки CSV в эти таблицы не попадают.
6. Для каждого `image_name` выбирается одна разметка по правилу ниже.
7. Во всех строках `dataset.csv` очищается `split`, даже если источник его заполнил.
8. Команда ищет каталоги [кэша изображений](../../GLOSSARY.md#images-and-caches), где лежат файлы из `image_path`, и записывает эти каталоги в `dataset.yaml`.
9. Все файлы команда пишет во временный каталог `.cveta2-managed-*` рядом с `directory` и затем переименовывает его в `directory`. Если любой шаг завершился ошибкой, `directory` не появляется.

Сеть (реестр классов, CVAT и S3) нужна на шагах 3 и 4.

#### Какая разметка попадает в `dataset.csv`

Кандидат — это все строки одного `image_name` из одного источника и одной задачи; строка CSV без `task_id` относится к задаче 0. Задача CVAT даёт кандидата, только если она прочитана и завершена, а строки CSV участвуют всегда, даже с ID незавершённой задачи.

Выбранной разметкой изображения становится кандидат с наибольшим ID задачи, а при равных ID — кандидат из источника, указанного раньше. Все строки изображения в `dataset.csv` берутся из неё, остальные кандидаты туда не попадают.

Если выбранная разметка — удаление, изображения в `dataset.csv` нет, и кандидат с меньшим ID его не заменяет. Удаление остаётся выбранной разметкой и тогда, когда более новая незавершённая задача снова открыла удалённое изображение: в `dataset.csv` оно не вернётся, пока эта задача в CVAT не будет завершена.

Если кандидаты указывают разные `image_width` или `image_height`, команда останавливается. Кандидат без размера или с нулевым размером, например удаление, в этом сравнении не участвует.

Путь строк одного `image_name`:

```mermaid
flowchart TD
    A["Строки одного image_name<br/>из всех источников"] --> G["Кандидаты: источник и ID задачи<br/>CSV без task_id - задача 0"]
    G --> C{"Кандидат из незавершённой<br/>задачи CVAT?"}
    C -- "да" --> X["Не участвует в выборе"]
    C -- "нет" --> S{"Размеры изображения<br/>у кандидатов совпадают?"}
    S -- "нет" --> E["Команда останавливается"]
    S -- "да" --> M["Выбран наибольший ID задачи,<br/>при равенстве - более ранний источник"]
    M --> D{"Выбранная разметка - удаление?"}
    D -- "да" --> O["Изображения нет в dataset.csv"]
    D -- "нет" --> Y["Все строки выбранной разметки<br/>в dataset.csv, split пустой"]
```

### Результат

В каталоге `directory` появляются:

- `dataset.yaml` с источниками, назначением в ClearML, API классов и каталогами изображений, но без блока `classes`.
- `tasks.yaml` — [снимок источников](../../GLOSSARY.md#managed-datasets) вместе с ответом реестра классов; `expected_parent` в нём `null`.
- `dataset.csv` с выбранной разметкой и пустым столбцом `split`.
- `extended/obsolete.csv.tar.gz`, `extended/in_progress.csv.tar.gz`, `extended/deleted.csv.tar.gz` — [архивы `extended/`](../../GLOSSARY.md#managed-datasets). С `--raw` к ним добавляется `extended/raw.csv.tar.gz`, с `--save-tasks` — `extended/.tasks/task_<ID>.csv.tar.gz`.

Каждый архив содержит один CSV и читается через `pandas.read_csv`. Поля файлов описаны в разделе [«Управляемый датасет»](../dataset-format.md#управляемый-датасет).

Последняя строка в stderr называет каталог:

```text
Черновик готов: /home/user/first
```

Перед публикацией заполните `split` в `dataset.csv` значениями `train`, `val` или `test`.

#### Коды завершения

| Код | Когда |
| --- | --- |
| `0` | Черновик создан. |
| `1` | Ошибка в аргументах, источниках или при записи. Каталог `directory` не создан. |
| `2` | Не указан обязательный аргумент. |

### Частые ошибки

**`Output /home/user/first already exists. Choose a different --output directory.`**

Каталог `directory` уже существует (даже пустой) или это символическая ссылка. Флага `--output` у `init` нет, поэтому укажите другой путь в `directory`.

**`Expected a numeric project ID after cvat:`**

После `cvat:` стоит не число. Укажите числовой ID проекта CVAT, например `cvat:123`.

**`uri: Value error, Expected an exact s3://bucket/key object URI without credentials, query or fragment`**

Источник не начинается с `cvat:`, и это не точный объект S3. Укажите полный ключ CSV, например `s3://example-bucket/annotations/extra.csv`: префикс с `/` на конце, параметры после `?` и логин в URI не принимаются.

**`sources: Value error, Duplicate source identity in sources`**

Один проект или один объект S3 указан дважды. Оставьте один флаг `--source`.

**`Укажите в --dataset-name имя набора без разделителей пути.`**

В `--dataset-name` есть `/` или `\`, или имя пустое, `.` или `..`. Подпроекты укажите в `--clearml-project`.

**`Use a ClearML dataset reference in the form PROJECT[/SUBPROJECT...]/DATASET.`**

В `--clearml-project` есть `\`, пустая часть (например, `Quality//Steel`) или часть `.` или `..`. Исправьте имя проекта.

**`api_url: Value error, Class API must be HTTP(S) without embedded credentials`**

Адрес API классов не HTTP или HTTPS либо содержит логин. Укажите публичный адрес, например `https://registry.example/classes`.

**`Class API request failed; check its URL, connectivity and timeout`**

Реестр классов недоступен: проверьте URL и сеть. Если реестр ответил кодом ошибки HTTP, сообщение будет другим: `Class API returned HTTP <код>; check the public endpoint`.

**`Учётные данные CVAT не настроены. Задайте CVAT_USERNAME и CVAT_PASSWORD или запустите cveta2 setup.`**

Для источника CVAT нужны учётные данные. Настройте их по [setup.md](setup.md) или [configuration.md](../configuration.md).

**`S3 HEAD failed for s3://example-bucket/annotations/extra.csv (NoCredentialsError)`**

cveta2 не смог прочитать объект S3; в скобках — класс ошибки. Проверьте ключи доступа к S3 и путь к объекту. Если ошибка случилась при чтении содержимого, сообщение начинается с `S3 GET failed for`.

**`Conflicting dimensions for 'steel.jpg': {(200.0, 100.0): ('s3-csv', 's3://example-bucket/annotations/extra.csv'), (90.0, 100.0): ('cvat-project', 123)}`**

Источники указывают разный размер одного изображения; сообщение называет каждый размер и его источник. Исправьте `image_width` и `image_height` в неверном источнике и повторите команду. Если размеры расходятся внутри одного источника, сообщение выглядит так: `Conflicting dimensions for 'steel.jpg' in <источник>: {...}`.

**`s3://example-bucket/annotations/extra.csv, row 2: invalid task_id '1.5'`**

В CSV есть `task_id`, но это не целое неотрицательное число. Номер строки считается вместе с заголовком. Исправьте ячейку или оставьте её пустой.

**`CVAT task 15 changed during fetch. Retry the update.`**

Задачу изменили во время выгрузки — повторите команду. `init` выводит это же сообщение, хотя в нём сказано `update`. Похожее сообщение `CVAT task 15 lost its data during fetch. Retry the update.` значит, что у задачи пропали данные.

**`S3 returned a different ETag for s3://example-bucket/annotations/extra.csv. Retry the update.`**

Объект S3 изменили между запросом версии и чтением — повторите команду. Для объекта с версиями сообщение начинается с `S3 returned a different version for`.

**`s3://example-bucket/annotations/extra.csv: missing annotation columns ['bbox_x_br', 'bbox_x_tl', 'bbox_y_br', 'bbox_y_tl', 'image_height', 'image_width', 'instance_label', 'instance_shape']`**

В CSV нет обязательных столбцов, сообщение их перечисляет. Добавьте столбцы в CSV и повторите команду.

**`Cannot read configuration <путь>: FileNotFoundError`**

Путь к [общей конфигурации](../../GLOSSARY.md#configuration) задан, но файла по этому пути нет. Проверьте путь по [configuration.md](../configuration.md).

### Из Python

```python
ManagedDataset.init(
    directory: str | Path,
    *,
    reference: str,
    api_url: str,
    sources: Sequence[str],
    raw: bool = False,
    save_tasks: bool = False,
) -> ManagedDataset
```

`reference` — ссылка `<проект>/<имя>`, где часть после последнего `/` становится именем датасета; остальные параметры соответствуют флагам CLI. Метод возвращает объект `ManagedDataset`, в поле `directory` которого лежит абсолютный путь черновика. Ошибки cveta2 — подклассы `Cveta2Error`. Строки прогресса, как и в CLI, идут в stderr.

```python
from cveta2 import ManagedDataset

dataset = ManagedDataset.init(
    "./first",
    reference="Quality/Steel/defects",
    api_url="https://registry.example/classes",
    sources=["cvat:123", "s3://example-bucket/annotations/extra.csv"],
)
print(dataset.directory)
```

## get

`cveta2 dataset get` скачивает одну финализированную версию ClearML в рабочую копию. Используйте её, чтобы посмотреть, проверить или поправить опубликованную версию.

### Примеры

```bash
cveta2 dataset get Quality/Steel/defects
```

Команда скачивает последнюю финализированную версию `defects` из проекта `Quality/Steel` в `./defects`.

```bash
cveta2 dataset get --from-version VERSION_ID --output ./older-defects
```

Версия с ID `VERSION_ID` скачивается в `./older-defects`.

### Синтаксис и аргументы

```text
cveta2 dataset get [-h] [--from-version VERSION_ID] [--output OUTPUT]
                   [reference]
```

Укажите `reference` или `--from-version`, но не оба.

| Аргумент | По умолчанию | Описание |
| --- | --- | --- |
| `reference` | — | Ссылка `<проект>[/<подпроект>...]/<имя>`. Всё до последнего `/` — точное имя проекта ClearML. Команда берёт последнюю финализированную версию с этим именем. |
| `--from-version VERSION_ID` | — | ID финализированной версии ClearML. |
| `--output OUTPUT` | `./<имя датасета>` | Каталог рабочей копии: его не должно быть или он должен быть пустым. Имя по умолчанию берётся из скачанной версии. |

### Как это работает

1. Без сети команда проверяет формат ссылки или то, что ID не пустой.
2. По ссылке команда ищет финализированные версии в проекте ClearML из ссылки, без подпроектов и архивных версий, и берёт последнюю версию с этим именем. По `--from-version` она берёт версию с этим ID, и эта версия должна быть финализирована. Дальше все файлы скачиваются по найденному ID, так что версия, которая появится во время скачивания, в копию не попадёт.
3. Команда проверяет каталог `--output`: его не должно быть или он должен быть пустым. Эта проверка идёт уже после обращения к ClearML.
4. Команда проверяет, что в версии есть `dataset.yaml`, `tasks.yaml` и `dataset.csv`, и сначала скачивает `dataset.yaml` и `tasks.yaml`. Назначение в `dataset.yaml` должно совпадать с проектом и именем версии, а в самом `dataset.yaml` должен быть блок `classes`; список файлов версии должен совпадать со списком архивов в `tasks.yaml`.
5. Затем скачиваются остальные файлы: каждый копируется из кэша ClearML SDK как обычный файл с правом записи, и правка копии кэш не меняет.
6. В `.cveta2/checkout.yaml` команда записывает ID версии, проект, имя и блок `classes` версии в поле `published_classes`.
7. Если в `dataset.csv` есть заполненные `split`, команда сохраняет их в `.cveta2/splits.yaml`.
8. Копия собирается во временном каталоге, который затем переименовывается в `--output`. Если шаг завершился ошибкой, каталог `--output` остаётся в прежнем виде: его нет или он пуст.

Команде нужен только ClearML: CVAT, CSV-источники в S3, изображения и реестр классов не нужны.

Храните каталог `.cveta2/` вместе с копией: `update` и `publish` берут [expected parent](../../GLOSSARY.md#managed-datasets) из `.cveta2/checkout.yaml`, а `update`, кроме того, берёт из `.cveta2/splits.yaml` split изображений, которые вы удалили из `dataset.csv`.

### Результат

В каталоге `--output` появляются все файлы версии и каталог `.cveta2/` (состав описан в разделе [«Управляемый датасет»](../dataset-format.md#управляемый-датасет)). В stderr команда выводит, например, такие строки:

```text
Рабочая копия сохранена в /home/user/defects.
cveta2 dataset verify /home/user/defects
```

Вторая строка — команда для [локальной проверки](../../GLOSSARY.md#managed-datasets) этой копии.

#### Коды завершения

| Код | Когда |
| --- | --- |
| `0` | Рабочая копия создана. |
| `1` | Версия не найдена, ClearML недоступен, каталог занят, версия создана не через `dataset publish`, ссылка неверна или ID версии пустой. |
| `2` | Не указан ни `reference`, ни `--from-version`, или указаны оба. |

### Частые ошибки

**`Use a ClearML dataset reference in the form PROJECT[/SUBPROJECT...]/DATASET.`**

В ссылке нет `/`, есть пустая часть или часть `.` или `..`. Укажите ссылку вида `Quality/Steel/defects`.

**`Supply a nonempty ClearML version ID.`**

В `--from-version` пустая строка или пробелы. Укажите ID версии.

**`Cannot resolve a finalized managed ClearML dataset; check ClearML configuration, credentials and connectivity (<текст ClearML SDK>)`**

ClearML SDK не настроен или сервер недоступен; в скобках — текст ClearML SDK. Проверьте настройки ClearML и сеть.

**`No finalized dataset Quality/Steel/defects. Use cveta2 dataset init to start a new dataset.`**

В проекте нет финализированной версии с таким именем. Проверьте ссылку, а для нового датасета используйте `init`.

**`ClearML did not return finalized dataset VERSION_ID.`**

Версия с этим ID не финализирована. Укажите ID финализированной версии.

**`Output /home/user/defects already exists. Choose a different --output directory.`**

Каталог не пустой. Укажите другой `--output`.

**`ClearML dataset name cannot select a local directory. Supply --output.`**

Имя датасета нельзя использовать как имя каталога. Укажите `--output`.

**`ClearML dataset is missing managed payload files: tasks.yaml.`**

В версии нет файла, который нужен управляемому датасету. Такая версия не подходит для `get`.

**`The finalized version does not contain frozen classes in dataset.yaml.`**

В `dataset.yaml` версии нет блока `classes`. Такую версию `get` не скачивает.

**`ClearML dataset manifest differs from the archives declared in tasks.yaml.`**

Список файлов версии не совпадает с `tasks.yaml`. Сообщите владельцу версии.

**`Invalid managed file <путь>/dataset.yaml: <поле>: <правило>`**

Файл `dataset.yaml` версии не в формате управляемого датасета; сообщение перечисляет каждое неверное поле через `;`, например `format: Field required`. Так бывает с версией, которую опубликовала `cveta2 upload-dataset`: в её `dataset.yaml` нет `format` и `sources`, и `get` такую версию не скачивает. `<путь>` лежит во временном каталоге `.cveta2-managed-*` рядом с `--output`.

### Из Python

```python
ManagedDataset.get(
    reference: str | None = None,
    *,
    version_id: str | None = None,
    output: str | Path | None = None,
) -> ManagedDataset
```

Передайте `reference` или `version_id`. Если не передан ни один или переданы оба, метод выбрасывает `Cveta2Error` с текстом `Supply exactly one ClearML reference or --from-version ID.` Поле `directory` результата содержит абсолютный путь рабочей копии.

```python
from cveta2 import ManagedDataset

dataset = ManagedDataset.get("Quality/Steel/defects", output="./defects")
print(dataset.metadata.classes)
```

## update

`cveta2 dataset update` заново читает источники и пишет новый черновик. Ваши правки в `dataset.csv` переходят в него, если выбранная разметка изображения осталась прежней. Запускайте команду перед каждой следующей версией.

### Примеры

```bash
cveta2 dataset update --from-dir ./defects --output ./next
```

Команда берёт рабочую копию `./defects` с вашими правками и пишет черновик в `./next`.

```bash
cveta2 dataset update Quality/Steel/defects --output ./next
```

Команда скачивает последнюю финализированную версию во временный каталог и обновляет её, а после работы удаляет временную копию.

```bash
cveta2 dataset update --from-version VERSION_ID --output ./next --raw
```

Здесь обновляется версия `VERSION_ID`, а в новом черновике сохраняется `extended/raw.csv.tar.gz`.

### Синтаксис и аргументы

```text
cveta2 dataset update [-h] [--from-version VERSION_ID]
                      [--from-dir FROM_DIR] [--output OUTPUT] [--raw]
                      [--save-tasks]
                      [reference]
```

Укажите ровно один из `reference`, `--from-version` и `--from-dir`.

| Аргумент | По умолчанию | Описание |
| --- | --- | --- |
| `reference` | — | Ссылка `<проект>[/<подпроект>...]/<имя>`. Команда берёт последнюю финализированную версию, как `get`. |
| `--from-version VERSION_ID` | — | ID финализированной версии ClearML. |
| `--from-dir FROM_DIR` | — | Локальный каталог: черновик или рабочая копия. Команда его не меняет. |
| `--output OUTPUT` | `./<имя датасета>` | Каталог нового черновика. Он не должен существовать, даже пустым. Имя по умолчанию берётся из `clearml.dataset` в `dataset.yaml` входного каталога. |
| `--raw` | выключен | Сохранить `extended/raw.csv.tar.gz` в новом черновике. |
| `--save-tasks` | выключен | Сохранить `extended/.tasks/task_<ID>.csv.tar.gz` в новом черновике. |

`--raw` и `--save-tasks` относятся только к новому черновику: архив, которого вы не запросили, в него не попадает, даже если он был во входном каталоге.

### Как это работает

1. С `reference` или `--from-version` команда скачивает версию во временный каталог, как `get`, и дальше работает с этой копией как с `--from-dir`.
2. Команда читает `dataset.yaml`, `tasks.yaml` и `dataset.csv` входного каталога.
3. Проверяет, что каталога `--output` нет.
4. Читает архивы, перечисленные в `tasks.yaml`. Expected parent команда берёт из `.cveta2/checkout.yaml`, а если этого файла нет — из `expected_parent` в `tasks.yaml`. Split изображений она собирает из `.cveta2/splits.yaml` и заполненных `split` в `dataset.csv`.
5. Читает текущее состояние источников в порядке `dataset.yaml`: список задач и jobs проекта CVAT, версию или ETag объекта S3. Источники, которые вы добавили, убрали или переставили в `dataset.yaml`, учитываются.
6. Решает, что читать заново (правило ниже).
7. Снова выбирает разметку изображения по правилу из раздела [`init`](#какая-разметка-попадает-в-datasetcsv).
8. Для каждого изображения решает, оставить ли строки из входного `dataset.csv`.
9. Читает реестр классов и записывает его ответ в новый `tasks.yaml`. Если реестр изменился, строка этапа `Снимок источников` перечисляет изменения, например `#42 name: 'Unused' → 'Renamed'`, `#0 + Added`, `#-1 − Removed`.
10. Пишет черновик во временный каталог (туда же — `.cveta2/splits.yaml`, если известен split хотя бы одного изображения) и затем переименовывает этот каталог в `--output`. Если шаг завершился ошибкой, `--output` не появляется, а входной каталог не меняется.

Сеть нужна на шагах 5, 6 и 9, а на шаге 1 — если указаны ссылка или ID версии.

#### Что `update` берёт из входного каталога и что читает заново

Разметку команда не читает, если состав источников и их состояние не изменились, то есть выполнены три условия:

- список источников, задач и jobs совпадает со снимком источников;
- у каждого объекта S3 те же версия или ETag;
- архивы `raw` и `.tasks`, которые вы запросили, уже есть во входном каталоге.

Тогда `dataset.csv` и архивы переносятся как есть, со всеми правками.

Если не выполнено хотя бы одно условие, команда заново читает все CSV из S3. Задачу CVAT она берёт из архива `extended/raw.csv.tar.gz` входного каталога, если архив есть, сервер и организация CVAT те же, а запись о задаче в снимке не изменилась; флаг `--raw` в текущем запуске на это не влияет. Остальные задачи читаются из CVAT.

Когда команда читает источники заново, строки изображения, которого нет ни в одном источнике (например, добавленного вручную), в новый черновик не попадают.

После нового выбора команда сравнивает выбранную разметку изображения с прежней:

- Тот же источник и та же задача: строки изображения остаются из входного `dataset.csv` вместе с вашими правками bbox, меток и `split`, а изображение, которое вы удалили из `dataset.csv`, так и остаётся удалённым. Для этого `task_id` в оставленных строках должен совпадать с ID задачи выбранной разметки.
- Другой источник или другая задача: команда берёт свежие строки из источника, а `split` — из `.cveta2/splits.yaml` и заполненных `split` входного `dataset.csv`; если там его нет, `split` остаётся пустым. Например, вы удалили изображение, а потом более новая задача заменила его разметку: изображение возвращается в `dataset.csv`, и его split команда берёт из `.cveta2/splits.yaml` входного каталога. У черновика после `init` этого файла нет, поэтому у такого изображения split остаётся пустым.

Строки CSV с ненулевым `task_id` подчиняются правилу для задач: если источник и `task_id` выбранной разметки прежние, строки остаются из входного `dataset.csv`, даже если объект S3 изменился. Строки CSV без `task_id` остаются из входного `dataset.csv` только в двух случаях: если объект S3 не изменился или если команда прочитала прежнюю версию объекта через S3 VersionId и строки изображения в ней совпадают с текущими. Прочитать прежнюю версию можно, только если в снимке записан её VersionId. Иначе команда берёт строки текущего объекта.

```mermaid
flowchart TD
    A["Состояние источников сейчас"] --> B{"Источники, задачи, jobs и объекты S3<br/>не изменились, архивы есть?"}
    B -- "да" --> C["dataset.csv и архивы переносятся<br/>без чтения разметки"]
    B -- "нет" --> D["CSV из S3 читаются заново"]
    D --> E{"Задача CVAT не изменилась<br/>и во входном каталоге есть raw?"}
    E -- "да" --> F["Строки задачи из raw-архива"]
    E -- "нет" --> G["Задача читается из CVAT"]
    F --> H["Новый выбор разметки изображения"]
    G --> H
    H --> Z{"Выбранная разметка - удаление?"}
    Z -- "да" --> O["Изображения нет в dataset.csv"]
    Z -- "нет" --> I{"Тот же источник и та же задача?<br/>Для CSV без task_id: объект или строки не изменились?"}
    I -- "да" --> J["Строки и удаление<br/>из входного dataset.csv"]
    I -- "нет" --> K["Свежие строки источника,<br/>split из .cveta2/splits.yaml и dataset.csv"]
    C --> R["Чтение реестра классов, запись черновика"]
    J --> R
    K --> R
    O --> R
```

Блок `classes` в `dataset.yaml` нового черновика:

- с `reference` и `--from-version` команда его удаляет;
- с `--from-dir` для рабочей копии команда удаляет его, если он совпадает с классами в `.cveta2/checkout.yaml`, а изменённый вами блок остаётся;
- если во входном черновике блока `classes` нет, новый черновик его тоже не получает.

В `expected_parent` нового `tasks.yaml` команда записывает ID из `.cveta2/checkout.yaml` входного каталога, а если этого файла нет — `expected_parent` из `tasks.yaml` входного каталога.

`dataset publish` не меняет `tasks.yaml` черновика и не пишет `.cveta2/checkout.yaml`, поэтому у опубликованного черновика остаётся прежний expected parent. Не обновляйте опубликованный черновик через `--from-dir`: проверка нового черновика остановится с сообщением `The latest finalized ClearML version differs from the draft's expected parent.` После публикации обновляйте датасет из версии в ClearML, например `cveta2 dataset update Quality/Steel/defects --output ./next`.

### Результат

В `--output` появляется черновик с тем же составом файлов, что после `init`, и ещё `.cveta2/splits.yaml`, если известен split хотя бы одного изображения. Последняя строка в stderr:

```text
Обновлённый черновик: /home/user/next
```

#### Коды завершения

| Код | Когда |
| --- | --- |
| `0` | Новый черновик создан. |
| `1` | Ошибка во входном каталоге, в источниках, в ClearML или при записи. Каталог `--output` не создан. |
| `2` | Не указан ни один или указано несколько из `reference`, `--from-version`, `--from-dir`. |

### Частые ошибки

**`Output /home/user/next already exists. Choose a different --output directory.`**

Каталог `--output` уже существует — укажите новый путь. Без `--output` команда пишет в `./<имя датасета>`, и этот каталог тоже не должен существовать.

**`Supply --output to select a local directory.`**

Имя датасета из `dataset.yaml` нельзя использовать как имя каталога. Укажите `--output`.

**`defects/dataset.yaml: required payload file is missing.`**

В `--from-dir` нет `dataset.yaml`, `tasks.yaml` или `dataset.csv`. Проверьте путь.

**`S3 HEAD failed for s3://example-bucket/annotations/extra.csv (NoCredentialsError)`**

cveta2 не смог прочитать состояние объекта S3. Проверьте ключи доступа к S3.

**`CVAT task 15 changed during fetch. Retry the update.`**

Задачу изменили во время чтения — повторите команду.

**`S3 returned a different version for s3://example-bucket/annotations/extra.csv. Retry the update.`**

Объект изменили во время чтения — повторите команду.

**`Conflicting dimensions for 'steel.jpg': {...}`**

Источники указывают разный размер изображения. Исправьте размер в неверном источнике.

**`Cannot resolve a finalized managed ClearML dataset; check ClearML configuration, credentials and connectivity (<текст ClearML SDK>)`**

С `reference` или `--from-version` команда не смогла связаться с ClearML. Проверьте настройки ClearML; остальные ошибки скачивания описаны в разделе [`get`](#get).

**`Use a ClearML dataset reference in the form PROJECT[/SUBPROJECT...]/DATASET.`**

Ссылка в неверном формате. Укажите ссылку вида `Quality/Steel/defects`.

Ошибки чтения источников и разметки те же, что у [`init`](#частые-ошибки).

### Из Python

```python
ManagedDataset.open(directory).update(
    *,
    output: str | Path | None = None,
    raw: bool = False,
    save_tasks: bool = False,
) -> ManagedDataset

ManagedDataset.update_from(
    reference: str | None = None,
    *,
    version_id: str | None = None,
    output: str | Path | None = None,
    raw: bool = False,
    save_tasks: bool = False,
) -> ManagedDataset
```

`update` соответствует `--from-dir`, `update_from` — `reference` или `--from-version`. Оба метода возвращают `ManagedDataset` нового черновика. Ошибки cveta2 — подклассы `Cveta2Error`.

```python
from cveta2 import ManagedDataset

working_copy = ManagedDataset.open("./defects")
draft = working_copy.update(output="./next")
print(draft.directory)
```

## verify

`cveta2 dataset verify` проверяет управляемый датасет. Без `--for-publish` она делает локальную проверку без сети, а с `--for-publish` проверяет черновик перед публикацией и пишет каталог проверки.

### Примеры

```bash
cveta2 dataset verify ./defects
```

Команда проверяет рабочую копию `./defects` без сети.

```bash
cveta2 dataset verify ./next --for-publish
```

Команда сверяет черновик `./next` с реестром классов, expected parent и изображениями, а результат пишет в `./next-review`.

```bash
cveta2 dataset verify ./next --for-publish --output ./next-review --force-resplit
```

Результат попадает в `./next-review`, а изменённые split ранее опубликованных изображений принимаются.

### Синтаксис и аргументы

```text
cveta2 dataset verify [-h] [--for-publish] [--output OUTPUT]
                      [--force-resplit]
                      directory
```

| Аргумент | По умолчанию | Описание |
| --- | --- | --- |
| `directory` | обязателен | Каталог управляемого датасета: черновик, рабочая копия или `preview/` каталога проверки. |
| `--for-publish` | выключен | Проверка перед публикацией вместо локальной проверки. |
| `--output OUTPUT` | `<directory>-review` рядом с `directory` | Каталог проверки. Только с `--for-publish`. |
| `--force-resplit` | выключен | Принять изменённый `split` у изображений, которые есть в expected parent. Только с `--for-publish`. |

### Как это работает

#### Локальная проверка

1. Команда читает `dataset.yaml`, `tasks.yaml` и `dataset.csv`. Если файла нет или он неверен, она сообщает об этом и дальше не проверяет.
2. Проверяет список архивов в `tasks.yaml`: три архива `obsolete`, `in_progress` и `deleted` обязательны, архив `raw` должен соответствовать полю `extended.raw`, а архивы `.tasks` требуют `extended.save_tasks` и должны относиться к прочитанным задачам.
3. Читает каждый архив. В архиве должен быть ровно один CSV с заголовком [полной выгрузки](../../GLOSSARY.md#fetch-and-partition).
4. Сравнивает порядок источников в `dataset.yaml` и `tasks.yaml`.
5. Требует блок `classes` в `dataset.yaml`. У черновика после `init` его нет, а после `update` он есть, только если вы добавили или изменили его во входном каталоге, поэтому черновик эту проверку обычно не проходит. Черновик проверяйте с `--for-publish`.
6. Проверяет строки `dataset.csv`: структуру по профилю `cveta2`, заполненный `split` со значением `train`, `val` или `test`, отсутствие строк `deleted`. Метка каждого bbox должна быть в блоке `classes`, а поле `is_empty` каждого класса должно соответствовать тому, есть ли у этого класса bbox.
7. Если все источники — проекты CVAT, `task_id` каждой строки должен указывать на завершённую прочитанную задачу из `tasks.yaml`.

Изображения, реестр классов, CVAT, S3 и ClearML не нужны, поэтому каталог можно перенести на другую машину.

#### Проверка перед публикацией

1. Команда читает текущие файлы черновика, а expected parent берёт из `.cveta2/checkout.yaml` или, если этого файла нет, из `tasks.yaml`.
2. Если источники в `dataset.yaml` и `tasks.yaml` различаются, команда сразу записывает [blocker](../../GLOSSARY.md#verification). Сеть на этом шаге не нужна.
3. Команда проверяет, что последняя финализированная версия в ClearML — это expected parent, и скачивает `dataset.yaml` и `dataset.csv` этой версии.
4. Читает реестр классов.
5. Проверяет изображения. Файл сначала ищется по `image_path`, причём относительный путь считается от `directory`. Если файла нет, а путь лежит в каталоге кэша проекта, команда ищет тот же относительный путь в других копиях этого каталога — в [общих каталогах кэша](../../GLOSSARY.md#images-and-caches) и в `images.local_root` из `dataset.yaml`. Если локального файла нет или он не открывается как изображение, команда читает изображение из S3 по `s3_image_path`, и последняя часть ключа должна совпадать с `image_name`. Устройство кэша описано в [images-and-cache.md](../images-and-cache.md).
6. Проверяет строки так же, как `cveta2 verify` с профилем `clearml-yolo`. Bbox, который выходит за край изображения меньше чем на 10 пикселей, команда обрезает. Изображение с ошибкой целиком исключается из публикации и попадает в `errors.csv`; само по себе это публикацию не блокирует.
7. Вычисляет блок `classes`: каждый номер реестра, его имя и `is_empty`.
8. Собирает все blocker — они перечислены в разделе «Частые ошибки».
9. Пишет каталог проверки во временный каталог и затем заменяет им `--output`. Если нет ни одного blocker, команда пишет [предпросмотр публикации](../../GLOSSARY.md#managed-datasets) `preview/` и проверяет его локальной проверкой.

Если ClearML, реестр классов или конфигурация недоступны, команда записывает ошибку как blocker, а `report.json` и `errors.csv` всё равно появляются. Сам черновик команда не меняет.

### Результат

Локальная проверка выводит каждое замечание, затем список blocker и итог:

```text
high_iou (строка 3): Later box overlaps a retained annotation.
pending_split (строка 2): Assign a train, val or test split before publication.
pending_split (строка 3): Assign a train, val or test split before publication.
pending_split (строка 4): Assign a train, val or test split before publication.
dataset.yaml: frozen classes are missing. Run dataset verify --for-publish.
dataset.csv failed offline validation.
Локальная проверка /home/user/first завершена. Строк — 3, архивов — 3.
Управляемый набор не прошёл локальную проверку.
```

Номер строки считается в файле `dataset.csv` вместе с заголовком. Предупреждения вроде `empty_dataset: The dataset is empty.` проверку не останавливают. Если нет ни одного blocker, последней строкой идёт итог `Локальная проверка ... завершена. ...`.

Проверка перед публикацией пишет в каталог проверки:

- `report.json` — отчёт с замечаниями, списком blocker, изменениями и expected parent;
- `errors.csv` — все bbox изображений с ошибками и строки с `issue_state=new` и `issue_text`;
- `preview/` — файлы будущей версии, только если нет ни одного blocker;
- `.cveta2-review` — пустой файл, по которому команда при повторном запуске узнаёт свой каталог проверки.

Поля файлов описаны в разделе [«Управляемый датасет»](../dataset-format.md#управляемый-датасет). Повторный запуск заменяет каталог проверки целиком.

В stderr команда выводит сводку:

```text
ClearML Quality/Steel/defects · s3://example-bucket/versions
Добавлены изображения (2): train.jpg, val.jpg
Удалены изображения (0): —
Изменены split (0): —
Автоисправлений — 2, изображений на проверку — 0.
Отчёт: /home/user/next-review/report.json
CSV для проверки: /home/user/next-review/errors.csv
Предпросмотр: /home/user/next-review/preview
cveta2 dataset publish /home/user/next
```

В первой строке — назначение и `output_uri` из `dataset.yaml`; если `output_uri` не задан, вместо него стоит `хранилище по умолчанию в ClearML`. Изменения считаются относительно expected parent, а в каждом списке выводится до 10 имён и затем `(и ещё N)`. Изменения реестра классов считаются относительно `classes` в `tasks.yaml` черновика и выводятся строками `Реестр классов · <изменение>`. Если черновик не готов, вместо строки `Предпросмотр:` команда выводит список blocker и команду повторной проверки:

```text
Pending split for: val.jpg
cveta2 dataset verify /home/user/next --for-publish --output /home/user/next-review
Управляемый набор пока не готов к публикации.
```

Если в `errors.csv` есть строки, загрузите его в CVAT командой [`cveta2 upload`](upload.md), например `cveta2 upload -p 456 -d ./next-review/errors.csv --labels all --name defects-review`: в задаче появятся bbox и issue. Когда исправите разметку в CVAT, запустите `update`. Полный цикл описан в [managed-workflow.md](../managed-workflow.md).

#### Коды завершения

| Код | Когда |
| --- | --- |
| `0` | Локальная проверка прошла, или черновик готов к публикации. |
| `1` | Есть хотя бы один blocker, каталог проверки нельзя записать, или `--output` либо `--force-resplit` указан без `--for-publish`. |
| `2` | Не указан `directory`. |

### Частые ошибки

Локальная проверка:

**`dataset.yaml: frozen classes are missing. Run dataset verify --for-publish.`**

У черновика после `init` блока `classes` нет, и это ожидаемо, а после `update` он есть, только если вы добавили или изменили его во входном каталоге. Проверьте черновик с `--for-publish`: блок `classes` окажется в `preview/dataset.yaml`.

**`pending_split (строка 2): Assign a train, val or test split before publication.`**

В строке пустой `split`. Заполните его значением `train`, `val` или `test`.

**`invalid_split (строка 2): Expected train, val or test (an empty split is allowed only in cveta2): split.`**

В `split` другое значение. Замените его на `train`, `val` или `test`.

**`/home/user/defects/extended/deleted.csv.tar.gz: required payload file is missing.`**

Нет архива из `tasks.yaml`. Скачайте ту же версию снова командой `get`.

**`/home/user/defects/extended/obsolete.csv.tar.gz: invalid tar.gz archive (EOFError).`**

Архив повреждён. Скачайте ту же версию снова командой `get`.

**`The ordered sources disagree between dataset.yaml and tasks.yaml.`**

Вы изменили `sources` в `dataset.yaml`. Чтобы выгрузить источники заново, запустите `cveta2 dataset update --from-dir <каталог>`.

**`Для --output и --force-resplit укажите --for-publish.`**

Флаги `--output` и `--force-resplit` работают только с `--for-publish`.

Проверка перед публикацией. Эти строки выводятся как blocker, а команда завершается сообщением `Управляемый набор пока не готов к публикации.`

**`Sources changed since fetch. Refresh the draft with cveta2 dataset update --from-dir /home/user/next.`**

Источники в `dataset.yaml` отличаются от снимка. Запустите предложенную команду.

**`The latest finalized ClearML version differs from the draft's expected parent.`**

Expected parent больше не последняя финализированная версия назначения. Обычно это значит, что в ClearML появилась новая версия после того, как вы выгрузили черновик: скачайте её через `get`, перенесите свои правки и запустите `update --from-dir`. У черновика после `init` expected parent нет, и для него сообщение значит, что в назначении уже есть финализированная версия. Укажите другое назначение в блоке `clearml` файла `dataset.yaml` или начните от этой версии через `cveta2 dataset update Quality/Steel/defects`. Версию, которую опубликовала `cveta2 upload-dataset`, `get` и `update` не скачивают.

**`Pending split for: val.jpg`**

У перечисленных изображений пустой `split`. Заполните его в `dataset.csv` черновика.

**`Every split must be train, val or test.`**

В `split` есть другое значение. Исправьте его.

**`dataset.csv has structural validation errors.`**

В `dataset.csv` нет обязательного столбца (например, `image_name`) или имена столбцов повторяются. Замечания перечислены в поле `issues` файла `report.json`. Исправьте `dataset.csv`.

**`Published splits changed. Use --force-resplit to confirm the new assignments.`**

Вы изменили `split` изображения, которое есть в expected parent. Если изменение намеренное, добавьте `--force-resplit` и к `verify`, и к `publish`, иначе верните прежний `split`.

**`dataset.yaml classes does not match the registry and cleaned annotation rows.`**

Блок `classes` в `dataset.yaml` черновика не совпадает с реестром и строками. Удалите блок `classes`: команда вычислит его сама.

**`No valid images remain for publication.`**

После проверки не осталось ни одного изображения. Откройте `report.json` и `errors.csv`.

**`Required train split has no valid images.`**

В `train` не осталось ни одного изображения без ошибок. Похожие сообщения — `Required val split has no valid images.` и `At least one valid training box is required.` Добавьте изображения или bbox в нужный split.

**`Cannot retrieve the latest finalized ClearML dataset; check ClearML configuration, credentials and connectivity (<текст ClearML SDK>)`**

ClearML недоступен. Проверьте настройки ClearML и сеть.

**`Class API request failed; check its URL, connectivity and timeout`**

Реестр классов недоступен. Проверьте `api_url` в `dataset.yaml` и сеть.

**`Cannot read configuration <путь>: FileNotFoundError`**

Команда не прочитала общую конфигурацию, где заданы общие каталоги кэша. Проверьте путь по [configuration.md](../configuration.md).

Ошибки каталога проверки. С ними команда завершается без сводки.

**`Review output must be separate from the editable draft.`**

`--output` совпадает с черновиком или содержит его. Укажите каталог вне черновика.

**`Review output /home/user/next contains unrelated files. Choose a different --output.`**

В каталоге есть файлы, которые не записала проверка. Укажите пустой или новый каталог.

### Из Python

```python
ManagedDataset.open(directory).verify(
    *,
    for_publish: bool = False,
    output: str | Path | None = None,
    force_resplit: bool = False,
) -> ManagedVerificationResult | ManagedPublicationPreview
```

Без `for_publish` метод возвращает `ManagedVerificationResult` с полями `ready`, `blockers`, `findings`, `row_count` и `archive_count`. Каждый элемент `findings` содержит `code`, `message`, `severity` и `row_position`; `row_position` считается от нуля без заголовка. Если передать `output` или `force_resplit` без `for_publish`, метод выбрасывает `Cveta2Error` с текстом `Review output and force_resplit require for_publish=True.`

С `for_publish=True` метод возвращает `ManagedPublicationPreview` с полями `ready`, `blockers`, `report_path`, `errors_csv`, `preview_directory`, `expected_parent`, `changes` и `autofixes`. Поле `preview_directory` равно `None`, если черновик не готов. Найденные blocker метод не выбрасывает, а возвращает в `blockers`. Все поля результата перечислены в разделе [«Результат проверки перед публикацией»](../python-api.md#результат-проверки-перед-публикацией).

```python
from cveta2 import ManagedDataset

result = ManagedDataset.open("./defects").verify()
print(result.ready, result.row_count, result.archive_count)
for finding in result.findings:
    print(finding.code, finding.row_position, finding.message)
```

## publish

`cveta2 dataset publish` проверяет текущие файлы черновика и публикует их как новую версию ClearML. Используйте её после успешной проверки `verify --for-publish`.

> Команда создаёт новую версию в ClearML, а удалять версии не умеет ни одна подкоманда `cveta2 dataset`. Проверьте предпросмотр публикации до запуска.

### Примеры

```bash
cveta2 dataset publish ./next
```

Команда проверяет `./next` и создаёт новую версию `Quality/Steel/defects`.

```bash
cveta2 dataset publish ./next --force-resplit
```

Команда публикует черновик с намеренно изменёнными `split` ранее опубликованных изображений.

### Синтаксис и аргументы

```text
cveta2 dataset publish [-h] [--force-resplit] directory
```

| Аргумент | По умолчанию | Описание |
| --- | --- | --- |
| `directory` | обязателен | Каталог черновика или рабочей копии. |
| `--force-resplit` | выключен | Принять изменённый `split` у изображений, которые есть в expected parent, как в `verify`. |

### Как это работает

1. Команда создаёт `directory/.cveta2/` и берёт исключительную блокировку `.cveta2/publication.lock`, так что вторая публикация того же каталога в это время останавливается.
2. Если есть `.cveta2/publication-pending.json`, команда восстанавливает прошлую попытку (порядок описан ниже).
3. Заново делает проверку перед публикацией по текущим файлам, как `verify --for-publish`; каталог проверки от прошлого `verify` она не читает. Предпросмотр собирается во временном каталоге внутри `.cveta2/`.
4. Копирует `report.json` и `errors.csv` проверки в `directory` и, если есть хотя бы один blocker, останавливается.
5. Вычисляет SHA-256 каждого файла предпросмотра.
6. Ещё раз проверяет, что последняя финализированная версия в ClearML — это expected parent.
7. Пишет `.cveta2/publication-pending.json` без ID версии и затем просит ClearML создать версию. Родителем новой версии становится expected parent, хранилищем — `output_uri` из `dataset.yaml`, если он задан. Полученный ID команда сразу дописывает в `.cveta2/publication-pending.json`.
8. Убирает из новой версии унаследованные файлы и добавляет файлы предпросмотра, затем загружает их без повторов, финализирует версию и сверяет список файлов.
9. Пишет `publication.json`, добавляет результат в `report.json` и удаляет `.cveta2/publication-pending.json`.

Остальные файлы черновика команда не меняет.

#### Восстановление после потерянного ответа

В `.cveta2/publication-pending.json` хранятся назначение, expected parent, SHA-256 каждого файла и ID созданной версии. Повторный запуск `cveta2 dataset publish` с тем же каталогом действует по этому файлу:

- ID записан, версия финализирована. Команда проверяет проект, имя и родителя версии, скачивает файлы версии и сравнивает их SHA-256 с сохранёнными в этом файле. Если они совпадают, команда пишет `publication.json` и удаляет `.cveta2/publication-pending.json`. Новую проверку она не запускает и новую версию не создаёт.
- ID записан, версия не финализирована. Команда заново проверяет текущие файлы; файлы, назначение и expected parent должны совпасть с сохранёнными в `.cveta2/publication-pending.json`. Тогда команда проверяет родителя и продолжает загрузку в ту же версию.
- ID не записан. Команда не знает, создала ли ClearML версию, поэтому останавливается и вторую версию не создаёт. Найдите в ClearML версию этого датасета, родитель которой — expected parent. Если такой версии нет, удалите `.cveta2/publication-pending.json` и повторите команду. Если она есть, запишите её ID в поле `child_id` этого файла и повторите команду. Поля файла описаны в разделе [«Управляемый датасет»](../dataset-format.md#управляемый-датасет).

```mermaid
flowchart TD
    A["dataset publish"] --> B{"Есть<br/>.cveta2/publication-pending.json?"}
    B -- "да, без ID версии" --> U["Остановка: исход создания неизвестен"]
    B -- "да, с ID версии" --> R{"Версия финализирована?"}
    R -- "да" --> H["Сверка файлов версии по SHA-256"]
    R -- "нет" --> V["Проверка текущих файлов<br/>как verify for-publish"]
    B -- "нет" --> V
    V --> P{"Есть хотя бы один blocker?"}
    P -- "да" --> S["Остановка: report.json<br/>и errors.csv в черновике"]
    P -- "нет" --> Q{"Последняя финализированная версия -<br/>expected parent?"}
    Q -- "нет, родитель изменился" --> X["Остановка с ошибкой"]
    Q -- "да" --> N{"ID версии уже записан?"}
    N -- "нет" --> C["publication-pending.json без ID,<br/>создание версии, ID дописан в файл"]
    N -- "да, файлы те же" --> L["Загрузка файлов и финализация"]
    N -- "да, файлы другие" --> X
    C --> L
    L --> F["publication.json,<br/>publication-pending.json удалён"]
    H --> F
    H -- "SHA-256 не совпадают" --> X
```

### Результат

После успешной публикации в `directory` лежат:

- `publication.json` — ID и номер новой версии, назначение и expected parent;
- `report.json` — отчёт проверки с результатом публикации;
- `errors.csv` этой попытки;
- `.cveta2/publication.lock` — файл блокировки.

Если проверка прошла, а запись в ClearML не удалась, причина лежит в поле `publication_failure` файла `report.json`. Поля описаны в разделе [«Управляемый датасет»](../dataset-format.md#управляемый-датасет).

В stderr команда выводит:

```text
Опубликована версия ClearML 0123456789abcdef0123456789abcdef · 1.0.0.
Отчёт: /home/user/next/report.json
CSV для проверки: /home/user/next/errors.csv
```

Сообщения ClearML SDK команда тоже перенаправляет в stderr. Если ошибка случилась после проверки, команда выводит строки `Отчёт:` и `CSV для проверки:`, а затем сообщение об ошибке.

#### Коды завершения

| Код | Когда |
| --- | --- |
| `0` | Версия опубликована, или прошлая публикация завершена по `.cveta2/publication-pending.json`. |
| `1` | Есть blocker, родитель изменился, ClearML вернул ошибку или исход прошлой попытки неизвестен. |
| `2` | Не указан `directory`. |

### Частые ошибки

Проверка находит те же blocker, что и [`verify --for-publish`](#частые-ошибки-3), и команда выводит их по одному на строку.

**`The previous ClearML create request has an unknown outcome. Reconcile its child in ClearML and the local .cveta2/publication-pending.json receipt before retrying.`**

В `.cveta2/publication-pending.json` нет ID версии: команда не знает, создала ли ClearML версию. Действуйте по шагам из раздела «Восстановление после потерянного ответа».

**`ClearML creation outcome is unknown. Reconcile the child before retrying.`**

Вы прервали команду во время создания версии, и `.cveta2/publication-pending.json` остался без ID. Действуйте так же, как в предыдущем пункте.

**`Cannot locate or create ClearML child; reconcile any pending create before retry; check ClearML configuration, credentials and connectivity (<текст ClearML SDK>)`**

ClearML SDK вернул ошибку при проверке родителя или при создании версии. Если после этого остался `.cveta2/publication-pending.json` без ID, действуйте по разделу «Восстановление после потерянного ответа», иначе проверьте настройки ClearML и сеть и повторите команду.

**`The draft differs from the verified payload of unfinished ClearML child 0123456789abcdef0123456789abcdef. Restore the earlier draft to resume that child, or reconcile it in ClearML.`**

Версия создана, но не финализирована, а файлы черновика с тех пор изменились. Чтобы продолжить загрузку в эту версию, верните прежние файлы.

**`ClearML child 0123456789abcdef0123456789abcdef has different contents for dataset.csv.`**

Версия из `.cveta2/publication-pending.json` финализирована, но SHA-256 её файла расходится с сохранённым там. Команда останавливается и не пишет `publication.json`. Похожее сообщение `ClearML child 0123456789abcdef0123456789abcdef has an unexpected finalized file manifest.` значит, что у версии другой список файлов. Проверьте `child_id` в `.cveta2/publication-pending.json`.

**`ClearML child 0123456789abcdef0123456789abcdef has a different parent lineage.`**

Родитель версии из `.cveta2/publication-pending.json` — не expected parent. Похожие сообщения — `ClearML child 0123456789abcdef0123456789abcdef belongs to a different project or dataset.` и `ClearML did not return the expected child 0123456789abcdef0123456789abcdef.` Проверьте `child_id` в этом файле.

**`Cannot reconcile ClearML child 0123456789abcdef0123456789abcdef; check ClearML configuration, credentials and connectivity (<текст ClearML SDK>)`**

ClearML SDK вернул ошибку, когда команда читала версию из `.cveta2/publication-pending.json`. Проверьте `child_id` в этом файле, настройки ClearML и сеть.

**`Cannot read publication receipt (ValidationError): /home/user/next/.cveta2/publication-pending.json`**

`.cveta2/publication-pending.json` не соответствует формату, например после ручной правки. Исправьте поля по разделу [«Управляемый датасет»](../dataset-format.md#управляемый-датасет).

**`ClearML parent changed (expected None, latest '0123456789abcdef0123456789abcdef'). Update the draft from the latest finalized version.`**

Между проверкой и созданием версии в ClearML появилась новая версия. Скачайте её, перенесите правки и запустите `update --from-dir`.

**`Publication interrupted for ClearML dataset 0123456789abcdef0123456789abcdef; its remote state is uncertain. Inspect it before retrying.`**

Вы прервали команду после создания версии, и ID версии уже записан. Повторите `publish`: команда проверит эту версию и продолжит работу с ней.

**`Cannot take the publication lock (BlockingIOError): /home/user/next/.cveta2/publication.lock`**

Этот каталог уже публикует другой процесс — дождитесь его завершения.

**`Cannot access publication state (FileNotFoundError): /home/user/next/.cveta2`**

Каталога `directory` нет. Проверьте путь.

**`Publication failed for ClearML child 0123456789abcdef0123456789abcdef; reconcile it before retrying; check ClearML configuration, credentials and connectivity (<текст ClearML SDK>)`**

Загрузка в созданную версию не удалась, но ID версии записан. Повторите `publish`: команда продолжит работу с этой версией.

### Из Python

```python
ManagedDataset.open(directory).publish(*, force_resplit: bool = False) -> Publication
```

Метод возвращает `Publication` с полями `dataset_id` и `version`. Если проверка нашла blocker или запись в ClearML не удалась, метод выбрасывает `ManagedPublicationError` из `cveta2.domain.managed.publication` — подкласс `Cveta2Error`. Его поле `result` содержит `report_path` и `errors_csv` в каталоге черновика или `None`, если проверка не началась.

```python
from cveta2 import Cveta2Error, ManagedDataset

dataset = ManagedDataset.open("./next")
try:
    publication = dataset.publish()
except Cveta2Error as error:
    print(error)
else:
    print(publication.dataset_id, publication.version)
```

## См. также

- [managed-workflow.md](../managed-workflow.md) — первая версия, следующая версия и проверка через CVAT.
- [dataset-format.md](../dataset-format.md#управляемый-датасет) — файлы управляемого датасета.
- [upload.md](upload.md) — загрузка `errors.csv` в CVAT.
- [verify.md](verify.md) — проверка CSV вне управляемого датасета.
- [ignore.md](ignore.md) — список игнорируемых задач.
- [configuration.md](../configuration.md) — конфигурация, CVAT и общие каталоги кэша.
- [images-and-cache.md](../images-and-cache.md) — где команды ищут изображения.
- [python-api.md](../python-api.md) — `ManagedDataset.open`, `metadata` и `observe_progress`.
- [GLOSSARY.md](../../GLOSSARY.md#managed-datasets) — термины управляемого датасета.
