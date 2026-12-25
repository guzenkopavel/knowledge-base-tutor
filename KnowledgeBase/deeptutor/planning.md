---
type: reference
title: "DeepTutor · Планирование, календарь и работа в фоне"
description: "В DeepTutor есть несколько способов вернуться к учёбе. Выберите тот, который соответствует намерению ученика."
sources:
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs/pages/en/docs/learning-workspace/calendar.md
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs/pages/en/docs/learning-workspace/task-board.md
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/task_board.py
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/cron/service.py
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/cron/executor.py
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/calendar.py
---

# Планирование, календарь и работа в фоне

[Все возможности DeepTutor](index.md) · [Проверка версии](evidence.md) · 1.7.7 · `37d9d984`

В DeepTutor есть несколько способов вернуться к учёбе. Выберите тот, который соответствует намерению ученика.

## Какой объект создавать

| Намерение | Механизм | Что произойдёт |
| --- | --- | --- |
| «В четверг с 18 до 19 у меня физика» | Событие календаря | Резерв времени, повторяемость, напоминания, детали места и заметка. Событие принадлежит аккаунту |
| «До четверга закончить расчёт» | Карточка Task Board | Название, описание, локальная календарная дата, состояние `todo`, `doing` или `done`. Можно связать с беседой |
| «Каждый понедельник подготовь подборку» | `cron`, запланированное действие | Выполнение инструкции от имени владельца в беседе или у партнёра. Возможно потребление ресурсов модели |
| «Снова спроси сложный термин» | Банк Practice | Следующее предъявление в очереди конкретных вопросов |
| «Проверь, сохранился ли навык» | Повторение Mastery Path | Следующая проверка цели в зависимости от её типа и накопленных результатов |
| «Продолжим исследование на следующем занятии» | Журнал и состояние беседы | Передача контекста, которая сама по себе не ставит событие или срок |

## Как получить повторения одного пути

Используйте [чтение темы](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/mastery_path.py#L672) `GET /api/mastery-paths/topics/{path_id}`. [Обработчик](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/mastery_path.py#L455) возвращает `next`, `reviews`, `review_settings` и `path_revision`. В очередь для показа попадают [освоенные точки](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/learning/policy.py#L211). Для каждой видны цель, срок `due_at`, признак наступления срока `due`, причина и доступные ссылки на основания. Состояние повторения после неудачной попытки ещё не означает задание в этом списке.

[Проекция чтения](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/mastery_path.py#L405) пересобирается на текущий момент. В [синтетической пробе Ф6](../discovery/experiments/persea-deeptutor-revisions.py) до срока локальный путь завершён, через две секунды при той же версии ближайшее действие уже повторение. При записи другой даты сохранился ID. [Идентификатор](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/learning/scheduler.py#L502) строится из ID учебной точки. Проба вызывает обработчик напрямую на временной базе, время и изменение срока заданы вручную.

Поэтому при возвращении к занятию нужно перечитать состояние даже без новых событий. [Наставник Persea](../product/persea-learning-domain.md#личная-редакция-прогресс-и-расписание) использует предложенную дату, согласует окно между курсами и отдельно отслеживает срок сдачи и действие зачёта. Для смены окна не нужно отправлять ответ в DeepTutor.

## Календарь и задача

В интерфейсе календаря поверх собственных событий показываются слои текущей рабочей области — задачи, повторения, инструкции по расписанию и следы активности. При переключении проекта личные события сохраняются. Есть поиск, выгрузка ICS, блоки времени для задач, поток изменений и операция отмены. У доски есть собственное представление по рабочим областям и связи карточек с беседами.

Срок задачи хранится как день без перевода через UTC. Для повторяющегося события с часами и для общей очереди повторения необходимо учитывать часовой пояс. Одинаковая дата в разных источниках не означает одно и то же обязательство.

## Автоматизация

У `CronSchedule` есть однократное время `at`, интервал `every` и выражение `cron`. Запуск связан с владельцем, состояние и история запусков учитываются отдельно. Фоновая синхронизация [источников KB](knowledge.md) зарегистрирована собственными службами. Запланированный запрос модели и синхронизация корпуса решают разные задачи.

**Для наставника Persea.** Можно переиспользовать события, связи с беседой и рекомендации обоих расписаний. Ученик может иметь четыре повтора, домашнюю работу и только двадцать минут. Решение, что перенести между курсами и какую нагрузку не превышать, в исследованных механизмах не подтверждено как готовый общий оптимизатор. [Проработка общего плана](../discovery/persea-learning-plan.md).

[HTTP календаря](catalog/http-courses.md#calendar) · [Доска](catalog/http-courses.md#task-board) · [Фоновые службы](catalog/runtime.md#фоновые-службы-модулей)

## Исходники и руководство

[learning-workspace/calendar.md](https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs/pages/en/docs/learning-workspace/calendar.md) · [learning-workspace/task-board.md](https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs/pages/en/docs/learning-workspace/task-board.md) · [services/task_board.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/task_board.py) · [cron/service.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/cron/service.py) · [cron/executor.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/cron/executor.py) · [routers/calendar.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/calendar.py)
