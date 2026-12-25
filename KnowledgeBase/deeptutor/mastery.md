---
type: reference
title: "DeepTutor · Как DeepTutor строит программу и ведёт урок"
description: "Когда нужна программа с накоплением прогресса, посмотрите Mastery Path. Для сборника объяснений и упражнений есть [книга](books.md), для обычного разговора с продолжением — [журнал](memory.md)."
sources:
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs/pages/en/docs/learning-workspace/mastery.md
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/learning/models.py
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/learning/policy.py
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/mastery/tools.py
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/learning/storage.py
---

# Как DeepTutor строит программу и ведёт урок

[Все возможности DeepTutor](index.md) · [Проверка версии](evidence.md) · 1.7.7 · `37d9d984`

Когда нужна программа с накоплением прогресса, посмотрите Mastery Path. Для сборника объяснений и упражнений есть [книга](books.md), для обычного разговора с продолжением — [журнал](memory.md).

## Что сохраняется между встречами

Путь объединяет тему, материалы, согласованную структуру и состояние учёбы. Внутри темы можно завести несколько бесед и возвращаться к прежним. Новая беседа по тому же пути и создание новой темы дают разные результаты. Если нужен другой стиль объяснения без потери достигнутого, сначала проверьте привязку к пути.

| Объект | Зачем нужен |
| --- | --- |
| `MasteryTopic`, `TopicSource` | Тема и прикреплённые к ней основания. Подготовку источников отделяют от построения учебной карты |
| `LearningProgress`, `LearningModule` | Состояние одного пути и упорядоченные разделы. Внутреннее поле `book_id` у пути историческое. Оно не устанавливает связь с объектом Interactive Book |
| `KnowledgePoint` | Конкретная цель внутри модуля с типом проверки. Одинаковое название в двух программах не доказывает эквивалентность |
| `MasteryInteraction`, `PendingQuestion` | Жизненный цикл поставленного вопроса и карточка, ожидающая действия |
| `QuizAttempt`, `LearningEvidence` | Ответ с решением проверяющего и сведения, используемые при повторениях. [Разница в оценивании](assessment.md) |
| `MasteryPathLease`, история событий | Координация изменений при нескольких беседах. Открытие ещё одного окна не создаёт независимую копию прогресса |

Состояние находится в SQLite рабочей области. Хранилище учитывает редакции, переносит старые файлы и отдельно ведёт операции с вопросами. Клиенту подходят [API](catalog/http-courses.md#mastery-paths) и [события](catalog/interfaces.md). Прямое изменение таблиц обходит согласование прогресса.

## Создать, изменить или продолжить

1. Через тему задают предмет, цель и источники. Возможны предварительное построение структуры по материалам и передача готового описания модулей. Девять видов источников и различия между импортом и генерацией разобраны в [создании курса](authoring.md). Смотрите [подготовку темы](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/learning/topic_generation.py) и [материалы](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/learning/topic_materials.py).
2. В `outline` преподаватель составляет и пересматривает карту через `mastery_build` и `mastery_revise`. При изменениях важны устойчивые идентификаторы. [Редакции карты](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/learning/outline_revision.py) и [связи целей](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/learning/objective_relations.py) стоит изучить до переноса прежней программы. Наличие связей само по себе не устанавливает обязательный порядок всех пререквизитов.
3. В `study` преподаватель проходит программу. В `review` можно вернуться к освоенному, в том числе до срока повторения. Для переходов есть `mastery_mode`. [Правила режима](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/mastery/mode.py) разделяют изменение карты и проверку. Незнакомое название режима не создаёт новых ограничений. Отдельный режим экзамена здесь не заявлен.
4. Навигация доступна через `mastery_topics`, `mastery_sessions`, `mastery_open_session`, `mastery_new_session` и переключение пути. Ученик может отложить цель, пропустить вопрос или продолжить позднее. Эти действия стоит хранить раздельно.

## Кто выбирает следующий шаг

Функция [next_objective](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/learning/policy.py#L314) сначала проверяет открытый вопрос, затем наступившие повторения с учётом отложенных целей, затем очередь ещё не освоенных точек. Если работы не осталось, путь может завершиться. При первой встрече допускается проба или объяснение по предпочтению `teach_first`. Текущая рекомендация сообщает модели тип цели и причину шага.

[MasteryLoop](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/mastery/loop.py) получает актуальное состояние до генерации. [Подготовка контекста](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/mastery/pipeline.py) сверяет пакет урока при новых обращениях к модели. Преподаватель решает, какой вопрос задать, как объяснить ошибку и когда вернуться к теме. Движок сохраняет результат действий. Поэтому при интеграции интересны как текст, так и вызванные операции.

## Источник, объяснение и практика

- `mastery_prepare_lesson` собирает опоры для текущей цели. [Пакет доказательств](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/learning/lesson_evidence.py) позволяет различить покрытие объяснения, задания и решения. Подбор материала и фактический показ страницы — разные действия.
- `mastery_profile` и [наблюдения преподавателя](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/learning/teaching.py) помогают адаптировать подачу. `mastery_note_explained` фиксирует объяснение. Прослушанный пример сам по себе не закрывает цель.
- `mastery_quiz` создаёт карточку. При постановке вопроса ход может закончиться без заключительной фразы. Для возвращения есть `pending_action=resume` с исходным идентификатором. `mastery_grade` проверяет ответ, `mastery_assess` — качественное исполнение.
- `mastery_record` читает завершённые проверки этого пути, включая прежние беседы. Для продолжения чтения списка используется редакция пути. Записи открытых и аннулированных ответов не следует искать среди подтверждённых работ.
- [Визуальная практика](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/learning/visual_practice.py) нужна, когда задание опирается на изображение. Для проверки чтения графика важна сама доступная иллюстрация. Текст с готовым выводом меняет условия самостоятельности.

## Где заканчивается маршрут

Для Mobile AppSec можно связать работу с целями «различать владельца» и «обосновывать решение». Для физики можно использовать одну поездку в двух темах с разными действиями. Общность примера ещё не означает, что выполнение с линейкой подтверждает чтение графика. Версии национальной программы, глобальные ID компетенций и правила переноса между продуктами определяет [модель Persea](../product/persea-learning-domain.md).

## Исходники и руководство

[learning-workspace/mastery.md](https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs/pages/en/docs/learning-workspace/mastery.md) · [learning/models.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/learning/models.py) · [learning/policy.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/learning/policy.py) · [mastery/tools.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/mastery/tools.py) · [learning/storage.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/learning/storage.py)
