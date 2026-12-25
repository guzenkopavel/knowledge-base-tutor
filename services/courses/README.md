# Persea Courses v1

Локальный текстовый пилот для синтетических данных. Все команды выполняются из корня репозитория. Требуются Docker, uv, Python 3.13, Node 22.13+ с npm, OpenSSL. На стенде использовались Python 3.13.14, PostgreSQL 16.4, Chrome, Playwright 1.66.1. [Архитектура и расширение](../../KnowledgeBase/architecture/persea-courses.md) · [Протокол](../../packages/courses-contracts/openapi.json) · [Веб](../../apps/courses-web/README.md).

## Первый запуск

В чистом дереве создайте окружение и соберите клиент. Не переустанавливайте зависимости в дереве другого разработчика.

```sh
uv venv --python 3.13 .venv
uv pip install -r services/courses/requirements.txt
npm ci
npm run build -w @persea/courses-web
sh services/courses/bootstrap.sh
. "$HOME/.local/share/persea-courses/local.env"
.venv/bin/python -m services.courses.pilot --publish --new-learner
sh services/courses/run.sh
```

Откройте [курс](http://127.0.0.1:18550). В другой вкладке терминала на macOS скопируйте код командой `pbcopy < "$HOME/.local/share/persea-courses/learner"`, вставьте в поле входа. После входа очистите буфер. Код даёт доступ к одному тестовому аккаунту. Повторный запуск с `--new-learner` создаёт нового ученика и заменяет локальный файл кода. Старое зачисление сохраняется. Чтобы вернуться к тому же ученику, оставьте прежний код.

По умолчанию новые регистрации идут на ReferenceAdapter. Для локального режима DeepTutor без платных вызовов следуйте [инструкции Ollama](../../scripts/learning_lab/local-model.md). Для DeepTutor с OpenRouter перед run.sh выполните следующие команды в той же оболочке. Для полного переключения обратно сохраните оба маршрута до окончания всех переносов. Смена COURSES_ENGINE затрагивает только новые зачисления. Внешние вызовы расходуют баланс модели.

```sh
export COURSES_ROUTES=reference,deeptutor COURSES_ENGINE=deeptutor
export COURSES_ROUTER_ENV=/absolute/path/to/private/.env
export COURSES_DEEPTUTOR_ROOT="$HOME/.local/share/persea-deeptutor"
.venv/bin/python -m services.courses.engine.deeptutor.probe
```

[Требования к неизменённому DeepTutor и ключам](engine/deeptutor/README.md). В файле нужны OPENROUTER_API_KEY и OPENROUTER_LLM_MODEL. API работает только на loopback. Не открывайте доступ из сети. Локальные процессы на этом компьютере считаются доверенными. Встроенный шлюз изолирует инструменты модели, сетевой песочницы ОС нет.

## Процессы и состояние

- bootstrap.sh создаёт отдельный контейнер persea-courses-pg-18549 и роль companion_courses. Секреты и тестовые коды находятся вне git в COURSES_HOME. Запускайте bootstrap повторно для запуска остановленного контейнера. Для второго окружения задайте отдельные COURSES_HOME и COURSES_DB_PORT до bootstrap, затем используйте его local.env. Для другого порта HTTP согласуйте COURSES_ORIGIN в этом файле с портом запуска. Домен и порт должны быть точными.
- run.sh повторно проверяет миграции и редакцию, запускает HTTP, worker и transfer. Ctrl+C останавливает эти процессы. База и приватные каталоги остаются. Команда `docker stop persea-courses-pg-18549` останавливает только пилот. При переносе окружения сохраняйте согласованную копию PostgreSQL и COURSES_HOME при остановленных процессах. Для отката программы проверьте совместимость схемы на копии, не удаляйте историю миграций.
- После загрузки local.env отдельные команды запуска — `.venv/bin/python -m uvicorn services.courses.http:create_app --factory --host 127.0.0.1 --port 18550 --no-access-log`, `.venv/bin/python -m services.courses.worker`, `.venv/bin/python -m services.courses.transfer`. У всех одинаковые COURSES_HOME, COURSES_DSN, COURSES_PILOT, COURSES_SERVER_A/B, COURSES_ROUTES. Не логируйте заголовки, тело, параметры пути или содержимое env.
- `GET /health/ready` проверяет доступность основного хранилища. `.venv/bin/python -m services.courses.diagnostics` даёт состояния, очередь (всего, на ручной сверке, максимальный возраст в секундах), переносы и очистку. С аргументом operationId показывает поколение, версию, исход, число аренд, причину и секунды. Запускайте только под локальной учётной записью оператора.
- При установке исправлений PR 2 остановите обработчики Courses, примените миграцию Memory 0114 и обновите Memory. Затем установите Courses 0008 и обновите сервер, обработчики и клиент. Миграция сохраняет старые неопределённые отправки на сверке. При возврате к прежней сборке сохраните таблицы и историю отправок. Перед откатом исключите одновременную работу обработчиков разных версий.
- `reconciling` означает, что подтверждения нет. Сначала восстановите исходный маршрут, проверьте авторизацию, идентификатор шага и квитанцию. Аренда длится 180 секунд, до пяти взятий задания с задержкой. После исчерпания попыток или requires_review автоматическая отправка остановлена. Не отправляйте текст заново. Для повторной **сверки** по прежнему ключу после устранения причины оператор может запустить `.venv/bin/python -m services.courses.diagnostics --reconcile OPERATION_UUID`. Оператор восстанавливает таймер. Шаг с установленным dispatch_started допускает только запрос квитанции. При доказанном отсутствии отправки выполняется исходная команда. Ручного присвоения зачёта нет.
- Истёкшие данные ответа и подтверждения очищаются после семи суток для закрытых операций. Отложенные шаги сохраняются. Старая привязка хранится семь суток, отменённая копия идёт в очистку сразу. При отзыве аккаунта отключаются также неактивные поколения. Если поставщик выключен, очередь очистки сохраняется до восстановления соответствующего маршрута. Отзыв и очистка принадлежат процессу transfer. Приватные записи действующего движка существуют до удаления привязки. Для реальных пользователей нужна отдельная политика хранения и контроля данных.

## Воспроизведение

Сначала запустите `npm run build && npm run check && npm test`. Веб-тест Voice использует собранный dist. Для Courses нужны также `npm run build -w @persea/courses-web` и `.venv/bin/ruff check services/courses`.

1. С выключенными работниками на отдельной пустой очереди после bootstrap и загрузки local.env выполните `COURSES_QUEUE_TEST=1 .venv/bin/python -m services.courses.conformance --engine reference -q`. Сценарии реальной модели, негативных проверок и переноса запускаются отдельно, их пропуски в этой команде ожидаемы.
2. Для проверок отказов выделите 18552 и 18572, следуйте разделу «Как повторить» в отчёте. При повторном использовании старой базы сначала примените новые миграции через pilot. Не смешивайте две проверки, каждая из которых забирает следующий элемент очереди.
3. Для реального адаптера загрузите переменные живого режима и задайте `COURSES_LIVE=1 .venv/bin/python -m pytest -q services/courses/tests/test_deeptutor.py`. Для A01–A11 опубликуйте A1, запустите worker с обоими маршрутами и отдельно `COURSES_CASES=1 COURSES_TEST_ENGINE=deeptutor .venv/bin/python -m pytest -q services/courses/tests/test_cases.py`. Повторите с reference. Два дополнительных процесса worker ускоряют прогон.
4. Для проверки переноса создайте отдельную базу, без внешнего worker. Тесты запускают шаги сами.

```sh
export COURSES_HOME="$HOME/.local/share/persea-courses-transfers" COURSES_DB_PORT=18553
sh services/courses/bootstrap.sh
. "$COURSES_HOME/local.env"
export COURSES_ROUTES=reference,deeptutor
COURSES_TRANSFER_TEST=1 .venv/bin/python -m pytest -q services/courses/tests/test_transfer.py
```

5. Для Chrome нужны чистые ученики, Playwright и собранный клиент. Скрипты запуска и сравнения находятся в отчётах, связанных из [статьи](../../KnowledgeBase/architecture/persea-courses.md). Для повторной браузерной проверки используйте новую пару логинов либо отдельный стенд. В тестах с реальной моделью не меняйте ожидаемые критерии при сетевом сбое.
