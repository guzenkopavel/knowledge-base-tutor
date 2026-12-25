---
type: reference
title: "DeepTutor · Как проверяются ответы и назначаются повторения"
description: "Здесь различаются проверка одной работы, освоение цели, повторение вопроса и запись в общий профиль. Для создания самих вопросов см. [банк и практика](practice.md)."
sources:
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/learning/mastery.py
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/learning/policy.py
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/learning/service.py
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/learning/semantic_assessment.py
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/learning/assessment.py
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/learning/review_strategy.py
---

# Как проверяются ответы и назначаются повторения

[Все возможности DeepTutor](index.md) · [Проверка версии](evidence.md) · 1.7.7 · `37d9d984`

Здесь различаются проверка одной работы, освоение цели, повторение вопроса и запись в общий профиль. Для создания самих вопросов см. [банк и практика](practice.md).

## Два пути к оценке ответа

Открытая карточка хранит ожидаемый ответ и закрытое объяснение на стороне движка. Для показа используют [публичное представление](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/learning/pending.py). Отправка `mastery_answer` может запустить [проверку ещё до генерации](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/session/turns/learning_adapter.py#L165). При обычной реплике модель может сама вызвать `mastery_grade`. Уточняющий вопрос `ask_user` обслуживает другой сценарий.

Возможны выбор варианта, короткий и открытый ответ, а также группа из 2–4 отдельных вопросов. Группу можно заполнять частями. Уже окончательно принятый ответ нельзя произвольно заменить повторной отправкой. Уточнение частичного решения может дополнять предыдущую попытку. Дефект вопроса исправляют через `mastery_repair_question`. Для новой самостоятельной пробы нужен новый подходящий вопрос.

[Проверка по ключу](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/learning/semantic_assessment.py#L66) различает однозначные варианты и некоторые эквивалентные записи числа. Если точного вывода нет, доступен смысловой разбор. Отсутствие вывода на первом этапе не равно ошибке ученика. В [общих типах](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/core/assessment.py) есть `correct`, `partial`, `incorrect`, `ungraded` и `voided`. Последние два нельзя сводить к неправильному ответу. У смыслового вердикта есть уверенность и недостающий элемент, который можно уточнить.

## Что открывает следующую цель

| Тип | Что учитывается | Что можно увидеть |
| --- | --- | --- |
| `memory`, `procedure` | Самостоятельные действующие попытки. Частичное выполнение даёт 0,5. Подсказанные и аннулированные исключаются из количественного условия | Порог 0,9. Текущее качество и факт, что порог когда-то достигнут, могут различаться |
| `concept`, `design` | Качественное заключение о понимании или проектном решении и необходимые подтверждения | Успешная качественная проверка отображается как 1,0. Это не статистическая вероятность |
| `required_visual_tasks` | Если точке назначены обязательные визуальные действия, проверяется их выполнение | Даже высокий показатель по другим действиям может оказаться недостаточным |
| `learner_mastery_overrides` | Явное заявление ученика «уже знаю» | Путь может продвинуться с происхождением `learner` без новой попытки. `system` означает другой источник решения |

`compute_mastery` берёт до пяти последних значений. Веса от старого к новому — 0,50, 0,70, 0,85, 0,95, 1,00. Для более короткой истории используется правый конец ряда. Потолок после одной попытки равен 0,5, после двух — 0,8. Три самостоятельных правильных ответа дают 1,0. Если затем ошибиться, текущая оценка снизится, а уже достигнутое прохождение может сохраниться. Аннулирование попытки, на которой держался результат, меняет основание прохождения.

## Три разных расписания

| Где | За что отвечает | Что проверить |
| --- | --- | --- |
| [Mastery Scheduler](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/learning/scheduler.py) | Повторение цели пути с учётом истории и типа | Есть четыре стандартных стратегии для длительного обучения, экзамена, языков и естественных наук. Можно создать свою. К пути привязывается снимок настроек, поэтому правка шаблона не переписывает прежний график |
| [Practice Scheduler](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/practice/scheduler.py) | Следующее предъявление карточки из банка | Шкала `again`, `hard`, `good`, `easy` и местные сутки. Используется алгоритм семейства SM-2. Обученная модель FSRS здесь не заявлена |
| [Календарь и задачи](planning.md) | Когда у человека есть время и какие действия запланированы | Календарное событие и очередность повторения имеют разные основания |

## Одна работа в нескольких интерфейсах

`record_assessment` ведёт текущую запись в банке и журнал попыток. Источники включают `deep_question`, `mastery_path`, `immersive_reading`, `book`, `partner_chat` и `import`. Для прямой связи с повторением нужны путь и ID точки. При повторной фиксации того же события важно сохранять идентичность попытки. Поздно пришедшее событие может вызвать пересчёт последовательности.

**Проверено на стенде.** Повтор одного внешнего результата дал одно обновление повторения и ноль новых попыток пути. В другом опыте число `1,67` засчитано при ключе `1,67 м/с`. Ответ после готовой подсказки в обычном тексте мог получить `independent=true`. [Условия и ограничения проб](../discovery/persea-deeptutor-first.md). Для отдельного профиля Persea нужно учитывать ещё и реально показанный фрагмент, условия задачи и намерение предъявить работу. Возможность вызвать внутреннюю функцию Python не доказывает наличие публичного API импорта зачёта.

## Исходники и руководство

[learning/mastery.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/learning/mastery.py) · [learning/policy.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/learning/policy.py) · [learning/service.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/learning/service.py) · [learning/semantic_assessment.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/learning/semantic_assessment.py) · [learning/assessment.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/learning/assessment.py) · [learning/review_strategy.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/learning/review_strategy.py)
