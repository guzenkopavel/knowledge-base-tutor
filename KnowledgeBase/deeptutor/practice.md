---
type: reference
title: "DeepTutor · Как генерировать задания, вести банк и разбирать ошибки"
description: "Откройте эту страницу для генерации теста, упражнений по образцу, импорта таблицы, диагностики слабых мест и решения по фотографии."
sources:
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs/pages/en/docs/learning-workspace/questions.md
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/runtime/request_contracts.py
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/agents/question/pipeline.py
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/practice/importing.py
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/practice/analytics.py
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs-for-dev/PRACTICE.md
---

# Как генерировать задания, вести банк и разбирать ошибки

[Все возможности DeepTutor](index.md) · [Проверка версии](evidence.md) · 1.7.7 · `37d9d984`

Откройте эту страницу для генерации теста, упражнений по образцу, импорта таблицы, диагностики слабых мест и решения по фотографии.

## Какой режим подходит

| Нужно | Точка входа | Результат |
| --- | --- | --- |
| Построить набор по теме | `deep_question`, псевдоним `quiz`, режим `custom` | Отдельные вопросы с параметрами сложности, количества и типов |
| Составить похожее по переданному образцу | `deep_question`, режим `mimic`, [разбор примера](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/agents/question/mimic_source.py) | Новые задания по структуре исходного материала |
| Проверить цель на конкретном этапе | `mastery_quiz` внутри [пути](mastery.md) | Зарегистрированный вопрос с привязкой к цели, попытке и состоянию урока |
| Потренироваться на накопленном | `/learning/practice`, банк, `question_bank` | Очередь на сегодня, работа с ошибками, повторение или отбор вопросов |
| Разобрать трудное решение | `deep_solve`, для изображений см. [решение по фото](research.md) | Диалог и ход рассуждения по задаче, условия помощи важны для оценки |

## Генерация

В [конфигурации](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/runtime/request_contracts.py#L39) есть тема, сложность, разрешённые типы и желаемое число каждого типа. Для `num_questions` указан диапазон 1–50, для `max_questions` отдельный диапазон 1–100. Это разные параметры. Пустой список типов даёт планировщику свободу выбора. При заданной разбивке сумму согласуют с общим количеством. Параметры шаблона и источника для режима по образцу проверяют отдельно.

В модуле есть планирование и создание вопросов. Движок также предоставляет отдельные каналы `/ws/questions/generate`, `/ws/questions/mimic` и `/ws/questions/judge`. Формат этих сообщений нужно сверять с соответствующим [обработчиком](catalog/interfaces.md). Пересылка туда обычного `start_turn` не следует из поддержки основного `/ws`.

## Импорт и занятия

1. В качестве назначения выбирают банк или ошибки. Поддерживаются XLSX, CSV, TSV и JSON. Руководство указывает до 500 вопросов и 5 МБ. Для XLSX берут активный лист. Нужны условие и правильный ответ.
2. Сначала показывается предварительный разбор со статусом строк. На подтверждении формируется импорт. Для уже знакомого вопроса проверьте предсказанный результат сопоставления, прежде чем считать запись новой.
3. В банке есть организация по тегам и состоянию, избранное или отбор трудных заданий в зависимости от представления. Проверка ответа и самооценка воспроизведения служат разным целям. В API практики ищите `/api/question-notebook/practice`.
4. При разборе ошибок полезны сохранённая формулировка, последняя работа, правильный ответ, объяснение и история. Приоритет повтора зависит и от действий самого ученика. [Проверки и расписания](assessment.md) объясняют, почему высокий результат в этом списке не гарантирует прохождения курса.

**Пример.** Из поездки F1 можно построить упражнения на остановку, длину пути и проекцию скорости. Чтобы проверить перенос, понадобится незнакомый случай. Простая перестановка вариантов уже показанного вопроса с раскрытым ответом плохо проверяет самостоятельность.

[HTTP банка и практики](catalog/http-courses.md#question-notebook) · [Все инструменты](catalog/tools.md)

## Исходники и руководство

[learning-workspace/questions.md](https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs/pages/en/docs/learning-workspace/questions.md) · [runtime/request_contracts.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/runtime/request_contracts.py) · [question/pipeline.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/agents/question/pipeline.py) · [practice/importing.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/practice/importing.py) · [practice/analytics.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/practice/analytics.py) · [docs-for-dev/PRACTICE.md](https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs-for-dev/PRACTICE.md)
