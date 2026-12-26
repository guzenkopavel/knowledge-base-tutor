---
type: reference
title: "DeepTutor · Как встраивают DeepTutor в другие продукты"
description: "Примеры MCP, CLI, ACP, DSH, синхронизации библиотек, расширений Reader и адаптеров. Где на самом деле исполняется учебное действие."
sources:
  - https://github.com/Suyutao/DeepTutor-MCP
  - https://github.com/HKUDS/DeepTutor/pull/1785
  - https://github.com/TecFancy/dsh-deeptutor
  - https://github.com/hyyzero/dsh-deeptutor-study
  - https://github.com/SaMappp/DeepTutor-Personalization
  - https://github.com/evan188199-tech/deeptutor-reading-plugins
  - https://github.com/j75689/deeptutor_acp_bridge
  - https://github.com/henrywu829/TutorFlow
  - https://github.com/xiao9-web/deeptutor-engine
  - https://github.com/ericzhoun/deeptutor-backend
  - https://github.com/ndpvt-web/deeptutor-claude-skill
---

# Как встраивают DeepTutor в другие продукты

[Внедрения DeepTutor](index.md) · [Справочник возможностей](../index.md)

У интеграции нужно найти **место исполнения**. Один и тот же пользовательский запрос «разбери задачу и запомни ошибку» может запустить штатный ход DeepTutor, внешнего агента с доступом к его данным или вообще независимую программу.

## 18 · DeepTutor-MCP — полезный адаптер с зависимостью от патча

[Suyutao/DeepTutor-MCP](https://github.com/Suyutao/DeepTutor-MCP) позволяет другому агенту обращаться к учебным данным. В [реализации](https://github.com/Suyutao/DeepTutor-MCP/blob/b98897664337f84473ab9f9992a7dd56c9849171/deeptutor_mcp.py) видны разные способы работы.

| Операция | Что происходит | Где граница |
| --- | --- | --- |
| Прочитать темы, книгу, заметки или историю | Сервер MCP обращается к HTTP API DeepTutor | Доступ к записям не запускает урок |
| Искать по первоисточнику | Различаются чтение ограниченного фрагмента, буквальный поиск и векторное извлечение | Для векторного поиска адаптеру нужны доступ к индексу и среда исполнения |
| Запустить учебное действие | Отдельно включается возможность отправить запрос в учебный режим | Надо проверить владельца диалога, права и запись результата |
| Вызвать внутренний инструмент Mastery | `get_mastery_tutor_tools` получает схемы, `call_mastery_tutor` передаёт выбранное действие | Есть дополнительная зависимость от версии сервера |

Последний путь разобран в [инструкции адаптера](https://github.com/Suyutao/DeepTutor-MCP/blob/b98897664337f84473ab9f9992a7dd56c9849171/docs/MASTERY_TUTOR.md). Он требует `GET /api/mastery-paths/tutor-tools` и `POST /api/mastery-paths/topics/{path_id}/tutor`. На дату исследования [PR #1785](https://github.com/HKUDS/DeepTutor/pull/1785) открыт. В проверенном [маршрутизаторе 37d9d984](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/mastery_path.py) и [каталоге HTTP](../catalog/http-courses.md) этих маршрутов нет. Репозиторий адаптера предлагает патч.

**Практическое следствие.** Даже после установки такого расширения выбор конкретного инструмента остаётся у внешнего агента. Для сценария, в котором преподаватель DeepTutor сам решает следующий шаг, ближе [пример собственного клиента](clients.md) с естественным продолжением хода.

## 19 · TecFancy — четыре инструмента вместо копирования приложения

[TecFancy/dsh-deeptutor](https://github.com/TecFancy/dsh-deeptutor) подключает DeepTutor к DeepSeek Harness, Claude Code и pi. [Определения инструментов](https://github.com/TecFancy/dsh-deeptutor/blob/da82e085d21dac811341e55bcd68d803eb40f56a/src/tools.ts) общие. Установка зависит от принимающей среды.

1. Внешний помощник выбирает `deeptutor_run`, например `deep_solve` для объяснения или `deep_question` для самопроверки. Клиент запускает CLI локально или через SSH.
2. [Обработчик хода](https://github.com/TecFancy/dsh-deeptutor/blob/da82e085d21dac811341e55bcd68d803eb40f56a/src/turn.ts) разбирает поток JSONL, выделяет результат, ошибки, вызовы инструментов и ID сессии. Допускается оформление ответа в HTML.
3. `deeptutor_kb` ищет материал, `deeptutor_note` сохраняет Markdown в серверный блокнот. Это два явных действия сверх получения ответа.
4. Для общей команды `deeptutor_cli` выделена [классификация](https://github.com/TecFancy/dsh-deeptutor/blob/da82e085d21dac811341e55bcd68d803eb40f56a/src/cli-policy.ts) на чтение, подтверждение и запрет. Она относится к собственной обёртке. Нельзя автоматически считать её политикой самого DeepTutor.

Автор иллюстрирует сценарий объяснением асинхронного программирования с сохранением конспекта. Полезный вариант для внутренней подготовки преподавателя и редактора. Универсальная оболочка команд избыточна для детского клиента.

## 20 · DSH Study — как знания попадают из разговора в библиотеку

[hyyzero/dsh-deeptutor-study](https://github.com/hyyzero/dsh-deeptutor-study) добавляет учебный режим и панели ошибок, базы и повторения в интерфейс другого агента. [Серверная часть плагина](https://github.com/hyyzero/dsh-deeptutor-study/blob/8486b87848d4870a29dd12d3be7cef3802225bc0/lib/index.js) регистрирует собственные операции `/api/study/…`. При проверке выбранного ответа часть работы выполняется локально. Совпадение названия функции с DeepTutor не гарантирует общую историю попыток.

Особенно полезен [digest.py](https://github.com/hyyzero/dsh-deeptutor-study/blob/8486b87848d4870a29dd12d3be7cef3802225bc0/scripts/digest.py). По команде пользователя выбирается разговор, длинный текст режется на части, модель сводит их в учебный материал. В Markdown записываются метаданные источника и время подготовки. Файл помещается в исходный каталог базы, затем вызывается `deeptutor kb add`. Сбой индексации явно оставляет документ записанным, но пока недоступным через поиск. Данная реализация запуска ориентирована на Windows.

**Как применить.** Для Persea разговор по умолчанию остаётся личным. Из него можно подготовить личную заметку. В общий фонд допускается только отдельно проверенный материал с первоисточником и разрешением на использование. Индексацию можно повторять без повторной генерации конспекта.

## 21 · DeepTutor-Personalization — одна книга в поиске и читалке

[SaMappp/DeepTutor-Personalization](https://github.com/SaMappp/DeepTutor-Personalization) публикует изменения относительно 1.7.1. В архиве проекта доступна [синхронизация Knowledge → Reading](https://github.com/SaMappp/DeepTutor-Personalization/blob/870e79e46990b07719f864824a1736f2a745d42f/archive/workspace/DeepTutor-knowledge-reading-sync/patch/knowledge_sync.py) и [тесты сохранности](https://github.com/SaMappp/DeepTutor-Personalization/blob/870e79e46990b07719f864824a1736f2a745d42f/archive/workspace/DeepTutor-knowledge-reading-sync/test_sync.py).

| Действие | Ожидание, зафиксированное в тестах |
| --- | --- |
| Снова синхронизировать тот же файл | Переиспользуется прежний материал, оригинал не изменяется |
| Под прежним именем пришёл другой текст | Появляется ещё один материал |
| Коллекция уже создана вручную | Сохраняются её название и позиция чтения |
| У другого читателя отдельное хранилище | Одно чтение не создаёт материал у второго |
| Один файл не удалось обработать | Следующий запуск может восстановить обработку |

Сверка содержимого решает задачу повторной доставки файла. Два пересказа одной темы могут иметь разные отпечатки. Семантическое объединение знаний требует другой проверки. Граница «общий оригинал — личная позиция и заметки» переносится напрямую как критерий тестирования.

## 22 · Reading Plugins — действие над выделением без вызова модели

[evan188199-tech/deeptutor-reading-plugins](https://github.com/evan188199-tech/deeptutor-reading-plugins) показывает расширение через штатную группу `deeptutor.reading_extensions`. [Загрузчик ядра](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/reading/extensions.py) обнаруживает установленный серверный пакет. Манифест описывает действие и требуемый контекст. Reader получает результат известного типа.

В [примере упражнения](https://github.com/evan188199-tech/deeptutor-reading-plugins/blob/38d552b75006b0d1a5f11ec803ec4853729cb7bb/examples/quiz/src/simple_quiz_plugin/__init__.py) используется видимый текст. По частоте длинных слов выбирается пропуск. Сетевой вызов модели не нужен. Второй образец — [словарь](https://github.com/evan188199-tech/deeptutor-reading-plugins/tree/38d552b75006b0d1a5f11ec803ec4853729cb7bb/examples/dictionary). Это хороший вариант дешёвого детерминированного упражнения, но частое слово может не иметь отношения к цели урока. Для русских форм слов, единиц и терминов нужен свой критерий отбора. Модуль исполняется на сервере и требует доверия к его коду.

## 23 · ACP Bridge — направление связи меняется

[j75689/deeptutor_acp_bridge](https://github.com/j75689/deeptutor_acp_bridge) позволяет уже самому DeepTutor обращаться к другому агенту. Со стороны DeepTutor используется удалённый Hermes с HTTP и потоком SSE. [Мост на Go](https://github.com/j75689/deeptutor_acp_bridge/blob/a865c727611a79d4bd2ca0f0907a0ef6e84f0510/internal/bridge/bridge.go) общается с агентом через ACP по стандартным потокам процесса. Примеры включают настройку Claude и Antigravity.

Для выбора архитектуры важно проследить, кто после подключения формирует ответ, какой контекст видит внешняя сторона и как прерывается работа. Передача запроса другому агенту меняет исполнителя и набор доступных действий. Такая замена не требуется для добавления голоса.

## 24 · TutorFlow — новое составное действие в самом движке

[henrywu829/TutorFlow](https://github.com/henrywu829/TutorFlow) сохраняет механизмы Tool, Capability и StreamBus. Добавленный [agent_workflow](https://github.com/henrywu829/TutorFlow/blob/22fcfa816f47534b62b58811a297391f352c5c96/deeptutor/capabilities/agent_workflow.py) принимает задачу, строит шаги, по конфигурации обращается к инструментам, сводит результат и выпускает события о ходе работы. Варианты сценария включают исследование, разбор данных и планирование.

Код полезен для понимания расширения изнутри. Часть шагов и итоговых формулировок задаётся шаблонами. Названия нескольких ролей в потоке сами по себе не подтверждают независимые обращения к нескольким моделям. Проверять надо фактическую трассу, результат инструмента и изменение состояния.

## 25–27 · Три похожих проекта, которые легко ошибочно принять за внедрения

| Проект | Что обнаружено | Как использовать исследование |
| --- | --- | --- |
| 25 · [xiao9-web/deeptutor-engine](https://github.com/xiao9-web/deeptutor-engine) | [Адаптер engine.v1](https://github.com/xiao9-web/deeptutor-engine/blob/c22a484ee101e6a7b825978f591bd4c2dc10a708/deeptutor/api/routers/engine_v1.py) перечисляет диагностику, программу, урок, оценку и память. В этой ревизии возвращает заготовки с явным предупреждением `phase0_adapter_scaffold_only`. [Тесты](https://github.com/xiao9-web/deeptutor-engine/blob/c22a484ee101e6a7b825978f591bd4c2dc10a708/tests/test_engine_v1_adapter.py) проверяют границы предложений | Полезен для сравнения ответственности за данные. Ответ HTTP и список функций не доказывают генерацию урока |
| 26 · [ericzhoun/deeptutor-backend](https://github.com/ericzhoun/deeptutor-backend) | Сайт курса Backend System Design использует [FastAPI](https://github.com/ericzhoun/deeptutor-backend/blob/08b7ec4f894bda61d64215b6bbc85feeb9d76fbe/api/index.py), [локальную выборку модулей](https://github.com/ericzhoun/deeptutor-backend/blob/08b7ec4f894bda61d64215b6bbc85feeb9d76fbe/api/kb.py) и совместимый интерфейс модели. [Зависимости](https://github.com/ericzhoun/deeptutor-backend/blob/08b7ec4f894bda61d64215b6bbc85feeb9d76fbe/requirements.txt) и описание подтверждают отдельную реализацию подхода | Пример упрощённой консультации по одному курсу. Не свидетельствует о запуске Mastery, памяти и очередей DeepTutor на Vercel |
| 27 · [ndpvt-web/deeptutor-claude-skill](https://github.com/ndpvt-web/deeptutor-claude-skill) | Автор переносит методику в Claude Code. Собственный [поисковый скрипт](https://github.com/ndpvt-web/deeptutor-claude-skill/blob/f60c18da8948ab7f1310bcb595388392926774cf/scripts/graph_retriever.py) сочетает BM25 и расширение по графу | Заимствование методики. Показатели и возможности этого скрипта нельзя приписывать серверу HKUDS |

См. также [штатные способы расширения](../extensions.md), [официальные рецепты и EduHub](official.md), [развёртывание и полевые наблюдения](field.md).
