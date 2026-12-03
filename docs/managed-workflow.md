# Управляемый датасет: от первой версии до следующей

Здесь показан полный цикл [управляемого датасета](../GLOSSARY.md#managed-datasets): вы собираете разметку из двух проектов CVAT и одного CSV в S3, назначаете split, проверяете и публикуете версию в ClearML, затем скачиваете версию, проверяете её без сети и готовите следующую. Ошибки разметки вы отправляете разметчикам через задачу CVAT.

Подробнее о каждой команде — в [commands/dataset.md](commands/dataset.md), о файлах управляемого датасета — в [dataset-format.md](dataset-format.md#управляемый-датасет).

В примерах:

- проекты CVAT `123` и `456`;
- CSV в S3 `s3://example-bucket/annotations/extra.csv`;
- проект ClearML `Quality/Steel`, датасет `defects`;
- [реестр классов](../GLOSSARY.md#classes) `https://registry.example/classes`;
- классы `person`, `bicycle`, `car`.

```mermaid
flowchart TD
    A["dataset init<br/>черновик"] --> B["Вы назначаете split<br/>в dataset.csv"]
    B --> C{"dataset verify --for-publish:<br/>результат проверки"}
    C -- "незаполненный split" --> B
    C -- "изображения на проверку" --> D["errors.csv<br/>в каталоге проверки"]
    D --> E["cveta2 upload<br/>в проект-источник CVAT"]
    E --> F["Разметчики исправляют,<br/>задача завершена"]
    F --> G["dataset update --from-dir<br/>новый черновик"]
    G --> B
    C -- "готово к публикации" --> H["dataset publish<br/>новая версия ClearML"]
    H --> I["dataset get<br/>рабочая копия"]
    I --> J["dataset verify<br/>без сети"]
    J --> K["dataset update<br/>черновик следующей версии"]
    K --> B
```

## Первая версия

### Выгрузить источники

Создайте [черновик](../GLOSSARY.md#managed-datasets) в новом каталоге `./first`:

```bash
cveta2 dataset init ./first --clearml-project Quality/Steel --dataset-name defects \
  --api-url https://registry.example/classes \
  --source cvat:123 --source cvat:456 \
  --source s3://example-bucket/annotations/extra.csv
```

Каталог `./first` не должен существовать, а порядок флагов `--source` важен: это [порядок источников](../GLOSSARY.md#managed-datasets). В конце команда печатает:

```text
Черновик готов: /home/user/work/first
```

Добавьте `--raw` и `--save-tasks`, если вам нужны `extended/raw.csv.tar.gz` и архивы отдельных задач.

По умолчанию `dataset init` и `dataset update` меняют job в CVAT. Если все job задачи в state `completed`, но ещё стоят на stage `annotation`, команда [принимает её готовую разметку](commands/fetch.md#принятие-готовой-разметки): переводит job на stage `acceptance`, и разметка такой задачи попадает в `dataset.csv`. Обратно job команда не возвращает. Чтобы она только читала проекты `123` и `456`, добавьте `--no-skip-validation`.

### Посмотреть файлы

- `first/dataset.csv` — разметка датасета с пустым столбцом `split`. Все строки одного изображения взяты из одной [выбранной разметки](../GLOSSARY.md#managed-datasets); правило выбора — в [commands/dataset.md](commands/dataset.md#init).
- `first/snapshot.yaml` и `first/tasks.csv` — [снимок источников](../GLOSSARY.md#managed-datasets): в `snapshot.yaml` лежат источники, expected parent и список архивов `extended/`, а в `tasks.csv` — строка на каждый job задач проектов с `task_status`, `job_stage` и `job_state`; столбец `outcome` показывает, прочитана ли задача.
- `first/classes.yaml` — запись каждого класса из ответа реестра классов: полная запись `api`, `retired: false`, `old_names: []` и ожидание `is_empty: false`. Ожидание стоит у каждого класса, даже если его bbox в выгрузке нет, и правите его вы.
- `first/extended/` — [архивы](../GLOSSARY.md#managed-datasets): строки [в работе](../GLOSSARY.md#fetch-and-partition) лежат в `in_progress.csv.tar.gz`, [устаревшие аннотации](../GLOSSARY.md#fetch-and-partition) — в `obsolete.csv.tar.gz`, а архивы источников `extended/sources/source_<N>.csv.tar.gz` хранят всё, что cveta2 прочитал из источника номер N в `sources` (счёт с нуля): из них `dataset update` берёт задачи и CSV, которые с тех пор не изменились.
- `first/dataset.yaml` — источники и назначение в ClearML.

Чтобы новые версии хранились не в хранилище ClearML по умолчанию, добавьте в `first/dataset.yaml` ключ `output_uri`:

```yaml
clearml:
  project: Quality/Steel
  dataset: defects
  output_uri: s3://example-bucket/.clearml
```

Тогда в первой строке вывода `dataset verify --for-publish` будет этот адрес вместо `хранилище по умолчанию в ClearML`.

### Задать ожидания по классам

`is_empty: false` требует хотя бы один bbox класса в опубликованном датасете, а `is_empty: true` не допускает ни одного. После `dataset init` стоит `false` у всех классов:

```yaml
classes:
- api:
    id: 85
    number: 0
    name: person
    # techClass, isPeriodical, isCritical, threshold
  retired: false
  old_names: []
  is_empty: false
- api:
    id: 86
    number: 1
    name: bicycle
    # techClass, isPeriodical, isCritical, threshold
  retired: false
  old_names: []
  is_empty: false
```

В выгрузке только `person`, поэтому до первой публикации поставьте `is_empty: true` у остальных классов, которых в датасете быть не должно. Иначе проверка выдаст `missing_class` на каждый из них:

```yaml
- api:
    id: 86
    number: 1
    name: bicycle
    # techClass, isPeriodical, isCritical, threshold
  retired: false
  old_names: []
  is_empty: true
```

Правку достаточно сделать один раз: `dataset update` переносит `is_empty` по номеру класса. Подробнее об [`is_empty`](../GLOSSARY.md#managed-datasets) — в [dataset-format.md](dataset-format.md#classesyaml).

### Назначить split

Назначьте split каждому изображению: нужны хотя бы одно изображение в `val` и хотя бы один bbox в `train`. Например, так:

```python
import pandas as pd

rows = pd.read_csv("first/dataset.csv", dtype=str, keep_default_na=False)
splits = {
    "000000000009.jpg": "train",
    "000000000025.jpg": "train",
    "000000000030.jpg": "train",
    "000000000034.jpg": "val",
    "000000000036.jpg": "train",
}
rows["split"] = rows["image_name"].map(splits).fillna("")
print(rows.loc[rows["split"] == "", "image_name"].unique())
rows.to_csv("first/dataset.csv", index=False)
```

`dtype=str` и `keep_default_na=False` оставляют остальные ячейки как есть, а последний `print` выводит изображения с [незаполненным split](../GLOSSARY.md#preparation-and-publication).

### Проверить перед публикацией

```bash
cveta2 dataset verify ./first --for-publish
```

Команда сверяется с ClearML, читает изображения и сверяет метки с `classes.yaml`; реестр классов она не читает. Результат она складывает в [каталог проверки](../GLOSSARY.md#managed-datasets) `./first-review` (другой каталог — через `--output`). Для готового черновика вывод такой, строки прогресса опущены:

```text
ClearML Quality/Steel/defects · хранилище по умолчанию в ClearML
Добавлены изображения (5): 000000000009.jpg, 000000000025.jpg, 000000000030.jpg, 000000000034.jpg, 000000000036.jpg
Удалены изображения (0): —
Изменены split (0): —
Автоисправлений — 0, изображений на проверку — 0.
Отчёт: /home/user/work/first-review/report.json
CSV для проверки: /home/user/work/first-review/errors.csv
Предпросмотр: /home/user/work/first-review/preview
cveta2 dataset publish /home/user/work/first
```

Если нашёлся хотя бы один [blocker](../GLOSSARY.md#verification), команда перечисляет их и завершается с ошибкой. Поправьте `first/dataset.csv` и запустите её снова: каталог проверки каждый раз перезаписывается целиком.

Если в отчёте есть изображения на проверку, отправьте их разметчикам, как описано в разделе [Проверка через CVAT](#проверка-через-cvat).

`dataset verify ./first` без `--for-publish` делает только [локальную проверку](../GLOSSARY.md#managed-datasets): файлы каталога и метки по `classes.yaml`, без ClearML и изображений. Она нужна для [рабочей копии](../GLOSSARY.md#managed-datasets) и для [предпросмотра публикации](../GLOSSARY.md#managed-datasets) `first-review/preview`.

### Смешанное изображение и два замечания

Допустим, вы решили, что `bicycle` нужен, поставили ему `is_empty: false` и добавили на `000000000009.jpg` bbox `bicycle`, а заодно по ошибке bbox `car`, хотя у `car` стоит `is_empty: true`. Проверка останавливается:

```text
Публикация заблокирована. Замечаний — 2, блокирующих условий — 2, автоисправлений — 0, карантин — 1 изображений.
Причина | Затронуто | Пример
forbidden_class | 1 изображений | The box belongs to class 2 'car', which classes.yaml marks is_empty: true. Remove the box or change the expectation. (строки (8,))
missing_class | 1 замечаний | classes.yaml requires class 1 'bicycle' (is_empty: false), but no valid box of it remains for publication.
Добавлены изображения (4): 000000000025.jpg, 000000000030.jpg, 000000000034.jpg, 000000000036.jpg
Отчёт: /home/user/work/first-review/report.json
CSV для проверки: /home/user/work/first-review/errors.csv
```

Замечаний два, и оба блокируют публикацию:

- `forbidden_class` относится к строке: bbox `car` лежит в строке 8 `dataset.csv` (номер считается с заголовком). Изображение при этом уходит в карантин целиком, поэтому в `errors.csv` попадают все его три строки, а в `Добавлены изображения` `000000000009.jpg` нет.
- `missing_class` относится ко всему датасету, номера строки у него нет. `bicycle` нужен, но его единственный bbox лежал на том же изображении, и после карантина у класса не осталось ни одного годного bbox.

Так выглядит `first-review/errors.csv`, часть столбцов: issue стоит только на `car`, а `person` и `bicycle` приложены как соседние bbox кадра.

```csv
image_name,instance_label,bbox_x_tl,bbox_y_tl,bbox_x_br,bbox_y_br,issue_text,issue_state
000000000009.jpg,person,1.0,1.0,5.0,5.0,,
000000000009.jpg,bicycle,10,10,30,30,,
000000000009.jpg,car,40,10,60,30,"The box belongs to class 2 'car', which classes.yaml marks is_empty: true. Remove the box or change the expectation. Inspect this annotation and correct the reported problem.",new
```

В `report.json` те же замечания лежат в `issues`: у `forbidden_class` там `row_position` (счёт от нуля, здесь `6`), у `missing_class` он `null`. Если `car` попал в разметку по ошибке, удалите его строку из `first/dataset.csv`: изображение вернётся в данные, и `bicycle` снова будет в них. Если `car` нужен, поставьте ему `is_empty: false`. Затем повторите проверку: вывод станет таким, как в примере выше, а `000000000009.jpg` вернётся в `Добавлены изображения`.

### Опубликовать

```bash
cveta2 dataset publish ./first
```

Команда заново проверяет текущие файлы `./first` (`first-review/preview` она не читает) и создаёт версию в ClearML. Версия получает `classes.yaml` ровно в том виде, в каком вы его проверили, а метки в её `dataset.csv` — текущие имена классов; к реестру классов команда не обращается. `report.json`, `errors.csv` и `publication.json` появляются в `./first`, а после успеха команда печатает:

```text
Опубликована версия ClearML 0123456789abcdef0123456789abcdef · 1.0.0.
Отчёт: /home/user/work/first/report.json
CSV для проверки: /home/user/work/first/errors.csv
```

## Скачать и проверить без сети

Скачайте последнюю финализированную версию в рабочую копию:

```bash
cveta2 dataset get Quality/Steel/defects --output ./published
```

Конкретную версию выберите по ID: `cveta2 dataset get --from-version VERSION_ID --output ./published`.

Локальной проверке сеть не нужна: ожидания по классам лежат в самой версии. Скопируйте каталог целиком, вместе с `extended/`, на другую машину и проверьте его там:

```bash
cp -r ./published /home/user/offline/defects
cveta2 dataset verify /home/user/offline/defects
```

```text
Локальная проверка пройдена · /home/user/offline/defects. Строк — 6, архивов — 9; замечаний — 0, блокирующих условий — 0.
Журнал: /home/user/.local/state/cveta2/logs/verify-402d5usj.log
```

Если какого-то файла или архива нет или он повреждён, команда называет его и завершается с ошибкой. Чтобы смотреть сами изображения, нужен доступ к их хранилищу.

Архивы из `extended/` pandas читает без распаковки:

```python
import pandas as pd

obsolete = pd.read_csv("/home/user/offline/defects/extended/obsolete.csv.tar.gz")
print(obsolete[["image_name", "instance_label", "task_id"]])
```

## Следующая версия

Соберите черновик следующей версии от последней финализированной:

```bash
cveta2 dataset update Quality/Steel/defects --output ./next
```

Если рабочая копия уже скачана, начните от неё: `cveta2 dataset update --from-dir ./published --output ./next` (входной каталог команда не меняет). Что `dataset update` берёт из прежней версии, а что читает заново, описано в [commands/dataset.md](commands/dataset.md#update).

Проверьте новый черновик:

- Новым изображениям split назначаете вы, а изображения, у которых split уже был, получают его из `dataset.csv` и `.cveta2/splits.yaml` исходной версии или каталога.
- Если реестр классов изменился, команда печатает изменения в строке прогресса `Снимок источников` (см. ниже).

Найдите строки без split:

```python
import pandas as pd

rows = pd.read_csv("next/dataset.csv", dtype=str, keep_default_na=False)
print(rows.loc[rows["split"] == "", "image_name"].unique())
```

Назначьте им split так же, как в первой версии, затем проверьте и опубликуйте черновик:

```bash
cveta2 dataset verify ./next --for-publish
cveta2 dataset publish ./next
```

В выводе проверки смотрите на строки `Добавлены изображения`, `Удалены изображения` и `Изменены split`. Если вы меняете split опубликованного изображения, добавьте `--force-resplit` к обеим командам.

### Реестр классов изменился

`dataset update` читает реестр классов и печатает изменения вместе с заменами меток одной строкой этапа. После переименования класса 0 из `person` в `pedestrian`:

```text
Снимок источников · #0 name: 'person' → 'pedestrian'
#0 label 'person' → 'pedestrian' in 3 boxes · 2/2 · finished (0.0s)
```

Запись в `classes.yaml` хранит прежнее имя в `old_names`, а метки в `dataset.csv` заменены на текущее:

```yaml
- api:
    id: 85
    number: 0
    name: pedestrian
    # techClass, isPeriodical, isCritical, threshold
  retired: false
  old_names:
  - person
  is_empty: false
```

Новый номер выглядит как `#11 + van` и получает `is_empty: false`. Номер, которого реестр больше не возвращает, выглядит как `#8 − coach (retired)`: его запись остаётся с `retired: true` и `is_empty: true`, поэтому bbox этого класса проверка отклонит как `forbidden_class`. Если они нужны, поставьте `is_empty: false`, и следующие `update` этот выбор сохранят. Если реестр вернёт номер, помеченный `retired: true`, `update` остановится до записи и попросит решить вручную; как, описано в [commands/dataset.md](commands/dataset.md#update).

## Проверка через CVAT

Проверка перед публикацией не пропускает в версию изображения с ошибками разметки — например, когда bbox выходит за границы изображения на 10 пикселей или больше, или когда метка не подходит ни одному классу из `classes.yaml`. Если bbox выходит за границы меньше чем на 10 пикселей, команда обрезает его сама. Файл `dataset.csv` черновика команда не меняет. Изображения с ошибками перечислены в `report.json` в `changes.quarantined_images`; сами по себе они публикацию не блокируют, и их можно отправить разметчикам в новой задаче CVAT.

### Что лежит в errors.csv

В `first-review/errors.csv` попадают только изображения с ошибками:

- bbox с меткой, которые лежат внутри кадра;
- строки с `issue_state` = `new` и текстом ошибки в `issue_text`.

Ошибка привязана к bbox, в котором она найдена, а если bbox выходит за кадр или не задан — ко всему кадру. Формат файла описан в [dataset-format.md](dataset-format.md#каталог-проверки-errorscsv). Если ошибок нет, в файле только заголовок и загружать нечего.

### Загрузить задачу в CVAT

Загрузите задачу в проект, который есть в `sources` датасета, например в `123`:

```bash
cveta2 upload -p 123 -d ./first-review/errors.csv --labels all \
  --name "defects review 1" --image-dir /data/cache-a/images --segment-size 20
```

- `--labels all` выбирает все изображения файла. У строки ошибки на весь кадр нет метки, поэтому без `all` изображение, у которого есть только такая строка, в задачу не попадёт.
- Из строк с меткой и полным bbox `upload` создаёт [shape](../GLOSSARY.md#cvat-annotations), а из строк с `issue_state` = `new` — issue CVAT в том же месте кадра.
- `upload` требует в CSV столбцы `image_name` и `instance_label`; в `errors.csv` они есть.
- Каждая метка выбранных изображений должна быть в проекте CVAT, иначе `upload` останавливается до создания задачи: `Метки из CSV не найдены в проекте …`. Если метки нет в `classes.yaml`, поправьте строку в `first/dataset.csv` и запустите проверку снова. Если класс есть в `classes.yaml`, но метки нет в проекте, укажите в `-p` другой проект из `sources` — тот, где есть все метки выбранных изображений.
- Изображения `upload` ищет по `image_name` в `--image-dir` и в [кэше изображений](../GLOSSARY.md#images-and-caches) проекта `123`. Изображения из проекта `456` и из CSV в S3 лежат в другом месте: укажите каталог, где они есть.
- `--segment-size` задаёт число кадров в одном job; без флага в job до 100 кадров.

Остальные флаги и восстановление после обрыва описаны в [commands/upload.md](commands/upload.md).

Если в файле есть строки с `issue_state` = `new`, команда печатает в stderr прогресс: `Загрузка результатов проверки в CVAT (defects review 1)`, `Поиск и загрузка изображений для проверки`, `Создание задачи CVAT и привязка изображений`, `Загрузка аннотаций в задачу CVAT 30`, `Создание замечаний в задаче CVAT 30`. В конце она печатает `Задача создана: id=30, …` и адрес задачи `URL: https://cvat.example/tasks/30`.

### Вернуть исправления в датасет

Разметчики исправляют bbox, закрывают issue и переводят job в state `completed`. Задача становится [завершённой](../GLOSSARY.md#fetch-and-partition), когда каждый её job стоит на stage `acceptance` со state `completed`, но переводить job на `acceptance` вручную не обязательно: следующий `dataset update` сам [примет готовую разметку](commands/fetch.md#принятие-готовой-разметки) задачи, все job которой в state `completed` на stage `annotation`. Когда разметчики закончили, соберите новый черновик.

Если вы ещё не публиковали `./first`, начните от него:

```bash
cveta2 dataset update --from-dir ./first --output ./second
```

У новой задачи самый большой ID в проекте, поэтому её разметка становится выбранной разметкой своих изображений (точное правило — в [commands/dataset.md](commands/dataset.md#update)). Split этих изображений команда берёт из `first/dataset.csv`.

Если вы уже опубликовали `./first`, начните от последней финализированной версии:

```bash
cveta2 dataset update Quality/Steel/defects --output ./second
```

Не используйте `--from-dir ./first` после публикации `./first`: `dataset publish` не меняет `snapshot.yaml` черновика, поэтому [expected parent](../GLOSSARY.md#managed-datasets) нового черновика будет пустым, и проверка остановится с сообщением `The latest finalized ClearML version differs from the draft's expected parent.`

Изображения на проверку не попали в опубликованную версию, поэтому в черновике, собранном из неё, их `split` пустой — назначьте его заново.

Задача в проекте, которого нет в `sources`, в `dataset update` не попадает.

Затем проверьте `./second` и опубликуйте его:

```bash
cveta2 dataset verify ./second --for-publish
cveta2 dataset publish ./second
```

## Если что-то пошло не так

### Незаполненный split

`dataset verify --for-publish` печатает `Pending split for: a.jpg, b.jpg` и завершается с ошибкой. Локальная проверка показывает причину `pending_split` одной строкой таблицы, с числом затронутых изображений и примером: `pending_split | 2 изображений | Assign a train, val or test split before publication. (строки (2,))`. Номер строки считается с заголовком: первая строка данных — строка 2.

Назначьте split этим изображениям в `dataset.csv` и повторите проверку.

### Ожидания по классам не выполнены

`dataset verify --for-publish` и `dataset publish` печатают `forbidden_class`, если в `dataset.csv` есть bbox класса с `is_empty: true`, и `missing_class`, если у класса с `is_empty: false` не осталось ни одного годного bbox. Удалите лишний bbox или поправьте `is_empty` в `classes.yaml`; разбор на примере — в разделе [«Смешанное изображение и два замечания»](#смешанное-изображение-и-два-замечания), остальные случаи — в [commands/dataset.md](commands/dataset.md#verify).

### Появилась новая финализированная версия

`dataset verify --for-publish` или `dataset publish` печатает `The latest finalized ClearML version differs from the draft's expected parent.`, если после выгрузки черновика в ClearML появилась другая версия.

Это же сообщение вы получите, если `dataset update --from-dir` собрал черновик из уже опубликованного каталога.

Соберите черновик от новой версии:

```bash
cveta2 dataset update Quality/Steel/defects --output ./next-2
```

Правки из прежнего черновика в новый не переносятся: внесите их заново и повторите проверку.

### Источники изменились после выгрузки

Если вы изменили `sources` в `dataset.yaml`, проверка печатает `Sources changed since fetch. Refresh the draft with cveta2 dataset update --from-dir /home/user/work/first.` Запустите эту команду с `--output`, например `cveta2 dataset update --from-dir ./first --output ./second`: без `--output` черновик окажется в `./defects`.

Локальная проверка в этом случае печатает `The ordered sources disagree between dataset.yaml and snapshot.yaml.`

### Публикация прервалась

Если связь с ClearML оборвалась во время публикации, в каталоге остаётся `.cveta2/publication-pending.json`. Ничего в каталоге не меняйте и повторите ту же команду:

```bash
cveta2 dataset publish ./first
```

Команда проверит уже созданную версию и не создаст вторую. Если ID версии не успел записаться, она остановится и попросит сверить версию в ClearML вручную. Все случаи разобраны в [commands/dataset.md](commands/dataset.md#publish).
