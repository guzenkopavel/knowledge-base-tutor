---
type: reference
title: "DeepTutor · Как устроены чат, преподаватель и выбор действий"
description: "У одного сообщения есть исполнитель хода, разрешённые инструменты, история разговора и события для клиента. Эти элементы можно исследовать по отдельности."
sources:
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs/pages/en/docs/learning-workspace/agent-loop.md
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/agents/loop/pipeline.py
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/agents/_shared/tool_composition.py
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/core/turn_request.py
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/ask_questions/capability.py
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs-for-dev/TOOLS_AND_CAPABILITIES.md
---

# Как устроены чат, преподаватель и выбор действий

[Все возможности DeepTutor](index.md) · [Проверка версии](evidence.md) · 1.7.7 · `37d9d984`

У одного сообщения есть исполнитель хода, разрешённые инструменты, история разговора и события для клиента. Эти элементы можно исследовать по отдельности.

## Четыре понятия для чтения исходников

| Термин | Что обозначает | Пример |
| --- | --- | --- |
| Module | Устанавливаемая часть с зависимостями, служебными точками входа и регистрациями | `mastery`, `reading`, `books` |
| Capability | Исполнитель целого хода. Выбирается как режим запроса, иногда через маршрутизацию | `chat`, `deep_question`, `mastery_path` |
| Loop extension | Дополняет основной цикл в подходящем контексте | Подготовка урока, работа с заметкой, настройка, обращение к партнёру |
| Tool | Одна операция, которую может вызвать модель | Найти страницу, показать рисунок, поставить вопрос, оценить ответ |

Отсюда частая путаница при интеграции. У книги есть собственные API и жизненный цикл. В списке из 11 режимов отдельного `book` нет. Расширение для Obsidian активируется по контексту. Для поиска по файлам не нужно придумывать режим `workspace_search`.

## Как проходит диалог

1. Задаются беседа, рабочая область, содержимое, язык и доступные ссылки. У чата есть постоянные настройки беседы и одноразовые вложения или ссылки на материал. Проверяйте, что именно сохранится для следующего хода.
2. [Подготовка запроса](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/session/turns/request_preparer.py) учитывает выбор режима и доступ. Среда собирает контекст, инструменты и активные расширения. Модель может исследовать вопрос в несколько раундов и прочитать полученное наблюдение перед следующим решением.
3. В ходе диалога можно потребовать уточнения через `ask_user`. Отдельный `ask_questions` запускает режим интервью по выбору пользователя. Ожидание ввода и карточка Mastery завершаются разными способами. См. [интеграцию](interfaces.md).
4. Для ответа передаются текст, результат, источники, события выполнения и иногда отдельный объект. Клиент показывает подходящее представление. Внутренние сообщения для модели, технические наблюдения и поля проверки не предназначены для прямой озвучки.
5. В истории есть поиск, организация бесед, активная ветка, повторная генерация, отдельные обсуждения, корзина и восстановление. Little Tutor открывает отдельное обсуждение выделенного текста рядом с исходным разговором. Оно привязано к фрагменту и ограничивает контекст, общую память и инструменты.

## Какие инструменты появляются

В пользовательском списке восемь переключателей — `brainstorm`, `web_search`, `paper_search`, `zotero_search`, `reason`, `geogebra_analysis`, `imagegen`, `videogen`. Ещё есть встроенные операции текущей области, действия конкретного режима, доступные по контексту операции, MCP и отложенная подгрузка через `load_tools` и `call_tool`. [Полный перечень встроенных имён](catalog/tools.md).

Управление доступом включает настройки установки, права пользователя, рабочую область, выбранный режим и конкретный ресурс. Пустой список опциональных инструментов не выключает встроенный механизм проверки. У ограниченного школьного аккаунта действует [дополнительная политика](school.md).

## Что это даёт голосовому приложению

При запросе «объясни иначе» преподаватель сам выбирает между примером, чтением, вопросом и схемой. Команды «пауза», «не отправляй черновик» и «останови озвучивание» требуют реакции клиента независимо от принятого решения модели. [Выбранное направление Persea](../discovery/persea-deeptutor-first.md) оставляет у продукта коммуникацию и полномочия, а у DeepTutor — ход занятия.

## Исходники и руководство

[learning-workspace/agent-loop.md](https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs/pages/en/docs/learning-workspace/agent-loop.md) · [loop/pipeline.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/agents/loop/pipeline.py) · [_shared/tool_composition.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/agents/_shared/tool_composition.py) · [core/turn_request.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/core/turn_request.py) · [ask_questions/capability.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/ask_questions/capability.py) · [docs-for-dev/TOOLS_AND_CAPABILITIES.md](https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs-for-dev/TOOLS_AND_CAPABILITIES.md)
