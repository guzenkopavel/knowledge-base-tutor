---
type: reference
title: "DeepTutor · Из чего состоит база знаний и как её пополнять"
description: "Путь от файла, сайта, GitHub или внешнего хранилища до доступного фрагмента с указанием источника. Выбор способа поиска вынесен в [сравнение RAG](retrieval.md)."
sources:
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/knowledge/kb_types.py
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/knowledge/manifest.py
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/parsing/service.py
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs-for-dev/INDEXING_RECOVERY.md
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs/pages/en/docs/learning-workspace/knowledge.md
---

# Из чего состоит база знаний и как её пополнять

[Все возможности DeepTutor](index.md) · [Проверка версии](evidence.md) · 1.7.7 · `37d9d984`

Путь от файла, сайта, GitHub или внешнего хранилища до доступного фрагмента с указанием источника. Выбор способа поиска вынесен в [сравнение RAG](retrieval.md).

## Сначала определите, кто хранит оригинал

| Задача | Механизм | Существенное ограничение |
| --- | --- | --- |
| Собрать корпус из своих документов | Создать KB, загрузить документы, разложить по папкам, добавить файлы позднее | Новому файлу нужно пройти обработку. Наличие в списке ещё не даёт поискового результата |
| Использовать содержимое каталога | Подключение папки, проверка расположения, синхронизация и управление привязанными каталогами | Доступ процесса к диску проверяется отдельно от разрешений ученика |
| Подключить уже построенный индекс | [Linked KB](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/rag/linked_kb.py), проверка готовой версии и совместимости | Необходимо совпадение движка и представления векторов. Для PageIndex механизм привязки такого каталога не предусмотрен |
| Следить за документацией | `github-source` с веткой, путём и фильтром файлов либо `web-source` со стартовой страницей и пределами обхода | Отдельно управляют описанием источника, запуском синхронизации и удалением. При обновлении нужно различать редакции |
| Искать на другом сервере | Подключение и проба LightRAG Server, IMA, WeKnora или уже опубликованного ZIM в Kiwix | За внешнюю индексацию отвечает другой сервис. Отдельные функции локальной KB могут отсутствовать |
| Читать коллекцию заметок | Интеграции Obsidian, MarginNote 4 и IMA | Список доступных операций разный. Поиск по заметкам и перенос полного архива имеют разные требования |
| Обсудить одну статью, книгу или видеозапись | Добавление материала в [Reading](reading.md) | Для чтения рядом с чатом не обязательно сначала собирать отдельную векторную базу |

## Извлечение текста и структуры

Фабрика видит восемь движков. Возможные входные расширения сведены в [каталог форматов](catalog/providers.md#расширения-файлов). Итоговую поддержку определяет выбранный парсер, его установка и конкретный файл.

- `text_only` подходит для дешёвой проверки обычного текста. Сложную вёрстку, формулы и координаты иллюстраций нужно проверять отдельно.
- `mineru`, `docling`, `paddle` — кандидаты для документов со сложной структурой или изображениями. Уточняйте, где выполняется обработка, нужны ли локальные веса, OCR и удалённый сервис.
- `markitdown`, `pymupdf4llm` и `liteparse` имеют отдельные модули установки. Для сравнения на учебном материале проверьте сохранность знака минус, единиц, строк таблицы и связи подписи с графиком.
- `tika` использует отдельную интеграцию с Apache Tika. Проверка подключения доступна в настройках.

[Кэш](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/parsing/cache.py) и [сигнатура](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/parsing/signature.py) помогают переиспользовать извлечение. Успех повторного чтения документа и пригодность старого поискового индекса проверяются раздельно. Для скана без слоя текста нужен подходящий OCR. Режим обычного чтения может отклонить такой документ.

## Что проверить при обновлении

1. Состав исходников получают из `manifest` и `kb_files`. Счётчик файлов нельзя надёжно восстановить по нескольким лучшим результатам поиска.
2. Проверяют готовность движка и модели, предварительные условия запуска, политику индексации. Путь кода проходит через [staging](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/knowledge/staging.py), [indexing_run](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/knowledge/indexing_run.py) и обработчики API.
3. Во время работы доступны сообщения о прогрессе, отмена, состояние запуска и повтор. По завершении проверяют выбранную версию, ошибки отдельных файлов, поиск известной цитаты и открытие исходной страницы.
4. Для долгоживущего источника есть зарегистрированные службы `github_sync` и `web_source_sync`. Поддерживаются ручная синхронизация через CLI и управление расписанием через API. Это пригодно для наблюдения за изменениями согласованного источника. Проверка качества, лицензии и публикация в общей библиотеке требуют своего решения.

## Что обозначает «знание»

У файла, найденного фрагмента, графа понятий книги, `KnowledgePoint` учебного пути и записи личной памяти разные владельцы и сроки жизни. Удаление дублей файлов не отвечает на вопрос, равнозначны ли два утверждения. Для Persea границу задают [единицы общей библиотеки](../discovery/shared-knowledge-units.md), [граф](../product/persea-knowledge-graph.md) и [приём данных от парсеров](../discovery/shared-knowledge-ingestion.md).

[HTTP загрузки, индексации и синхронизации](catalog/http-knowledge.md) · [Параметры парсеров](catalog/http-settings.md) · [Команды kb](catalog/interfaces.md)

## Исходники и руководство

[knowledge/kb_types.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/knowledge/kb_types.py) · [knowledge/manifest.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/knowledge/manifest.py) · [routers/knowledge.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py) · [parsing/service.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/parsing/service.py) · [docs-for-dev/INDEXING_RECOVERY.md](https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs-for-dev/INDEXING_RECOVERY.md) · [learning-workspace/knowledge.md](https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs/pages/en/docs/learning-workspace/knowledge.md)
