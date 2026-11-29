# Сценарии работы

## 1. Первая выгрузка и данные для обучения

После настройки подключения выполните полную выгрузку в отдельный каталог:

```bash
cveta2 fetch -p "Retail shelves" -o output/
```

Для обучения нужен `output/dataset.csv`. Остальные три таблицы оставьте рядом для последующих обновлений. Проверьте `image_path`: при недоступном хранилище разметка может выгрузиться без изображений. Если нужны и другие файлы из хранилища проекта, используйте `cveta2 s3-sync -p "Retail shelves"`.

1. Назначьте split. `fetch` оставляет столбец `split` пустым. Все строки одного изображения должны попасть в один split, поэтому делите список изображений, а не строки. Скрипт ниже заполняет split только там, где он пуст, поэтому подходит и для сценария 2:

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

   Скрипт печатает число изображений в каждом split. Если новых изображений хотя бы два, и `train`, и `val` получат хотя бы по одному. Для первой публикации нужны как минимум два изображения и хотя бы один bbox в `train`. pandas ставится вместе с cveta2. Правила столбца — `docs/dataset-format.md`.

2. Конвертируйте в YOLO:

   ```bash
   cveta2 convert --to-yolo -d output/dataset-split.csv -o output/yolo --image-dir ~/data/images
   ```

   В `output/yolo` появятся `dataset.yaml`, `images/<split>/` и `labels/<split>/`. Подставьте свой каталог изображений. С общими каталогами кэша после `fetch` флаг `--image-dir` обычно можно опустить. Для COCO замените `--to-yolo` на `--to-coco`.

## 2. Обновление датасета

У вас есть прошлая выгрузка в `~/data/old/` (все четыре файла) и датасет с назначенным split `~/data/old/dataset-split.csv`. Аннотаторы завершили новые задачи (task).

1. Проверьте, есть ли что забирать:

   ```bash
   cveta2 whats-new -p "Retail shelves" -d ~/data/old/dataset.csv
   ```

   Команда сравнивает проект с точкой отсчёта whats-new и печатает завершённые задачи, которых нет в прошлой выгрузке, например `id=456 shelves-batch-07 (updated ...)`. Если ничего нового нет, печатается `Новых завершённых задач ... не найдено`. Держите рядом с `dataset.csv` остальные три файла: иначе завершённые задачи из них будут показаны как новые. Подробнее — `docs/commands/whats-new.md`.

2. Сделайте новую полную выгрузку в отдельный каталог:

   ```bash
   cveta2 fetch -p "Retail shelves" -o output/new/
   ```

   Неизменённые job на stage `acceptance` со state `completed` берутся из кэша аннотаций, поэтому повторная выгрузка быстрее первой.

3. Объедините старый датасет с новым:

   ```bash
   cveta2 merge --old ~/data/old/dataset-split.csv --new output/new/dataset.csv \
     --deleted output/new/deleted.csv --in-progress output/new/in_progress.csv \
     -o ~/data/merged.csv
   ```

   Изображение берётся целиком из одного файла; если оно есть в обоих файлах, побеждает `--new`. Split переносится из старого файла, поэтому изображения не переходят из train в test. Удалённые изображения из `--deleted` убираются из обоих файлов, изображения с переоткрытым удалением из `--in-progress` — только из `--old`. В конце печатается итог, например `Результат слияния: только в old=0, только в new=4, конфликт→new=8, ...`.

4. У новых изображений split пустой. Назначьте его тем же скриптом из сценария 1: он не трогает уже заполненный split.

   ```bash
   python assign_split.py ~/data/merged.csv ~/data/merged-split.csv
   cveta2 convert --to-yolo -d ~/data/merged-split.csv -o output/yolo-v2 --image-dir ~/data/images
   ```

## 3. Цикл предразметки

Модель сделала предсказания в формате YOLO, а аннотаторы должны их исправить в CVAT.

1. Положите файлы предсказаний `.txt` (по одному на изображение, имя файла как у изображения) в `output/predictions/` и опишите классы в `~/data/names.yaml`:

   ```yaml
   names:
     0: bottle
     1: can
   ```

   Имена классов должны совпадать с метками проекта. Список меток показывает `cveta2 labels -p "Retail shelves" --list`.

2. Переведите предсказания в CSV:

   ```bash
   cveta2 convert --from-yolo -i output/predictions -o output/predictions.csv \
     --names-file ~/data/names.yaml --image-dir ~/data/images/"Retail shelves"
   ```

   Укажите каталог, в котором непосредственно лежат изображения с именами файлов предсказаний. По ним команда восстанавливает размеры кадра и пиксельные координаты bbox.

3. Создайте задачу в CVAT:

   ```bash
   cveta2 upload -p "Retail shelves" -d output/predictions.csv --labels all \
     --name "shelves-preannot-01" --image-dir ~/data/images/"Retail shelves"
   ```

   Команда загружает в S3 изображения, которых там нет, создаёт задачу, переносит bbox и печатает `Задача создана: id=456, ...` и ссылку на задачу. Каждый успешный запуск создаёт новую задачу: не запускайте команду второй раз. Если загрузка оборвалась, повторите ту же команду с `--resume`.

4. Аннотаторы исправляют разметку в CVAT и завершают задачу: все job на stage `acceptance` со state `completed`. Если это нужно сделать без интерфейса CVAT:

   ```bash
   cveta2 task status -p "Retail shelves" -t 456 --stage acceptance --state completed
   ```

5. Выгрузите исправленную задачу:

   ```bash
   cveta2 fetch-task -p "Retail shelves" -t 456 -o output/reviewed/
   ```

   Выгрузка задач пишет только `dataset.csv` и `deleted.csv`. Завершённая задача также попадёт в следующую полную выгрузку проекта, как любая другая.

6. Уберите то, что не должно попасть в датасет.

   - Неудачные кадры пометьте удалёнными, а все фигуры лишней метки удалите из задачи (метка в проекте остаётся):

     ```bash
     cveta2 task mark-deleted -p "Retail shelves" -t 456 --frame 0 --image shelf_0025.jpg
     cveta2 task drop-label -p "Retail shelves" -t 456 --label can --yes
     ```

   - Задачу, которую нужно оставить в CVAT, но не выгружать, добавьте в список игнорируемых задач:

     ```bash
     cveta2 ignore -p "Retail shelves" --add 456 -d "предразметка, не проверена"
     cveta2 ignore --list
     ```

     Список хранится в общей конфигурации, и проект должен быть в ней описан. Иначе команда завершается с ошибкой `Unknown shared projects` и кодом `1`, и список не сохраняется.

   - Ненужную задачу удалите. Удаление нельзя отменить:

     ```bash
     cveta2 task delete -p "Retail shelves" -t 456 --yes
     cveta2 ignore -p "Retail shelves" --remove 456
     ```

     Вторая команда нужна, только если задача была в списке игнорируемых задач.

## 4. Публикация в ClearML

Если в разделе `datasets` общей конфигурации уже описаны нужные источники CVAT и S3, подготовьте управляемый датасет по `docs/managed-dataset-flow.md`. Там же разобран выпуск следующей версии с сохранением split по содержимому изображений.

Для публикации одной полной выгрузки запись в `datasets` не нужна. В этом режиме split наследуется по имени изображения.

### Ручная подготовка

1. Один раз опишите настройки публикации проекта в общей конфигурации. Это делает тот, кто ведёт общий файл:

   ```bash
   cveta2 setup --global --project "Retail shelves" --clearml-project Retail/Datasets \
     --dataset-name retail-shelves --api-url https://classes.example.com/api
   ```

   Без этих настроек всё работает так же, но значения придётся передавать флагами `verify` или вписывать в черновик.

2. Сделайте полную выгрузку:

   ```bash
   cveta2 fetch -p "Retail shelves" -o out/fetch
   ```

   Рядом с четырьмя CSV появится черновик `dataset.yaml`: назначение в ClearML, API классов и исключённые классы из настроек публикации проекта, а также корни изображений: локальный — каталог, куда `fetch` скачал изображения, S3 — из настроек публикации или облачного хранилища проекта (или корня синхронизации, если он задан). Если чего-то не хватает, `fetch` печатает предупреждение и подсказку, но не завершается с ошибкой. Черновик можно поправить. Подробнее — `docs/commands/fetch.md`.

3. Подготовьте датасет:

   ```bash
   cveta2 verify out/fetch
   ```

   Команда читает черновик, ищет родительский датасет в ClearML, сверяет классы с API, проверяет каждое изображение и пишет подготовленный датасет в `out/fetch-prepared` (если он занят — в `out/fetch-prepared-2` и так далее). Отклонённые строки не попадают в датасет: команда печатает их число, а строки изображений с отклонёнными строками пишет в `broken-images.csv`. Последние строки вывода:

   ```text
   Набор подготовлен: ~/out/fetch-prepared
   Перед публикацией: заполните split у <N> изображений в ~/out/fetch-prepared/dataset.csv
   Затем: cveta2 upload-dataset ~/out/fetch-prepared
   ```

   Код завершения `0`. Если датасет не подготовлен (например, у неисключённого класса нет ни одного bbox), команда печатает причины, `Набор не подготовлен; отчёт: …/report.json` и завершается с кодом `1`. Состав каталога — `docs/dataset-format.md`, флаги и правила — `docs/commands/verify.md`.

4. Заполните оставшиеся пустые `split` в `out/fetch-prepared/dataset.csv`. Изображения, уже опубликованные в родителе, получили свой split от `verify`; скрипт из сценария 1 заполняет только пустые ячейки:

   ```bash
   python assign_split.py out/fetch-prepared/dataset.csv out/fetch-prepared/dataset.csv
   ```

   Просмотрите `report.json`, `broken-images.csv` и `dataset.yaml`. Файлы каталога можно править: `upload-dataset` проверяет их такими, какие они есть.

5. Опубликуйте:

   ```bash
   cveta2 upload-dataset out/fetch-prepared
   ```

   Команда заново проверяет файлы каталога, загружает новую версию и печатает `Опубликован датасет <id>, версия <версия>.` Если ClearML не вернул номер версии, вместо него печатается `назначена сервером`. Если вы изменили split изображения, уже опубликованного в родителе, публикация останавливается; `--force-resplit` разрешает это явно. Публикацию нельзя отменить.
