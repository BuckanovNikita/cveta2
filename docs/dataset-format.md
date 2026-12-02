# Формат данных

Здесь описаны файлы, которые cveta2 читает и пишет: CSV с разметкой, [файлы полной выгрузки](../GLOSSARY.md#fetch-and-partition), каталог [подготовленного датасета](../GLOSSARY.md#preparation-and-publication) и файлы [управляемого датасета](../GLOSSARY.md#managed-datasets). Форматы YOLO и COCO описаны в [commands/convert.md](commands/convert.md).

## Строка CSV

Одна строка CSV — это один bbox: если на изображении пять bbox, у него пять строк, и общие поля изображения (имя, размер, задача) повторяются в каждой из них.

Тип строки задаёт столбец `instance_shape`:

| Значение | Что означает строка |
|---|---|
| `box` | Один bbox. Заполнены метка и координаты. |
| `none` | [Изображение без аннотаций](../GLOSSARY.md#merge-and-detection-formats). Такая строка одна на изображение и задачу, столбцы bbox пустые. |
| `deleted` | Изображение, удалённое в CVAT. Такие строки есть в `deleted.csv`, `raw.csv` и `in_progress.csv` (в последнем — [отложенное удаление](../GLOSSARY.md#fetch-and-partition) и [переоткрытое удаление](../GLOSSARY.md#fetch-and-partition), см. ниже). |

Полигоны из CVAT выгружаются как bbox: cveta2 берёт описанный вокруг вершин прямоугольник и пишет предупреждение. [Shape](../GLOSSARY.md#cvat-annotations) других типов пропускаются с предупреждением.

Все CSV записываются в UTF-8, без столбца индекса.

## Столбцы CSV

Порядок столбцов во всех файлах выгрузки один и тот же, в Python он доступен как `cveta2.CSV_COLUMNS`.

| № | Столбец | Тип | Описание |
|---|---|---|---|
| 1 | `image_name` | строка | Имя файла изображения без каталогов, например `000123.jpg`. По этому имени cveta2 связывает строки одного изображения. |
| 2 | `image_width` | целое | Ширина изображения в пикселях. В строках `deleted` может быть `0`. |
| 3 | `image_height` | целое | Высота изображения в пикселях. В строках `deleted` может быть `0`. |
| 4 | `instance_shape` | строка | `box`, `none` или `deleted` (см. выше). |
| 5 | `instance_label` | строка | Имя метки bbox. Пусто в строках `none` и `deleted`. |
| 6 | `bbox_x_tl` | число | X левого верхнего угла, в пикселях. |
| 7 | `bbox_y_tl` | число | Y левого верхнего угла, в пикселях. |
| 8 | `bbox_x_br` | число | X правого нижнего угла, в пикселях. |
| 9 | `bbox_y_br` | число | Y правого нижнего угла, в пикселях. |
| 10 | `task_id` | целое | ID задачи CVAT, из которой пришла строка. `convert --from-yolo` пишет `0`. |
| 11 | `task_name` | строка | Имя задачи. `convert --from-yolo` пишет `yolo`. |
| 12 | `job_stage` | строка | stage job, к которому относится кадр: `annotation`, `validation` или `acceptance`. |
| 13 | `job_state` | строка | state этого job: `new`, `in progress`, `completed` или `rejected`. |
| 14 | `task_completed` | логический | `True`, если задача завершена: каждый её job стоит на stage `acceptance` со state `completed`. |
| 15 | `task_updated_date` | строка | Время последнего изменения задачи в CVAT. |
| 16 | `created_by_username` | строка | Автор shape в CVAT, если CVAT его вернул. |
| 17 | `frame_id` | целое | Номер кадра в задаче CVAT. |
| 18 | `split` | строка | `train`, `val` или `test`. fetch оставляет столбец пустым, а split новых изображений вы заполняете при подготовке. |
| 19 | `subset` | строка | Subset задачи в CVAT. |
| 20 | `occluded` | логический | Флаг «перекрыт» из CVAT. |
| 21 | `z_order` | целое | Порядок отрисовки из CVAT. |
| 22 | `rotation` | число | Поворот bbox в градусах из CVAT. Для полигонов `0`. |
| 23 | `source` | строка | Источник shape в CVAT, например `manual`. `convert --from-yolo` пишет `yolo`. |
| 24 | `annotation_id` | целое | ID shape в CVAT. |
| 25 | `confidence` | число | Уверенность модели. fetch оставляет столбец пустым, а `convert --from-yolo` берёт значение из шестого поля строки YOLO, если оно есть. |
| 26 | `issue_text` | строка | Тексты issue CVAT на этом кадре (см. ниже). |
| 27 | `issue_state` | строка | Состояния этих issue (см. ниже). |
| 28 | `s3_image_path` | строка | Ключ объекта изображения в S3 (см. ниже). |
| 29 | `image_path` | строка | Абсолютный путь к изображению на вашем диске. |
| 30 | `attributes` | JSON | Атрибуты shape в CVAT как объект JSON: `{"имя": "значение"}`. Если атрибутов нет, пустой объект `{}`. |

### Пустые ячейки

Пустая ячейка означает «нет значения». В строках `none` и `deleted` пусты все столбцы bbox и shape: `instance_label`, координаты, `created_by_username`, `occluded`, `z_order`, `rotation`, `source`, `annotation_id`, `confidence`. В строках `deleted` пусты ещё `split` и столбцы issue.

Если в выгрузке есть хотя бы одна строка `none`, целочисленные столбцы с пустыми ячейками записываются как дробные: вы увидите `z_order` = `0.0` и `annotation_id` = `78.0`. Команда `fetch` пишет так `dataset.csv`, `obsolete.csv` и `in_progress.csv`, даже если в самом файле строк `none` нет, а в `raw.csv` к этому приводит и любая строка `deleted`.

### Координаты

Координаты — дробные числа в пикселях исходного изображения, начало отсчёта в его левом верхнем углу. `tl` — левый верхний угол bbox, `br` — правый нижний.

### Атрибуты

`attributes` — объект JSON в одной ячейке: ключ — имя атрибута CVAT, значение — строка. Русские символы пишутся как есть, без экранирования:

```csv
attributes
"{""цвет"": ""красный""}"
```

При создании задачи `upload` атрибуты не передаёт: в CVAT уходят только метка и координаты bbox.

### Столбцы issue

fetch собирает issue CVAT по кадру и пишет их в каждую строку этого кадра:

- в `issue_text` комментарии одного issue соединены через `; `, а разные issue — через ` | `;
- в `issue_state` для каждого issue стоит `open` или `resolved`, через ` | `, в том же порядке.

Issue [завершённой задачи](../GLOSSARY.md#fetch-and-partition) берутся из [кэша аннотаций](../GLOSSARY.md#images-and-caches), а кэш перечитывает их, только когда меняется время обновления задачи или один из её job. Если новый или решённый issue этого времени не меняет, в CSV остаются прежние `issue_text` и `issue_state`; чтобы их обновить, выгрузите задачу с `--force` (см. [images-and-cache.md](images-and-cache.md)).

Чтобы `upload` создал issue в новой задаче, поставьте в строке bbox `issue_state` = `new`, а текст — в `issue_text`: на каждый такой bbox появится отдельный issue с этим текстом. Полностью одинаковые строки (то же изображение, тот же текст, те же координаты) дают один issue, а строки без полного bbox пропускаются с предупреждением. Подробнее — в [commands/upload.md](commands/upload.md).

### split

`split` — часть датасета для обучения: `train`, `val` или `test`. Другие значения не допускаются.

Split назначаете вы: cveta2 никогда не выбирает его сам, а только переносит [стабильный split](../GLOSSARY.md#preparation-and-publication), то есть split изображения, уже опубликованного в [родительском датасете](../GLOSSARY.md#preparation-and-publication). Это делают `verify <каталог>` и `upload-dataset`.

- fetch и fetch-task столбец не заполняют.
- Для `convert` и для [подготовки каталога](../GLOSSARY.md#preparation-and-publication) (`verify <каталог>`) split заполняете вы; `convert` останавливается с ошибкой, если у изображения split пустой или недопустимый.
- `verify <каталог>` вписывает опубликованный split в пустые ячейки `split` тех изображений, которые есть в родительском датасете (сопоставляет по `image_name`), а ваши значения не трогает. Оставшийся пустой `split` — это [незаполненный split](../GLOSSARY.md#preparation-and-publication): он разрешён, попадает в `pending` в `report.json`, и заполняете его вы в подготовленном `dataset.csv`. В `pending` попадает и изображение родителя, которому вы сами вписали другой split.
- `upload-dataset` требует split у каждой строки, хотя бы одно изображение `train` и одно `val` и хотя бы один bbox в `train`. Изображение родителя с другим split он публикует только с `--force-resplit`.
- `convert --from-yolo` берёт split датасета YOLO из раздела `train`, `val` или `test` его YAML, а у отдельных файлов предсказаний YOLO (без YAML) split остаётся пустым.

Как split работает в управляемом датасете, описано в разделе [Управляемый датасет](#управляемый-датасет).

### Имя и пути изображения

- `image_name` — только имя файла. Если имя кадра в CVAT содержит подкаталоги (`2026-02/img.jpg`), в `image_name` остаётся `img.jpg`.
- `s3_image_path` — ключ объекта с полным путём кадра в бакете S3 проекта, без `s3://` и без имени бакета. При пустом префиксе cloud storage ключ совпадает с именем кадра, а если у проекта нет cloud storage, ячейка пустая. [Sync root](../GLOSSARY.md#images-and-caches) заменяет префикс хранилища, а если в sync root указан бакет, то и бакет. В управляемом датасете здесь полный URI, см. [dataset.csv](#datasetcsv-управляемого-датасета).
- `image_path` — абсолютный путь к файлу в [кэше изображений](../GLOSSARY.md#images-and-caches). fetch заполняет его, только если файл уже лежит на диске, иначе ячейка пустая. Где находится кэш, см. в [images-and-cache.md](images-and-cache.md).

`upload` ищет изображения по `image_name` в каталогах поиска, и из столбцов ему обязательны только `image_name` и `instance_label`.

## Файлы полной выгрузки

[Полная выгрузка](../GLOSSARY.md#fetch-and-partition) — это `fetch` по всем задачам проекта. В каталог вывода она пишет четыре файла полной выгрузки с одинаковыми столбцами и [черновик `dataset.yaml`](../GLOSSARY.md#fetch-and-partition):

```text
output/
├── dataset.csv
├── obsolete.csv
├── in_progress.csv
├── deleted.csv
└── dataset.yaml
```

Черновик `dataset.yaml` нужен команде `verify` для подготовки каталога. В нём лежат назначение в ClearML, API классов, [исключённые классы](../GLOSSARY.md#classes) и блок `images`, заполненный по конфигурации и этой выгрузке. Черновик пишется заново при каждом запуске, а прежний `dataset.yaml` с другим содержимым сохраняется как `dataset.yaml.bak`. Ключи черновика и предупреждения описаны в [commands/fetch.md](commands/fetch.md).

| Файл | Что в нём |
|---|---|
| `dataset.csv` | [Датасет](../GLOSSARY.md#fetch-and-partition): строки последней завершённой задачи каждого изображения, которое не удалено и не переоткрыто. |
| `obsolete.csv` | [Устаревшие аннотации](../GLOSSARY.md#fetch-and-partition): строки завершённых задач, которые перекрыла более новая завершённая задача; все строки [удалённых изображений](../GLOSSARY.md#fetch-and-partition); остальные завершённые строки переоткрытого изображения. |
| `in_progress.csv` | [В работе](../GLOSSARY.md#fetch-and-partition): строки незавершённых задач неудалённых изображений, перенесённые строки переоткрытых изображений, строки `deleted` отложенных и переоткрытых удалений. |
| `deleted.csv` | Удалённые изображения: одна строка `deleted` на изображение. Если удалённых нет, в файле только заголовок. |

### Как строка попадает в файл

Решают только завершённые задачи, то есть задачи с `task_completed` = `True`. В старых CSV без этого столбца (и в строке с пустой ячейкой) задача считается завершённой, когда во всех её строках `job_stage` = `acceptance` и `job_state` = `completed`. Одна незавершённая строка делает незавершённой всю задачу.

Новее та задача, у которой больше `task_id`; дата изменения не учитывается.

Для каждого изображения cveta2 делает так:

1. Находит самую новую завершённую задачу, в которой изображение есть как разметка или как удаление. Если одна задача и разметила кадр, и удалила его, побеждает удаление.
2. Если в этой задаче изображение удалено, оно считается удалённым: все его строки идут в `obsolete.csv`, а запись об удалении — в `deleted.csv`.
3. Исключение из шага 2: изображение переоткрыто, если более новая незавершённая задача содержит его как обычный (не удалённый) кадр. Это переоткрытое удаление:
   - изображения нет в `deleted.csv`;
   - строки самой новой завершённой задачи, в которой кадр не удалён, переносятся в `in_progress.csv`;
   - остальные завершённые строки идут в `obsolete.csv`;
   - завершённая запись об удалении пишется в `in_progress.csv` строкой `deleted` с `task_completed` = `True`.
4. Если изображение не удалено, строки самой новой завершённой задачи идут в `dataset.csv`, строки более старых завершённых задач — в `obsolete.csv`.
5. Строки незавершённых задач неудалённого изображения идут в `in_progress.csv`.
6. Удаление в незавершённой задаче, которая новее завершённого результата (или у изображения нет завершённого результата), — это отложенное удаление. Оно ничего не решает, пока задача не завершена, и пишется в `in_progress.csv` строкой `deleted` с `task_completed` = `False`. Удаление старше завершённого результата и незавершённое удаление уже удалённого изображения (шаг 2) не попадают ни в один из четырёх файлов.

На схеме — путь одной строки: строки `box` и `none` слева, записи об удалении справа.

```mermaid
flowchart TD
    A{"Строка box или none:<br/>состояние изображения?"}
    A -- "не удалено" --> B{"Задача завершена?"}
    B -- "нет" --> IP["in_progress.csv"]
    B -- "да" --> C{"Самая новая завершённая<br/>задача изображения?"}
    C -- "да" --> DS["dataset.csv"]
    C -- "нет" --> OB["obsolete.csv"]
    A -- "удалено" --> OB
    A -- "переоткрыто" --> D{"Задача завершена?"}
    D -- "нет" --> IP
    D -- "да" --> E{"Самая новая завершённая задача,<br/>где кадр не удалён?"}
    E -- "да" --> IP
    E -- "нет" --> OB
    F{"Запись об удалении:<br/>задача завершена?"}
    F -- "да" --> G{"Состояние изображения?"}
    G -- "удалено, это его<br/>решающее удаление" --> DL["deleted.csv"]
    G -- "переоткрыто, это его<br/>решающее удаление" --> IP
    G -- "иначе" --> NO["ни в один файл"]
    F -- "нет" --> H{"Изображение не удалено<br/>и задача новее<br/>завершённого результата?"}
    H -- "да" --> IP
    H -- "нет" --> NO
```

Решающее удаление — удаление из самой новой завершённой задачи изображения (шаг 1). Изображение без завершённого результата считается неудалённым.

Задачи из [списка игнорируемых задач](../GLOSSARY.md#fetch-and-partition) в выгрузку не попадают.

### Пример

Задачи 10 и 20 завершены, задача 30 в работе.

| Изображение | Задача 10 | Задача 20 | Задача 30 | `dataset.csv` | `obsolete.csv` | `in_progress.csv` | `deleted.csv` |
|---|---|---|---|---|---|---|---|
| `a.jpg` | bbox | bbox | — | строки задачи 20 | строки задачи 10 | — | — |
| `b.jpg` | bbox | удалено | — | — | строки задачи 10 | — | запись задачи 20 |
| `c.jpg` | bbox | — | bbox | строки задачи 10 | — | строки задачи 30 | — |
| `d.jpg` | bbox | — | удалено | строки задачи 10 | — | `deleted` задачи 30, `task_completed=False` | — |
| `e.jpg` | bbox | удалено | bbox | — | — | строки задач 10 и 30; `deleted` задачи 20, `task_completed=True` | — |

`d.jpg` — отложенное удаление: изображение остаётся в датасете, пока задача 30 не завершена. `e.jpg` — переоткрытое удаление.

## Выгрузка задач

`fetch-task` — это [выгрузка задач](../GLOSSARY.md#fetch-and-partition), и пишет она только два файла:

| Файл | Что в нём |
|---|---|
| `dataset.csv` | Все строки `box` и `none` выбранных задач, без разбиения на файлы. Сюда попадают и незавершённые задачи, если не указан `--completed-only`. |
| `deleted.csv` | Все записи об удалении из выбранных задач, без отбора по новизне. |

С `--save-tasks` и `fetch`, и `fetch-task` дополнительно пишут по файлу на задачу, `output/.tasks/task_<id>.csv`, со строками `box` и `none` этой задачи. Если таких строк у задачи нет, файл не создаётся.

## Сырой CSV

`fetch --raw` дополнительно пишет `raw.csv` — [сырой CSV](../GLOSSARY.md#fetch-and-partition), а четыре файла полной выгрузки при этом пишутся как обычно.

В `raw.csv` все строки всех задач без разбиения: сначала строки `box` и `none`, затем строки `deleted` всех удалений. Столбцы те же.

## Подготовленный датасет

Подготовленный датасет — каталог, который `verify <каталог>` создаёт из полной выгрузки. Пишется он один раз:

- каталог не должен существовать заранее;
- каталог не должен лежать внутри исходного каталога выгрузки;
- `verify <каталог>` собирает его во временном каталоге рядом и переносит на место одним переименованием, поэтому прерванная запись не оставляет недописанного каталога.

Готовность (`ready`) означает, что нет ни одного [blocker](../GLOSSARY.md#verification). При подготовке blocker возникает, если:

- в CSV есть структурные ошибки;
- после проверки не осталось ни одной допустимой строки;
- нужна очистка (есть [отклонённые строки](../GLOSSARY.md#verification) или исправления), а [подтверждения очистки](../GLOSSARY.md#verification) нет; у `verify <каталог>` оно есть по умолчанию, пока не задан `--no-clean`;
- у неисключённого класса нет ни одного bbox;
- по файлам выгрузки нельзя построить `tasks.yaml`, например в одном из четырёх файлов есть недопустимый `task_id`.

Условия split подготовку не блокируют: пустой `split`, пустые `train` или `val`, отсутствие bbox в `train` и другой split у изображений из родителя попадают в `pending` и проверяются при публикации.

### verify <каталог>

На входе — каталог полной выгрузки с четырьмя файлами.

```text
prepared/
├── sources.tar.gz
├── broken-images.csv
├── report.json
├── dataset.csv           только если ready
├── dataset.yaml          только если ready
├── tasks.yaml            только если ready
└── publication.json      после upload-dataset
```

`sources.tar.gz` — архив четырёх файлов выгрузки (`dataset.csv`, `obsolete.csv`, `in_progress.csv`, `deleted.csv`). Архив детерминированный: порядок, время и владелец файлов в нём фиксированы, поэтому из одинаковых файлов всегда получаются одинаковые байты. Контрольных сумм нет. Файлы `dataset.csv`, `dataset.yaml` и `tasks.yaml` можно править до публикации.

### Файлы каталога

| Файл | Назначение | Публикуется в ClearML |
|---|---|---|
| `sources.tar.gz` | Архив четырёх файлов выгрузки. | да |
| `broken-images.csv` | Все строки изображений, у которых есть отклонённая строка: если у изображения отклонён один bbox, отклоняется всё изображение. Значения в строках — уже после заполнения пустых split из родителя. | нет |
| `report.json` | [Отчёт проверки](../GLOSSARY.md#verification) с итогом подготовки. | нет |
| `dataset.csv` | Очищенные строки датасета. | да |
| `dataset.yaml` | Назначение в ClearML, классы, API классов и блок `images` с разрешёнными каталогами и префиксами S3. | да |
| `tasks.yaml` | [Список задач датасета](../GLOSSARY.md#preparation-and-publication). | да |
| `publication.json` | Запись об успешной публикации (только `upload-dataset`). | нет |

При публикации `upload-dataset` загружает в новую версию ClearML ровно четыре файла: `dataset.csv`, `dataset.yaml`, `tasks.yaml`, `sources.tar.gz`. Файлы каталога он проверяет в их текущем виде: правки разрешены, если результат проходит проверки (см. [commands/upload-dataset.md](commands/upload-dataset.md)).

### dataset.yaml

При публикации `upload-dataset` проверяет текущие строки по формату v1. Для изображения без аннотаций оставьте пустыми `instance_label` и четыре координаты bbox. Имя класса `background` зарезервировано.

```yaml
clearml:
  project: Quality/Steel
  dataset: defects
  output_uri: s3://example-bucket/.clearml
schema_version: 1
api_url: https://registry.example/classes
classes:
  scratch:
    prod_id: 1
    empty: false
    alt_names: []
images:
  local_root:
  - /data/cache-a/images
  s3_root:
  - s3://example-bucket/images
```

| Ключ | Значение |
|---|---|
| `schema_version` | Версия формата опубликованных файлов; при подготовке `verify` записывает целое число `1`. Метаданные родителя без этого поля читаются, а чтобы опубликовать старый подготовленный датасет, добавьте в его `dataset.yaml` строку `schema_version: 1` или подготовьте каталог заново. |
| `clearml.project`, `clearml.dataset` | Проект и имя датасета ClearML, куда `upload-dataset` публикует версию. Без них `upload-dataset` отказывается публиковать. |
| `clearml.output_uri` | Необязательно. Хранилище файлов версии, например `s3://example-bucket/.clearml`. Без ключа ClearML берёт хранилище по умолчанию. |
| `api_url` | Адрес API [реестра классов](../GLOSSARY.md#classes). Только HTTP(S), без логина и пароля. |
| `classes` | Словарь: [каноническое имя класса](../GLOSSARY.md#classes) → описание. |
| `classes.<имя>.prod_id` | [Номер класса](../GLOSSARY.md#classes). |
| `classes.<имя>.empty` | `true` для исключённого класса. |
| `classes.<имя>.alt_names` | Старые имена класса, которые переписываются на каноническое. |
| `images.local_root` | Разрешённые локальные каталоги изображений. |
| `images.s3_root` | Разрешённые префиксы S3 вида `s3://bucket/prefix`. |

Блок `clearml` пишет `verify <каталог>`.

### tasks.yaml

```yaml
included:
- 5
obsolete:
- 1
- 2
- 3
- 4
```

| Ключ | Значение |
|---|---|
| `included` | ID задач, чьи строки остались в очищенном `dataset.csv`. Учитываются только задачи, с которыми строки связаны в `sources.tar.gz`: пара `task_id` и `image_name` есть в его `dataset.csv`. `upload-dataset` строит `tasks.yaml` заново из текущего `dataset.csv` и перезаписывает его в каталоге. |
| `obsolete` | ID завершённых задач, которые полностью перекрыты: для каждого их изображения есть более новая завершённая задача или удаление. |

### report.json

`report.json`, который пишет `verify <каталог>`, содержит отчёт проверки и итог подготовки. Ключи отчёта проверки CSV описаны в [commands/verify.md](commands/verify.md), а ключи итога подготовки такие:

| Ключ | Значение |
|---|---|
| `blockers` | Список blocker (см. выше). Пока он не пуст, `dataset.csv`, `dataset.yaml` и `tasks.yaml` не пишутся. |
| `ready` | `true`, если нет ни одного blocker. |
| `pending` | Условия split, которые нужно выполнить до публикации; для этого правьте `split` в `dataset.csv`. |
| `destination` | `{"project": …, "dataset": …}`: куда собирались публиковать при подготовке. |
| `parent` | `{"id": …, "version": …}` родительского датасета, который видел `verify`, или `null`, если его не было. `upload-dataset` сравнивает с ним последнюю версию. |
| `class_changes` | Добавленные и переименованные классы относительно родителя. Без родителя все классы — добавленные. |
| `class_marks` | Классы, у которых отметка `empty` отличается от родителя: `[{"prod_id", "name", "empty"}]`. Без родителя — исключённые классы. |
| `dropped_local_roots` | Каталоги `images.local_root` родителя, которых нет на этой машине. В новый `dataset.yaml` они не попали. |
| `broken_image_rows` | Число строк в `broken-images.csv`. |
| `split_prefilled` | Сколько изображений получили split родителя в пустые ячейки `split`. Изображение, у которого в другой строке уже стоит другой `split`, не заполняется. |

Ключа `metadata_columns` из отчёта проверки CSV здесь нет: подготовка каталога его удаляет.

### publication.json

`upload-dataset` пишет его в каталог после успешной публикации. Хешей в нём нет.

| Ключ | Значение |
|---|---|
| `dataset_id`, `version` | ID и версия опубликованного датасета в ClearML. |
| `project`, `dataset` | Куда опубликовано. |
| `published_at` | Время публикации, UTC, ISO 8601. |

Если в каталоге уже есть `publication.json`, повторный `upload-dataset` печатает предупреждение с ID прежней публикации и продолжает, но обычно его затем останавливает проверка родителя: прежняя публикация стала последней версией.

## Управляемый датасет

Управляемый датасет — каталог, который создают и читают команды `cveta2 dataset`. Здесь описаны его файлы; что делает каждая команда, рассказано в [commands/dataset.md](commands/dataset.md), а пример полного цикла есть в [managed-workflow.md](managed-workflow.md).

Команды `dataset` читают `dataset.yaml`, `snapshot.yaml` и `classes.yaml` строго: неизвестный ключ, повтор ключа или значение другого типа — ошибка. Например, `project_id: "123"` вместо `project_id: 123` не читается. Лишние ключи допускаются только в записи `api` файла `classes.yaml`, где они сохраняются как есть.

### Каталоги

[Черновик управляемого датасета](../GLOSSARY.md#managed-datasets) пишут `dataset init` и `dataset update`:

```text
first/
├── dataset.yaml
├── snapshot.yaml
├── tasks.csv
├── classes.yaml
├── dataset.csv
├── extended/
│   ├── obsolete.csv.tar.gz
│   ├── in_progress.csv.tar.gz
│   ├── deleted.csv.tar.gz
│   ├── raw.csv.tar.gz            только с --raw
│   ├── .tasks/
│   │   └── task_15.csv.tar.gz    только с --save-tasks
│   └── sources/                  архивы источников, если они есть
│       ├── source_0.csv.tar.gz
│       └── source_1.csv.tar.gz
└── .cveta2/
    └── splits.yaml               после dataset update, если split есть
```

`dataset publish` дописывает в этот же каталог свои файлы:

```text
first/
├── report.json
├── errors.csv
├── publication.json                   после успешной публикации
└── .cveta2/
    ├── publication.lock
    ├── publish-…/                     временный, пока идёт публикация
    └── publication-pending.json       пока публикация не завершена
```

[Рабочая копия](../GLOSSARY.md#managed-datasets) — каталог, который пишет `dataset get`. В ней лежат `dataset.yaml`, `snapshot.yaml`, `tasks.csv`, `classes.yaml`, `dataset.csv` и архивы из `snapshot.yaml` опубликованной версии, а также служебный каталог `.cveta2/`:

```text
defects/
├── dataset.yaml
├── snapshot.yaml
├── tasks.csv
├── classes.yaml
├── dataset.csv
├── extended/
│   ├── …
│   └── sources/       если они есть в версии
│       └── …
└── .cveta2/
    ├── checkout.yaml
    └── splits.yaml
```

`dataset verify --for-publish` пишет [каталог проверки](../GLOSSARY.md#managed-datasets), по умолчанию это `<каталог>-review` рядом с управляемым датасетом:

```text
first-review/
├── .cveta2-review     признак каталога проверки
├── report.json
├── errors.csv
└── preview/           только если публикацию ничто не блокирует
    ├── dataset.yaml
    ├── snapshot.yaml
    ├── tasks.csv
    ├── classes.yaml
    ├── dataset.csv
    └── extended/
        ├── …
        └── sources/   если они есть в управляемом датасете
            └── …
```

### dataset.yaml

Файл описывает [источники](../GLOSSARY.md#managed-datasets), назначение в ClearML и реестр классов. Ключ `format` отличает его от черновика `dataset.yaml` полной выгрузки и от `dataset.yaml` подготовленного датасета.

| Ключ | Тип | Обязательный | Значение |
|---|---|---|---|
| `format` | строка | да | Всегда `cveta2-managed`. |
| `schema_version` | целое | да | Всегда `2`. Каталог прежнего формата с `tasks.yaml` и `schema_version: 1` не читается: `the retired tasks.yaml layout is no longer read; create the dataset again with cveta2 dataset init`. |
| `clearml.project` | строка | да | Проект ClearML, например `Quality/Steel`. |
| `clearml.dataset` | строка | да | Имя датасета ClearML, например `defects`. |
| `clearml.output_uri` | строка | нет | Хранилище файлов новой версии, без логина и пароля. `dataset init` этот ключ не пишет: добавьте его сами, если версии должны храниться не в хранилище ClearML по умолчанию. |
| `api_url` | строка | да | Адрес реестра классов. Только HTTP(S), без логина и пароля. |
| `sources` | список | да, не пустой | Источники в порядке флагов `--source`. Один и тот же проект или объект S3 можно указать только один раз. |
| `sources[].type` | строка | да | `cvat-project` или `s3-csv`. |
| `sources[].project_id` | целое | для `cvat-project` | ID проекта CVAT, больше нуля. |
| `sources[].uri` | строка | для `s3-csv` | Один объект S3: `s3://bucket/key.csv`. Не префикс (без `/` в конце), без `?`, `#` и учётных данных. |
| `images.local_root` | список строк | да | Абсолютные пути к каталогам кэша изображений, где лежат изображения строк `dataset.csv`; повторы запрещены. Команды заполняют список сами. |
| `images.s3_root` | список строк | нет | В черновик этот ключ не пишется. [Предпросмотр публикации](../GLOSSARY.md#managed-datasets) переносит его из черновика или пишет пустой список. Команды `dataset` его не используют. |
| `classes` | словарь | нет | Номер класса в реестре → `name` и `is_empty`. |
| `classes.<номер>.name` | строка | да | Имя класса в реестре. У двух номеров не может быть одного имени. |
| `classes.<номер>.is_empty` | логический | да | `true`, если в очищенном `dataset.csv` нет ни одного bbox этого класса. |

Ключ внутри блока `classes` — номер класса реестра, записанный строкой (`'1'`, `'0'`, `'-1'`); число без кавычек — ошибка. `dataset verify --for-publish` пишет блок `classes` в предпросмотр публикации, поэтому блок есть в опубликованных версиях и в рабочих копиях. `dataset init` блок не пишет, а `dataset update` убирает блок, который пришёл из ClearML без изменений. Строка `classes: null` — ошибка: уберите блок целиком.

`dataset.yaml` из предпросмотра публикации:

```yaml
format: cveta2-managed
schema_version: 2
clearml:
  project: Quality/Steel
  dataset: defects
  output_uri: s3://example-bucket/.clearml
api_url: https://registry.example/classes
sources:
- type: cvat-project
  project_id: 123
- type: cvat-project
  project_id: 456
- type: s3-csv
  uri: s3://example-bucket/annotations/extra.csv
images:
  local_root:
  - /data/cache-a/images/example-org/Retail shelves.123
  s3_root: []
classes:
  '1':
    name: scratch
    is_empty: false
  '2':
    name: dent
    is_empty: false
  '3':
    name: rust
    is_empty: true
```

### snapshot.yaml

`snapshot.yaml` вместе с [`tasks.csv`](#taskscsv) — [снимок источников](../GLOSSARY.md#managed-datasets): что команда увидела в источниках при выгрузке. Разметки в них нет, bbox лежат в `dataset.csv` и архивах `extended/`. `dataset init` и `dataset update` пишут `schema_version: 4`, другие версии снимка не читаются.

| Ключ | Тип | Обязательный | Значение |
|---|---|---|---|
| `format` | строка | да | Всегда `cveta2-managed-snapshot`. |
| `schema_version` | целое | да | Всегда `4`. |
| `observed_at` | строка | да | Время выгрузки, ISO 8601. |
| `expected_parent` | строка или `null` | да | [Expected parent](../GLOSSARY.md#managed-datasets): ID версии ClearML. После `dataset init` — `null`. |
| `sources` | список | да | Состояние каждого источника, в том же порядке, что `sources` в `dataset.yaml`. |
| `extended` | словарь | да | Какие [архивы `extended/`](../GLOSSARY.md#managed-datasets) записаны. |

Запись проекта CVAT в `sources` (задачи проекта лежат в `tasks.csv`):

| Ключ | Тип | Значение |
|---|---|---|
| `type`, `project_id` | | Как в `dataset.yaml`. |
| `host` | строка | Адрес сервера CVAT. Только HTTP(S), без логина и пароля. |
| `organization` | строка или `null` | Организация CVAT. `null`, пустая строка или отсутствующий ключ — личное пространство. |
| `ignored_task_ids` | список целых | Задачи из списка игнорируемых задач на момент выгрузки. |

Запись объекта S3 в `sources`:

| Ключ | Тип | Значение |
|---|---|---|
| `type`, `uri` | | Как в `dataset.yaml`. |
| `version_id` | строка, необязательный | Версия объекта S3, если бакет хранит версии. |
| `etag` | строка, необязательный | ETag объекта. |

Ключи `extended`:

| Ключ | Тип | Значение |
|---|---|---|
| `raw` | логический | `true`, если выгрузка шла с `--raw`. Тогда в `archives` есть `extended/raw.csv.tar.gz`. |
| `save_tasks` | логический | `true`, если выгрузка шла с `--save-tasks`. Только тогда в `archives` могут быть архивы задач. |
| `archives` | список строк | Пути всех архивов от корня каталога. Три архива `obsolete`, `in_progress` и `deleted` обязательны, а архив задачи должен относиться к задаче с `outcome` = `read` в `tasks.csv`. [Архивы источников](#архивы-extended) `extended/sources/source_<N>.csv.tar.gz` перечислены либо все, по одному на каждую запись `sources` (`N` от `0`), либо ни одного; иначе это ошибка `snapshot.yaml: source archives must correspond to the entire source inventory.` `dataset init` и `dataset update` ставят их в конец списка, в порядке источников. |

Пример:

```yaml
format: cveta2-managed-snapshot
schema_version: 4
observed_at: '2026-12-02T23:01:49.589709+00:00'
expected_parent: null
sources:
- host: https://cvat.example
  organization: example-org
  type: cvat-project
  project_id: 123
  ignored_task_ids:
  - 16
- host: https://cvat.example
  organization: example-org
  type: cvat-project
  project_id: 456
  ignored_task_ids: []
- type: s3-csv
  uri: s3://example-bucket/annotations/extra.csv
  version_id: 3HL4kqtJlcpXroDTDmJ
  etag: '"9b2cf535f27731c974343645a3985328"'
extended:
  raw: false
  save_tasks: false
  archives:
  - extended/obsolete.csv.tar.gz
  - extended/in_progress.csv.tar.gz
  - extended/deleted.csv.tar.gz
  - extended/sources/source_0.csv.tar.gz
  - extended/sources/source_1.csv.tar.gz
  - extended/sources/source_2.csv.tar.gz
```

### tasks.csv

В `tasks.csv` лежат все задачи каждого проекта CVAT из `snapshot.yaml`, по строке на job. Заголовок файла — ровно эти столбцы в этом порядке:

| Столбец | Значение |
|---|---|
| `source_index` | Номер проекта CVAT в `sources` файла `snapshot.yaml`, с нуля. |
| `task_id` | ID задачи, больше нуля. |
| `task_status` | Статус задачи в CVAT. |
| `task_updated_at` | Время изменения задачи, ISO 8601. |
| `outcome` | `read` — разметка прочитана; `ignored` — задача в списке игнорируемых; `no-data` — [задача без данных](../GLOSSARY.md#fetch-and-partition). |
| `job_id` | ID job, больше нуля. |
| `job_type` | Тип job в CVAT, например `annotation`. |
| `start_frame`, `stop_frame` | Первый и последний кадр job. `stop_frame` не меньше `start_frame`. |
| `job_stage`, `job_state` | stage и state job. |
| `job_updated_at` | Время изменения job, ISO 8601. |

Первые пять столбцов повторяются в каждой строке задачи и должны совпадать. В строке job заполнены все семь столбцов job, а у задачи без job ровно одна строка, где они пустые. Команды пишут строки по порядку `source_index`, `task_id` и `job_id`, а если задач CVAT нет, в файле остаётся только заголовок. Числа записываются как обычные десятичные целые, без знака, дробной части и ведущих нулей. Задача с `outcome` = `ignored` должна быть в `ignored_task_ids` своего проекта, и наоборот. ID job не повторяется на одном сервере CVAT, а ID задачи не встречается в двух проектах одного сервера.

Ошибку в строке команда называет по пути файла и номеру строки, считая заголовок первой строкой, например `…/tasks.csv, row 6: source_index does not refer to a CVAT project in snapshot.yaml.` Если файл не в UTF-8 или заголовок другой, в ошибке назван только файл.

Пример (сокращён):

```csv
source_index,task_id,task_status,task_updated_at,outcome,job_id,job_type,start_frame,stop_frame,job_stage,job_state,job_updated_at
0,15,completed,2026-12-01T10:00:00+00:00,read,150,annotation,0,1,acceptance,completed,2026-12-01T10:00:00+00:00
0,16,completed,2026-12-01T10:00:00+00:00,ignored,160,annotation,0,1,acceptance,completed,2026-12-01T10:00:00+00:00
1,31,completed,2026-12-01T10:00:00+00:00,read,310,annotation,0,4,acceptance,completed,2026-12-01T10:00:00+00:00
1,31,completed,2026-12-01T10:00:00+00:00,read,311,ground_truth,0,4,annotation,new,2026-12-01T10:00:00+00:00
```

### classes.yaml

В `classes.yaml` под ключом `classes` лежит по записи на каждый номер класса из реестра; команды пишут их по возрастанию номера.

| Ключ | Тип | Значение |
|---|---|---|
| `api` | словарь | Запись реестра целиком: `id`, `number`, `name`, `threshold` и флаги `techClass`, `isPeriodical`, `isCritical`, если реестр их вернул; другие ключи ответа сохраняются как есть. `number` не повторяется, `name` не пустое, отсутствующий флаг читается как `false`. |
| `retired` | логический | `dataset init` пишет `false`. |
| `old_names` | список строк | Непустые строки без повторов. `dataset init` пишет `[]`. |
| `is_empty` | логический | `true` — отметка, что в датасете нет bbox этого класса. `dataset init` пишет `false`. |

`dataset update` и предпросмотр публикации берут записи `api` из текущего ответа реестра и переносят `retired`, `old_names` и `is_empty` тех номеров, которые в ответе остались; новый номер получает значения как после `dataset init`, а номер, которого в ответе больше нет, из файла пропадает. Если реестр вернул один номер дважды, `dataset init` и `dataset update` останавливаются: `The class API returned one registry number more than once.`

Ни одна команда не сверяет `is_empty`, `retired` и `old_names` из `classes.yaml` с разметкой: эти поля только хранятся и переносятся. `is_empty` в блоке `classes` файла `dataset.yaml` — другое поле, его вычисляет проверка перед публикацией по текущему реестру и очищенному `dataset.csv`.

Пример (сокращён):

```yaml
classes:
- api:
    id: 11
    number: 1
    name: scratch
    isCritical: true
    threshold: 0.5
  retired: false
  old_names: []
  is_empty: false
- api:
    id: 12
    number: 2
    name: dent
    threshold: 0.5
  retired: false
  old_names: []
  is_empty: false
```

### dataset.csv управляемого датасета

В `dataset.csv` лежат строки `box` и `none`, причём все строки одного изображения берутся из одной выбранной разметки (как она выбирается, описано в [commands/dataset.md](commands/dataset.md#init)). После `dataset update` в файле могут остаться и изображения, которые вы добавили вручную (подробнее — в [commands/dataset.md](commands/dataset.md#что-update-берёт-из-входного-каталога-и-что-читает-заново)).

У строк из проекта CVAT есть все [столбцы CSV](#столбцы-csv). В объекте S3 обязательны столбцы `image_name`, `image_width`, `image_height`, `instance_shape`, `instance_label` и четыре столбца bbox, остальные необязательны. Столбцы объекта S3, которых нет в списке столбцов CSV, сохраняются в `dataset.csv`, а локальная проверка сообщает о них предупреждением `unknown_columns`. Если первым в `sources` стоит объект S3, порядок столбцов в файле может отличаться от обычного: первыми идут столбцы этого объекта.

Отличия от `dataset.csv` полной выгрузки:

- Строки изображения могут прийти не только из CVAT, но и из объекта S3. У строки из S3 без `task_id` или с `task_id` = `0` ячейка `task_id` пустая.
- Строк `deleted` нет.
- `s3_image_path` — полный URI `s3://bucket/key` или пустая ячейка. В строки CVAT команда добавляет бакет cloud storage проекта или бакет sync root (если хранилища нет, ячейка остаётся пустой), а в строки из объекта S3 — бакет этого объекта, если в ячейке нет `://`.
- `split` после `dataset init` пустой, а `dataset update` заполняет `split` новых строк из `dataset.csv` и `.cveta2/splits.yaml` входного каталога. Перед публикацией у каждой строки должен быть `train`, `val` или `test`.
- В предпросмотре публикации и в опубликованной версии лежат очищенные строки. Ячейка `image_path` там содержит путь, по которому команда нашла изображение на этой машине, или остаётся пустой.

### Архивы extended/

Архивы лежат в каталоге `extended/`. В каждом архиве `.csv.tar.gz` ровно один CSV, и его имя совпадает с именем архива без `.tar.gz`. Заголовок CSV — ровно [столбцы CSV](#столбцы-csv), кроме архивов источников (о них ниже); у пустой таблицы строка заголовка остаётся.

| Архив | Что в нём |
|---|---|
| `extended/obsolete.csv.tar.gz` | Устаревшие аннотации, как `obsolete.csv` полной выгрузки. |
| `extended/in_progress.csv.tar.gz` | В работе, как `in_progress.csv` полной выгрузки. |
| `extended/deleted.csv.tar.gz` | Удалённые изображения, как `deleted.csv` полной выгрузки. |
| `extended/raw.csv.tar.gz` | Только с `--raw`. Все строки прочитанных задач, сначала `box` и `none`, затем `deleted`. |
| `extended/.tasks/task_<ID>.csv.tar.gz` | Только с `--save-tasks`. Строки `box` и `none` одной задачи CVAT. Для задачи без таких строк архива нет. |
| `extended/sources/source_<N>.csv.tar.gz` | Архив источника: исходные строки источника номер `N` в `sources`, с нуля. |

Все эти таблицы, кроме архивов источников, `dataset init` и `dataset update` строят для каждого проекта CVAT отдельно и объединяют в [порядке источников](../GLOSSARY.md#managed-datasets); объекты S3 строк в них не добавляют.

Архивы источников `dataset init` пишет по одному на каждый источник, даже если источник не дал ни одной строки: тогда в архиве только заголовок. В архиве проекта CVAT лежат все строки каждой задачи с `outcome` = `read` в `tasks.csv`, завершённой или нет, включая строки `deleted`, со столбцами CSV. Если между обновлениями добавили обычные job, в строках задачи может появиться служебный столбец `deferred_job_ids`: это ID через пробел тех job, разметку которых команда ещё не читала. Это позволяет сохранить исходные bbox перекрывающихся кадров только пока их покрывает хотя бы одна уже прочитанная job. В архиве объекта S3 — все строки объекта с его собственными столбцами; меняется только относительный `s3_image_path`: к нему команда дописывает бакет объекта, `s3://bucket/key`.

Из архивов источников `dataset update` берёт строки неизменённых задач и объектов S3 и по ним же восстанавливает прежнюю выбранную разметку, от которой зависит, останутся ли ваши правки (подробнее — в [commands/dataset.md](commands/dataset.md#что-update-берёт-из-входного-каталога-и-что-читает-заново)). Если команда пересобирает черновик, архивы источников она пишет заново, а если переносит входной каталог без пересборки, они переходят в черновик без изменений. Если `snapshot.yaml` не перечисляет архивов источников, `dataset update` добавляет их в новый черновик, только когда пересобирает его.

pandas читает архив без распаковки:

```python
import pandas as pd

deleted = pd.read_csv("first/extended/deleted.csv.tar.gz")
obsolete = pd.read_csv("first/extended/obsolete.csv.tar.gz")
print(obsolete[["image_name", "instance_label", "task_id"]])
```

### .cveta2/checkout.yaml

`dataset get` пишет этот файл в рабочую копию.

| Ключ | Тип | Значение |
|---|---|---|
| `format` | строка | Всегда `cveta2-managed-checkout`. |
| `schema_version` | целое | Всегда `1`. |
| `version_id` | строка | ID скачанной версии ClearML; для `dataset update` и `dataset publish` это expected parent. |
| `project`, `dataset` | строка | Проект и имя датасета ClearML. |
| `published_classes` | словарь или `null` | Блок `classes` скачанной версии; `dataset update` сравнивает с ним `classes` в `dataset.yaml`. |

```yaml
dataset: defects
format: cveta2-managed-checkout
project: Quality/Steel
published_classes:
  '1':
    is_empty: false
    name: scratch
schema_version: 1
version_id: 0123456789abcdef0123456789abcdef
```

### .cveta2/splits.yaml

Словарь `image_name` → `train`, `val` или `test`, по алфавиту.

```yaml
a.jpg: train
b.jpg: train
c.jpg: val
```

`dataset get` пишет сюда split из `dataset.csv` скачанной версии, а `dataset update` — split из `.cveta2/splits.yaml` и `dataset.csv` входного каталога. Если split есть в обоих файлах, команда берёт его из `dataset.csv`; если же у изображения в `dataset.csv` два разных split, оттуда его split не берётся. Если ни одного split нет, файл не создаётся.

### .cveta2/publication-pending.json

`dataset publish` пишет этот файл перед запросом на создание версии ClearML, а после ответа ClearML команда дописывает в него ID новой версии. После успешной публикации файл удаляется. Что делать, если публикация прервалась, описано в [commands/dataset.md](commands/dataset.md#publish).

| Ключ | Тип | Значение |
|---|---|---|
| `format` | строка | Всегда `cveta2-managed-publication`. |
| `schema_version` | целое | Всегда `1`. |
| `destination` | объект | `project`, `dataset` и `output_uri`, если он задан. |
| `expected_parent` | строка или `null` | Expected parent. |
| `manifest` | объект | Путь каждого публикуемого файла → SHA-256 его байтов (64 шестнадцатеричных символа). |
| `child_id` | строка или `null` | ID созданной версии ClearML. `null`, пока команда не получила ID от ClearML. |

`.cveta2/publication.lock` — файл блокировки, который не даёт запустить две публикации одного каталога одновременно; после публикации он остаётся на месте.

Во время публикации в `.cveta2/` появляется временный каталог `publish-…`. В конце команда его удаляет, но если процесс оборвался, каталог может остаться.

### Каталог проверки: report.json

`report.json` — отчёт проверки перед публикацией. Ключи проверки строк совпадают с отчётом `verify <файл>` и описаны в [commands/verify.md](commands/verify.md): `profile`, `is_valid`, `requires_cleanup`, `structural_errors`, `counts`, `clean_row_positions`, `broken_row_positions`, `checked_checks`, `skipped_checks`, `issues`, `metadata_columns`. Строки в них нумеруются с нуля, без учёта заголовка. Если проверка остановилась раньше, чем дошла до строк (например, реестр классов недоступен), этих ключей нет.

Остальные ключи есть всегда:

| Ключ | Тип | Значение |
|---|---|---|
| `ready` | логический | `true`, если публикацию ничто не блокирует; тогда записан и `preview/`. |
| `blockers` | список строк | Что блокирует публикацию. |
| `destination` | объект или `null` | `project`, `dataset` и `output_uri`, если он задан. |
| `expected_parent` | строка или `null` | Expected parent. |
| `changes` | объект | Изменения относительно expected parent (см. ниже). |
| `unplaced_review_findings` | список | Ошибки, которые не удалось поставить на изображение в `errors.csv`. |

Ключи `changes`:

| Ключ | Значение |
|---|---|
| `added_images` | Изображения очищенного `dataset.csv`, которых нет в expected parent. Без родителя — все изображения. |
| `removed_images` | Изображения из expected parent, которых нет в очищенном `dataset.csv`. |
| `split_changes` | `[image_name, опубликованный split, новый split]` для изображений родителя с другим split. |
| `missing_split_images` | Изображения с пустым `split`. |
| `quarantined_images` | Изображения, которые проверка убрала из очищенного `dataset.csv`. Публикацию они не блокируют и в версию не попадают. |
| `registry_changes` | Изменения реестра классов относительно записей `api` в `classes.yaml` управляемого датасета, по номеру класса. `#3 + rust` — класс добавлен, `#3 − rust` — класс удалён, `#3 name: 'rust' → 'corrosion'` — изменено поле записи. `#3 + isCritical=True` и `#3 − isCritical=True` — поле записи появилось или пропало. |
| `autofixes` | Число автоматических исправлений. |

Запись `unplaced_review_findings`: `image_name` (или `null`), `row_position` (от нуля), `code` и `reason`. Причина — `Frame name unavailable or invalid.` или `Frame dimensions unavailable.`

`dataset publish` пишет `report.json` и `errors.csv` в сам управляемый датасет, в том же формате, что и в каталоге проверки. После ошибки публикации в `report.json` есть ключ `publication_failure` с текстом ошибки, а после успешной публикации — ключ `publication` с тем же объектом, что в `publication.json`.

### Каталог проверки: errors.csv

`errors.csv` — файл для `cveta2 upload` с обычными [столбцами CSV](#столбцы-csv). Если ошибок нет, в нём только заголовок.

В файл попадают строки только тех изображений, у которых есть ошибка, привязанная к месту на кадре; для каждого такого изображения в нём есть:

- Каждый bbox с меткой, который лежит внутри кадра. Если проверка обрезала bbox по краю изображения, координаты в файле уже обрезанные. Одинаковые bbox (та же метка, те же координаты) записаны один раз.
- Строка для каждой ошибки: `issue_state` = `new` и текст ошибки в `issue_text`.

Где стоит ошибка:

- Если bbox ошибочной строки лежит внутри кадра, ошибка стоит на этом bbox; обычно это сама строка bbox с `issue_state` = `new`. Текст заканчивается фразой `Inspect this annotation and correct the reported problem.`
- Если bbox нельзя поставить внутрь кадра (он целиком за кадром, задан не полностью или перевёрнут), ошибка покрывает весь кадр (`0`, `0`, ширина, высота), а `instance_shape` и `instance_label` у такой строки пусты. Текст заканчивается фразой `The issue position covers the whole frame.`

Координаты ошибки задают четыре столбца bbox, в пикселях. `cveta2 upload` создаёт shape из строк с меткой, а issue CVAT — из строк с `issue_state` = `new`; пример загрузки есть в [managed-workflow.md](managed-workflow.md#проверка-через-cvat).

Пример (часть столбцов):

```csv
image_name,image_width,image_height,instance_shape,instance_label,bbox_x_tl,bbox_y_tl,bbox_x_br,bbox_y_br,issue_text,issue_state
d.jpg,64,48,box,scratch,30.0,5.0,50.0,25.0,,
d.jpg,64,48,box,crack,4.0,4.0,20.0,20.0,Unknown class: 'crack' Inspect this annotation and correct the reported problem.,new
e.jpg,64,48,,,0,0,64,48,Box extends outside image bounds 0..64 x 0..48; image/task is rejected. Inspect the frame and correct the reported problem. The issue position covers the whole frame.,new
```

### Каталог проверки: preview/

Предпросмотр публикации — это ровно те файлы, которые загрузила бы публикация:

- `dataset.csv` — очищенные строки;
- `dataset.yaml` — с блоком `classes` и пересчитанным `images.local_root`;
- `classes.yaml` — с текущими записями реестра классов и перенесёнными `retired`, `old_names` и `is_empty`;
- `snapshot.yaml`, `tasks.csv` и архивы `extended/` — байт в байт из управляемого датасета.

`preview/` проходит локальную проверку `dataset verify`. `dataset publish` этот каталог не читает: он заново строит свой предпросмотр. Если `snapshot.yaml`, `tasks.csv` или `classes.yaml` управляемого датасета изменились, пока шла проверка, предпросмотр не пишется, а в `blockers` появляется `The fetch snapshot or classes.yaml changed during preview. Run the verification again.`

Каталог проверки при каждом запуске заменяется целиком. Если он уже существует и не пуст, в нём должен быть `.cveta2-review` и могут лежать только `.cveta2-review`, `report.json`, `errors.csv` и `preview/`, иначе команда останавливается: `Review output <каталог> contains unrelated files. Choose a different --output.` Если управляемый датасет лежит внутри `--output` или совпадает с ним, команда тоже останавливается: `Review output must be separate from the editable draft.`

### publication.json управляемого датасета

`dataset publish` пишет `publication.json` в управляемый датасет после успешной публикации. Его ключи отличаются от [publication.json](#publicationjson) подготовленного датасета.

| Ключ | Тип | Значение |
|---|---|---|
| `dataset_id` | строка | ID новой версии ClearML. |
| `version` | строка или `null` | Номер версии ClearML. |
| `destination` | объект | `project`, `dataset` и `output_uri`, если он задан. |
| `expected_parent` | строка или `null` | Родительская версия новой версии. |

```json
{
  "dataset_id": "0123456789abcdef0123456789abcdef",
  "version": "1.0.0",
  "destination": {
    "project": "Quality/Steel",
    "dataset": "defects"
  },
  "expected_parent": null
}
```
