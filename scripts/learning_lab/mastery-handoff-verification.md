# Проверки переноса T-DT6

Проверки выполняются в изолированных PostgreSQL и Library. Тестовый
преподаватель воспроизводит границу нативного порта, независимый исполнитель
и запись работ работают штатно. Отдельные проверки реального SDK приведены
в [журнале плана](../../KnowledgeBase/SDD/changes/persea-learning-core/tasks.md).
Результаты живого пилота учитываются отдельно.

| Условие | Доказательство | Уровень и остаток |
| --- | --- | --- |
| Открытая работа, показ, диктовка, согласие | [HTTP handoff](../../services/courses/tests/test_mastery_handoff.py) | PG, Library, тестовый преподаватель. Проверяются две формы ответа, сохранение происхождения и поздний голосовой допуск |
| Повтор подготовки и отмена | [HTTP handoff](../../services/courses/tests/test_mastery_handoff.py) | PG, повтор ключа, отмена и новое поколение |
| Работа после переключения и возврат | [HTTP handoff](../../services/courses/tests/test_mastery_handoff.py) | PG, независимый исполнитель, разбор по критериям после возврата |
| Поздние команды и права управления | [HTTP handoff](../../services/courses/tests/test_mastery_handoff.py) | Старые команды и допуски отклоняются, вопрос сохраняется при закрытии встречи |
| Отзыв опоры | [HTTP handoff](../../services/courses/tests/test_mastery_handoff.py) | Отказ проверки ранее разрешённого источника |
| Ожидающее изменение программы | [HTTP handoff](../../services/courses/tests/test_mastery_handoff.py) | Старое согласие требует сверки, прежний черновик не применяется автоматически |
| Сроки повторения | [Проверки плана](../../services/courses/tests/test_plan_mastery_read.py) | Чтение закреплённого расписания; проверка переноса срока требует отдельного прохода |
| Отсутствующий компонент и неполный снимок | [Проверки версии и снимка](../../services/courses/tests/test_mastery_handoff_guards.py), [HTTP handoff](../../services/courses/tests/test_mastery_handoff.py) | Проверка отсутствующего и старого Git-источника, отказ импорта до записи. HTTP проверяет паузу и отмену |
| Memory недоступна | [HTTP handoff](../../services/courses/tests/test_mastery_handoff.py) | Courses не обращается к Memory при переносе. Живой SDK с отключённой Memory проверяется отдельно |
| Согласие и помощь | [HTTP handoff](../../services/courses/tests/test_mastery_handoff.py) | 2026-12-25, PG/HTTP, `False-True` прошёл за 30,42 с. Открытая работа с принятым или отклонённым переходом в тренировку блокирует перенос. После сдачи сохраняются отмеченная помощь и согласие. `queued`, `sent`, `unknown` блокируют перенос до сверки |
| Скорость показа | [test_teacher_learner_control_and_device_fences](../../services/courses/tests/test_lesson_controls.py) | Изолированный PG, скорость 0,5×, передача управления, отказ неверной скорости и сохранение позиции |

Команда из корня проекта

```sh
LEARNING_LAB_TEST=1 .venv/bin/python -B -m pytest -q -p no:cacheprovider services/courses/tests/test_mastery_handoff.py
.venv/bin/python -B -m pytest -q -p no:cacheprovider services/courses/tests/test_mastery_handoff_guards.py
```
