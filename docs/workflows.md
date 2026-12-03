# Сценарии работы

Здесь собраны сценарии, в которых команды cveta2 работают вместе с CSV-файлами: от выгрузки разметки до обучения, повторной разметки в CVAT и [публикации](../GLOSSARY.md#preparation-and-publication) в ClearML. Каждый сценарий — последовательность команд с результатом каждого шага, а флаги и ошибки команд описаны на их страницах в `docs/commands/`.

Если датасет собирается из нескольких источников и публикуется версиями через `cveta2 dataset`, читайте [сценарии управляемого датасета](managed-workflow.md).

Перед первым сценарием подключите [личную конфигурацию](../GLOSSARY.md#configuration) к [общей конфигурации](../GLOSSARY.md#configuration) командой `cveta2 setup`, см. [README](../README.md#первая-выгрузка). Если у вас остался личный файл прежней версии cveta2, начните со [сценария 5](#5-обновление-со-старой-версии-cveta2).

Команды пишут сообщения в stderr через журнал. Перед каждой строкой журнала стоят время, уровень и место в коде; в примерах ниже эта часть убрана.

## 1. Первая выгрузка и данные для обучения

Сделайте [полную выгрузку](../GLOSSARY.md#fetch-and-partition) в отдельный каталог:

```bash
cveta2 fetch -p "Retail shelves" -o output/
```

В `output/` появятся четыре [файла полной выгрузки](../GLOSSARY.md#fetch-and-partition) и [черновик `dataset.yaml`](../GLOSSARY.md#fetch-and-partition). Для обучения нужен `output/dataset.csv`, остальные три файла оставьте рядом для следующих обновлений. Столбцы файлов описаны в [dataset-format.md](dataset-format.md#файлы-полной-выгрузки).

Изображения команда сохраняет в [общие каталоги кэша](../GLOSSARY.md#images-and-caches), а путь к файлу пишет в столбец `image_path`. Если часть изображений не нашлась в S3, не скачалась до конца или не записалась на диск, команда всё равно завершается с кодом `0`. В конце она печатает число строк с пустым `image_path`; что делать в этом случае, описано в [fetch.md](commands/fetch.md#частые-ошибки). А если S3 отказал в запросе (например, нет доступа или соединения), команда останавливается с кодом `1`.

`cveta2 s3-sync -p "Retail shelves"` копирует в общие каталоги кэша все объекты из cloud storage проекта, а не только изображения задач, см. [s3-sync.md](commands/s3-sync.md).

1. Назначьте [split](../GLOSSARY.md#merge-and-detection-formats): `fetch` оставляет столбец `split` пустым. Все строки одного изображения должны попасть в один split, поэтому делите список изображений, а не строки. Скрипт ниже заполняет split только там, где он пуст, так что подойдёт и для сценариев 2 и 4:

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

   Скрипт читает все ячейки как текст, меняет только столбец `split` и печатает число изображений в каждом split. Для выгрузки из 10 изображений вывод такой:

   ```text
   split
   test     1
   train    8
   val      1
   Name: image_name, dtype: int64
   ```

   Если новых изображений хотя бы два, и `train`, и `val` получат хотя бы по одному. Для публикации это важно: в `train` и в `val` должно быть хотя бы одно изображение, а в `train` — ещё и хотя бы один bbox. Если у одного изображения в разных строках разные split, скрипт печатает `Проверьте split у изображений: <имена>` и не пишет файл. pandas ставится вместе с cveta2. Правила столбца `split` описаны в [dataset-format.md](dataset-format.md#split).

   Проверьте CSV перед конвертацией:

   ```bash
   cveta2 verify output/dataset-split.csv
   ```

   ```text
   Проверка: 15 строк; допустимых 15, отклонённых 0.
   ```

   Код завершения `0`. Если нашлись [отклонённые строки](../GLOSSARY.md#verification) или структурная ошибка, команда завершается с кодом `1`, а если файла нет или его нельзя прочитать — с кодом `2`. Правила проверки описаны в [verify.md](commands/verify.md#проверка-csv).

2. Конвертируйте в YOLO:

   ```bash
   cveta2 convert --to-yolo -d output/dataset-split.csv -o output/yolo --image-dir /home/user/data/images
   ```

   Команда печатает [индексы классов](../GLOSSARY.md#merge-and-detection-formats) и итог:

   ```text
   Загружен output/dataset-split.csv: 15 строк
   Классов: 2, map: {'dent': 0, 'scratch': 1}
   Сплиты: ['test', 'train', 'val']
   Готово: 10 изображений, 13 боксов, 2 классов -> output/yolo
   ```

   В `output/yolo` появятся `dataset.yaml`, `images/<split>/` и `labels/<split>/`. Каталог изображений подставьте свой. Если в общей конфигурации заданы `cache_folders`, флаг `--image-dir` можно не указывать: команда берёт файл из `image_path` и ищет изображения в общих каталогах кэша. Для COCO замените `--to-yolo` на `--to-coco`, подробнее — в [convert.md](commands/convert.md).

## 2. Обновление датасета

У вас есть прошлая выгрузка в `old/` (все четыре файла) и датасет с назначенным split `old/dataset-split.csv`. Разметчики завершили новые задачи.

1. Проверьте, есть ли что забирать:

   ```bash
   cveta2 whats-new -p "Retail shelves" -d old/dataset.csv
   ```

   Команда сравнивает проект с [baseline](../GLOSSARY.md#fetch-and-partition): ищет задачи со статусом CVAT `completed`, которых нет среди [завершённых задач](../GLOSSARY.md#fetch-and-partition) прошлой выгрузки, и печатает каждую строкой вида `id=15 shelves-batch-07 (updated ...)`. Если ничего нового нет, строка начинается с `Новых завершённых задач в проекте 'Retail shelves'`. Держите рядом с `dataset.csv` остальные три файла, иначе завершённые задачи из них команда покажет как новые. Задач, которые разметчики закончили, но оставили на stage `annotation`, в списке нет, хотя `fetch` на следующем шаге [примет их готовую разметку](commands/fetch.md#принятие-готовой-разметки) и выгрузит их как завершённые. Подробнее — в [whats-new.md](commands/whats-new.md).

2. Сделайте новую полную выгрузку в отдельный каталог:

   ```bash
   cveta2 fetch -p "Retail shelves" -o output/new/
   ```

   Аннотации неизменённых завершённых [job](../GLOSSARY.md#cvat-annotations) берутся из [кэша аннотаций](../GLOSSARY.md#images-and-caches), а не скачиваются из CVAT заново.

3. Объедините старый датасет с новым:

   ```bash
   cveta2 merge --old old/dataset-split.csv --new output/new/dataset.csv \
     --deleted output/new/deleted.csv --in-progress output/new/in_progress.csv \
     -o merged.csv
   ```

   Изображение берётся целиком из одного файла. Если оно есть в обоих, это [конфликт при объединении](../GLOSSARY.md#merge-and-detection-formats): команда берёт изображение из `--new`, а его пустой split заполняет из старого файла. `fetch` оставляет split пустым, поэтому изображение остаётся в прежнем split; если же split в файле `--new` заполнен, команда оставляет значение из `--new`, см. [split при объединении](commands/merge.md#что-происходит-со-split). Изображения из `--deleted` команда убирает из обоих файлов, а изображения с [переоткрытым удалением](../GLOSSARY.md#fetch-and-partition) из `--in-progress` — только из `--old`. В конце печатается итог, например:

   ```text
   Результат слияния: только в old=8, только в new=2, конфликт→new=1, конфликт→old=0, удалено=1, снова в работе=0, итого строк=15
   ```

   Подробнее — в [merge.md](commands/merge.md).

4. У новых изображений split пустой: назначьте его тем же скриптом из сценария 1, он не меняет уже заполненный split.

   ```bash
   python assign_split.py merged.csv merged-split.csv
   cveta2 convert --to-yolo -d merged-split.csv -o output/yolo-v2 --image-dir /home/user/data/images
   ```

## 3. Цикл предразметки

Модель сделала предсказания в формате YOLO, а разметчики должны исправить их в CVAT.

1. Положите файлы предсказаний `.txt` в `output/predictions/`, по одному на изображение. Имя файла без `.txt` совпадает с именем изображения без расширения, например `shelf_0011.txt` и `shelf_0011.jpg`. Опишите классы в `names.yaml`:

   ```yaml
   names:
     0: scratch
     1: dent
   ```

   Имена классов должны совпадать с [метками проекта](../GLOSSARY.md#cvat-annotations); список меток показывает `cveta2 labels -p "Retail shelves" --list`.

2. Переведите предсказания в CSV:

   ```bash
   cveta2 convert --from-yolo -i output/predictions -o output/predictions.csv \
     --names-file names.yaml --image-dir /home/user/data/images
   ```

   Укажите каталог, где лежат изображения с теми же именами, что у файлов предсказаний: по заголовку изображения команда узнаёт его размер и переводит координаты bbox в пиксели. Пустой файл предсказаний пропускается, и такое изображение в CSV не попадёт. Подробнее — в [convert.md](commands/convert.md#--from-yolo).

3. Создайте задачу в CVAT:

   ```bash
   cveta2 upload -p "Retail shelves" -d output/predictions.csv --labels all \
     --name "shelves-preannot-01" --image-dir /home/user/data/images
   ```

   Команда загружает в S3 изображения, которых там нет, создаёт задачу, переносит bbox и печатает строку `Задача создана: id=30, имя='shelves-preannot-01', ...`. Каждый успешный запуск создаёт новую задачу, поэтому второй раз команду не запускайте; если загрузка оборвалась, повторите ту же команду с `--resume`. См. [upload.md](commands/upload.md).

4. Разметчики исправляют разметку в CVAT и завершают задачу: все job на stage `acceptance` со state `completed`. Без интерфейса CVAT задачу можно завершить так:

   ```bash
   cveta2 task status -p "Retail shelves" -t 30 --stage acceptance --state completed
   ```

   Для следующего шага stage `acceptance` обязателен: `fetch-task` готовую разметку не принимает и задачу с job на stage `annotation` выгрузит как незавершённую. Полная выгрузка `cveta2 fetch` [приняла бы готовую разметку](commands/fetch.md#принятие-готовой-разметки) сама.

5. Выгрузите исправленную задачу:

   ```bash
   cveta2 fetch-task -p "Retail shelves" -t 30 -o output/reviewed/
   ```

   [Выгрузка задач](../GLOSSARY.md#fetch-and-partition) пишет `dataset.csv` и `deleted.csv`. Завершённая задача, как и любая другая, попадёт и в следующую полную выгрузку проекта.

6. Уберите то, что не должно попасть в датасет.

   - Неудачное изображение пометьте удалённым, а все [shape](../GLOSSARY.md#cvat-annotations) лишней метки удалите из задачи (сама метка в проекте останется):

     ```bash
     cveta2 task mark-deleted -p "Retail shelves" -t 30 --image shelf_0011.jpg
     cveta2 task drop-label -p "Retail shelves" -t 30 --label dent --yes
     ```

   - Задачу, которую нужно оставить в CVAT, но не выгружать, добавьте в [список игнорируемых задач](../GLOSSARY.md#fetch-and-partition):

     ```bash
     cveta2 ignore -p "Retail shelves" --add 30 -d "предразметка, не проверена"
     cveta2 ignore --list
     ```

     Список хранится в общей конфигурации, поэтому проект должен быть в ней описан, иначе команда печатает `Unknown shared projects: ['Retail shelves']` и не сохраняет список. См. [ignore.md](commands/ignore.md).

   - Ненужную задачу удалите; удаление нельзя отменить:

     ```bash
     cveta2 task delete -p "Retail shelves" -t 30 --yes
     cveta2 ignore -p "Retail shelves" --remove 30
     ```

     Вторая команда нужна, только если задача была в списке игнорируемых.

## 4. Публикация в ClearML

[Подготовка каталога](../GLOSSARY.md#preparation-and-publication) превращает полную выгрузку в [подготовленный датасет](../GLOSSARY.md#preparation-and-publication), а затем `upload-dataset` публикует его как новую версию в ClearML. Если изображение уже опубликовано в [родительском датасете](../GLOSSARY.md#preparation-and-publication), `verify` заполняет его пустой split значением из родителя, сопоставляя изображения по имени.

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

1. Попросите того, кто ведёт общий файл, добавить [настройки публикации](../GLOSSARY.md#configuration) в [описание проекта](../GLOSSARY.md#configuration) — например, блок `publication` в `projects.shelves`:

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

   Рядом с четырьмя CSV появится черновик `dataset.yaml`: в нём назначение в ClearML, API классов и [исключённые классы](../GLOSSARY.md#classes) из настроек публикации проекта, а также блок `images`. Если чего-то не хватает, `fetch` печатает предупреждение и подсказку, но завершается с кодом `0`. Черновик `dataset.yaml` можно поправить. Подробнее — в [fetch.md](commands/fetch.md).

3. Подготовьте датасет:

   ```bash
   cveta2 verify out/fetch
   ```

   Команда читает черновик `dataset.yaml`, ищет родительский датасет в ClearML, сверяет классы с API классов, проверяет каждое изображение и пишет подготовленный датасет в `out/fetch-prepared` (если такой каталог уже есть — в `out/fetch-prepared-2`, затем `-3` и так далее). В `dataset.csv` отклонённые строки не попадают, а все строки изображений, где они есть, команда пишет в `broken-images.csv`. Последние строки вывода:

   ```text
   Набор подготовлен: /home/user/out/fetch-prepared
   Перед публикацией: заполните split у <N> изображений в /home/user/out/fetch-prepared/dataset.csv
   Затем: cveta2 upload-dataset /home/user/out/fetch-prepared
   ```

   Код завершения `0`. Если нашёлся хотя бы один [blocker](../GLOSSARY.md#verification) (например, у неисключённого класса нет ни одного bbox), команда перечисляет их, печатает строку `Набор не подготовлен; отчёт: <каталог>/report.json` и завершается с кодом `1`. Каталог с `report.json` при этом остаётся, поэтому следующий запуск выберет `out/fetch-prepared-2`; в шагах 4 и 5 используйте каталог из строки `Набор подготовлен:`. Если команда не может прочитать файлы или получить ответ ClearML или API классов, она печатает `Ошибка проверки: ` с причиной и завершается с кодом `2`. Флаги и правила описаны в [verify.md](commands/verify.md#подготовка-каталога), состав каталога — в [dataset-format.md](dataset-format.md#подготовленный-датасет).

4. Заполните оставшиеся пустые `split` в `out/fetch-prepared/dataset.csv` (у изображений из родителя split уже заполнил `verify`). Скрипт из сценария 1 заполняет только пустые ячейки и может писать в тот же файл:

   ```bash
   python assign_split.py out/fetch-prepared/dataset.csv out/fetch-prepared/dataset.csv
   ```

   Просмотрите `report.json`, `broken-images.csv` и `dataset.yaml`. Файлы каталога можно править: `upload-dataset` проверяет их такими, какие они есть.

5. Опубликуйте:

   ```bash
   cveta2 upload-dataset out/fetch-prepared
   ```

   Команда заново проверяет файлы каталога, загружает в ClearML новую версию из четырёх файлов и в конце печатает `Опубликован датасет <ID>, версия <версия>.` (если ClearML не вернул номер версии, на его месте будет `назначена сервером`). После публикации в каталоге появляется `publication.json` с ID и версией нового датасета. Если вы изменили split изображения, уже опубликованного в родителе, публикация останавливается с кодом `2`; разрешить это явно можно флагом `--force-resplit`. В cveta2 нет команды, которая удаляет опубликованную версию. См. [upload-dataset.md](commands/upload-dataset.md).

## 5. Обновление со старой версии cveta2

Личный файл прежней версии cveta2 хранил адрес CVAT, личные пути кэша и другие настройки. Текущая версия берёт адрес CVAT, организацию по умолчанию и общие каталоги кэша только из общего файла, а в личном остаются версия формата, путь к общему файлу, логин и пароль.

1. Как понять, что файл нужно обновить: команды, которым нужна конфигурация, кроме `setup` и `doctor`, останавливаются с кодом `1`:

   ```text
   Personal configuration needs an upgrade. Run cveta2 setup.
   ```

   Ни команды, ни функции Python такой файл не меняют.

2. Попросите путь к общему файлу у того, кто его ведёт, и подключите диски с общими каталогами кэша: мастеру нужен хотя бы один каталог из `cache_folders`, доступный для записи, чтения и удаления файлов. Что ещё нужно, описано в [cveta2 setup](commands/setup.md#что-нужно-перед-запуском).

3. Запустите мастер в терминале:

   ```bash
   cveta2 setup
   ```

   Мастер предлагает путь к общему файлу из `CVETA2_GLOBAL_CONFIG` или из старого личного файла и показывает адрес CVAT, организацию и общие каталоги кэша. Если сохранённый адрес CVAT отличается от выбранного, мастер просит новые логин и пароль. Иначе он спрашивает, можно ли взять сохранённые логин и пароль, но только если они есть. Правила описаны в разделе [Перенос сохранённых логина и пароля](commands/setup.md#перенос-сохранённых-логина-и-пароля). Перед сохранением мастер перечисляет удаляемые разделы и спрашивает подтверждение, затем проверяет вход в CVAT и каждый общий каталог кэша.

   Мастер записывает новый личный файл, а исходный сохраняет рядом в резервную копию, обычно `config.yaml.pre-migration.bak`, с правами `0600`. Личные пути кэша, `sync_roots`, `ignore` и другие старые разделы мастер не переносит. [Sync root](../GLOSSARY.md#images-and-caches) и список игнорируемых задач теперь хранятся в описании проекта в общем файле. Подробнее — в разделе [Обновление личного файла прежней версии](commands/setup.md#обновление-личного-файла-прежней-версии).

4. Проверьте конфигурацию:

   ```bash
   cveta2 doctor
   ```

   До обновления команда завершается с кодом `1`, и в выводе есть строки:

   ```text
   doctor: обязательная проверка конфигурации недоступна: Personal configuration needs an upgrade. Run cveta2 setup.
   doctor: обязательные проверки не пройдены
   ```

   После обновления обязательная проверка проходит, и команда завершается с кодом `0`:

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

   Изображения команда сохраняет в общие каталоги кэша, а изображения из старого личного каталога кэша не использует.

Если нужен прежний файл, восстановите его из резервной копии, как описано в разделе [Резервная копия и восстановление](commands/setup.md#резервная-копия-и-восстановление). Копия содержит прежний файл целиком, вместе с сохранёнными логином и паролем, поэтому храните её так же, как личный файл. У восстановленного файла снова прежний формат, и текущая версия cveta2 опять остановится с сообщением `Personal configuration needs an upgrade. Run cveta2 setup.`; после этого мастер можно запустить ещё раз.
