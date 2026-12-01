# cveta2 dataset

`cveta2 dataset` ведёт управляемый датасет ([Managed dataset](../../GLOSSARY.md#managed-datasets)) от первой выгрузки до версии в ClearML. Команда собирает разметку из проектов CVAT и CSV в S3 в локальный каталог. Вы правите файлы этого каталога, проверяете их и публикуете новую версию. Для этого цикла есть пять подкоманд: `init`, `get`, `update`, `verify` и `publish`.

Схема показывает, какие каталоги создаёт каждая подкоманда и что она читает.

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

`init` и `update` создают черновик ([Managed draft](../../GLOSSARY.md#managed-datasets)). `get` создаёт рабочую копию ([Working copy](../../GLOSSARY.md#managed-datasets)). Ни одна подкоманда не меняет свой входной каталог, кроме `publish`: она записывает в черновик результат публикации. Состав файлов описан в разделе [«Управляемый датасет»](../dataset-format.md#управляемый-датасет). Полные сценарии с первой и следующей версией описаны в [managed-workflow.md](../managed-workflow.md).

## Примеры

```bash
cveta2 dataset init ./first \
  --clearml-project Quality/Steel --dataset-name defects \
  --api-url https://registry.example/classes \
  --source cvat:123 --source cvat:456 --source s3://example-bucket/annotations/extra.csv
```

Команда выгружает три источника ([Source](../../GLOSSARY.md#managed-datasets)) в новый каталог `./first`. Столбец `split` в `./first/dataset.csv` пустой. Заполните его значениями `train`, `val` или `test` и выполните:

```bash
cveta2 dataset verify ./first --for-publish
cveta2 dataset publish ./first
```

Первая команда проверяет черновик и пишет каталог проверки ([Review directory](../../GLOSSARY.md#managed-datasets)) `./first-review`. Вторая проверяет черновик ещё раз и публикует его как новую версию `Quality/Steel/defects`.

```bash
cveta2 dataset get Quality/Steel/defects
cveta2 dataset update --from-dir ./defects --output ./next
```

Первая команда скачивает последнюю финализированную версию в `./defects`. Вторая заново читает источники и пишет черновик следующей версии в `./next`. Правки из `./defects` переходят в `./next`, если выбранная разметка изображения ([Image winner](../../GLOSSARY.md#managed-datasets)) осталась прежней. Правило описано в разделе [«Что `update` берёт из входного каталога и что читает заново»](#что-update-берёт-из-входного-каталога-и-что-читает-заново).

## Общие правила вывода

Все подкоманды пишут сообщения в stderr. Сама cveta2 ничего не пишет в stdout. `verify --for-publish` и `publish` перенаправляют в stderr и вывод ClearML SDK. `get` и `update` по ссылке его не перенаправляют.

Каждый этап работы выводит строку при начале и при конце:

```text
Чтение реестра классов · started (0.0s)
Чтение реестра классов · finished (0.4s)
```

Пока команда работает, она каждые 10 секунд выводит строку со статусом `waiting` для текущего этапа и время с начала этого этапа. В терминале эта строка перезаписывает себя. Этап с ошибкой заканчивается статусом `failed`, прерванный этап — статусом `interrupted`. Между этими строками могут появиться строки журнала уровня `DEBUG`. Примеры ниже сокращены: строки `started` и `finished` в них опущены.

Коды завершения общие для всех подкоманд:

| Код | Когда |
| --- | --- |
| `0` | Подкоманда выполнена. |
| `1` | Подкоманда остановилась с сообщением. Сообщение cveta2 выводится как есть. Ошибка файловой системы выводится как `Ошибка ввода-вывода: <класс>: <текст>`. Ошибка в файлах конфигурации выводится как `Некорректная конфигурация: <поле>: <правило>. Проверьте YAML и переменные окружения.` |
| `2` | Неверные аргументы. argparse печатает строку `usage` и причину. |

Ни одна подкоманда `cveta2 dataset` ничего не спрашивает в терминале. Поэтому раздела об интерактивном режиме на этой странице нет.

## init

`cveta2 dataset init` выгружает источники в новый черновик. Используйте её, когда в ClearML ещё нет ни одной версии датасета.

### Примеры

```bash
cveta2 dataset init ./first \
  --clearml-project Quality/Steel --dataset-name defects \
  --api-url https://registry.example/classes \
  --source cvat:123 --source cvat:456
```

Команда выгружает задачи двух проектов CVAT в `./first`. В `dataset.csv` попадает разметка только завершённых задач ([Completed task](../../GLOSSARY.md#fetch-and-partition)).

```bash
cveta2 dataset init ./first \
  --clearml-project Quality/Steel --dataset-name defects \
  --api-url https://registry.example/classes \
  --source cvat:123 --source s3://example-bucket/annotations/extra.csv \
  --raw --save-tasks
```

Команда добавляет проект CVAT и CSV из S3. Флаг `--raw` сохраняет все строки CVAT в `extended/raw.csv.tar.gz`. Флаг `--save-tasks` сохраняет отдельную таблицу для каждой задачи.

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
| `--api-url API_URL` | обязателен | API классов ([Class API](../../GLOSSARY.md#classes)): URL, по которому команда читает реестр классов ([Class registry](../../GLOSSARY.md#classes)). Только HTTP или HTTPS, без логина и пароля в URL. |
| `--source SOURCE` | обязателен | Источник: `cvat:<ID проекта>` или точный объект `s3://bucket/key.csv`. Повторите флаг для каждого источника. Порядок флагов задаёт порядок источников ([Source order](../../GLOSSARY.md#managed-datasets)). Один источник можно указать только один раз. |
| `--raw` | выключен | Сохранить все строки источников CVAT, включая удаления, в `extended/raw.csv.tar.gz`. Следующий `update` берёт из этого архива неизменённые задачи и не читает их из CVAT. |
| `--save-tasks` | выключен | Сохранить строки разметки каждой задачи CVAT в `extended/.tasks/task_<ID>.csv.tar.gz`. Задача без строк разметки архива не получает. |

### Как это работает

1. Команда проверяет аргументы без сети: имя датасета, ссылку `<проект>/<имя>`, адрес API классов и каждый `--source`.
2. Команда проверяет, что каталога `directory` нет.
3. Команда читает реестр классов по `--api-url`.
4. Команда обходит источники в порядке флагов `--source`.
   - Проект CVAT: команда читает список задач и jobs. Задачи из списка игнорируемых задач ([Ignore list](../../GLOSSARY.md#fetch-and-partition)) отмечаются как `ignored` и не читаются. Список описан в [ignore.md](ignore.md). Задачи без данных ([Task without data](../../GLOSSARY.md#fetch-and-partition)) отмечаются как `no-data` и не читаются. Каждую остальную задачу команда выгружает целиком. После выгрузки команда сверяет время изменения задачи и её jobs с прочитанными ранее. При ошибке 5xx от CVAT команда останавливается и не пропускает задачу. Переменная `CVETA2_RAISE_ON_FAILURE` на это не влияет. `dataset update` действует так же.
   - CSV в S3: команда запрашивает версию объекта или ETag (S3 HEAD). Затем она читает именно эту версию объекта.
5. Строки каждого проекта CVAT команда делит на три таблицы, как `cveta2 fetch`. Это устаревшие аннотации ([Obsolete](../../GLOSSARY.md#fetch-and-partition)), строки в работе ([In progress](../../GLOSSARY.md#fetch-and-partition)) и удалённые изображения ([Deleted image](../../GLOSSARY.md#fetch-and-partition)). Строки CSV в эти таблицы не попадают.
6. Для каждого `image_name` команда выбирает одну разметку. Правило описано ниже.
7. Команда очищает `split` во всех строках `dataset.csv`, даже если источник его заполнил.
8. Команда ищет каталоги кэша изображений ([Image cache](../../GLOSSARY.md#images-and-caches)), где лежат файлы из `image_path`, и записывает их в `dataset.yaml`.
9. Команда пишет все файлы во временный каталог `.cveta2-managed-*` рядом с `directory`. Затем она переименовывает его в `directory`. Если любой шаг завершился ошибкой, `directory` не появляется.

Шаги 3 и 4 требуют сети: реестр классов, CVAT и S3.

#### Какая разметка попадает в `dataset.csv`

Кандидат — все строки одного `image_name` из одного источника и одной задачи. Строка CSV без `task_id` относится к задаче 0. Задача CVAT даёт кандидата, только если она прочитана и завершена. Строки CSV участвуют всегда, даже с ID незавершённой задачи.

Выбранной разметкой изображения становится кандидат с наибольшим ID задачи. При равных ID выбирается кандидат из источника, указанного раньше. Все строки изображения в `dataset.csv` берутся из неё. Остальные кандидаты в `dataset.csv` не попадают.

Если выбранная разметка — удаление, изображения нет в `dataset.csv`. Кандидат с меньшим ID его не заменяет. Если более новая незавершённая задача снова открыла удалённое изображение, удаление тоже остаётся выбранной разметкой. Изображение не вернётся в `dataset.csv`, пока эта задача в CVAT не завершена.

Если кандидаты указывают разные `image_width` или `image_height`, команда останавливается. Кандидат без размера или с нулевым размером, например удаление, в этом сравнении не участвует.

Схема показывает путь строк одного `image_name`.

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

- `dataset.yaml` с источниками, назначением в ClearML, API классов и каталогами изображений. Блока `classes` в нём нет.
- `tasks.yaml` — снимок источников ([Fetch snapshot](../../GLOSSARY.md#managed-datasets)) с ответом реестра классов. Ожидаемая родительская версия ([Expected parent](../../GLOSSARY.md#managed-datasets)) в нём `null`.
- `dataset.csv` с выбранной разметкой. Столбец `split` пустой.
- `extended/obsolete.csv.tar.gz`, `extended/in_progress.csv.tar.gz`, `extended/deleted.csv.tar.gz` — расширенные таблицы ([Extended tables](../../GLOSSARY.md#managed-datasets)). С `--raw` добавляется `extended/raw.csv.tar.gz`, с `--save-tasks` — `extended/.tasks/task_<ID>.csv.tar.gz`.

Поля файлов описаны в разделе [«Управляемый датасет»](../dataset-format.md#управляемый-датасет). Каждый архив содержит один CSV и читается через `pandas.read_csv`.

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

Каталог `directory` уже существует, даже пустой, или это символическая ссылка. У `init` нет флага `--output`: укажите другой путь в `directory`.

**`Expected a numeric project ID after cvat:`**

После `cvat:` стоит не число. Укажите числовой ID проекта CVAT, например `cvat:123`.

**`uri: Value error, Expected an exact s3://bucket/key object URI without credentials, query or fragment`**

Источник не начинается с `cvat:`, и это не точный объект S3. Укажите полный ключ CSV, например `s3://example-bucket/annotations/extra.csv`. Префикс с `/` на конце, параметры после `?` и логин в URI не принимаются.

**`sources: Value error, Duplicate source identity in sources`**

Один проект или один объект S3 указан дважды. Оставьте один флаг `--source`.

**`Укажите в --dataset-name имя набора без разделителей пути.`**

В `--dataset-name` есть `/` или `\`, или имя пустое, `.` или `..`. Подпроекты укажите в `--clearml-project`.

**`Use a ClearML dataset reference in the form PROJECT[/SUBPROJECT...]/DATASET.`**

В `--clearml-project` есть `\`, пустая часть, например `Quality//Steel`, или часть `.` или `..`. Исправьте имя проекта.

**`api_url: Value error, Class API must be HTTP(S) without embedded credentials`**

Адрес API классов не HTTP или HTTPS либо содержит логин. Укажите публичный адрес, например `https://registry.example/classes`.

**`Class API request failed; check its URL, connectivity and timeout`**

Реестр классов недоступен. Проверьте URL и сеть. Ответ с кодом ошибки HTTP выводится как `Class API returned HTTP <код>; check the public endpoint`.

**`Учётные данные CVAT не настроены. Задайте CVAT_USERNAME и CVAT_PASSWORD или запустите cveta2 setup.`**

Для источника CVAT нужны учётные данные. Настройте их по [setup.md](setup.md) или [configuration.md](../configuration.md).

**`S3 HEAD failed for s3://example-bucket/annotations/extra.csv (NoCredentialsError)`**

cveta2 не смогла прочитать объект S3. В скобках указан класс ошибки. Проверьте ключи доступа к S3 и путь к объекту. При чтении содержимого сообщение начинается с `S3 GET failed for`.

**`Conflicting dimensions for 'steel.jpg': {(200.0, 100.0): ('s3-csv', 's3://example-bucket/annotations/extra.csv'), (90.0, 100.0): ('cvat-project', 123)}`**

Источники указывают разный размер одного изображения. Сообщение называет каждый размер и его источник. Исправьте `image_width` и `image_height` в неверном источнике и повторите команду. Если размеры расходятся внутри одного источника, сообщение выглядит так: `Conflicting dimensions for 'steel.jpg' in <источник>: {...}`.

**`s3://example-bucket/annotations/extra.csv, row 2: invalid task_id '1.5'`**

В CSV есть `task_id`, но это не целое неотрицательное число. Номер строки считается с заголовком. Исправьте ячейку или оставьте её пустой.

**`CVAT task 15 changed during fetch. Retry the update.`**

Задачу изменили во время выгрузки. Повторите команду. Это же сообщение выводит `init`, хотя в нём сказано `update`. Похожее сообщение `CVAT task 15 lost its data during fetch. Retry the update.` значит, что у задачи пропали данные.

**`S3 returned a different ETag for s3://example-bucket/annotations/extra.csv. Retry the update.`**

Объект S3 изменили между запросом версии и чтением. Повторите команду. Для объекта с версиями сообщение начинается с `S3 returned a different version for`.

**`s3://example-bucket/annotations/extra.csv: missing annotation columns ['bbox_x_br', 'bbox_x_tl', 'bbox_y_br', 'bbox_y_tl', 'image_height', 'image_width', 'instance_label', 'instance_shape']`**

В CSV нет обязательных столбцов. Сообщение перечисляет их. Добавьте столбцы в CSV и повторите команду.

**`Cannot read configuration <путь>: FileNotFoundError`**

Путь к общей конфигурации ([Global configuration](../../GLOSSARY.md#configuration)) задан, но файла по этому пути нет. Проверьте путь по [configuration.md](../configuration.md).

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

`reference` — ссылка `<проект>/<имя>`: часть после последнего `/` становится именем датасета. Остальные параметры соответствуют флагам CLI. Метод возвращает объект `ManagedDataset`. Поле `directory` этого объекта содержит абсолютный путь черновика. Ошибки cveta2 — подклассы `Cveta2Error`. Сообщения о ходе работы идут в stderr, как в CLI.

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

Команда скачивает версию с ID `VERSION_ID` в `./older-defects`.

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
| `--output OUTPUT` | `./<имя датасета>` | Каталог рабочей копии. Он должен не существовать или быть пустым. Имя по умолчанию берётся из скачанной версии. |

### Как это работает

1. Команда проверяет формат ссылки или что ID не пустой. Сеть на этом шаге не нужна.
2. По ссылке команда ищет финализированные версии в этом проекте ClearML, без подпроектов и архивных версий. Она берёт последнюю версию с этим именем. По `--from-version` команда берёт версию с этим ID, и версия должна быть финализирована. Дальше все файлы скачиваются по найденному ID. Версия, которая появится во время скачивания, в копию не попадёт.
3. Команда проверяет каталог `--output`: он должен не существовать или быть пустым. Эта проверка идёт после обращения к ClearML.
4. Команда проверяет, что версия содержит `dataset.yaml`, `tasks.yaml` и `dataset.csv`. Сначала она скачивает `dataset.yaml` и `tasks.yaml`. Назначение в `dataset.yaml` должно совпадать с проектом и именем версии. В `dataset.yaml` должны быть зафиксированные классы ([Frozen classes](../../GLOSSARY.md#managed-datasets)). Список файлов версии должен совпадать со списком архивов в `tasks.yaml`.
5. Команда скачивает остальные файлы. Каждый файл копируется из кэша ClearML SDK как обычный файл с правом записи. Правка копии не меняет кэш.
6. Команда пишет квитанцию версии ([Checkout receipt](../../GLOSSARY.md#managed-datasets)) `.cveta2/checkout.yaml`: ID версии, проект, имя и зафиксированные классы.
7. Если в `dataset.csv` есть заполненные `split`, команда пишет известные split ([Known splits](../../GLOSSARY.md#managed-datasets)) в `.cveta2/splits.yaml`.
8. Команда собирает копию во временном каталоге и переименовывает его в `--output`. Если шаг завершился ошибкой, каталог `--output` остаётся в прежнем виде: его нет или он пуст.

Команде нужен только ClearML. CVAT, CSV-источники в S3, изображения и реестр классов не нужны.

Сохраняйте каталог `.cveta2/` вместе с копией. `update` и `publish` берут из квитанции ожидаемую родительскую версию. `update` берёт из `.cveta2/splits.yaml` split изображений, которые вы удалили из `dataset.csv`.

### Результат

В каталоге `--output` появляются все файлы версии и каталог `.cveta2/`. Состав описан в разделе [«Управляемый датасет»](../dataset-format.md#управляемый-датасет). В stderr команда выводит, например, такие строки:

```text
Рабочая копия сохранена в /home/user/defects.
cveta2 dataset verify /home/user/defects
```

Вторая строка — команда локальной проверки ([Local check](../../GLOSSARY.md#managed-datasets)) этой копии.

#### Коды завершения

| Код | Когда |
| --- | --- |
| `0` | Рабочая копия создана. |
| `1` | Версия не найдена, ClearML недоступен, каталог занят или версия создана не через `dataset publish`. Также неверная ссылка или пустой ID версии. |
| `2` | Не указаны или указаны оба: `reference` и `--from-version`. |

### Частые ошибки

**`Use a ClearML dataset reference in the form PROJECT[/SUBPROJECT...]/DATASET.`**

В ссылке нет `/`, есть пустая часть или часть `.` или `..`. Укажите ссылку вида `Quality/Steel/defects`.

**`Supply a nonempty ClearML version ID.`**

В `--from-version` пустая строка или пробелы. Укажите ID версии.

**`Cannot resolve a finalized managed ClearML dataset; check ClearML configuration, credentials and connectivity (<текст ClearML SDK>)`**

ClearML SDK не настроен или сервер недоступен. В скобках — текст ClearML SDK. Проверьте настройки ClearML и сеть.

**`No finalized dataset Quality/Steel/defects. Use cveta2 dataset init to start a new dataset.`**

В проекте нет финализированной версии с таким именем. Проверьте ссылку. Для нового датасета используйте `init`.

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

Файл `dataset.yaml` версии не в формате управляемого датасета. Сообщение перечисляет каждое неверное поле через `;`, например `format: Field required`. Так бывает с версией, которую опубликовала `cveta2 upload-dataset`: в её `dataset.yaml` нет `format` и `sources`. Такую версию `get` не скачивает. `<путь>` лежит во временном каталоге `.cveta2-managed-*` рядом с `--output`.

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

`cveta2 dataset update` заново читает источники и пишет новый черновик. Ваши правки в `dataset.csv` переходят в него, если выбранная разметка изображения осталась прежней. Используйте команду перед каждой следующей версией.

### Примеры

```bash
cveta2 dataset update --from-dir ./defects --output ./next
```

Команда берёт рабочую копию `./defects` с вашими правками и пишет черновик в `./next`.

```bash
cveta2 dataset update Quality/Steel/defects --output ./next
```

Команда скачивает последнюю финализированную версию во временный каталог и обновляет её. Временная копия удаляется после работы.

```bash
cveta2 dataset update --from-version VERSION_ID --output ./next --raw
```

Команда обновляет версию `VERSION_ID` и сохраняет `extended/raw.csv.tar.gz` в новом черновике.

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

`--raw` и `--save-tasks` относятся только к новому черновику. Архив, которого вы не запросили, в новый черновик не попадает, даже если он был во входном каталоге.

### Как это работает

1. С `reference` или `--from-version` команда скачивает версию во временный каталог, как `get`. Дальше она работает с этой копией как с `--from-dir`.
2. Команда читает `dataset.yaml`, `tasks.yaml` и `dataset.csv` входного каталога.
3. Команда проверяет, что каталога `--output` нет.
4. Команда читает архивы из `tasks.yaml`. Ожидаемую родительскую версию она берёт из `.cveta2/checkout.yaml`, а без квитанции — из `expected_parent` в `tasks.yaml`. Известные split она собирает из `.cveta2/splits.yaml` и заполненных `split` в `dataset.csv`.
5. Команда читает текущее состояние источников в порядке `dataset.yaml`: список задач и jobs проекта CVAT и версию или ETag объекта S3. Команда учитывает источники, которые вы добавили, убрали или переставили в `dataset.yaml`.
6. Команда решает, что читать заново. Правило описано ниже.
7. Команда снова выбирает разметку изображения по правилу из раздела [`init`](#какая-разметка-попадает-в-datasetcsv).
8. Для каждого изображения команда решает, оставить ли строки из входного `dataset.csv`.
9. Команда читает реестр классов и записывает его ответ в новый `tasks.yaml`. Если реестр изменился, строка этапа `Снимок источников` перечисляет изменения, например `#42 name: 'Unused' → 'Renamed'`, `#0 + Added`, `#-1 − Removed`.
10. Команда пишет черновик во временный каталог. Туда же она пишет `.cveta2/splits.yaml`, если известные split есть. Затем она переименовывает временный каталог в `--output`. Если шаг завершился ошибкой, `--output` не появляется, а входной каталог не меняется.

Сети требуют шаг 1 со ссылкой или ID версии, а также шаги 5, 6 и 9.

#### Что `update` берёт из входного каталога и что читает заново

Если состав источников и их состояние не изменились, команда не читает разметку. Для этого нужны три условия:

- список источников, задач и jobs совпадает со снимком источников;
- у каждого объекта S3 те же версия или ETag;
- архивы `raw` и `.tasks`, которые вы запросили, уже есть во входном каталоге.

Тогда команда переносит `dataset.csv` и архивы как есть, со всеми правками.

Если хотя бы одно условие не выполнено, команда читает все CSV из S3 заново. Задачу CVAT команда берёт из архива `extended/raw.csv.tar.gz` входного каталога. Для этого нужны три условия: архив есть, сервер и организация CVAT те же, запись о задаче в снимке не изменилась. Флаг `--raw` в текущем запуске на это не влияет. Остальные задачи команда читает из CVAT.

Когда команда читает источники заново, строки изображения, которого нет ни в одном источнике, например добавленного вручную, в новый черновик не попадают.

После нового выбора команда сравнивает выбранную разметку изображения с прежней:

- Тот же источник и та же задача: команда оставляет строки изображения из входного `dataset.csv`. Ваши правки bbox, меток и `split` сохраняются. Если вы удалили изображение из `dataset.csv`, оно остаётся удалённым. Условие: `task_id` в оставленных строках совпадает с ID задачи выбранной разметки.
- Другой источник или другая задача: команда берёт свежие строки из источника. `split` она берёт из известных split, иначе оставляет пустым. Пример: вы удалили изображение, а затем более новая задача заменила разметку этого изображения. Тогда изображение возвращается в `dataset.csv`. Его split команда берёт из `.cveta2/splits.yaml` входного каталога. У черновика после `init` этого файла нет, поэтому split такого изображения остаётся пустым.

Строки CSV с ненулевым `task_id` подчиняются правилу для задач. Если источник и `task_id` выбранной разметки прежние, команда оставляет строки из входного `dataset.csv`. Это верно, даже если объект S3 изменился. Строки CSV без `task_id` остаются из входного `dataset.csv` только в двух случаях. Первый: объект S3 не изменился. Второй: команда прочитала прежнюю версию объекта через S3 VersionId, и строки изображения в ней совпадают с текущими. Прочитать прежнюю версию можно, только если в снимке записан её VersionId. Иначе команда берёт строки текущего объекта.

Схема показывает это решение.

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
    I -- "нет" --> K["Свежие строки источника,<br/>split из известных split"]
    C --> R["Чтение реестра классов, запись черновика"]
    J --> R
    K --> R
    O --> R
```

Блок `classes` в `dataset.yaml` нового черновика:

- с `reference` и `--from-version` команда его удаляет;
- с `--from-dir` для рабочей копии команда удаляет его, если он совпадает с квитанцией версии. Если вы его изменили, блок остаётся;
- если во входном черновике блока `classes` нет, новый черновик его тоже не получает.

Команда записывает ожидаемую родительскую версию в `expected_parent` нового `tasks.yaml`. Это ID из квитанции входного каталога, а без квитанции — `expected_parent` из `tasks.yaml` входного каталога.

`dataset publish` не меняет `tasks.yaml` черновика и не пишет квитанцию. Поэтому ожидаемая родительская версия опубликованного черновика остаётся прежней. Не обновляйте опубликованный черновик через `--from-dir`: проверка нового черновика остановится с сообщением `The latest finalized ClearML version differs from the draft's expected parent.` После публикации обновляйте датасет из версии в ClearML, например `cveta2 dataset update Quality/Steel/defects --output ./next`.

### Результат

В `--output` появляется черновик с тем же составом файлов, что после `init`. Кроме того, команда пишет `.cveta2/splits.yaml`, если известные split есть. Последняя строка в stderr:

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

Каталог `--output` уже существует. Укажите новый путь. Без `--output` команда пишет в `./<имя датасета>`, и этот каталог тоже не должен существовать.

**`Supply --output to select a local directory.`**

Имя датасета из `dataset.yaml` нельзя использовать как имя каталога. Укажите `--output`.

**`defects/dataset.yaml: required payload file is missing.`**

В `--from-dir` нет `dataset.yaml`, `tasks.yaml` или `dataset.csv`. Проверьте путь.

**`S3 HEAD failed for s3://example-bucket/annotations/extra.csv (NoCredentialsError)`**

cveta2 не смогла прочитать состояние объекта S3. Проверьте ключи доступа к S3.

**`CVAT task 15 changed during fetch. Retry the update.`**

Задачу изменили во время чтения. Повторите команду.

**`S3 returned a different version for s3://example-bucket/annotations/extra.csv. Retry the update.`**

Объект изменили во время чтения. Повторите команду.

**`Conflicting dimensions for 'steel.jpg': {...}`**

Источники указывают разный размер изображения. Исправьте размер в неверном источнике.

**`Cannot resolve a finalized managed ClearML dataset; check ClearML configuration, credentials and connectivity (<текст ClearML SDK>)`**

С `reference` или `--from-version` команда не смогла связаться с ClearML. Проверьте настройки ClearML. Остальные ошибки скачивания описаны в разделе [`get`](#get).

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

`cveta2 dataset verify` проверяет управляемый датасет. Без `--for-publish` команда выполняет локальную проверку без сети. С `--for-publish` команда проверяет черновик перед публикацией и пишет каталог проверки.

### Примеры

```bash
cveta2 dataset verify ./defects
```

Команда проверяет рабочую копию `./defects` без сети.

```bash
cveta2 dataset verify ./next --for-publish
```

Команда проверяет черновик `./next` с реестром классов, ожидаемой родительской версией и изображениями. Результат она пишет в `./next-review`.

```bash
cveta2 dataset verify ./next --for-publish --output ./next-review --force-resplit
```

Команда пишет результат в `./next-review` и принимает изменённые split ранее опубликованных изображений.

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
| `--force-resplit` | выключен | Принять изменённый `split` у изображений из ожидаемой родительской версии. Только с `--for-publish`. |

### Как это работает

#### Локальная проверка

1. Команда читает `dataset.yaml`, `tasks.yaml` и `dataset.csv`. Если файла нет или он неверен, команда сообщает об этом и дальше не проверяет.
2. Команда проверяет список архивов в `tasks.yaml`. Три архива `obsolete`, `in_progress` и `deleted` обязательны. Архив `raw` должен соответствовать полю `extended.raw`. Архивы `.tasks` требуют `extended.save_tasks` и должны относиться к прочитанным задачам.
3. Команда читает каждый архив. В архиве должен быть ровно один CSV с заголовком полной выгрузки ([Full fetch](../../GLOSSARY.md#fetch-and-partition)).
4. Команда сравнивает порядок источников в `dataset.yaml` и `tasks.yaml`.
5. Команда требует зафиксированные классы в `dataset.yaml`. У черновика после `init` их нет. После `update` блок `classes` есть, только если вы добавили или изменили его во входном каталоге. Поэтому черновик обычно эту проверку не проходит. Проверяйте черновик с `--for-publish`.
6. Команда проверяет строки `dataset.csv`: структуру по профилю `cveta2`, заполненный `split` со значением `train`, `val` или `test`, отсутствие строк `deleted`. Метка каждого bbox должна быть в зафиксированных классах. Поле `is_empty` каждого класса должно совпадать с наличием bbox этого класса.
7. Если все источники — проекты CVAT, `task_id` каждой строки должен быть завершённой прочитанной задачей из `tasks.yaml`.

Изображения, реестр классов, CVAT, S3 и ClearML не нужны. Каталог можно перенести на другую машину.

#### Проверка перед публикацией

1. Команда читает текущие файлы черновика и ожидаемую родительскую версию. Её она берёт из `.cveta2/checkout.yaml`, а без квитанции — из `tasks.yaml`.
2. Если источники в `dataset.yaml` и `tasks.yaml` различаются, команда сразу записывает блокирующее условие ([Blocker](../../GLOSSARY.md#verification)). Сеть на этом шаге не нужна.
3. Команда проверяет, что последняя финализированная версия в ClearML — ожидаемая родительская версия. Она скачивает `dataset.yaml` и `dataset.csv` ожидаемой родительской версии.
4. Команда читает реестр классов.
5. Команда проверяет изображения. Сначала она ищет файл по `image_path`: относительный путь считается от `directory`. Если файла нет, а путь лежит в каталоге кэша проекта, команда ищет тот же относительный путь в других копиях этого каталога. Копии она берёт из общих каталогов кэша ([Shared cache folder](../../GLOSSARY.md#images-and-caches)) и из `images.local_root` в `dataset.yaml`. Если локального файла нет или он не открывается как изображение, команда читает изображение из S3 по `s3_image_path`. Последняя часть ключа должна совпадать с `image_name`. Устройство кэша описано в [images-and-cache.md](../images-and-cache.md).
6. Команда проверяет строки, как `cveta2 verify` с профилем `clearml-yolo`. Если bbox выходит за край изображения меньше чем на 10 пикселей, команда обрезает bbox. Изображение с ошибкой команда целиком исключает из публикации. Изображение она записывает в CSV для проверки ([Review CSV](../../GLOSSARY.md#managed-datasets)). Само по себе это не блокирует публикацию.
7. Команда вычисляет зафиксированные классы: каждый номер реестра, его имя и `is_empty`.
8. Команда собирает блокирующие условия. Они перечислены в разделе «Частые ошибки».
9. Команда пишет каталог проверки во временный каталог и затем заменяет им `--output`. Если блокирующих условий нет, она пишет предпросмотр публикации ([Publication preview](../../GLOSSARY.md#managed-datasets)) `preview/` и проверяет его локальной проверкой.

Если ClearML, реестр классов или конфигурация недоступны, команда записывает ошибку как блокирующее условие. `report.json` и `errors.csv` всё равно появляются. Сам черновик команда не меняет.

### Результат

Локальная проверка выводит каждое замечание, затем блокирующие условия и итог:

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

Номер строки считается в файле `dataset.csv` вместе с заголовком. Предупреждения, например `empty_dataset: The dataset is empty.`, не останавливают проверку. Если блокирующих условий нет, последняя строка — итог `Локальная проверка ... завершена. ...`.

Проверка перед публикацией пишет в каталог проверки:

- `report.json` — отчёт с замечаниями, блокирующими условиями, изменениями и ожидаемой родительской версией;
- `errors.csv` — CSV для проверки: все bbox изображений с ошибками и строки с `issue_state=new` и `issue_text`;
- `preview/` — файлы будущей версии, только если блокирующих условий нет;
- `.cveta2-review` — пустой файл. По нему команда узнаёт свой каталог проверки при повторном запуске.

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

Первая строка называет назначение и `output_uri` из `dataset.yaml`. Без `output_uri` вместо него стоит `хранилище по умолчанию в ClearML`. Изменения считаются относительно ожидаемой родительской версии. Списки показывают до 10 имён и затем `(и ещё N)`. Изменения реестра классов считаются относительно `classes` в `tasks.yaml` черновика и выводятся строками `Реестр классов · <изменение>`. Если черновик не готов, вместо строки `Предпросмотр:` команда выводит блокирующие условия и команду повторной проверки:

```text
Pending split for: val.jpg
cveta2 dataset verify /home/user/next --for-publish --output /home/user/next-review
Управляемый набор пока не готов к публикации.
```

Если `errors.csv` содержит строки, загрузите его в CVAT командой [`cveta2 upload`](upload.md), например `cveta2 upload -p 456 -d ./next-review/errors.csv --labels all --name defects-review`. В задаче появятся bbox и issue. После исправления в CVAT выполните `update`. Полный цикл описан в [managed-workflow.md](../managed-workflow.md).

#### Коды завершения

| Код | Когда |
| --- | --- |
| `0` | Локальная проверка прошла, или черновик готов к публикации. |
| `1` | Есть блокирующее условие, каталог проверки нельзя записать, или `--output` либо `--force-resplit` указан без `--for-publish`. |
| `2` | Не указан `directory`. |

### Частые ошибки

Локальная проверка:

**`dataset.yaml: frozen classes are missing. Run dataset verify --for-publish.`**

Черновик после `init` не содержит блок `classes`. Это ожидаемо. После `update` блок есть, только если вы добавили или изменили его во входном каталоге. Проверьте черновик с `--for-publish`: зафиксированные классы окажутся в `preview/dataset.yaml`.

**`pending_split (строка 2): Assign a train, val or test split before publication.`**

В строке пустой `split`. Заполните его значением `train`, `val` или `test`.

**`invalid_split (строка 2): Expected train, val or test (an empty split is allowed only in cveta2): split.`**

В `split` другое значение. Замените его на `train`, `val` или `test`.

**`/home/user/defects/extended/deleted.csv.tar.gz: required payload file is missing.`**

Нет архива из `tasks.yaml`. Скачайте ту же версию снова командой `get`.

**`/home/user/defects/extended/obsolete.csv.tar.gz: invalid tar.gz archive (EOFError).`**

Архив повреждён. Скачайте ту же версию снова командой `get`.

**`The ordered sources disagree between dataset.yaml and tasks.yaml.`**

Вы изменили `sources` в `dataset.yaml`. Выполните `cveta2 dataset update --from-dir <каталог>`, чтобы выгрузить источники заново.

**`Для --output и --force-resplit укажите --for-publish.`**

Флаги `--output` и `--force-resplit` работают только с `--for-publish`.

Проверка перед публикацией. Эти строки выводятся как блокирующие условия, а команда завершается с `Управляемый набор пока не готов к публикации.`

**`Sources changed since fetch. Refresh the draft with cveta2 dataset update --from-dir /home/user/next.`**

Источники в `dataset.yaml` отличаются от снимка. Выполните предложенную команду.

**`The latest finalized ClearML version differs from the draft's expected parent.`**

Ожидаемая родительская версия больше не последняя финализированная версия назначения. Обычно в ClearML появилась новая версия после того, как вы выгрузили черновик. Скачайте её через `get`, перенесите свои правки и выполните `update --from-dir`. У черновика после `init` ожидаемой родительской версии нет. Для него сообщение значит, что в назначении уже есть финализированная версия. Укажите другое назначение в блоке `clearml` файла `dataset.yaml` или начните от этой версии через `cveta2 dataset update Quality/Steel/defects`. Версию, которую опубликовала `cveta2 upload-dataset`, `get` и `update` не скачивают.

**`Pending split for: val.jpg`**

У перечисленных изображений пустой `split`. Заполните его в `dataset.csv` черновика.

**`Every split must be train, val or test.`**

В `split` есть другое значение. Исправьте его.

**`dataset.csv has structural validation errors.`**

В `dataset.csv` нет обязательного столбца, например `image_name`, или имена столбцов повторяются. Замечания перечислены в `report.json` в поле `issues`. Исправьте `dataset.csv`.

**`Published splits changed. Use --force-resplit to confirm the new assignments.`**

Вы изменили `split` изображения, которое есть в ожидаемой родительской версии. Если изменение намеренное, добавьте `--force-resplit` к `verify` и к `publish`. Иначе верните прежний `split`.

**`dataset.yaml classes does not match the registry and cleaned annotation rows.`**

Блок `classes` в `dataset.yaml` черновика не совпадает с реестром и строками. Удалите блок `classes`: команда вычислит его сама.

**`No valid images remain for publication.`**

После проверки не осталось ни одного изображения. Откройте `report.json` и `errors.csv`.

**`Required train split has no valid images.`**

В `train` не осталось ни одного изображения без ошибок. Похожие сообщения: `Required val split has no valid images.` и `At least one valid training box is required.` Добавьте изображения или bbox в нужный split.

**`Cannot retrieve the latest finalized ClearML dataset; check ClearML configuration, credentials and connectivity (<текст ClearML SDK>)`**

ClearML недоступен. Проверьте настройки ClearML и сеть.

**`Class API request failed; check its URL, connectivity and timeout`**

Реестр классов недоступен. Проверьте `api_url` в `dataset.yaml` и сеть.

**`Cannot read configuration <путь>: FileNotFoundError`**

Команда не прочитала общую конфигурацию, где заданы общие каталоги кэша. Проверьте путь по [configuration.md](../configuration.md).

Ошибки каталога проверки. Команда завершается без сводки.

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

Без `for_publish` метод возвращает `ManagedVerificationResult` с полями `ready`, `blockers`, `findings`, `row_count` и `archive_count`. Каждый элемент `findings` содержит `code`, `message`, `severity` и `row_position`. `row_position` считается от нуля без заголовка. С `output` или `force_resplit`, но без `for_publish`, метод выбрасывает `Cveta2Error` с текстом `Review output and force_resplit require for_publish=True.`

С `for_publish=True` метод возвращает `ManagedPublicationPreview` с полями `ready`, `blockers`, `report_path`, `errors_csv`, `preview_directory`, `expected_parent`, `changes` и `autofixes`. Поле `preview_directory` равно `None`, если черновик не готов. Блокирующие условия метод не выбрасывает, а возвращает в `blockers`. Все поля результата перечислены в разделе [«Результат проверки перед публикацией»](../python-api.md#результат-проверки-перед-публикацией).

```python
from cveta2 import ManagedDataset

result = ManagedDataset.open("./defects").verify()
print(result.ready, result.row_count, result.archive_count)
for finding in result.findings:
    print(finding.code, finding.row_position, finding.message)
```

## publish

`cveta2 dataset publish` проверяет текущие файлы черновика и публикует их как новую версию ClearML. Используйте её после успешной проверки `verify --for-publish`.

> Команда создаёт новую версию в ClearML. Ни одна подкоманда `cveta2 dataset` не удаляет версии. Проверьте предпросмотр публикации до запуска.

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
| `--force-resplit` | выключен | Принять изменённый `split` у изображений из ожидаемой родительской версии, как в `verify`. |

### Как это работает

1. Команда создаёт `directory/.cveta2/` и берёт исключительную блокировку `.cveta2/publication.lock`. Вторая публикация того же каталога в это время останавливается.
2. Если есть запись о незавершённой публикации ([Pending publication record](../../GLOSSARY.md#managed-datasets)) `.cveta2/publication-pending.json`, команда восстанавливает прошлую попытку. Порядок описан ниже.
3. Команда заново выполняет проверку перед публикацией, как `verify --for-publish`, по текущим файлам. Каталог проверки от прошлого `verify` она не читает. Предпросмотр она собирает во временном каталоге внутри `.cveta2/`.
4. Команда копирует `report.json` и `errors.csv` проверки в `directory`. Если есть блокирующие условия, команда останавливается.
5. Команда вычисляет SHA-256 каждого файла предпросмотра.
6. Команда ещё раз проверяет, что последняя финализированная версия в ClearML — ожидаемая родительская.
7. Команда пишет запись о незавершённой публикации без ID версии. Затем она просит ClearML создать версию. Родитель новой версии — ожидаемая родительская версия. Хранилище — `output_uri` из `dataset.yaml`, если он задан. Полученный ID команда сразу дописывает в запись.
8. Команда убирает из новой версии унаследованные файлы и добавляет файлы предпросмотра. Затем она загружает их без повторов, финализирует версию и сверяет список файлов.
9. Команда пишет `publication.json`, добавляет результат в `report.json` и удаляет запись о незавершённой публикации.

Остальные файлы черновика команда не меняет.

#### Восстановление после потерянного ответа

Запись о незавершённой публикации хранит назначение, ожидаемую родительскую версию, SHA-256 каждого файла и ID созданной версии. Повторный запуск `cveta2 dataset publish` с тем же каталогом действует по записи:

- Записан ID, версия финализирована. Команда проверяет проект, имя и родителя версии. Она скачивает файлы версии и сравнивает их SHA-256 с записью. При совпадении она пишет `publication.json` и удаляет запись. Новую проверку она не выполняет и новую версию не создаёт.
- Записан ID, версия не финализирована. Команда выполняет проверку текущих файлов заново. Файлы, назначение и ожидаемая родительская версия должны совпасть с записью. Тогда команда проверяет родителя и продолжает загрузку в ту же версию.
- ID не записан. Команда не знает, создала ли ClearML версию. Команда останавливается и не создаёт вторую версию. Найдите в ClearML версию этого датасета с ожидаемой родительской версией. Если версии нет, удалите запись и повторите команду. Если версия есть, запишите её ID в `child_id` записи и повторите команду. Поля записи описаны в разделе [«Управляемый датасет»](../dataset-format.md#управляемый-датасет).

Схема показывает, как команда выбирает путь.

```mermaid
flowchart TD
    A["dataset publish"] --> B{"Есть запись о незавершённой<br/>публикации?"}
    B -- "да, без ID версии" --> U["Остановка: исход создания неизвестен"]
    B -- "да, с ID версии" --> R{"Версия финализирована?"}
    R -- "да" --> H["Сверка файлов версии по SHA-256"]
    R -- "нет" --> V["Проверка текущих файлов<br/>как verify for-publish"]
    B -- "нет" --> V
    V --> P{"Есть блокирующие условия?"}
    P -- "да" --> S["Остановка: report.json<br/>и errors.csv в черновике"]
    P -- "нет" --> Q{"Последняя финализированная версия -<br/>ожидаемая родительская?"}
    Q -- "нет, родитель изменился" --> X["Остановка с ошибкой"]
    Q -- "да" --> N{"ID версии уже записан?"}
    N -- "нет" --> C["Запись без ID, создание версии,<br/>ID дописан в запись"]
    N -- "да, файлы те же" --> L["Загрузка файлов и финализация"]
    N -- "да, файлы другие" --> X
    C --> L
    L --> F["publication.json, запись удалена"]
    H --> F
    H -- "SHA-256 не совпадают" --> X
```

### Результат

После успеха в `directory` есть:

- `publication.json` — ID и номер новой версии, назначение и ожидаемая родительская версия;
- `report.json` — отчёт проверки с результатом публикации;
- `errors.csv` — CSV для проверки этой попытки;
- `.cveta2/publication.lock` — файл блокировки.

Если проверка прошла, а запись в ClearML не удалась, `report.json` содержит причину в поле `publication_failure`. Поля описаны в разделе [«Управляемый датасет»](../dataset-format.md#управляемый-датасет).

В stderr команда выводит:

```text
Опубликована версия ClearML 0123456789abcdef0123456789abcdef · 1.0.0.
Отчёт: /home/user/next/report.json
CSV для проверки: /home/user/next/errors.csv
```

Сообщения ClearML SDK команда тоже перенаправляет в stderr. При ошибке после проверки команда выводит строки `Отчёт:` и `CSV для проверки:` и затем сообщение об ошибке.

#### Коды завершения

| Код | Когда |
| --- | --- |
| `0` | Версия опубликована, или прошлая публикация завершена по записи. |
| `1` | Блокирующее условие, изменившийся родитель, ошибка ClearML или неизвестный исход прошлой попытки. |
| `2` | Не указан `directory`. |

### Частые ошибки

Блокирующие условия проверки те же, что у [`verify --for-publish`](#частые-ошибки-3). Команда выводит их одной строкой на условие.

**`The previous ClearML create request has an unknown outcome. Reconcile its child in ClearML and the local .cveta2/publication-pending.json receipt before retrying.`**

В записи о незавершённой публикации нет ID версии: команда не знает, создала ли ClearML версию. Выполните шаги из раздела «Восстановление после потерянного ответа».

**`ClearML creation outcome is unknown. Reconcile the child before retrying.`**

Вы прервали команду во время создания версии. Запись о незавершённой публикации осталась без ID. Действуйте так же, как в предыдущем пункте.

**`Cannot locate or create ClearML child; reconcile any pending create before retry; check ClearML configuration, credentials and connectivity (<текст ClearML SDK>)`**

ClearML SDK вернул ошибку при проверке родителя или при создании версии. Если после этого осталась запись о незавершённой публикации без ID, действуйте по разделу «Восстановление после потерянного ответа». Иначе проверьте настройки ClearML и сеть и повторите команду.

**`The draft differs from the verified payload of unfinished ClearML child 0123456789abcdef0123456789abcdef. Restore the earlier draft to resume that child, or reconcile it in ClearML.`**

Версия создана, но не финализирована, а файлы черновика с тех пор изменились. Верните прежние файлы, чтобы продолжить загрузку в эту версию.

**`ClearML child 0123456789abcdef0123456789abcdef has different contents for dataset.csv.`**

Версия из записи финализирована, но SHA-256 её файла не совпадает с записью. Команда останавливается и не пишет `publication.json`. Похожее сообщение `ClearML child 0123456789abcdef0123456789abcdef has an unexpected finalized file manifest.` значит, что список файлов версии другой. Проверьте `child_id` в записи.

**`ClearML child 0123456789abcdef0123456789abcdef has a different parent lineage.`**

Родитель версии из записи не равен ожидаемой родительской версии. Похожие сообщения: `ClearML child 0123456789abcdef0123456789abcdef belongs to a different project or dataset.` и `ClearML did not return the expected child 0123456789abcdef0123456789abcdef.` Проверьте `child_id` в записи.

**`Cannot reconcile ClearML child 0123456789abcdef0123456789abcdef; check ClearML configuration, credentials and connectivity (<текст ClearML SDK>)`**

ClearML SDK вернул ошибку, когда команда читала версию из записи. Проверьте `child_id` в записи, настройки ClearML и сеть.

**`Cannot read publication receipt (ValidationError): /home/user/next/.cveta2/publication-pending.json`**

Файл записи о незавершённой публикации не соответствует формату, например после ручной правки. Исправьте поля по разделу [«Управляемый датасет»](../dataset-format.md#управляемый-датасет).

**`ClearML parent changed (expected None, latest '0123456789abcdef0123456789abcdef'). Update the draft from the latest finalized version.`**

Между проверкой и созданием версии в ClearML появилась новая версия. Скачайте её, перенесите правки и выполните `update --from-dir`.

**`Publication interrupted for ClearML dataset 0123456789abcdef0123456789abcdef; its remote state is uncertain. Inspect it before retrying.`**

Вы прервали команду после создания версии. ID версии записан. Повторите `publish`: команда проверит эту версию и продолжит работу с ней.

**`Cannot take the publication lock (BlockingIOError): /home/user/next/.cveta2/publication.lock`**

Тот же каталог уже публикует другой процесс. Дождитесь его завершения.

**`Cannot access publication state (FileNotFoundError): /home/user/next/.cveta2`**

Каталога `directory` нет. Проверьте путь.

**`Publication failed for ClearML child 0123456789abcdef0123456789abcdef; reconcile it before retrying; check ClearML configuration, credentials and connectivity (<текст ClearML SDK>)`**

Загрузка в созданную версию не удалась. ID записан. Повторите `publish`: команда продолжит работу с этой версией.

### Из Python

```python
ManagedDataset.open(directory).publish(*, force_resplit: bool = False) -> Publication
```

Метод возвращает `Publication` с полями `dataset_id` и `version`. Если проверка нашла блокирующие условия или запись в ClearML не удалась, метод выбрасывает `ManagedPublicationError` из `cveta2.domain.managed.publication`. Это подкласс `Cveta2Error`. Его поле `result` содержит `report_path` и `errors_csv` в каталоге черновика или `None`, если проверка не началась.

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
