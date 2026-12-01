# Сценарии работы

Эта страница показывает, как команды cveta2 работают вместе с CSV-файлами: от выгрузки разметки до обучения, повторной разметки в CVAT и публикации ([Publication](../GLOSSARY.md#preparation-and-publication)) в ClearML. Каждый сценарий — последовательность команд с результатом каждого шага. Флаги и ошибки каждой команды описаны на её странице в `docs/commands/`.

Если датасет собирается из нескольких источников и публикуется версиями через `cveta2 dataset`, читайте [сценарии управляемого датасета](managed-workflow.md).

Перед первым сценарием подключите личную конфигурацию ([Personal configuration](../GLOSSARY.md#configuration)) к общей конфигурации ([Global configuration](../GLOSSARY.md#configuration)) командой `cveta2 setup`, см. [README](../README.md#первая-выгрузка). Если у вас остался личный файл прежней версии cveta2, начните со [сценария 5](#5-обновление-со-старой-версии-cveta2).

Команды пишут сообщения в stderr через журнал. Перед каждой строкой журнала стоят время, уровень и место в коде. В примерах ниже эта часть убрана.

## 1. Первая выгрузка и данные для обучения

Выполните полную выгрузку ([Full fetch](../GLOSSARY.md#fetch-and-partition)) в отдельный каталог:

```bash
cveta2 fetch -p "Retail shelves" -o output/
```

Команда пишет в `output/` четыре файла полной выгрузки ([Partition outputs](../GLOSSARY.md#fetch-and-partition)) и черновик `dataset.yaml` ([Dataset draft](../GLOSSARY.md#fetch-and-partition)). Для обучения нужен `output/dataset.csv`. Остальные три файла оставьте рядом для следующих обновлений. Столбцы файлов описаны в [dataset-format.md](dataset-format.md#файлы-полной-выгрузки).

Изображения команда сохраняет в общие каталоги кэша ([Shared cache folder](../GLOSSARY.md#images-and-caches)), а путь к файлу пишет в столбец `image_path`. Если часть изображений не найдена в S3, не скачалась до конца или не записалась на диск, команда всё равно завершается с кодом `0`. В конце она печатает число строк с пустым `image_path`. Что делать в этом случае, описано в [fetch.md](commands/fetch.md#частые-ошибки). Если S3 отказал в запросе, например нет доступа или соединения, команда останавливается с кодом `1`.

Команда `cveta2 s3-sync -p "Retail shelves"` копирует в общие каталоги кэша все объекты из хранилища проекта, а не только изображения задач. См. [s3-sync.md](commands/s3-sync.md).

1. Назначьте split ([Split](../GLOSSARY.md#merge-and-detection-formats)). `fetch` оставляет столбец `split` пустым. Все строки одного изображения должны попасть в один split, поэтому делите список изображений, а не строки. Скрипт ниже заполняет split только там, где он пуст, поэтому подходит и для сценариев 2 и 4:

   ```python
   # assign_split.py
   import sys

   import pandas as pd

   src, dst = sys.argv[1], sys.argv[2]
   df = pd.read_csv(src, dtype=str, keep_default_na=False)

   # Сначала переносим уже заданный split на остальные bbox того же изображения.
   assigned = df.loc[df["split"] != "", ["image_name", "split"]].drop_duplicates()
   conflicts = assigned.loc[assigned["image_name"].duplicated(), "image_name"]
   if not conflicts.empty:
       raise SystemExit(f"Проверьте split у изображений: {', '.join(conflicts.unique())}")
   split_of = assigned.set_index("image_name")["split"].to_dict()
   missing = df.loc[~df["image_name"].isin(split_of), "image_name"].drop_duplicates()
   images = missing.sample(frac=1.0, random_state=42).tolist()

   n_train = max(1, int(len(images) * 0.8))
   n_val = max(1, int(len(images) * 0.1))
   for i, name in enumerate(images):
       if i < n_train:
           split_of[name] = "train"
       elif i < n_train + n_val:
           split_of[name] = "val"
       else:
           split_of[name] = "test"

   df["split"] = df["image_name"].map(split_of)
   df.to_csv(dst, index=False)
   print(df.groupby("split")["image_name"].nunique())
   ```

   ```bash
   python assign_split.py output/dataset.csv output/dataset-split.csv
   ```

   Скрипт читает все ячейки как текст и меняет только столбец `split`. Он печатает число изображений в каждом split. Для выгрузки из 10 изображений вывод такой:

   ```text
   split
   test     1
   train    8
   val      1
   Name: image_name, dtype: int64
   ```

   Если новых изображений хотя бы два, и `train`, и `val` получат хотя бы по одному. Это важно для публикации: в `train` и в `val` должно быть хотя бы одно изображение, а в `train` — хотя бы один bbox. pandas ставится вместе с cveta2. Правила столбца `split` описаны в [dataset-format.md](dataset-format.md#split). Если у одного изображения в разных строках разные split, скрипт печатает `Проверьте split у изображений: <имена>` и не пишет файл.

   Проверьте CSV перед конвертацией:

   ```bash
   cveta2 verify output/dataset-split.csv
   ```

   ```text
   Проверка: 15 строк; допустимых 15, отклонённых 0.
   ```

   Код завершения `0`. Если команда нашла отклонённые строки ([Broken rows](../GLOSSARY.md#verification)) или структурную ошибку, она завершается с кодом `1`. Если файла нет или его нельзя прочитать, код завершения `2`. Правила проверки описаны в [verify.md](commands/verify.md#проверка-csv).

2. Конвертируйте в YOLO:

   ```bash
   cveta2 convert --to-yolo -d output/dataset-split.csv -o output/yolo --image-dir /home/user/data/images
   ```

   Команда печатает индексы классов ([Class index](../GLOSSARY.md#merge-and-detection-formats)) и итог:

   ```text
   Загружен output/dataset-split.csv: 15 строк
   Классов: 2, map: {'dent': 0, 'scratch': 1}
   Сплиты: ['test', 'train', 'val']
   Готово: 10 изображений, 13 боксов, 2 классов -> output/yolo
   ```

   В `output/yolo` появятся `dataset.yaml`, `images/<split>/` и `labels/<split>/`. Подставьте свой каталог изображений. Если в общей конфигурации заданы `cache_folders`, флаг `--image-dir` можно опустить: команда берёт файл из `image_path` и ищет изображения в общих каталогах кэша. Для COCO замените `--to-yolo` на `--to-coco`. Подробнее — [convert.md](commands/convert.md).

## 2. Обновление датасета

У вас есть прошлая выгрузка в `old/` (все четыре файла) и датасет с назначенным split `old/dataset-split.csv`. Аннотаторы завершили новые задачи (task).

1. Проверьте, есть ли что забирать:

   ```bash
   cveta2 whats-new -p "Retail shelves" -d old/dataset.csv
   ```

   Команда сравнивает проект с точкой отсчёта whats-new ([What's-new baseline](../GLOSSARY.md#fetch-and-partition)). Она ищет задачи со статусом CVAT `completed`, которых нет среди завершённых задач ([Completed task](../GLOSSARY.md#fetch-and-partition)) прошлой выгрузки. Каждую такую задачу она печатает строкой вида `id=15 shelves-batch-07 (updated ...)`. Если ничего нового нет, строка начинается с `Новых завершённых задач в проекте 'Retail shelves'`. Держите рядом с `dataset.csv` остальные три файла: иначе завершённые задачи из них команда покажет как новые. Подробнее — [whats-new.md](commands/whats-new.md).

2. Сделайте новую полную выгрузку в отдельный каталог:

   ```bash
   cveta2 fetch -p "Retail shelves" -o output/new/
   ```

   Аннотации неизменённых завершённых job ([Job](../GLOSSARY.md#cvat-annotations)) команда берёт из кэша аннотаций ([Annotation cache](../GLOSSARY.md#images-and-caches)), поэтому команда не скачивает их из CVAT заново.

3. Объедините старый датасет с новым:

   ```bash
   cveta2 merge --old old/dataset-split.csv --new output/new/dataset.csv \
     --deleted output/new/deleted.csv --in-progress output/new/in_progress.csv \
     -o merged.csv
   ```

   Изображение берётся целиком из одного файла. Если оно есть в обоих файлах, команда берёт его из `--new` ([Merge conflict](../GLOSSARY.md#merge-and-detection-formats)). Пустой split у такого изображения команда заполняет из старого файла. `fetch` оставляет split пустым, поэтому изображение остаётся в прежнем split. Если split в файле `--new` заполнен, команда оставляет значение из `--new`, см. [split при объединении](commands/merge.md#что-происходит-со-split). Изображения из `--deleted` команда убирает из обоих файлов. Изображения с переоткрытым удалением ([Reopened deletion](../GLOSSARY.md#fetch-and-partition)) из `--in-progress` она убирает только из `--old`. В конце команда печатает итог, например:

   ```text
   Результат слияния: только в old=8, только в new=2, конфликт→new=1, конфликт→old=0, удалено=1, снова в работе=0, итого строк=15
   ```

   Подробнее — [merge.md](commands/merge.md).

4. У новых изображений split пустой. Назначьте его тем же скриптом из сценария 1: он не меняет уже заполненный split.

   ```bash
   python assign_split.py merged.csv merged-split.csv
   cveta2 convert --to-yolo -d merged-split.csv -o output/yolo-v2 --image-dir /home/user/data/images
   ```

## 3. Цикл предразметки

Модель сделала предсказания в формате YOLO, а аннотаторы должны исправить их в CVAT.

1. Положите файлы предсказаний `.txt` в `output/predictions/`, по одному на изображение. Имя файла без `.txt` совпадает с именем изображения без расширения, например `shelf_0011.txt` и `shelf_0011.jpg`. Опишите классы в `names.yaml`:

   ```yaml
   names:
     0: scratch
     1: dent
   ```

   Имена классов должны совпадать с метками проекта ([Project label](../GLOSSARY.md#cvat-annotations)). Список меток показывает `cveta2 labels -p "Retail shelves" --list`.

2. Переведите предсказания в CSV:

   ```bash
   cveta2 convert --from-yolo -i output/predictions -o output/predictions.csv \
     --names-file names.yaml --image-dir /home/user/data/images
   ```

   Укажите каталог, в котором лежат изображения с именами файлов предсказаний. По заголовку изображения команда узнаёт его размер и переводит координаты bbox в пиксели. Пустой файл предсказаний команда пропускает: такое изображение не попадёт в CSV. Подробнее — [convert.md](commands/convert.md#--from-yolo).

3. Создайте задачу в CVAT:

   ```bash
   cveta2 upload -p "Retail shelves" -d output/predictions.csv --labels all \
     --name "shelves-preannot-01" --image-dir /home/user/data/images
   ```

   Команда загружает в S3 изображения, которых там нет, создаёт задачу и переносит bbox. Затем она печатает строку `Задача создана: id=30, имя='shelves-preannot-01', ...`. Каждый успешный запуск создаёт новую задачу: не запускайте команду второй раз. Если загрузка оборвалась, повторите ту же команду с `--resume`. См. [upload.md](commands/upload.md).

4. Аннотаторы исправляют разметку в CVAT и завершают задачу: все job на stage `acceptance` со state `completed`. Чтобы сделать это без интерфейса CVAT, выполните:

   ```bash
   cveta2 task status -p "Retail shelves" -t 30 --stage acceptance --state completed
   ```

5. Выгрузите исправленную задачу:

   ```bash
   cveta2 fetch-task -p "Retail shelves" -t 30 -o output/reviewed/
   ```

   Выгрузка задач ([Task fetch](../GLOSSARY.md#fetch-and-partition)) пишет `dataset.csv` и `deleted.csv`. Завершённая задача попадёт и в следующую полную выгрузку проекта, как любая другая.

6. Уберите то, что не должно попасть в датасет.

   - Неудачное изображение пометьте удалённым. Все фигуры ([Shape](../GLOSSARY.md#cvat-annotations)) лишней метки удалите из задачи, метка в проекте останется:

     ```bash
     cveta2 task mark-deleted -p "Retail shelves" -t 30 --image shelf_0011.jpg
     cveta2 task drop-label -p "Retail shelves" -t 30 --label dent --yes
     ```

   - Задачу, которую нужно оставить в CVAT, но не выгружать, добавьте в список игнорируемых задач ([Ignore list](../GLOSSARY.md#fetch-and-partition)):

     ```bash
     cveta2 ignore -p "Retail shelves" --add 30 -d "предразметка, не проверена"
     cveta2 ignore --list
     ```

     Список хранится в общей конфигурации, поэтому проект должен быть в ней описан. Иначе команда печатает `Unknown shared projects: ['Retail shelves']` и не сохраняет список. См. [ignore.md](commands/ignore.md).

   - Ненужную задачу удалите. Удаление нельзя отменить:

     ```bash
     cveta2 task delete -p "Retail shelves" -t 30 --yes
     cveta2 ignore -p "Retail shelves" --remove 30
     ```

     Вторая команда нужна, только если задача была в списке игнорируемых задач.

## 4. Публикация в ClearML

Подготовка каталога ([Bundle preparation](../GLOSSARY.md#preparation-and-publication)) превращает полную выгрузку в подготовленный датасет ([Prepared bundle](../GLOSSARY.md#preparation-and-publication)). Затем `upload-dataset` публикует его как новую версию в ClearML. `verify` заполняет пустой split изображений, уже опубликованных в родительском датасете ([Parent dataset](../GLOSSARY.md#preparation-and-publication)), значением из родителя по имени изображения.

Схема показывает, что читает и пишет каждый шаг и где вы правите файлы.

```mermaid
flowchart TD
    G["Общий файл:<br/>настройки публикации проекта"] --> F["cveta2 fetch"]
    C["CVAT и S3"] --> F
    F --> O["out/fetch:<br/>четыре CSV и черновик dataset.yaml"]
    F --> I["Изображения<br/>в общих каталогах кэша"]
    O -- "вы можете поправить черновик dataset.yaml" --> V["cveta2 verify out/fetch"]
    P["ClearML:<br/>родительский датасет"] --> V
    A["API классов"] --> V
    I --> V
    V --> B["out/fetch-prepared:<br/>dataset.csv, dataset.yaml, tasks.yaml,<br/>sources.tar.gz, broken-images.csv, report.json"]
    B -- "вы заполняете split и правите файлы" --> U["cveta2 upload-dataset out/fetch-prepared"]
    P --> U
    A --> U
    I --> U
    U --> N["Новая версия в ClearML:<br/>dataset.csv, dataset.yaml, tasks.yaml, sources.tar.gz"]
```

1. Попросите того, кто ведёт общий файл, добавить настройки публикации ([Publication settings](../GLOSSARY.md#configuration)) в описание проекта ([Project definition](../GLOSSARY.md#configuration)). Например, блок `publication` в `projects.shelves`:

   ```yaml
   publication:
     clearml:
       project: Quality/Steel
       dataset: defects
     api_url: https://registry.example/classes
   ```

   Если блока нет, передайте значения флагами `verify` или заполните черновик `dataset.yaml`. Все ключи блока описаны в [руководстве по конфигурации](configuration.md#ключи-общего-файла).

2. Сделайте полную выгрузку:

   ```bash
   cveta2 fetch -p "Retail shelves" -o out/fetch
   ```

   Рядом с четырьмя CSV появится черновик `dataset.yaml`. В нём назначение в ClearML, API классов и исключённые классы ([Empty class](../GLOSSARY.md#classes)) из настроек публикации проекта, а также корни изображений. Если чего-то не хватает, `fetch` печатает предупреждение и подсказку, но завершается с кодом `0`. Черновик `dataset.yaml` можно поправить. Подробнее — [fetch.md](commands/fetch.md).

3. Подготовьте датасет:

   ```bash
   cveta2 verify out/fetch
   ```

   Команда читает черновик `dataset.yaml` и ищет родительский датасет в ClearML. Она сверяет классы с API классов и проверяет каждое изображение. Затем она пишет подготовленный датасет в `out/fetch-prepared`. Если этот каталог уже есть, она берёт `out/fetch-prepared-2`, затем `-3` и так далее. Отклонённые строки не попадают в `dataset.csv`. Все строки изображений с отклонёнными строками команда пишет в `broken-images.csv`. Последние строки вывода:

   ```text
   Набор подготовлен: /home/user/out/fetch-prepared
   Перед публикацией: заполните split у <N> изображений в /home/user/out/fetch-prepared/dataset.csv
   Затем: cveta2 upload-dataset /home/user/out/fetch-prepared
   ```

   Код завершения `0`. Если есть блокирующие условия ([Blocker](../GLOSSARY.md#verification)), команда печатает их, строку `Набор не подготовлен; отчёт: <каталог>/report.json` и завершается с кодом `1`. Пример блокирующего условия: у неисключённого класса нет ни одного bbox. Каталог с `report.json` при этом остаётся, поэтому следующий запуск выберет `out/fetch-prepared-2`. В шагах 4 и 5 используйте каталог из строки `Набор подготовлен:`. Если команда не может прочитать файлы или получить ответ ClearML или API классов, она печатает `Ошибка проверки: ` с причиной и завершается с кодом `2`. Флаги и правила описаны в [verify.md](commands/verify.md#подготовка-каталога), состав каталога — в [dataset-format.md](dataset-format.md#подготовленный-датасет).

4. Заполните оставшиеся пустые `split` в `out/fetch-prepared/dataset.csv`. У изображений из родителя `verify` уже заполнил split. Скрипт из сценария 1 заполняет только пустые ячейки и может писать в тот же файл:

   ```bash
   python assign_split.py out/fetch-prepared/dataset.csv out/fetch-prepared/dataset.csv
   ```

   Просмотрите `report.json`, `broken-images.csv` и `dataset.yaml`. Файлы каталога можно править: `upload-dataset` проверяет их такими, какие они есть.

5. Опубликуйте:

   ```bash
   cveta2 upload-dataset out/fetch-prepared
   ```

   Команда заново проверяет файлы каталога и загружает в ClearML новую версию из четырёх файлов. В конце она печатает `Опубликован датасет <ID>, версия <версия>.`. Если ClearML не вернул номер версии, вместо него печатается `назначена сервером`. После публикации команда записывает в каталог `publication.json` с ID и версией нового датасета. Если вы изменили split изображения, уже опубликованного в родителе, публикация останавливается с кодом `2`. Флаг `--force-resplit` разрешает это явно. В cveta2 нет команды, которая удаляет опубликованную версию. См. [upload-dataset.md](commands/upload-dataset.md).

## 5. Обновление со старой версии cveta2

Личный файл прежней версии cveta2 хранил адрес CVAT, личные пути кэша и другие настройки. Текущая версия берёт адрес CVAT, организацию по умолчанию и общие каталоги кэша только из общего файла. В личном файле остаются версия формата, путь к общему файлу, логин и пароль.

1. Узнайте, что файл нужно обновить. Команды, которым нужна конфигурация, кроме `setup` и `doctor`, останавливаются с кодом `1`:

   ```text
   Personal configuration needs an upgrade. Run cveta2 setup.
   ```

   Команды и функции Python не меняют такой файл.

2. Подготовьтесь. Попросите путь к общему файлу у того, кто его ведёт. Подключите диски с общими каталогами кэша: мастеру нужен хотя бы один каталог из `cache_folders`, доступный для записи, чтения и удаления файлов. Что ещё нужно, описано в [cveta2 setup](commands/setup.md#что-нужно-перед-запуском).

3. Запустите мастер в терминале:

   ```bash
   cveta2 setup
   ```

   Мастер предлагает путь к общему файлу из `CVETA2_GLOBAL_CONFIG` или из старого личного файла. Он показывает адрес CVAT, организацию и общие каталоги кэша. Если сохранённый адрес CVAT отличается от выбранного, мастер просит новые логин и пароль. Иначе он спрашивает, можно ли взять сохранённые логин и пароль. Этот вопрос он задаёт, только если они есть. Правила описаны в разделе [Перенос сохранённых логина и пароля](commands/setup.md#перенос-сохранённых-логина-и-пароля). Перед сохранением мастер перечисляет удаляемые разделы и спрашивает подтверждение. Затем он проверяет вход в CVAT и каждый общий каталог кэша.

   Мастер записывает новый личный файл. Исходный файл он сохраняет в резервную копию рядом, обычно `config.yaml.pre-migration.bak`, с правами `0600`. Личные пути кэша, `sync_roots`, `ignore` и другие старые разделы мастер не переносит. Корень синхронизации ([Sync root](../GLOSSARY.md#images-and-caches)) и список игнорируемых задач теперь хранятся в описании проекта в общем файле. Подробнее — [Обновление личного файла прежней версии](commands/setup.md#обновление-личного-файла-прежней-версии).

4. Проверьте конфигурацию:

   ```bash
   cveta2 doctor
   ```

   До обновления команда завершается с кодом `1`. В выводе есть строки:

   ```text
   doctor: обязательная проверка конфигурации недоступна: Personal configuration needs an upgrade. Run cveta2 setup.
   doctor: обязательные проверки не пройдены
   ```

   После обновления обязательная проверка проходит, команда завершается с кодом `0`:

   ```text
   doctor: checking configuration …
   Config file: /home/user/.config/cveta2/config.yaml
   cache_folders: /data/cache-a — OK
   Config: OK
   doctor: обязательные проверки пройдены
   ```

   В обоих случаях между проверкой конфигурации и последней строкой команда печатает необязательные проверки AWS, ClearML и прав кэша. К CVAT `doctor` не подключается: вход проверил мастер. См. [doctor.md](commands/doctor.md).

5. Сделайте первую выгрузку:

   ```bash
   cveta2 fetch -p "Retail shelves" -o output/
   ```

   Изображения команда сохраняет в общие каталоги кэша. Изображения из старого личного каталога кэша она не использует.

Если нужен прежний файл, восстановите его из резервной копии. Шаги описаны в разделе [Резервная копия и восстановление](commands/setup.md#резервная-копия-и-восстановление). Копия содержит прежний файл целиком, вместе с сохранёнными логином и паролем: храните её так же, как личный файл. Восстановленный файл снова имеет прежний формат. Текущая версия cveta2 снова остановится с сообщением `Personal configuration needs an upgrade. Run cveta2 setup.`. После этого мастер можно запустить ещё раз.
