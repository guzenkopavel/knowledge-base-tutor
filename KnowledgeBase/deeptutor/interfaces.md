---
type: reference
title: "DeepTutor · Как подключить свой интерфейс и продолжать диалог"
description: "Какие данные передавать преподавателю, как отличать текст от карточки, дождаться ответа и восстановить беседу после разрыва."
sources:
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs/pages/en/docs/developers/reference/turn-protocol.md
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/contracts/turn_protocol.py
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/app/facade.py
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/session/turn_runtime.py
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs/pages/en/docs/developers/guides/sdk.md
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/main.py
---

# Как подключить свой интерфейс и продолжать диалог

[Все возможности DeepTutor](index.md) · [Проверка версии](evidence.md) · 1.7.7 · `37d9d984`

Какие данные передавать преподавателю, как отличать текст от карточки, дождаться ответа и восстановить беседу после разрыва.

## Четыре способа доступа

| Способ | Для чего использовать | Где искать точное имя |
| --- | --- | --- |
| HTTP | Настройки, темы, материалы, состояния, журнал попыток, поиск бесед, операции управления и экспорт | [Все методы с обработчиками](catalog/http.md) |
| WebSocket | Получение хода по событиям, ожидание ответа, отмена, наблюдение за долгой работой | [9 адресов и команды](catalog/interfaces.md#websocket) |
| Python SDK | Встраивание в Python-процесс через `DeepTutorApp`, запуск и поток хода, работа с беседами и коллекциями | [22 публичных метода и свойства](catalog/interfaces.md#python-sdk--deeptutorapp) |
| CLI | Отдельная проверка режима, интерактивный диалог, инспекция установки и повторяемые операции от имени пользователя | [75 команд с учётом псевдонимов](catalog/interfaces.md#cli--deeptutor) |

Списки отличаются. Например, у CLI есть `kb search`, а из этого не следует наличие универсальной HTTP-операции `POST /knowledge/{name}/search`. Для своего клиента сначала сверяйте путь по схеме, режим по манифесту и операцию по реестру инструментов.

## Основной протокол 2.0

Минимальный пример тела команды для уже открытого соединения с `/ws`. Режим, язык и права должны быть доступны пользователю.

```json
{
  "protocol_version": "2.0",
  "type": "start_turn",
  "capability": "chat",
  "language": "ru",
  "content": "Чем путь отличается от перемещения?",
  "client_submission_id": "example-physics-turn-01"
}
```

1. При старте запомните идентификатор отправки клиента. В событии сеанса получите `session_id` и `turn_id`. Беседа переживает много ходов. Путь, материал и вопрос имеют собственные идентификаторы.
2. Поток может содержать начало и конец этапов, фрагменты `content`, прогресс, операции, основания, структурированный результат и ошибку. Отдельную карточку показывают по её представлению. Наличие `done` говорит об окончании потока. Проверяйте также предшествующий `error` и сам результат.
3. Для уточнения в ожидающем ходе используют `submit_user_reply`. Если урок завершил ход выставлением карточки, её ответ идёт как новый ход с `mastery_answer` и точным `question_id`. Для отказа от вопроса есть `mastery_skip`. Обычный вопрос преподавателю может оставаться разговором.
4. После разрыва `subscribe_turn` или `subscribe_session` с `after_seq` запрашивает продолжение журнала. После известного номера события следует убрать повторные отображения. `check_active_turn` помогает узнать о текущей операции. Если исход сдачи неизвестен, сначала сверяют сохранённое состояние.
5. У `cancel_turn` есть собственный `command_id`. Прекращение озвучивания уже сформированного результата, отмена вычисления и аннулирование учебной оценки — три разных действия.

## Что ещё передаётся

[Контракт запроса](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/core/turn_request.py) включает параметры режима, вложения, настройки языка, выбор модели, персону, инструменты и ссылки на материалы. Среди специальных полей есть режим пути, идентификатор заметки, область просмотра материала и временная позиция медиа. У `capability_once` меняется только отдельный ход. Для ряда параметров важна разница между отсутствующим и пустым значением. Не собирайте полное тело запроса путём слепой подстановки пустых массивов.

Для эксплуатации полезны поиск и ветви бесед, восстановление, проверка готовности сервиса, статистика расхода и источники событий. Перед показом пользователю выделяйте публичное представление результата. Для долгой работы сохраняйте идентификатор операции отдельно от отображаемой реплики.

## Что уже проверено в Persea

[Адаптер A1](../../services/courses/engine/deeptutor/README.md) проверял ограниченный маршрут. [Отдельная проба](../discovery/experiments/persea-deeptutor-dialogue.py) использует настоящий процесс, HTTP и WebSocket с управляемыми ответами модели. Она подтверждает некоторые свойства возобновления, карточек и оценок. Наличие этих проб не означает, что все 755 HTTP-операций протестированы из Persea.

[Распределение ответственности](../discovery/persea-deeptutor-first.md) · [Техническая сверка](evidence.md)

## Исходники и руководство

[reference/turn-protocol.md](https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs/pages/en/docs/developers/reference/turn-protocol.md) · [contracts/turn_protocol.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/contracts/turn_protocol.py) · [app/facade.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/app/facade.py) · [session/turn_runtime.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/session/turn_runtime.py) · [guides/sdk.md](https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs/pages/en/docs/developers/guides/sdk.md) · [deeptutor_cli/main.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/main.py)
