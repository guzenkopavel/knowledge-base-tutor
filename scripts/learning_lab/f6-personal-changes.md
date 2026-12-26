# Проверка изменений Ф6 и А-17

Сценарий использует отдельный синтетический экземпляр. Не публикуйте эти редакции
в demo. Сначала согласуйте окно локальной модели со стендом. Выберите новое имя
экземпляра и свободные loopback-порты. Примеры ниже используют 19671 и 19670.

## Изолированная проверка

```sh
LEARNING_LAB_TEST=1 LEARNING_LAB_TEST_NAMESPACE=f6policy \
  .venv/bin/python -m pytest -q -s services/courses/tests/test_personal_changes_f6.py
.venv/bin/python -m pytest -q services/courses/tests/test_f6_change_requirements.py
```

Первый тест использует реальные PostgreSQL, Library и HTTP Courses, а преподаватель
и перестановка модулей управляются тестовым исполнителем. Проверяются фиксированная
и гибкая программы, отказ и согласие, повтор ключа, устаревший отпечаток,
короткое окно, языки и независимость другого зачисления.

## Наблюдение с преподавателем

Откройте одну оболочку под владельцем временной среды. Все команды этого
раздела выполняйте в ней. При выходе её процессы и выделенные ресурсы будут
остановлены и очищены.

```sh
.venv/bin/python -B -m scripts.learning_lab.session -- zsh -i
```

Запустите Library в фоне и дождитесь готовности

```sh
export F6_INSTANCE=f6-change-pilot-check1
export LIBRARY_URL=http://127.0.0.1:19671
export COURSES_LESSON_TOOLS=1
.venv/bin/python -m scripts.learning_lab.library --instance "$F6_INSTANCE" --serve --port 19671 &
until curl --silent --fail http://127.0.0.1:19671/openapi.json >/dev/null; do sleep 1; done
```

После готовности Library опубликуйте редакции. Команда
откажется работать с существующими курсами или именем вне выделенного префикса.
Она выводит публичные ID редакций. Сохраните соответствие имени и ID.

```sh
export F6_INSTANCE=f6-change-pilot-check1
export LIBRARY_URL=http://127.0.0.1:19671
export COURSES_LESSON_TOOLS=1
.venv/bin/python -m scripts.learning_lab.f6_changes --instance "$F6_INSTANCE"
```

В той же оболочке запустите Web и обработчики.

```sh
.venv/bin/python -m scripts.learning_lab.web --instance "$F6_INSTANCE" --port 19670 &
.venv/bin/python -m scripts.learning_lab.web --instance "$F6_INSTANCE" --port 19670 --worker learning &
.venv/bin/python -m scripts.learning_lab.web --instance "$F6_INSTANCE" --port 19670 --worker meeting-review &
.venv/bin/python -m scripts.learning_lab.web --instance "$F6_INSTANCE" --port 19670 --worker transfer &
```

Откройте [учебную мастерскую](http://127.0.0.1:19670/?learning=1) под синтетическим
учеником. При необходимости выберите исходную редакцию по ID через штатное
зачисление Courses. Для зачисления на закреплённую редакцию подставьте её
публичный ID и имя редакции из вывода публикации. Команда создаёт новое
зачисление для синтетического ученика.

```sh
export EDITION_ID=PUBLIC_ID EDITION_NAME=EDITION_NAME_FROM_OUTPUT
.venv/bin/python - <<'PY'
import os
import uuid
import httpx
from scripts.learning_lab.f6_changes import acceptance_manifests
from scripts.learning_lab.fixtures import lab_actors

base = "http://127.0.0.1:19670"
manifest = next(m for m in acceptance_manifests() if m["edition"] == os.environ["EDITION_NAME"])
with httpx.Client(base_url=base, trust_env=False, timeout=90) as client:
    login = client.post("/lab/login/learner", headers={"Origin": base})
    login.raise_for_status()
    response = client.post("/v2/courses/enrollments", headers={
        "Origin": base, "X-CSRF-Token": login.json()["csrf"],
        "If-Match": '"0"', "Idempotency-Key": str(uuid.uuid4()),
    }, json={"editionId": os.environ["EDITION_ID"],
             "teacherId": lab_actors()["teacher"]["subject_id"],
             "capabilities": [*manifest["requiredCapabilities"], "mastery.v1"]})
    response.raise_for_status()
    print("Открыть после подготовки", base + "/?learning=1&enrollment=" + response.json()["resourceId"])
PY
```

Для изменений используйте предпросмотр личной программы.

1. В фиксированной Ф6 добавьте график как вспомогательный материал. Требования
   должны сохраниться. Попытка добавить обязательное чтение графика должна
   завершиться отказом без изменения программы.
2. В гибкой Ф6 предложите обязательное чтение графика. Сначала откажитесь,
   затем заново откройте предложение и подтвердите его. Проверьте причины,
   отдельную проверку чтения, короткое окно с переносом остатка и языки.
3. В А-17 предложите замену результата темы. В фиксированной программе
   замена запрещена. В гибкой проверьте отказ и затем явное согласие.
4. При открытом вопросе предложите допустимую перестановку тем. Проверьте
   сохранность вопроса до решения, отсутствие применения после отказа и
   сохранение принятого порядка после согласия. Другое зачисление не меняется.

Сверяйте квитанции и последующий разбор. Свободный выбор преподавателя может
дать объяснение вместо карточки. Такой исход отмечайте отдельно. Остановите
оболочку командой `exit` после проверки. Временная БД очищается при выходе.

## Автоматизированный проход гибкой Ф6

После согласования слота модели выполните отдельный опт-ин тест

```sh
LEARNING_LAB_TEST=1 LEARNING_LAB_TEST_NAMESPACE=f6live \
  COURSES_LIVE_F6_CHANGES=1 .venv/bin/python -m pytest -q -s \
  services/courses/tests/test_live_f6_changes.py
```

Тест использует реальные DeepTutor, Library, PostgreSQL и HTTP Courses.
Он предлагает изменение, фиксирует отказ, повторно запрашивает согласие и
проверяет применение. Если открытая работа мешает применению, встреча закрывается
штатным запросом. Открытая попытка не сдаётся автоматически. При выборе
преподавателем несовместимого действия тест завершится с указанием статуса.
Тест останавливает только свои процессы. Это проверка HTTP, без браузера.

## Потеря ответа локального поставщика

В согласованное окно модели выполните один опт-ин тест

```sh
COURSES_LIVE_PROVIDER_FAULT=1 .venv/bin/python -m pytest -q \
  services/courses/tests/test_live_provider_fault.py
```

Тест создаёт отдельный временный журнал DeepTutor. Loopback-прокси передаёт
один запрос закреплённой модели и закрывает соединение после ответа Ollama.
Проверяется отсутствие повторной отправки при сверке и повторе ключа.
Это проверка границы поставщика, она не подтверждает работу второго браузера
или физического микрофона при обрыве. Без переменной тест пропускается.
