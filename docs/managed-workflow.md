# Управляемый датасет: от первой версии до следующей

Этот сценарий показывает полный цикл управляемого датасета ([Managed dataset](../GLOSSARY.md#managed-datasets)). Вы собираете разметку из двух проектов CVAT и одного CSV в S3, назначаете split, проверяете и публикуете версию в ClearML. Затем вы скачиваете версию, проверяете её без сети и готовите следующую. Ошибки разметки вы отправляете разметчикам через задачу CVAT.

Подробное поведение каждой команды описано в [commands/dataset.md](commands/dataset.md). Файлы управляемого датасета описаны в [dataset-format.md](dataset-format.md#управляемый-датасет).

В примерах:

- проекты CVAT `123` и `456`;
- CSV в S3 `s3://example-bucket/annotations/extra.csv`;
- проект ClearML `Quality/Steel`, датасет `defects`;
- реестр классов ([Class registry](../GLOSSARY.md#classes)) `https://registry.example/classes`;
- классы `scratch`, `dent`, `rust`.

Схема показывает весь цикл и путь исправления ошибок через CVAT.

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

Создайте черновик управляемого датасета ([Managed draft](../GLOSSARY.md#managed-datasets)) в новом каталоге `./first`:

```bash
cveta2 dataset init ./first --clearml-project Quality/Steel --dataset-name defects \
  --api-url https://registry.example/classes \
  --source cvat:123 --source cvat:456 \
  --source s3://example-bucket/annotations/extra.csv
```

Порядок флагов `--source` важен: это порядок источников ([Source order](../GLOSSARY.md#managed-datasets)). Каталог `./first` не должен существовать. В конце команда печатает:

```text
Черновик готов: /home/user/work/first
```

Добавьте `--raw` и `--save-tasks`, если вам нужны `extended/raw.csv.tar.gz` и архивы отдельных задач.

### Посмотреть файлы

Откройте файлы черновика:

- `first/dataset.csv` — разметка датасета. Все строки одного изображения взяты из одной выбранной разметки ([Image winner](../GLOSSARY.md#managed-datasets)). Как она выбирается, описано в [commands/dataset.md](commands/dataset.md#init). Столбец `split` пустой.
- `first/tasks.yaml` — снимок источников ([Fetch snapshot](../GLOSSARY.md#managed-datasets)). В нём видны задачи проектов, их `status`, stage и state каждого job. Поле `outcome` показывает, прочитана ли задача.
- `first/extended/` — расширенные таблицы ([Extended tables](../GLOSSARY.md#managed-datasets)). В `in_progress.csv.tar.gz` лежат строки в работе ([In progress](../GLOSSARY.md#fetch-and-partition)). В `obsolete.csv.tar.gz` — устаревшие аннотации ([Obsolete](../GLOSSARY.md#fetch-and-partition)).
- `first/dataset.yaml` — источники и назначение в ClearML.

Чтобы новые версии хранились не в хранилище ClearML по умолчанию, добавьте в `first/dataset.yaml` ключ `output_uri`:

```yaml
clearml:
  project: Quality/Steel
  dataset: defects
  output_uri: s3://example-bucket/.clearml
```

Тогда первая строка вывода `dataset verify --for-publish` показывает этот адрес вместо `хранилище по умолчанию в ClearML`.

### Назначить split

Назначьте split каждому изображению. Нужны хотя бы одно изображение `val` и хотя бы один bbox в `train`. Например, так:

```python
import pandas as pd

rows = pd.read_csv("first/dataset.csv", dtype=str, keep_default_na=False)
splits = {"a.jpg": "train", "b.jpg": "train", "c.jpg": "val", "d.jpg": "test"}
rows["split"] = rows["image_name"].map(splits).fillna("")
print(rows.loc[rows["split"] == "", "image_name"].unique())
rows.to_csv("first/dataset.csv", index=False)
```

`dtype=str` и `keep_default_na=False` сохраняют остальные ячейки без изменений. Последний `print` показывает изображения с незаполненным split ([Pending split](../GLOSSARY.md#preparation-and-publication)).

### Проверить перед публикацией

Выполните проверку перед публикацией:

```bash
cveta2 dataset verify ./first --for-publish
```

Команда запрашивает реестр классов и ClearML и читает изображения. Результат она пишет в каталог проверки ([Review directory](../GLOSSARY.md#managed-datasets)) `./first-review`. Другой каталог задайте флагом `--output`. Вывод готового черновика (строки хода работы опущены):

```text
ClearML Quality/Steel/defects · хранилище по умолчанию в ClearML
Добавлены изображения (4): a.jpg, b.jpg, c.jpg, d.jpg
Удалены изображения (0): —
Изменены split (0): —
Автоисправлений — 0, изображений на проверку — 0.
Отчёт: /home/user/work/first-review/report.json
CSV для проверки: /home/user/work/first-review/errors.csv
Предпросмотр: /home/user/work/first-review/preview
cveta2 dataset publish /home/user/work/first
```

Если есть блокирующие условия ([Blocker](../GLOSSARY.md#verification)), команда печатает их и завершается с ошибкой. Исправьте `first/dataset.csv` и повторите ту же команду. Каталог проверки заменяется целиком.

Если в отчёте есть изображения на проверку, отправьте их разметчикам. Это описано в разделе [Проверка через CVAT](#проверка-через-cvat).

`dataset verify ./first` без `--for-publish` — локальная проверка ([Local check](../GLOSSARY.md#managed-datasets)). В черновике после `dataset init` нет зафиксированных классов ([Frozen classes](../GLOSSARY.md#managed-datasets)). Поэтому для такого черновика она всегда печатает `dataset.yaml: frozen classes are missing. Run dataset verify --for-publish.` и завершается с ошибкой. Локальная проверка нужна для рабочей копии ([Working copy](../GLOSSARY.md#managed-datasets)) и для предпросмотра публикации ([Publication preview](../GLOSSARY.md#managed-datasets)) `first-review/preview`.

### Опубликовать

```bash
cveta2 dataset publish ./first
```

Команда заново проверяет текущие файлы `./first` и создаёт версию в ClearML. Она не читает `first-review/preview`. `report.json`, `errors.csv` и `publication.json` команда пишет в `./first`. После успеха она печатает:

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

Локальная проверка не обращается к сети. Скопируйте весь каталог на другую машину, вместе с `extended/`, и проверьте его там:

```bash
cp -r ./published /home/user/offline/defects
cveta2 dataset verify /home/user/offline/defects
```

```text
Локальная проверка /home/user/offline/defects завершена. Строк — 4, архивов — 3.
```

Если файл или архив отсутствует или повреждён, команда называет его и завершается с ошибкой. Чтобы смотреть сами изображения, нужен доступ к их хранилищу.

Расширенную таблицу pandas читает без распаковки:

```python
import pandas as pd

obsolete = pd.read_csv("/home/user/offline/defects/extended/obsolete.csv.tar.gz")
print(obsolete[["image_name", "instance_label", "task_id"]])
```

## Следующая версия

Соберите черновик следующей версии от последней финализированной версии:

```bash
cveta2 dataset update Quality/Steel/defects --output ./next
```

Если рабочая копия уже скачана, начните от неё: `cveta2 dataset update --from-dir ./published --output ./next`. Входной каталог команда не меняет. Что `dataset update` берёт из прежней версии, а что читает заново, описано в [commands/dataset.md](commands/dataset.md#update).

Проверьте новый черновик:

- Новым изображениям split назначаете вы. Изображения, которые уже имели split, получают его из известных split ([Known splits](../GLOSSARY.md#managed-datasets)).
- Если реестр классов изменился, команда печатает изменения в строке хода работы `Снимок источников`.

Найдите строки без split:

```python
import pandas as pd

rows = pd.read_csv("next/dataset.csv", dtype=str, keep_default_na=False)
print(rows.loc[rows["split"] == "", "image_name"].unique())
```

Назначьте им split так же, как в первой версии. Затем проверьте и опубликуйте:

```bash
cveta2 dataset verify ./next --for-publish
cveta2 dataset publish ./next
```

В выводе проверки смотрите строки `Добавлены изображения`, `Удалены изображения` и `Изменены split`. Если реестр классов изменился после выгрузки черновика, проверка печатает строки `Реестр классов · …`. Если вы меняете split опубликованного изображения, добавьте `--force-resplit` к обеим командам.

## Проверка через CVAT

Проверка перед публикацией не включает в публикацию изображения с ошибками разметки. Пример такой ошибки: bbox выходит за границы изображения на 10 пикселей или больше. Другой пример: метки нет в реестре классов. Если bbox выходит за границы меньше чем на 10 пикселей, команда сама обрезает его. Файл `dataset.csv` черновика команда не меняет. Такие изображения перечислены в `report.json` в `changes.quarantined_images`. Сами по себе они не блокируют публикацию. Их можно отправить разметчикам в новой задаче CVAT.

### Что лежит в errors.csv

`first-review/errors.csv` — CSV для проверки ([Review CSV](../GLOSSARY.md#managed-datasets)). В нём только изображения с ошибками:

- bbox с меткой, которые лежат внутри кадра;
- строки с `issue_state` = `new` и текстом ошибки в `issue_text`.

Ошибка стоит на ошибочном bbox. Если bbox выходит за кадр или не задан, ошибка покрывает весь кадр. Формат файла описан в [dataset-format.md](dataset-format.md#каталог-проверки-errorscsv). Если ошибок нет, в файле только заголовок, и загружать нечего.

### Загрузить задачу в CVAT

Загрузите задачу в проект, который есть в `sources` датасета, например в `123`:

```bash
cveta2 upload -p 123 -d ./first-review/errors.csv --labels all \
  --name "defects review 1" --image-dir /data/cache-a/images --segment-size 20
```

- `--labels all` выбирает все изображения файла. Строка ошибки на весь кадр не имеет метки. Без `all` изображение, у которого есть только такая строка, в задачу не попадёт.
- `upload` создаёт фигуры ([Shape](../GLOSSARY.md#cvat-annotations)) из строк с меткой и полным bbox. Из строк с `issue_state` = `new` он создаёт issue CVAT в том же месте кадра.
- `upload` требует в CSV столбцы `image_name` и `instance_label`. В `errors.csv` они есть.
- Каждая метка выбранных изображений должна быть в проекте CVAT. Иначе `upload` останавливается до создания задачи: `Метки из CSV не найдены в проекте …`. Если метки нет в реестре классов, исправьте строку в `first/dataset.csv` и повторите проверку. Если метка есть в реестре, но нет в проекте, укажите в `-p` другой проект из `sources`. В этом проекте должны быть все метки выбранных изображений.
- `upload` ищет изображения по `image_name` в `--image-dir` и в кэше изображений ([Image cache](../GLOSSARY.md#images-and-caches)) проекта `123`. Изображения из проекта `456` и из CSV в S3 лежат в другом месте: укажите каталог, где они есть.
- `--segment-size` задаёт число кадров в одном job. Без флага job содержит до 100 кадров.

Остальные флаги и восстановление после обрыва описаны в [commands/upload.md](commands/upload.md).

Если в файле есть строки с `issue_state` = `new`, команда печатает ход работы в stderr: `Загрузка результатов проверки в CVAT (defects review 1)`, `Поиск и загрузка изображений для проверки`, `Создание задачи CVAT и привязка изображений`, `Загрузка аннотаций в задачу CVAT 30`, `Создание замечаний в задаче CVAT 30`. В конце она печатает сообщение `Задача создана: id=30, …` и адрес задачи `URL: https://cvat.example/tasks/30`.

### Вернуть исправления в датасет

Разметчики исправляют bbox и закрывают issue. Задача становится завершённой ([Completed task](../GLOSSARY.md#fetch-and-partition)), когда каждый её job стоит на stage `acceptance` со state `completed`. После этого соберите новый черновик.

Если вы ещё не публиковали `./first`, начните от него:

```bash
cveta2 dataset update --from-dir ./first --output ./second
```

У новой задачи самый большой ID в проекте. Поэтому её разметка становится выбранной разметкой своих изображений. Точное правило описано в [commands/dataset.md](commands/dataset.md#update). Split этих изображений команда берёт из `first/dataset.csv`.

Если вы уже опубликовали `./first`, начните от последней финализированной версии:

```bash
cveta2 dataset update Quality/Steel/defects --output ./second
```

Не используйте `--from-dir ./first` после публикации `./first`. `dataset publish` не меняет `tasks.yaml` черновика. Поэтому в новом черновике ожидаемая родительская версия ([Expected parent](../GLOSSARY.md#managed-datasets)) пустая, и проверка остановится с сообщением `The latest finalized ClearML version differs from the draft's expected parent.`

Изображения на проверку не попали в опубликованную версию. Поэтому в черновике, который собран из опубликованной версии, их `split` пустой. Назначьте его заново.

Задача в проекте, которого нет в `sources`, в `dataset update` не попадает.

Затем проверьте `./second` и опубликуйте его:

```bash
cveta2 dataset verify ./second --for-publish
cveta2 dataset publish ./second
```

## Если что-то пошло не так

### Незаполненный split

`dataset verify --for-publish` печатает `Pending split for: a.jpg, b.jpg` и завершается с ошибкой. Локальная проверка сообщает о каждой строке: `pending_split (строка 2): Assign a train, val or test split before publication.` Номер строки считается с заголовком: первая строка данных — строка 2.

Назначьте split этим изображениям в `dataset.csv` и повторите проверку.

### Зафиксированные классы расходятся с реестром

`dataset verify --for-publish` печатает `dataset.yaml classes does not match the registry and cleaned annotation rows.` Блок `classes` в `dataset.yaml` не совпадает с реестром классов или с очищенным `dataset.csv`. Например, в реестре переименовали класс, или вы удалили все bbox класса.

Блок `classes` есть в рабочей копии после `dataset get`. В черновике после `dataset init` его нет.

Сравните номер и имя каждого класса с реестром. Проверьте `is_empty`: `true` ставится, только если в очищенном `dataset.csv` нет bbox этого класса. Проще удалить блок `classes` целиком: проверка построит его заново. Опубликованная версия в ClearML при этом не меняется.

### Появилась новая финализированная версия

`dataset verify --for-publish` или `dataset publish` печатает `The latest finalized ClearML version differs from the draft's expected parent.` В ClearML появилась другая версия после того, как вы выгрузили черновик.

Это же сообщение вы получите, если `dataset update --from-dir` собрал черновик из уже опубликованного каталога.

Соберите черновик от новой версии:

```bash
cveta2 dataset update Quality/Steel/defects --output ./next-2
```

Правки из прежнего черновика в новый не переносятся. Внесите их заново и повторите проверку.

### Источники изменились после выгрузки

Если вы изменили `sources` в `dataset.yaml`, проверка печатает `Sources changed since fetch. Refresh the draft with cveta2 dataset update --from-dir /home/user/work/first.` Выполните эту команду с флагом `--output`, например `cveta2 dataset update --from-dir ./first --output ./second`. Без `--output` команда пишет черновик в `./defects`.

Локальная проверка в этом случае печатает `The ordered sources disagree between dataset.yaml and tasks.yaml.`

### Публикация прервалась

Если связь с ClearML оборвалась во время публикации, в каталоге остаётся запись о незавершённой публикации ([Pending publication record](../GLOSSARY.md#managed-datasets)) `.cveta2/publication-pending.json`. Не меняйте файлы каталога. Повторите ту же команду:

```bash
cveta2 dataset publish ./first
```

Команда проверит уже созданную версию и не создаст вторую. Если ID версии не успел записаться, команда останавливается и просит сверить версию в ClearML вручную. Все случаи описаны в [commands/dataset.md](commands/dataset.md#publish).
