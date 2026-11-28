# Документация cveta2

## С чего начать

- [README](../README.md) — что такое cveta2, установка, быстрый старт.
- [Сценарии работы](workflows.md) — первая выгрузка, обновление датасета, предразметка, публикация в ClearML.
- [Конфигурация](configuration.md) — личная ([personal configuration](../GLOSSARY.md)) и общая конфигурация в YAML, переменные окружения, неинтерактивный режим.

## Команды

Настройка:

- [setup](commands/setup.md) — логин и пароль CVAT, подключение общей конфигурации ([global configuration](../GLOSSARY.md)), кэш изображений и аннотаций ([image cache](../GLOSSARY.md), [annotation cache](../GLOSSARY.md)), настройки публикации.
- [doctor](commands/doctor.md) — проверка конфигурации, ключей S3, подключения ClearML и прав на кэш.

Выгрузка из CVAT:

- [fetch](commands/fetch.md) — полная выгрузка ([full fetch](../GLOSSARY.md)) проекта в четыре CSV-файла.
- [fetch-task](commands/fetch-task.md) — выгрузка выбранных задач (task).
- [whats-new](commands/whats-new.md) — завершённые задачи ([completed task](../GLOSSARY.md)), которых нет в прошлой выгрузке.
- [s3-sync](commands/s3-sync.md) — скачать в кэш изображений все файлы S3-хранилища проекта или только его корня синхронизации ([sync root](../GLOSSARY.md)), если он задан.

Работа с CSV:

- [merge](commands/merge.md) — объединить старый и новый датасет с сохранением split.
- [convert](commands/convert.md) — CSV в YOLO и COCO, YOLO в CSV.

Изменения в CVAT:

- [upload](commands/upload.md) — создать задачу из CSV.
- [labels](commands/labels.md) — посмотреть и изменить метки (label) проекта.
- [ignore](commands/ignore.md) — список игнорируемых задач ([ignore list](../GLOSSARY.md)): их выгрузка пропускает.
- [task](commands/task.md) — пометить кадры (frame) удалёнными, удалить аннотации метки или задачу, сменить stage и state.

Проверка и публикация в ClearML:

- [verify](commands/verify.md) — проверка CSV и подготовка каталога выгрузки: подготовленный датасет ([prepared bundle](../GLOSSARY.md)).
- [upload-dataset](commands/upload-dataset.md) — публикация датасета, подготовленного `verify <каталог>`.
- [dataset](commands/dataset.md) — управляемые датасеты ([managed dataset](../GLOSSARY.md)): список, описание и версии, выгрузка, подготовка, замечания, публикация, сравнение версий.

## Справочник

- [Архитектурные решения продукта](adr/) — решения о поведении команд и Python API; ссылки на код в них закреплены на ревизии `8bf1e29`.
- [Формат данных](dataset-format.md) — столбцы CSV, файлы полной выгрузки, каталог подготовленного датасета.
- [Управляемый датасет: полный цикл и файлы](managed-dataset-flow.md) — десять шагов от записи в общей конфигурации до второй версии в ClearML; каталоги и файлы, которые читает и пишет каждый шаг.
- [Изображения и кэши](images-and-cache.md) — кэш изображений, кэш аннотаций (локально и в S3), состояние загрузки.
- [Python API](python-api.md) — `Connection`, `CvatClient`, исключения, функции без отдельной команды.
- [Глоссарий продукта](../GLOSSARY.md) — термины разметки, подготовки и публикации датасетов с русскими названиями.
