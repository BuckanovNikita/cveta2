# Формат данных

На этой странице описаны файлы, которые cveta2 читает и пишет: CSV с разметкой, файлы полной выгрузки ([Partition outputs](../GLOSSARY.md#fetch-and-partition)), каталог подготовленного датасета ([Prepared bundle](../GLOSSARY.md#preparation-and-publication)) и файлы управляемого датасета ([Managed dataset](../GLOSSARY.md#managed-datasets)). Форматы YOLO и COCO описаны в [commands/convert.md](commands/convert.md).

## Строка CSV

Одна строка CSV описывает один bbox. Если на изображении пять bbox, у изображения пять строк. Общие поля изображения (имя, размер, задача) в каждой из них повторяются.

Тип строки задаёт столбец `instance_shape`:

| Значение | Что означает строка |
|---|---|
| `box` | Один bbox. Заполнены метка и координаты. |
| `none` | Изображение без аннотаций ([Negative image](../GLOSSARY.md#merge-and-detection-formats)). Такая строка одна на изображение и задачу, столбцы bbox пустые. |
| `deleted` | Изображение, удалённое в CVAT. Такие строки есть в `deleted.csv`, в `raw.csv` и в `in_progress.csv` (отложенное удаление ([Pending deletion](../GLOSSARY.md#fetch-and-partition)) и переоткрытое удаление ([Reopened deletion](../GLOSSARY.md#fetch-and-partition)), см. ниже). |

Полигоны из CVAT выгружаются как bbox: cveta2 берёт прямоугольник, описанный вокруг вершин, и пишет предупреждение. Фигуры ([Shape](../GLOSSARY.md#cvat-annotations)) других типов cveta2 пропускает с предупреждением.

Все CSV записываются в UTF-8, без столбца индекса.

## Столбцы CSV

Во всех файлах выгрузки порядок столбцов один и тот же. В Python он доступен как `cveta2.CSV_COLUMNS`.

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
| 16 | `created_by_username` | строка | Автор фигуры в CVAT, если CVAT его вернул. |
| 17 | `frame_id` | целое | Номер кадра в задаче CVAT. |
| 18 | `split` | строка | `train`, `val` или `test`. fetch оставляет столбец пустым. При подготовке вы заполняете split новых изображений. |
| 19 | `subset` | строка | Subset задачи в CVAT. |
| 20 | `occluded` | логический | Флаг «перекрыт» из CVAT. |
| 21 | `z_order` | целое | Порядок отрисовки из CVAT. |
| 22 | `rotation` | число | Поворот bbox в градусах из CVAT. Для полигонов `0`. |
| 23 | `source` | строка | Источник фигуры в CVAT, например `manual`. `convert --from-yolo` пишет `yolo`. |
| 24 | `annotation_id` | целое | ID фигуры в CVAT. |
| 25 | `confidence` | число | Уверенность модели. fetch оставляет пустым. `convert --from-yolo` заполняет его из шестого поля строки YOLO, если оно есть. |
| 26 | `issue_text` | строка | Тексты issue CVAT на этом кадре (см. ниже). |
| 27 | `issue_state` | строка | Состояния этих issue (см. ниже). |
| 28 | `s3_image_path` | строка | Ключ объекта изображения в S3 (см. ниже). |
| 29 | `image_path` | строка | Абсолютный путь к изображению на вашем диске. |
| 30 | `attributes` | JSON | Атрибуты фигуры CVAT как объект JSON: `{"имя": "значение"}`. Пустой объект `{}`, если атрибутов нет. |

### Пустые ячейки

Пустая ячейка означает «нет значения». В строках `none` и `deleted` пусты все столбцы bbox и фигуры: `instance_label`, координаты, `created_by_username`, `occluded`, `z_order`, `rotation`, `source`, `annotation_id`, `confidence`. В строках `deleted` также пусты `split` и столбцы issue.

Если в выгрузке есть хотя бы одна строка `none`, целые столбцы с пустыми ячейками записываются как дробные числа: вы увидите `z_order` = `0.0` и `annotation_id` = `78.0`. Команда `fetch` записывает так `dataset.csv`, `obsolete.csv` и `in_progress.csv`, даже если в самом файле строк `none` нет. В `raw.csv` к тому же приводит любая строка `deleted`.

### Координаты

Координаты задаются в пикселях исходного изображения. Начало отсчёта в левом верхнем углу изображения. `tl` — левый верхний угол bbox, `br` — правый нижний. Числа дробные.

### Атрибуты

`attributes` — объект JSON в одной ячейке. Ключ — имя атрибута CVAT, значение — строка. Русские символы пишутся как есть, без экранирования:

```csv
attributes
"{""цвет"": ""красный""}"
```

При создании задачи `upload` атрибуты не передаёт: в CVAT уходят только метка и координаты bbox.

### Столбцы issue

fetch собирает issue CVAT по кадру и пишет их в каждую строку этого кадра:

- в `issue_text` комментарии одного issue соединены через `; `, разные issue соединены через ` | `;
- в `issue_state` для каждого issue стоит `open` или `resolved`, через ` | `, в том же порядке.

Issues завершённой задачи ([Completed task](../GLOSSARY.md#fetch-and-partition)) берутся из кэша аннотаций ([Annotation cache](../GLOSSARY.md#images-and-caches)). Кэш перечитывает issues, только когда меняется время обновления задачи или один из её job. Если новый или решённый issue этого времени не меняет, в CSV остаются прежние `issue_text` и `issue_state`. Чтобы обновить их, выгрузите задачу с `--force` (см. [images-and-cache.md](images-and-cache.md)).

Если вы хотите, чтобы `upload` создал issue в новой задаче, поставьте в строке bbox `issue_state` = `new` и текст в `issue_text`. На каждый такой bbox создаётся отдельный issue с этим текстом. Полностью одинаковые строки (то же изображение, тот же текст, те же координаты) дают один issue. Строки без полного bbox пропускаются с предупреждением. Подробнее в [commands/upload.md](commands/upload.md).

### split

`split` — часть датасета для обучения: `train`, `val` или `test`. Другие значения не допускаются.

Split назначаете вы: cveta2 никогда не выбирает его сам. cveta2 только переносит стабильный split ([Stable split](../GLOSSARY.md#preparation-and-publication)) — split изображения, которое уже опубликовано в родительском датасете ([Parent dataset](../GLOSSARY.md#preparation-and-publication)). Так делают `verify <каталог>` и `upload-dataset`.

- fetch и fetch-task столбец не заполняют.
- Для `convert` и для подготовки каталога ([Bundle preparation](../GLOSSARY.md#preparation-and-publication), `verify <каталог>`) split заполняете вы. `convert` останавливается с ошибкой, если у изображения split пустой или недопустимый.
- `verify <каталог>` заполняет пустые ячейки `split` у изображений, которые есть в родительском датасете (по `image_name`). Он пишет туда их опубликованный split. Ваши значения не меняются. Оставшийся пустой `split` — незаполненный split ([Pending split](../GLOSSARY.md#preparation-and-publication)). Он разрешён и попадает в `pending` в `report.json`. Его заполняете вы в подготовленном `dataset.csv`. Изображение родителя, которому вы сами вписали другой split, тоже попадает в `pending`.
- `upload-dataset` требует split у каждой строки, хотя бы одно изображение `train` и одно `val` и хотя бы один bbox в `train`. Изображение родителя с другим split он публикует только с `--force-resplit`.
- `convert --from-yolo` для датасета YOLO берёт split из раздела `train`, `val` или `test` его YAML. Для отдельных файлов предсказаний YOLO (без YAML) split остаётся пустым.

Как split работает в управляемом датасете, описано в разделе [Управляемый датасет](#управляемый-датасет).

### Имя и пути изображения

- `image_name` — только имя файла. Если имя кадра в CVAT содержит подкаталоги (`2026-02/img.jpg`), в `image_name` остаётся `img.jpg`.
- `s3_image_path` — ключ объекта в бакете S3 проекта, без `s3://` и без имени бакета, с полным путём кадра. Если префикс хранилища пустой, ключ совпадает с именем кадра. Если у проекта нет облачного хранилища, ячейка пустая. Корень синхронизации ([Sync root](../GLOSSARY.md#images-and-caches)) заменяет префикс хранилища, а если в нём есть бакет, то и бакет. В управляемом датасете здесь полный URI, см. [dataset.csv](#datasetcsv-управляемого-датасета).
- `image_path` — абсолютный путь к файлу в кэше изображений ([Image cache](../GLOSSARY.md#images-and-caches)). fetch заполняет его, только если файл уже лежит на диске. Если файла нет, ячейка пустая. Где лежит кэш, описано в [images-and-cache.md](images-and-cache.md).

`upload` ищет изображения по `image_name` в каталогах поиска. Обязательны для него только столбцы `image_name` и `instance_label`.

## Файлы полной выгрузки

Полная выгрузка ([Full fetch](../GLOSSARY.md#fetch-and-partition)) — команда `fetch` по всем задачам проекта. Она пишет в каталог вывода четыре файла полной выгрузки с одинаковыми столбцами и черновик `dataset.yaml` ([Dataset draft](../GLOSSARY.md#fetch-and-partition)):

```text
output/
├── dataset.csv
├── obsolete.csv
├── in_progress.csv
├── deleted.csv
└── dataset.yaml
```

Черновик `dataset.yaml` нужен для подготовки каталога командой `verify`. В нём назначение в ClearML, API классов, исключённые классы ([Empty class](../GLOSSARY.md#classes)) и корни изображений, известные из конфигурации и этой выгрузки. Черновик `dataset.yaml` пишется заново при каждом запуске. Прежний `dataset.yaml` с другим содержимым сохраняется как `dataset.yaml.bak`. Ключи черновика `dataset.yaml` и предупреждения описаны в [commands/fetch.md](commands/fetch.md).

| Файл | Что в нём |
|---|---|
| `dataset.csv` | Датасет ([Dataset (partition)](../GLOSSARY.md#fetch-and-partition)): строки последней завершённой задачи каждого изображения, которое не удалено и не переоткрыто. |
| `obsolete.csv` | Устаревшие аннотации ([Obsolete](../GLOSSARY.md#fetch-and-partition)): строки завершённых задач, которые перекрыла более новая завершённая задача; все строки удалённых изображений ([Deleted image](../GLOSSARY.md#fetch-and-partition)); остальные завершённые строки переоткрытого изображения. |
| `in_progress.csv` | В работе ([In progress](../GLOSSARY.md#fetch-and-partition)): строки незавершённых задач неудалённых изображений, перенесённые строки переоткрытых изображений, строки `deleted` отложенных и переоткрытых удалений. |
| `deleted.csv` | Удалённые изображения: одна строка `deleted` на изображение. Если удалённых нет, в файле только заголовок. |

### Как строка попадает в файл

Решают только завершённые задачи. Задача считается завершённой, если `task_completed` = `True`. В старых CSV без этого столбца (и в строке, где ячейка пустая) задача завершена, когда во всех её строках `job_stage` = `acceptance` и `job_state` = `completed`. Одна незавершённая строка делает незавершённой всю задачу.

Новее та задача, у которой больше `task_id`. Дата изменения не учитывается.

Для каждого изображения cveta2 делает так:

1. Находит самую новую завершённую задачу, в которой изображение есть как разметка или как удаление. Если одна задача и разметила кадр, и удалила его, побеждает удаление.
2. Если в этой задаче изображение удалено, изображение удалённое. Все его строки идут в `obsolete.csv`, запись об удалении идёт в `deleted.csv`.
3. Исключение из шага 2: изображение переоткрыто, если более новая незавершённая задача держит его как обычный (не удалённый) кадр. Это переоткрытое удаление:
   - изображения нет в `deleted.csv`;
   - строки самой новой завершённой задачи, в которой кадр не удалён, переносятся в `in_progress.csv`;
   - остальные завершённые строки идут в `obsolete.csv`;
   - завершённая запись об удалении пишется в `in_progress.csv` строкой `deleted` с `task_completed` = `True`.
4. Если изображение не удалено, строки самой новой завершённой задачи идут в `dataset.csv`, строки более старых завершённых задач — в `obsolete.csv`.
5. Строки незавершённых задач неудалённого изображения идут в `in_progress.csv`.
6. Удаление в незавершённой задаче, которая новее завершённого результата (или у изображения нет завершённого результата), — отложенное удаление. Оно ничего не решает, пока задача не завершена. Оно пишется в `in_progress.csv` строкой `deleted` с `task_completed` = `False`. Удаление старше завершённого результата и незавершённое удаление уже удалённого изображения (шаг 2) не попадают ни в один из четырёх файлов.

Схема показывает путь одной строки. Строки `box` и `none` идут слева, записи об удалении — справа.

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

Задачи из списка игнорируемых задач ([Ignore list](../GLOSSARY.md#fetch-and-partition)) в выгрузку не попадают.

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

`fetch-task` — выгрузка задач ([Task fetch](../GLOSSARY.md#fetch-and-partition)). Она пишет только два файла:

| Файл | Что в нём |
|---|---|
| `dataset.csv` | Все строки `box` и `none` выбранных задач, без разбиения на файлы. Сюда попадают и незавершённые задачи, если не указан `--completed-only`. |
| `deleted.csv` | Все записи об удалении из выбранных задач, без отбора по новизне. |

С `--save-tasks` обе команды, `fetch` и `fetch-task`, дополнительно пишут по файлу на задачу: `output/.tasks/task_<id>.csv`. В нём строки `box` и `none` одной задачи. Для задачи без таких строк файл не создаётся.

## Сырой CSV

`fetch --raw` дополнительно пишет `raw.csv` — сырой CSV ([Raw output](../GLOSSARY.md#fetch-and-partition)). Четыре файла полной выгрузки пишутся как обычно.

В `raw.csv` все строки всех задач без разбиения: сначала строки `box` и `none`, затем строки `deleted` всех удалений. Столбцы те же.

## Подготовленный датасет

Подготовленный датасет — каталог, который создаёт `verify <каталог>` из полной выгрузки. Каталог пишется один раз:

- каталог не должен существовать заранее;
- каталог не должен лежать внутри исходного каталога выгрузки;
- `verify <каталог>` собирает каталог во временном каталоге рядом и переносит его на место одним переименованием. Поэтому прерванная запись не оставляет недописанный каталог.

Готовность (`ready`) означает, что нет ни одного блокирующего условия ([Blocker](../GLOSSARY.md#verification)). Блокирующие условия подготовки:

- в CSV есть структурные ошибки;
- после проверки не осталось ни одной допустимой строки;
- нужна очистка: есть отклонённые строки ([Broken rows](../GLOSSARY.md#verification)) или исправления. Подтверждения очистки ([Cleanup acceptance](../GLOSSARY.md#verification)) при этом нет. У `verify <каталог>` оно есть по умолчанию, пока не задан `--no-clean`;
- у неисключённого класса нет ни одного bbox;
- по файлам выгрузки нельзя построить `tasks.yaml`, например в одном из четырёх файлов есть недопустимый `task_id`.

Условия split подготовку не блокируют. Это пустой `split`, пустые `train` или `val`, нет bbox в `train`, другой split у изображений из родителя. Они попадают в `pending` и проверяются при публикации.

### verify <каталог>

Источник — каталог полной выгрузки с четырьмя файлами.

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

`sources.tar.gz` — архив четырёх файлов выгрузки (`dataset.csv`, `obsolete.csv`, `in_progress.csv`, `deleted.csv`). Архив детерминированный: из одинаковых файлов всегда получаются одинаковые байты (фиксированные порядок, время и владелец). Контрольных сумм нет. Файлы `dataset.csv`, `dataset.yaml` и `tasks.yaml` можно править до публикации.

### Файлы каталога

| Файл | Назначение | Публикуется в ClearML |
|---|---|---|
| `sources.tar.gz` | Архив четырёх файлов выгрузки. | да |
| `broken-images.csv` | Все строки изображений с отклонённой строкой. Строки сохраняют значения после заполнения пустых split из родителя. Если у изображения отклонён один bbox, отклоняется всё изображение. | нет |
| `report.json` | Отчёт проверки ([Verification report](../GLOSSARY.md#verification)) с итогом подготовки. | нет |
| `dataset.csv` | Очищенные строки датасета. | да |
| `dataset.yaml` | Назначение в ClearML, классы, API классов и разрешённые корни изображений. | да |
| `tasks.yaml` | Список задач датасета ([Task manifest](../GLOSSARY.md#preparation-and-publication)). | да |
| `publication.json` | Запись об успешной публикации (только `upload-dataset`). | нет |

При публикации `upload-dataset` загружает в новую версию ClearML ровно четыре файла: `dataset.csv`, `dataset.yaml`, `tasks.yaml`, `sources.tar.gz`. Он проверяет файлы каталога такими, какие они сейчас. Правки разрешены, если результат проходит проверки (см. [commands/upload-dataset.md](commands/upload-dataset.md)).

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
| `schema_version` | Версия формата опубликованных файлов. При подготовке `verify` записывает целое число `1`. Метаданные родителя без этого поля читаются. Чтобы опубликовать старый подготовленный датасет, добавьте в его `dataset.yaml` строку `schema_version: 1` или подготовьте каталог заново. |
| `clearml.project`, `clearml.dataset` | Проект и имя датасета ClearML, куда `upload-dataset` публикует версию. Без них `upload-dataset` отказывается публиковать. |
| `clearml.output_uri` | Необязательно. Хранилище файлов версии, например `s3://example-bucket/.clearml`. Без ключа ClearML берёт хранилище по умолчанию. |
| `api_url` | Адрес API реестра классов ([Class registry](../GLOSSARY.md#classes)). Только HTTP(S), без логина и пароля. |
| `classes` | Словарь: каноническое имя класса ([Canonical class name](../GLOSSARY.md#classes)) → описание. |
| `classes.<имя>.prod_id` | Номер класса ([Class identity](../GLOSSARY.md#classes)). |
| `classes.<имя>.empty` | `true` для исключённого класса. |
| `classes.<имя>.alt_names` | Старые имена класса. Они переписываются на каноническое имя. |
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

`report.json` подготовки `verify <каталог>` — отчёт проверки и итог подготовки. Остальные ключи — это ключи отчёта проверки CSV, они описаны в [commands/verify.md](commands/verify.md). Ключи итога подготовки:

| Ключ | Значение |
|---|---|
| `blockers` | Блокирующие условия (см. выше). Пока список не пуст, `dataset.csv`, `dataset.yaml` и `tasks.yaml` не пишутся. |
| `ready` | `true`, если блокирующих условий нет. |
| `pending` | Условия split, которые нужно выполнить до публикации. Правьте `split` в `dataset.csv`. |
| `destination` | `{"project": …, "dataset": …}`: куда собирались публиковать при подготовке. |
| `parent` | `{"id": …, "version": …}` родительского датасета, который видел `verify`, или `null`, если его не было. `upload-dataset` сравнивает с ним последнюю версию. |
| `class_changes` | Добавленные и переименованные классы относительно родителя. Без родителя все классы — добавленные. |
| `class_marks` | Классы, у которых отметка `empty` отличается от родителя: `[{"prod_id", "name", "empty"}]`. Без родителя — исключённые классы. |
| `dropped_local_roots` | Локальные корни родителя, которых нет на этой машине. В новый `dataset.yaml` они не попали. |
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

Если в каталоге уже есть `publication.json`, повторный `upload-dataset` печатает предупреждение с ID прежней публикации и продолжает. Обычно после этого его останавливает проверка родителя: прежняя публикация стала последней версией.

## Управляемый датасет

Управляемый датасет — каталог, который создают и читают команды `cveta2 dataset`. Здесь описаны его файлы. Что делает каждая команда, описано в [commands/dataset.md](commands/dataset.md). Пример полного цикла — в [managed-workflow.md](managed-workflow.md).

Команды `dataset` читают `dataset.yaml` и `tasks.yaml` строго. Неизвестный ключ, повтор ключа или значение другого типа — ошибка. Например, `project_id: "123"` вместо `project_id: 123` не читается.

### Каталоги

Черновик управляемого датасета ([Managed draft](../GLOSSARY.md#managed-datasets)) пишут `dataset init` и `dataset update`:

```text
first/
├── dataset.yaml
├── tasks.yaml
├── dataset.csv
├── extended/
│   ├── obsolete.csv.tar.gz
│   ├── in_progress.csv.tar.gz
│   ├── deleted.csv.tar.gz
│   ├── raw.csv.tar.gz            только с --raw
│   └── .tasks/
│       └── task_15.csv.tar.gz    только с --save-tasks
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

Рабочая копия ([Working copy](../GLOSSARY.md#managed-datasets)) — каталог, который пишет `dataset get`. В ней лежат `dataset.yaml`, `tasks.yaml`, `dataset.csv` и архивы из `tasks.yaml` опубликованной версии, а также служебный каталог `.cveta2/`:

```text
defects/
├── dataset.yaml
├── tasks.yaml
├── dataset.csv
├── extended/
│   └── …
└── .cveta2/
    ├── checkout.yaml
    └── splits.yaml
```

`dataset verify --for-publish` пишет каталог проверки ([Review directory](../GLOSSARY.md#managed-datasets)). По умолчанию это `<каталог>-review` рядом с управляемым датасетом:

```text
first-review/
├── .cveta2-review     признак каталога проверки
├── report.json
├── errors.csv
└── preview/           только если публикацию ничто не блокирует
    ├── dataset.yaml
    ├── tasks.yaml
    ├── dataset.csv
    └── extended/
        └── …
```

### dataset.yaml

Файл описывает источники, назначение в ClearML и реестр классов. Ключ `format` отличает его от черновика `dataset.yaml` полной выгрузки и от `dataset.yaml` подготовленного датасета.

| Ключ | Тип | Обязательный | Значение |
|---|---|---|---|
| `format` | строка | да | Всегда `cveta2-managed`. |
| `schema_version` | целое | да | Всегда `1`. |
| `clearml.project` | строка | да | Проект ClearML, например `Quality/Steel`. |
| `clearml.dataset` | строка | да | Имя датасета ClearML, например `defects`. |
| `clearml.output_uri` | строка | нет | Хранилище файлов новой версии. Без логина и пароля. `dataset init` этот ключ не пишет. Добавьте его сами, если версии должны храниться не в хранилище ClearML по умолчанию. |
| `api_url` | строка | да | Адрес реестра классов. Только HTTP(S), без логина и пароля. |
| `sources` | список | да, не пустой | Источники ([Source](../GLOSSARY.md#managed-datasets)) в порядке флагов `--source`. Один и тот же проект или объект S3 можно указать только один раз. |
| `sources[].type` | строка | да | `cvat-project` или `s3-csv`. |
| `sources[].project_id` | целое | для `cvat-project` | ID проекта CVAT, больше нуля. |
| `sources[].uri` | строка | для `s3-csv` | Один объект S3: `s3://bucket/key.csv`. Не префикс (без `/` в конце), без `?`, `#` и учётных данных. |
| `images.local_root` | список строк | да | Абсолютные каталоги кэша изображений, в которых лежат изображения строк `dataset.csv`. Повторы запрещены. Команды заполняют список сами. |
| `images.s3_root` | список строк | нет | Черновик этот ключ не пишет. Предпросмотр публикации ([Publication preview](../GLOSSARY.md#managed-datasets)) переносит его из черновика или пишет пустой список. Команды `dataset` его не используют. |
| `classes` | словарь | нет | Зафиксированные классы ([Frozen classes](../GLOSSARY.md#managed-datasets)): номер класса в реестре → `name` и `is_empty`. |
| `classes.<номер>.name` | строка | да | Имя класса в реестре. Два номера не могут иметь одно имя. |
| `classes.<номер>.is_empty` | логический | да | `true`, если в очищенном `dataset.csv` нет ни одного bbox этого класса. |

Ключ внутри блока `classes` — номер класса реестра, записанный строкой: `'1'`, `'0'`, `'-1'`. Число без кавычек — ошибка. `dataset verify --for-publish` пишет блок `classes` в предпросмотр публикации. Поэтому он есть в опубликованных версиях и в рабочих копиях. `dataset init` блок не пишет. `dataset update` убирает блок, который пришёл из ClearML без изменений. Строка `classes: null` — ошибка: уберите блок целиком.

Пример: `dataset.yaml` из предпросмотра публикации.

```yaml
format: cveta2-managed
schema_version: 1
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

### tasks.yaml

`tasks.yaml` — снимок источников ([Fetch snapshot](../GLOSSARY.md#managed-datasets)). Он описывает, что команда увидела в источниках при выгрузке. Разметки в нём нет: bbox лежат в CSV.

`dataset init` и `dataset update` пишут `schema_version: 3`. Команды также читают снимки версий 1 и 2, которые писали прежние версии cveta2. В версиях 1 и 2 нет списка `classes`, а у проектов CVAT есть ключ `labels_digest`. В версии 1 есть ещё список `candidates` с выбранной разметкой каждого изображения ([Image winner](../GLOSSARY.md#managed-datasets)). Предпросмотр публикации всегда пишет версию 3.

| Ключ | Тип | Обязательный | Значение |
|---|---|---|---|
| `format` | строка | да | Всегда `cveta2-managed-snapshot`. |
| `schema_version` | целое | да | `1`, `2` или `3`. |
| `observed_at` | строка | да | Время выгрузки, ISO 8601. |
| `expected_parent` | строка или `null` | да | Ожидаемая родительская версия ([Expected parent](../GLOSSARY.md#managed-datasets)): ID версии ClearML. После `dataset init` — `null`. |
| `sources` | список | да | Состояние каждого источника, в том же порядке, что `sources` в `dataset.yaml`. |
| `classes` | список | в версии 3 | Полный ответ реестра классов, отсортированный по `number`. В версиях 1 и 2 ключа нет. |
| `candidates` | список | в версии 1 | Выбранная разметка каждого изображения (см. ниже). В версиях 2 и 3 ключа нет. |
| `extended` | словарь | да | Какие расширенные таблицы ([Extended tables](../GLOSSARY.md#managed-datasets)) записаны. |

Запись проекта CVAT в `sources`:

| Ключ | Тип | Значение |
|---|---|---|
| `type`, `project_id` | | Как в `dataset.yaml`. |
| `host` | строка | Адрес сервера CVAT. Только HTTP(S), без логина и пароля. |
| `organization` | строка или `null` | Организация CVAT. `null`, пустая строка или отсутствующий ключ — личное пространство. |
| `labels_digest` | строка | Только в версиях 1 и 2, там обязателен. Строку записала прежняя версия cveta2. Команды проверяют только, что она не пустая. |
| `ignored_task_ids` | список целых | Задачи из списка игнорируемых задач на момент выгрузки. |
| `tasks` | список | Все задачи проекта. |
| `tasks[].task_id` | целое | ID задачи. |
| `tasks[].status` | строка | Статус задачи в CVAT. |
| `tasks[].updated_at` | строка | Время изменения задачи. |
| `tasks[].outcome` | строка | `read` — разметка прочитана; `ignored` — задача в списке игнорируемых; `no-data` — задача без данных ([Task without data](../GLOSSARY.md#fetch-and-partition)). |
| `tasks[].jobs` | список | jobs задачи: `job_id`, `type`, `start_frame`, `stop_frame`, `stage`, `state`, `updated_at`. |
| `tasks[].jobs[].job_id` | целое | ID job, больше нуля. |
| `tasks[].jobs[].type` | строка | Тип job в CVAT, например `annotation`. |
| `tasks[].jobs[].start_frame`, `stop_frame` | целое | Первый и последний кадр job. `stop_frame` не меньше `start_frame`. |
| `tasks[].jobs[].stage`, `state` | строка | stage и state job. |
| `tasks[].jobs[].updated_at` | строка | Время изменения job. |
| `tasks[].frames` | список | Только в версии 1, необязательный. Изображения задачи (см. ниже). |

Задача с `outcome: ignored` должна быть в `ignored_task_ids`, и наоборот. ID задачи и ID job не повторяются на одном сервере.

Запись объекта S3 в `sources`:

| Ключ | Тип | Значение |
|---|---|---|
| `type`, `uri` | | Как в `dataset.yaml`. |
| `version_id` | строка, необязательный | Версия объекта S3, если бакет хранит версии. |
| `etag` | строка, необязательный | ETag объекта. |

Запись реестра в `classes` содержит `id`, `number`, `name`, `threshold` и флаги `techClass`, `isPeriodical`, `isCritical`, если реестр их вернул. Другие ключи ответа сохраняются как есть. Номера `number` не повторяются.

| Ключ | Тип | Значение |
|---|---|---|
| `classes[].id` | целое | ID записи в реестре. |
| `classes[].number` | целое | Номер класса в реестре. |
| `classes[].name` | строка | Имя класса, не пустое. |
| `classes[].threshold` | число | Порог из реестра. |
| `classes[].techClass`, `isPeriodical`, `isCritical` | логический, необязательный | Флаги из реестра. Отсутствующий флаг читается как `false`. |

Ключи `extended`:

| Ключ | Тип | Значение |
|---|---|---|
| `raw` | логический | `true`, если выгрузка шла с `--raw`. Тогда в `archives` есть `extended/raw.csv.tar.gz`. |
| `save_tasks` | логический | `true`, если выгрузка шла с `--save-tasks`. Только тогда в `archives` могут быть архивы задач. |
| `archives` | список строк | Пути всех архивов от корня каталога. Три архива `obsolete`, `in_progress` и `deleted` обязательны. Архив задачи должен относиться к задаче с `outcome: read`. |

Запись в `candidates` (только версия 1):

| Ключ | Тип | Значение |
|---|---|---|
| `image_name` | строка | Имя изображения. |
| `source_index` | целое | Номер источника в `sources`, с нуля. |
| `task_id` | целое или `null` | ID задачи. `null` — строка без `task_id`. |
| `outcome` | строка | `live` — разметка, `deleted` — удаление, `reopened` — переоткрытое удаление. |
| `digest` | строка | Строку записала прежняя версия cveta2. Команды проверяют только, что она не пустая. |
| `winner` | логический | `true` у выбранной разметки изображения. |
| `image_width`, `image_height` | целое, необязательный | Размер изображения. |

Команды проверяют, что `winner: true` стоит ровно у одной записи изображения. Это запись с наибольшим `task_id`, а при равенстве — из более раннего источника. Локальная проверка ([Local check](../GLOSSARY.md#managed-datasets)) требует, чтобы каждая строка `dataset.csv` относилась к выбранной разметке `live` с тем же `task_id`.

Запись в `tasks[].frames` (только версия 1):

| Ключ | Тип | Значение |
|---|---|---|
| `image_name` | строка | Имя изображения. |
| `deleted` | логический | `true`, если задача удалила кадр. |
| `completed` | логический | Признак завершённости. Запись в `candidates` из этой задачи должна совпадать с кадром, у которого `completed: true`. |
| `width`, `height` | целое | Размер изображения. |
| `digest` | строка | Строку записала прежняя версия cveta2. Команды проверяют только, что она не пустая. |
| `source_digest` | строка, необязательный | Как `digest`. |

Пример (сокращён):

```yaml
format: cveta2-managed-snapshot
schema_version: 3
observed_at: '2026-12-01T10:00:00+00:00'
expected_parent: null
sources:
- host: https://cvat.example
  organization: example-org
  type: cvat-project
  project_id: 123
  ignored_task_ids: []
  tasks:
  - task_id: 15
    status: completed
    updated_at: '2026-12-01T10:00:00+00:00'
    outcome: read
    jobs:
    - job_id: 150
      type: annotation
      start_frame: 0
      stop_frame: 1
      stage: acceptance
      state: completed
      updated_at: '2026-12-01T10:00:00+00:00'
- type: s3-csv
  uri: s3://example-bucket/annotations/extra.csv
  version_id: 3HL4kqtJlcpXroDTDmJ
classes:
- id: 11
  number: 1
  name: scratch
  threshold: 0.5
extended:
  raw: false
  save_tasks: false
  archives:
  - extended/obsolete.csv.tar.gz
  - extended/in_progress.csv.tar.gz
  - extended/deleted.csv.tar.gz
```

### dataset.csv управляемого датасета

В `dataset.csv` лежат строки `box` и `none`. Для каждого изображения все строки берутся из одной выбранной разметки. Как она выбирается, описано в [commands/dataset.md](commands/dataset.md#init).

Строки из проекта CVAT имеют все [столбцы CSV](#столбцы-csv). Объект S3 должен содержать столбцы `image_name`, `image_width`, `image_height`, `instance_shape`, `instance_label` и четыре столбца bbox. Остальные столбцы необязательны. Столбцы объекта S3, которых нет в списке столбцов CSV, сохраняются в `dataset.csv`. Локальная проверка сообщает о них предупреждением `unknown_columns`. Если первым в `sources` стоит объект S3, порядок столбцов в файле может отличаться от обычного: первыми идут столбцы этого объекта.

Отличия от `dataset.csv` полной выгрузки:

- Строки изображения могут прийти из объекта S3, а не только из CVAT. У строки из S3 без `task_id` или с `task_id` = `0` ячейка `task_id` пустая.
- Строк `deleted` нет.
- `s3_image_path` содержит полный URI `s3://bucket/key` или пустой. Для строк CVAT команда добавляет бакет облачного хранилища проекта или корня синхронизации. Если хранилища нет, ячейка пустая. Для строк из объекта S3 команда добавляет бакет этого объекта, если в ячейке нет `://`.
- `split` после `dataset init` пустой. `dataset update` заполняет `split` новых строк из известных split ([Known splits](../GLOSSARY.md#managed-datasets)). Перед публикацией у каждой строки должен быть `train`, `val` или `test`.
- В предпросмотре публикации и в опубликованной версии лежат очищенные строки. Ячейка `image_path` там содержит путь, по которому команда нашла изображение на этой машине, или остаётся пустой.

### Расширенные таблицы

Расширенные таблицы лежат в каталоге `extended/`. Каждый архив `.csv.tar.gz` содержит ровно один CSV. Имя CSV совпадает с именем архива без `.tar.gz`. Заголовок CSV — ровно [столбцы CSV](#столбцы-csv). Пустая таблица сохраняет строку заголовка.

| Архив | Что в нём |
|---|---|
| `extended/obsolete.csv.tar.gz` | Устаревшие аннотации, как `obsolete.csv` полной выгрузки. |
| `extended/in_progress.csv.tar.gz` | В работе, как `in_progress.csv` полной выгрузки. |
| `extended/deleted.csv.tar.gz` | Удалённые изображения, как `deleted.csv` полной выгрузки. |
| `extended/raw.csv.tar.gz` | Только с `--raw`. Все строки прочитанных задач, сначала `box` и `none`, затем `deleted`. |
| `extended/.tasks/task_<ID>.csv.tar.gz` | Только с `--save-tasks`. Строки `box` и `none` одной задачи CVAT. Для задачи без таких строк архива нет. |

`dataset init` и `dataset update` строят таблицы для каждого проекта CVAT отдельно и объединяют их в порядке источников ([Source order](../GLOSSARY.md#managed-datasets)). Объекты S3 строк в них не добавляют.

pandas читает архив без распаковки:

```python
import pandas as pd

deleted = pd.read_csv("first/extended/deleted.csv.tar.gz")
obsolete = pd.read_csv("first/extended/obsolete.csv.tar.gz")
print(obsolete[["image_name", "instance_label", "task_id"]])
```

### .cveta2/checkout.yaml

Квитанция версии ([Checkout receipt](../GLOSSARY.md#managed-datasets)). Её пишет `dataset get` в рабочую копию.

| Ключ | Тип | Значение |
|---|---|---|
| `format` | строка | Всегда `cveta2-managed-checkout`. |
| `schema_version` | целое | Всегда `1`. |
| `version_id` | строка | ID скачанной версии ClearML. Это ожидаемая родительская версия для `dataset update` и `dataset publish`. |
| `project`, `dataset` | строка | Проект и имя датасета ClearML. |
| `published_classes` | словарь или `null` | Зафиксированные классы скачанной версии. `dataset update` сравнивает с ними `classes` в `dataset.yaml`. |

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

Известные split: словарь `image_name` → `train`, `val` или `test`, по алфавиту.

```yaml
a.jpg: train
b.jpg: train
c.jpg: val
```

`dataset get` пишет сюда split из `dataset.csv` скачанной версии. `dataset update` пишет split из `.cveta2/splits.yaml` и `dataset.csv` входного каталога. Если split есть в обоих файлах, команда берёт его из `dataset.csv`. Если у изображения в `dataset.csv` два разных split, команда не берёт его split из `dataset.csv`. Если ни одного split нет, файл не создаётся.

### .cveta2/publication-pending.json

Запись о незавершённой публикации ([Pending publication record](../GLOSSARY.md#managed-datasets)). `dataset publish` пишет её перед запросом на создание версии ClearML. После ответа ClearML команда дописывает ID новой версии. После успешной публикации файл удаляется. Что делать, если публикация прервалась, описано в [commands/dataset.md](commands/dataset.md#publish).

| Ключ | Тип | Значение |
|---|---|---|
| `format` | строка | Всегда `cveta2-managed-publication`. |
| `schema_version` | целое | Всегда `1`. |
| `destination` | объект | `project`, `dataset` и `output_uri`, если он задан. |
| `expected_parent` | строка или `null` | Ожидаемая родительская версия. |
| `manifest` | объект | Путь каждого публикуемого файла → SHA-256 его байтов (64 шестнадцатеричных символа). |
| `child_id` | строка или `null` | ID созданной версии ClearML. `null`, пока команда не получила ID от ClearML. |

`.cveta2/publication.lock` — файл блокировки. Он не даёт запустить две публикации одного каталога одновременно. После публикации файл остаётся.

Во время публикации в `.cveta2/` есть временный каталог `publish-…`. Команда удаляет его в конце. Если процесс оборвался, каталог может остаться.

### Каталог проверки: report.json

`report.json` — отчёт проверки перед публикацией. Ключи проверки строк совпадают с отчётом `verify <файл>` и описаны в [commands/verify.md](commands/verify.md): `profile`, `is_valid`, `requires_cleanup`, `structural_errors`, `counts`, `clean_row_positions`, `broken_row_positions`, `checked_checks`, `skipped_checks`, `issues`, `metadata_columns`. Номер строки в них считается от нуля, без строки заголовка. Если проверка остановилась до проверки строк (например, реестр классов недоступен), этих ключей нет.

Остальные ключи есть всегда:

| Ключ | Тип | Значение |
|---|---|---|
| `ready` | логический | `true`, если публикацию ничто не блокирует. Тогда записан `preview/`. |
| `blockers` | список строк | Что блокирует публикацию. |
| `destination` | объект или `null` | `project`, `dataset` и `output_uri`, если он задан. |
| `expected_parent` | строка или `null` | Ожидаемая родительская версия. |
| `changes` | объект | Изменения относительно ожидаемой родительской версии (см. ниже). |
| `unplaced_review_findings` | список | Ошибки, которые не удалось поставить на изображение в `errors.csv`. |

Ключи `changes`:

| Ключ | Значение |
|---|---|
| `added_images` | Изображения очищенного `dataset.csv`, которых нет в ожидаемой родительской версии. Без родителя — все изображения. |
| `removed_images` | Изображения ожидаемой родительской версии, которых нет в очищенном `dataset.csv`. |
| `split_changes` | `[image_name, опубликованный split, новый split]` для изображений родителя с другим split. |
| `missing_split_images` | Изображения с пустым `split`. |
| `quarantined_images` | Изображения, которые проверка убрала из очищенного `dataset.csv`. Публикацию они не блокируют и в версию не попадают. |
| `registry_changes` | Изменения реестра классов после выгрузки, по номеру класса. `#3 + rust` — класс добавлен, `#3 − rust` — класс удалён, `#3 name: 'rust' → 'corrosion'` — изменено поле записи. `#3 + isCritical=True` и `#3 − isCritical=True` — поле записи появилось или пропало. Если в `tasks.yaml` нет `classes` (версии 1 и 2), список пустой. |
| `autofixes` | Число автоматических исправлений. |

Запись `unplaced_review_findings`: `image_name` (или `null`), `row_position` (от нуля), `code` и `reason`. Причина — `Frame name unavailable or invalid.` или `Frame dimensions unavailable.`.

`dataset publish` пишет `report.json` и `errors.csv` в сам управляемый датасет. Их формат такой же, как у файлов каталога проверки. После ошибки публикации в `report.json` есть ключ `publication_failure` с текстом ошибки. После успешной публикации в нём есть ключ `publication` с тем же объектом, что в `publication.json`.

### Каталог проверки: errors.csv

CSV для проверки ([Review CSV](../GLOSSARY.md#managed-datasets)) — файл для `cveta2 upload`. Столбцы — [столбцы CSV](#столбцы-csv). Если ошибок нет, в файле только заголовок.

Файл содержит строки только тех изображений, у которых есть ошибка с местом на кадре. Для каждого такого изображения в файле есть:

- Каждый bbox с меткой, который лежит внутри кадра. Если проверка обрезала bbox по краю изображения, в файле обрезанные координаты. Одинаковые bbox (та же метка, те же координаты) записаны один раз.
- Строка для каждой ошибки: `issue_state` = `new` и текст ошибки в `issue_text`.

Где стоит ошибка:

- Если bbox ошибочной строки лежит внутри кадра, ошибка стоит на этом bbox. Обычно это сама строка bbox с `issue_state` = `new`. Текст заканчивается фразой `Inspect this annotation and correct the reported problem.`
- Если bbox нельзя поставить внутрь кадра (он целиком за кадром, задан не полностью или перевёрнут), ошибка покрывает весь кадр: `0`, `0`, ширина, высота. У такой строки пусты `instance_shape` и `instance_label`. Текст заканчивается фразой `The issue position covers the whole frame.`

Координаты ошибки — это четыре столбца bbox, в пикселях. `cveta2 upload` создаёт фигуры из строк с меткой, а issue CVAT — из строк с `issue_state` = `new`. Пример загрузки — в [managed-workflow.md](managed-workflow.md#проверка-через-cvat).

Пример (часть столбцов):

```csv
image_name,image_width,image_height,instance_shape,instance_label,bbox_x_tl,bbox_y_tl,bbox_x_br,bbox_y_br,issue_text,issue_state
d.jpg,64,48,box,scratch,30.0,5.0,50.0,25.0,,
d.jpg,64,48,box,crack,4.0,4.0,20.0,20.0,Unknown class: 'crack' Inspect this annotation and correct the reported problem.,new
e.jpg,64,48,,,0,0,64,48,Box extends outside image bounds 0..64 x 0..48; image/task is rejected. Inspect the frame and correct the reported problem. The issue position covers the whole frame.,new
```

### Каталог проверки: preview/

Предпросмотр публикации — точные файлы, которые загрузила бы публикация:

- `dataset.csv` — очищенные строки;
- `dataset.yaml` — с блоком `classes` и пересчитанным `images.local_root`;
- `tasks.yaml` — версии 3, с текущим ответом реестра классов;
- архивы `extended/` — байт в байт из управляемого датасета.

`preview/` проходит локальную проверку `dataset verify`. `dataset publish` этот каталог не читает: он заново строит свой предпросмотр.

Каталог проверки заменяется целиком при каждом запуске. Непустой существующий каталог должен содержать `.cveta2-review`, и в нём могут лежать только `.cveta2-review`, `report.json`, `errors.csv` и `preview/`. Иначе команда останавливается: `Review output <каталог> contains unrelated files. Choose a different --output.` Если управляемый датасет лежит внутри `--output` или совпадает с ним, команда останавливается: `Review output must be separate from the editable draft.`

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
