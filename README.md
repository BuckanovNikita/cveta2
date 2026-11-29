# cveta2

Командная утилита и Python-библиотека для работы с разметкой в CVAT. cveta2 выгружает
bbox-аннотации проекта в CSV, скачивает изображения из S3, создаёт задачи (task) в CVAT из
готового CSV, конвертирует разметку в YOLO и COCO, проверяет датасет и публикует его в ClearML.

Документация: [docs/README.md](docs/README.md). Термины: [GLOSSARY.md](GLOSSARY.md).

## Установка

Если вам нужна только команда `cveta2`, установите её в отдельное окружение uv.
Понадобится доступ по SSH на чтение репозиториев cveta2 и detection-dataset-contract. Команду можно запускать из любого каталога.

```bash
uv tool install --python 3.12 'git+ssh://git@<host>/<org>/cveta2@vX.Y.Z'
cveta2 --help
```

Вместо `vX.Y.Z` подставьте последний тег версии из списка тегов (releases) репозитория.

Если оболочка не находит `cveta2`, выполните `uv tool update-shell` и откройте новый терминал.

Нужен Python 3.12 или 3.13. Пакет использует cvat-sdk 2.82.0 или новее. Версию сервера CVAT cveta2 сам не проверяет: при подключении её сравнивает cvat-sdk и, если сервер не совместим с установленной версией SDK, пишет предупреждение в stderr; команда при этом продолжает работу. Пакет ставится из git-репозитория по тегу версии:

```bash
uv add git+ssh://git@<host>/<org>/cveta2@vX.Y.Z
pip install git+ssh://git@<host>/<org>/cveta2@vX.Y.Z
```

Вместо тега можно указать хеш коммита:

```bash
uv add git+ssh://git@<host>/<org>/cveta2@<хеш-коммита>
```

ClearML SDK ставится вместе с пакетом, а его подключение к серверу ClearML настраивается отдельно. Оно нужно для `verify <каталог>`, `upload-dataset` и команд `cveta2 dataset`, которые читают или публикуют версии в ClearML. Настройте его файлом `~/clearml.conf` (или файлом из `CLEARML_CONFIG_FILE`) либо переменными `CLEARML_API_HOST`, `CLEARML_API_ACCESS_KEY` и `CLEARML_API_SECRET_KEY`; если адрес сервера API не вида `api.<домен>` и без порта 8008, задайте ещё `CLEARML_WEB_HOST` и `CLEARML_FILES_HOST`. Проверить настройку можно командой [`cveta2 doctor`](docs/commands/doctor.md).

## Быстрый старт

Общую конфигурацию команды один раз создаёт тот, кто настраивает cveta2 для команды: `cveta2 setup --global --global-config /team/global-config.yaml --from-cvat --cache-folder /mnt/disk01/cveta2-cache` ([подробнее](docs/commands/setup.md#создание-общего-файла-из-cvat---from-cvat)). Остальные подключают готовый файл:

```bash
cveta2 setup --global-config ~/team/project-config.yaml   # подключить общую конфигурацию команды
cveta2 setup                                               # логин, пароль CVAT и пути кэша (в терминале)
cveta2 doctor                                              # проверить настройки
cveta2 fetch -p "Retail shelves" -o output/                # выгрузить разметку в CSV, изображения — в кэш
```

Если общая конфигурация задаёт общие каталоги кэша ([shared cache folder](GLOSSARY.md)), пути кэша у себя
задавать не нужно: `cveta2 setup` их не спрашивает, а изображения и кэш аннотаций хранятся в каталогах команды
(см. [Общие каталоги кэша](docs/images-and-cache.md#общие-каталоги-кэша)).

`fetch` пишет в `output/` четыре CSV-файла; их состав описан в
[формате данных](docs/dataset-format.md). Перед конвертацией в YOLO или COCO назначьте [split](GLOSSARY.md):
`fetch` оставляет его пустым. Как это сделать и что дальше — в [сценариях работы](docs/workflows.md).

## Команды

| Команда | Что делает |
| --- | --- |
| [`setup`](docs/commands/setup.md) | Настроить подключение к CVAT, кэш и общую конфигурацию ([global configuration](GLOSSARY.md)) |
| [`doctor`](docs/commands/doctor.md) | Проверить конфигурацию и кэш |
| [`fetch`](docs/commands/fetch.md) | Выгрузить все аннотации проекта |
| [`fetch-task`](docs/commands/fetch-task.md) | Выгрузить аннотации выбранных задач |
| [`whats-new`](docs/commands/whats-new.md) | Показать завершённые задачи ([completed task](GLOSSARY.md)), которых нет в прошлой выгрузке |
| [`s3-sync`](docs/commands/s3-sync.md) | Скачать изображения из S3 в кэш изображений ([image cache](GLOSSARY.md)) |
| [`upload`](docs/commands/upload.md) | Создать задачу в CVAT из `dataset.csv` |
| [`merge`](docs/commands/merge.md) | Объединить два CSV-файла датасета |
| [`convert`](docs/commands/convert.md) | Конвертировать CSV в YOLO и COCO, YOLO в CSV |
| [`labels`](docs/commands/labels.md) | Посмотреть и изменить метки проекта ([project label](GLOSSARY.md)) |
| [`ignore`](docs/commands/ignore.md) | Вести список игнорируемых задач ([ignore list](GLOSSARY.md)): их `fetch` пропускает |
| [`task`](docs/commands/task.md) | Изменить задачу: пометить кадры ([frame](GLOSSARY.md)) удалёнными, удалить аннотации метки или задачу, сменить stage и state |
| [`verify`](docs/commands/verify.md) | Проверить CSV или подготовить каталог выгрузки к публикации ([publication](GLOSSARY.md)) |
| [`upload-dataset`](docs/commands/upload-dataset.md) | Опубликовать подготовленный датасет ([prepared bundle](GLOSSARY.md)) в ClearML |
| [`dataset`](docs/commands/dataset.md) | Работать с управляемыми датасетами ([managed dataset](GLOSSARY.md)): выгрузка, подготовка, публикация |

Флаги любой команды показывает `cveta2 <команда> --help`.
