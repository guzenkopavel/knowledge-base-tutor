# Два диалога и память Persea

[Результаты и границы проверки](../../persea-english-mvp.md#память-между-диалогами--22-декабря-2026). Только изолированный локальный DeepTutor на порту 18081 с синтетическими данными. Вызовы модели платные. Журналы сохраняются вне репозитория. Нужны Docker, uv и Python 3.13.

Запуск из корня репозитория в отдельном Bash. Выбирайте свободный порт. Скрипты мигрируют две тестовые базы. Используйте только новый одноразовый контейнер с паролями из примера.

```bash
set -eu
export PYTHONPATH="$PWD" TEST_PG_PORT=18439 PYTHONDONTWRITEBYTECODE=1
export PERSEA_TEST_STATE="$(mktemp -d)"
dir=KnowledgeBase/discovery/experiments/persea-memory
uv venv --python 3.13 "$PERSEA_TEST_STATE/env"
py="$PERSEA_TEST_STATE/env/bin/python"
uv pip install --python "$py" -r services/common/requirements.txt httpx websockets
"$py" "$dir/dialog.py"
cid=$(docker run -d --rm -p "127.0.0.1:$TEST_PG_PORT:5432" \
  -e POSTGRES_PASSWORD=test-local -e MEMORY_DB_PASSWORD=test-memory \
  -e USER_PROFILE_DB_PASSWORD=test-user -e AGENT_PROFILE_DB_PASSWORD=test-agent \
  -e HINDSIGHT_DB_PASSWORD=test-hindsight \
  -v "$PWD/deploy/postgres/provision.sh:/docker-entrypoint-initdb.d/01-provision.sh:ro" \
  pgvector/pgvector@sha256:b513c48566e4777cd3370451400000c78eda6a08131d68f4c31d4a76f27bd8fd \
  postgres -c track_commit_timestamp=on -c max_prepared_transactions=32)
trap 'docker stop "$cid"' EXIT
for i in {1..60}; do
  if docker exec "$cid" pg_isready -h 127.0.0.1 -U postgres; then break; fi
  sleep 1
done
docker exec "$cid" pg_isready -h 127.0.0.1 -U postgres
"$py" "$dir/probe.py"
"$py" "$dir/cold.py"
```

dialog.py пишет журнал завершённых ходов. При обрыве сверить последний ход через GET /api/sessions/{session_id} перед повторным запуском с тем же каталогом. probe.py открывает отдельные HTTP-сервисы, проверяет авторство, области видимости и повторы команд. cold.py создаёт четыре новых чата по снимкам до добавления имени. При повторном запуске cold.py снова вызывает модель. В тесте нет выбора личности, реального показа реплик или автоматического включения памяти в продукт.

## Фоновая консолидация

[Результаты проверки](../../persea-english-mvp.md#автоматическая-консолидация-hindsight--22-декабря-2026). Отдельный запуск без probe.py и cold.py. Из предыдущего примера нужны только переменные окружения, venv и результаты dialog.py. Для повторного использования журналов задайте PERSEA_TEST_STATE равным их каталогу с cafe.jsonl, hotel.jsonl и intro.jsonl. Остановите предыдущую одноразовую БД. В корне нужен закрытый .env с OPENROUTER_API_KEY и OPENROUTER_LLM_MODEL без кавычек. Контейнер получает ключ через окружение. Проверка отправляет синтетические реплики и запросы на векторизацию в OpenRouter. Порты 18439 и 18441 и тестовая подсеть должны быть свободны.

В отдельном Bash из корня с указанными выше переменными выполните следующее.

```bash
set -eu
unset PERSEA_VERIFY_APP
export TEST_PG_PORT=18439 PYTHONPATH="$PWD" PYTHONDONTWRITEBYTECODE=1
dir=KnowledgeBase/discovery/experiments/persea-memory
py="$PERSEA_TEST_STATE/env/bin/python"
export HINDSIGHT_API_URL=http://127.0.0.1:18441
export HINDSIGHT_FENCE_DATABASE_URL=postgresql://companion_hindsight:test-hindsight@127.0.0.1:18439/companion_hindsight
docker network create --subnet 10.235.249.0/28 persea-bg-net
cleanup() {
  if [ -n "${hs:-}" ]; then docker stop -t 75 "$hs"; fi
  if [ -n "${pg:-}" ]; then docker stop "$pg"; fi
  docker network rm persea-bg-net
}
hs=''
pg=''
trap cleanup EXIT
pg=$(docker run -d --rm --name persea-bg-pg --network persea-bg-net \
  -p 127.0.0.1:18439:5432 -e POSTGRES_PASSWORD=test-local \
  -e MEMORY_DB_PASSWORD=test-memory -e USER_PROFILE_DB_PASSWORD=test-user \
  -e AGENT_PROFILE_DB_PASSWORD=test-agent -e HINDSIGHT_DB_PASSWORD=test-hindsight \
  -v "$PWD/deploy/postgres/provision.sh:/docker-entrypoint-initdb.d/01-provision.sh:ro" \
  pgvector/pgvector@sha256:b513c48566e4777cd3370451400000c78eda6a08131d68f4c31d4a76f27bd8fd \
  postgres -c track_commit_timestamp=on -c max_prepared_transactions=32)
for i in {1..60}; do
  if docker exec "$pg" pg_isready -h 127.0.0.1 -U postgres; then break; fi
  sleep 1
done
docker exec "$pg" pg_isready -h 127.0.0.1 -U postgres
hs=$("$py" "$dir/start_hindsight.py")
for i in {1..120}; do
  if curl -fs "$HINDSIGHT_API_URL/health" >/dev/null; then break; fi
  sleep 1
done
curl -fsS "$HINDSIGHT_API_URL/health"
"$py" -m services.memory.install_hindsight_fence
"$py" -u "$dir/background.py"
```

В тесте Memory запускает обработку после отправки всего журнала, обработчики работают самостоятельно. После завершения 37 источников проверяются счётчики, активные записи и выдача в новых сессиях. Результаты /context пишутся в hindsight/verified.jsonl в каталоге состояния. Для проверки с перезапуском API до остановки контейнеров выполните там же `PERSEA_VERIFY_APP=<идентификатор_из_строки_app> "$py" "$dir/background.py"`, заменив идентификатор вместе с угловыми скобками. Создаётся новый тестовый credential в тех же БД, события не переотправляются. Не используйте этот режим на общей базе. Одноразовые БД удаляются при выходе из оболочки.

## Естественные диалоги и поправки

Для нового теста с нуля создайте чистый каталог PERSEA_TEST_STATE и venv из первого раздела. Вместо dialog.py запустите из корня с работающим локальным DeepTutor следующие команды. Реплики ученицы синтетические, подготовлены заранее, ответы получаются от модели. Каждый ход открывает отдельный WebSocket. Не использовать для реальных данных.

```bash
for stage in intro cafe hotel change return check; do
  "$py" "$dir/natural_dialog.py" "$stage" || exit 1
done
```

Каждый из первых пяти этапов добавляет 15 обменов. В режиме check клиент подключается к исходным трём чатам и проверяет через GET последовательность вопросов. Эту проверку выполняйте один раз для каждого нового корпуса. Результаты хранятся в check-*.jsonl за пределами входных журналов. При прерывании сравните хвост истории DeepTutor и локальный файл до повтора.

Выполните раздел «Фоновая консолидация» с отдельным пустым PostgreSQL. Замените последнюю команду запуска background.py следующими двумя строками.

```bash
"$py" -u "$dir/background.py" --natural
"$py" -u "$dir/natural_compare.py"
```

Вместо интервала 65 с тест использует 5 с и окна ровно по 15 сообщений ученицы. События идут через штатный API, у тестового клиента нет разрешения memory.write_explicit. Во время воспроизведения цикл ждёт окончания первого этапа до отправки исправлений. Состояния профиля, содержимое пакетов /context и новые ответы сохраняются в hindsight/stages.jsonl. Первый столбец задаёт этап, второй содержит данные. Сравните before, immediate, after и final. Для каждой редакции выводятся субъект, факт, статус, версия профиля и признак текущей редакции. Проверьте, не осталось ли нескольких актуальных значений одного поля. Терминальные состояния conflict и retired требуют отдельного разбора.

natural_compare.py задаёт одинаковый вопрос в четырёх новых чатах по сохранённым синтетическим пакетам с разными поисковыми запросами. Это офлайн-сравнение снимков. Перед использованием данных в продукте нужно проверять права и актуальность заново. Результаты генерации могут отличаться. Время в журнале соответствует воспроизведению, тест не моделирует многодневную паузу.

Для следующих проверок оставьте тестовые контейнеры запущенными до конца серии. Передайте идентификатор из строки app основного запуска. Дополнительные проходы открывают экземпляры API с тестовыми правами на тех же БД. В основном опыте нейтральные запросы выполнялись после обновления профиля, пока последняя сводка кафе ещё собиралась.

```bash
export PERSEA_VERIFY_APP="${PERSEA_VERIFY_APP:?set the test app id first}"
for mode in --neutral --wide --boundary; do
  "$py" -u "$dir/background.py" --natural "$mode" || exit 1
done
"$py" "$dir/natural_isolated.py"
```

В режиме --neutral проверяются дополнительные запросы в новых чатах. В --wide повторяется чтение с лимитом 4096 токенов, в --boundary с четырьмя лимитами для «альте». natural_isolated.py передаёт только текст rendered и вопрос в отдельные запросы к той же модели через OpenRouter. Чат DeepTutor имеет собственную память даже с пустыми memory_references. Сравнение идёт по ответам, исходным блокам и полям, а не по точному совпадению формулировок. Ответы сохраняются в hindsight/isolated.jsonl, уже выполненные ключи пропускаются. Для нового полного опыта нужен новый каталог и чистые БД.

## Изоляция DeepTutor 37d9d984

Используйте отдельный DEEPTUTOR_HOME с синтетическим журналом, отдельным окружением DeepTutor и настройками модели. PERSEA_TEST_STATE указывает на каталог natural с hindsight/stages.jsonl. Команды выполняются из корня монорепозитория. Переменная DT указывает на checkout DeepTutor, dtpy на его тестовый Python. Запросы к модели платные.

```bash
export PYTHONPATH="${DT:?}"
export DEEPTUTOR_HOME="${TEST_HOME:?}"
dir=KnowledgeBase/discovery/experiments/persea-memory
"$dtpy" -m deeptutor_cli module disable partners
"$dtpy" -m deeptutor_cli module disable memory
"$dtpy" "$dir/isolated_tutor.py"
```

Скрипт пропускает готовые строки isolated-tutor.jsonl. Для независимого повтора скопируйте только входные снимки в новый каталог. Сверяйте ответы с таблицей в статье [Persea](../../persea-english-mvp.md). Внутренние методы сборки инструментов и поиска требуют проверки при смене ревизии.

Для проверки базы нужны зависимости requirements/modules/knowledge.txt, настроенные эмбеддинги и проиндексированный через API документ a1.md в базе PerseaA1Lab с провайдером llamaindex. Поместите в него две строки «At the cafe the practice password is SUNBIRD-623.» и «At reception the practice password is RIVER-428.». Остановите параллельные записи в тестовый каталог. Команда `"$dtpy" "$dir/isolated_tutor.py" --course` вызывает поиск напрямую, добавляет wide-goal и проверяет оба кода и неизменность содержимого data/memory. Цель и число примеров сверяются по ответу. Обычный rag можно сравнить вызовом one с kb=True в этом же тестовом окружении. Он оставляет следы запросов.

## Живая Persea Memory и адаптер DeepTutor

Используйте новый закрытый каталог PERSEA_TEST_STATE и пустые тестовые БД. Исходные фразы берутся из natural_dialog.py. Запускать этот файл для подготовки ответов не нужно. Нужны два окружения Python. Переменная py указывает на Python сервисов Memory, DTPY на Python тестового DeepTutor. В окружении DeepTutor заранее выключите partners и memory, оставив knowledge и mastery включёнными, как в предыдущем разделе. Задайте DT и DEEPTUTOR_HOME абсолютными путями к исходникам и изолированному каталогу данных. Требуется доступ модели к OpenRouter.

Выполните блок «Фоновая консолидация» до установки Hindsight fence включительно. В том же Bash замените последний вызов background.py следующими командами. Оставьте обработчик cleanup до завершения всех проверок.

```bash
export DT="${DT:?}" DTPY="${DTPY:?}" DEEPTUTOR_HOME="${DEEPTUTOR_HOME:?}"
export PYTHONPATH="$PWD:$PWD/$dir"
unset PERSEA_VERIFY_APP
set -o pipefail
"$py" -u "$dir/background.py" --natural --live | tee "$PERSEA_TEST_STATE/run.log"
export PERSEA_VERIFY_APP="$(awk '/^app /{print $2;exit}' "$PERSEA_TEST_STATE/run.log")"
"$py" -u "$dir/background.py" --natural --live --questions
"$py" "$dir/live_audit.py"
```

Каждый блок из 15 обменов открывает новую сессию. До ответа Memory принимает final_input и собирает /context по тексту текущей реплики с бюджетом 4 096 токенов. Адаптер получает rendered и историю только текущего блока. Эти источники могут частично дублироваться. Затем тест пишет generated, синтетическую доставку shown и turn_end. Все записи профиля выполняют штатные обработчики. Для проверки сразу после исправления, после консолидации и с другим пользователем создаются отдельные сессии без истории. Контрольные запросы не добавляют событий. Режим --questions повторно открывает API с тем же app_id и проверяет поиск целой фразой. Он требует завершённого основного прогона.

live.jsonl содержит входы, реальные ответы, выдачи Memory и снимки профиля. adapter.log содержит вывод отдельного процесса DeepTutor. Храните оба файла вне репозитория. При прерывании проверьте число событий и последнюю реплику до возобновления с PERSEA_VERIFY_APP. При частичной записи используйте новый тестовый стенд. Аудит сверяет все 300 событий, контрольного пользователя и коды бронирований. Смысл ответов и противоречия нужно сверять с выданными блоками.

Если на стенде есть PerseaA1Lab из предыдущего раздела, дополните вызов --questions параметром --course. Проверка live-course объединяет прямой векторный поиск по материалу A1 с живым запросом профиля по слову «английский». Ожидаются два контрольных кода, текущая цель и формат. Результат оценивается отдельно от изоляции кода брони.

В режиме --questions дополнительно сравниваются запрос о прежнем заказе, поиск по слову order и диагностическое объединение трёх выдач в рамках одной сессии на сценарий. После них для сравнения семантического поиска выполните `"$py" -u "$dir/background.py" --natural --live --questions --semantic`, затем повторите live_audit.py. Этот вариант повышает ревизию конфигурации тестового приложения Memory до 2 и включает semantic_search. Он запускается последним, повторная регистрация ревизии 1 будет отклонена. Эти чтения не изменяют профиль и не создают событий диалога.

## Семантический поиск с первой реплики, правки и действия преподавателя

Режим --adaptive относится только к одноразовому синтетическому стенду. Он включает semantic_search в первой ревизии приложения. Приготовьте чистый каталог и тестовые сервисы, как в разделе о живом прогоне, до установки fence включительно. Используйте отдельное окружение DeepTutor с выключенными partners и memory. Запускайте эти команды вместо предыдущего варианта. Не совмещайте --adaptive с --semantic, который переключает старое приложение на ревизию 2.

```bash
export DT="${DT:?}" DTPY="${DTPY:?}" DEEPTUTOR_HOME="${DEEPTUTOR_HOME:?}"
export PYTHONPATH="$PWD:$PWD/$dir"
unset PERSEA_VERIFY_APP
set -o pipefail
"$py" "$dir/test_course_state.py"
"$py" -u "$dir/background.py" --natural --live --adaptive | tee "$PERSEA_TEST_STATE/run.log"
export PERSEA_VERIFY_APP="$(awk '/^app /{print $2;exit}' "$PERSEA_TEST_STATE/run.log")"
"$py" -u "$dir/background.py" --natural --live --adaptive --questions
"$py" "$dir/live_audit.py"
```

Для базы PerseaA1Lab можно дополнить второй вызов параметром --course. --questions перезапускает API и адаптер при работающих PostgreSQL и Hindsight. После проверки остановите временные контейнеры через cleanup из примера. Локальные данные содержат полные синтетические диалоги. Вызовы классификатора через OpenRouter платные, помимо вызовов преподавателя и Hindsight.

- course_state.py сохраняет в course.sqlite только изменения с дословными основаниями. Видимость ограничена тестовым приложением, учеником, парой, каналом и сценой. Действия привязаны к сгенерированной реплике и полному подтверждению её показа. Факт показа не доказывает выполнение обещания во внешнем мире. Внешние инструменты не запускаются этим журналом.
- Преподаватель видит исходный контекст Memory и дополнение адаптера с текущими значениями и действиями своей сцены. Лимит /context относится только к первому. Для проверки смотрите packet.rendered и packet.adapter_input раздельно.
- reconcile_profile.py после завершения окон проверяет пары активных утверждений с одной ссылкой на доказательство у каждого. Связывает их с исходными репликами через тестовую БД. При явной смене значения, подтверждённой моделью и цитатами, вызывает штатную операцию reject с ожидаемыми версиями. Поддержаны три поля этого опыта. Не использовать эту политику для реальных профилей без правил различения ошибки, смены цели и параллельных значений.
- Для повторного запуска после прерывания нужны те же БД и каталог, PERSEA_VERIFY_APP и исходные флаги. Воспроизводимые завершённые ходы повторно не пишутся. При расхождении числа событий сначала сверяйте журнал с БД.

## Общий движок Persea

Подготовьте новый каталог PERSEA_TEST_STATE, отдельные тестовые БД и Hindsight по инструкции живого прогона выше. Используйте DeepTutor с выключенной персональной памятью и настроенным DTPY. Запускайте из корня проекта. Журналы содержат исходные сообщения и пакеты памяти, храните их локально.

```bash
umask 077
export PYTHONPATH="$PWD:$PWD/$dir"
unset PERSEA_VERIFY_APP
set -o pipefail
"$py" -u "$dir/background.py" --natural --live --engine | tee "$PERSEA_TEST_STATE/run.log"
export PERSEA_VERIFY_APP="$(awk '/^app /{print $2;exit}' "$PERSEA_TEST_STATE/run.log")"
"$py" -u "$dir/background.py" --natural --live --engine --questions --course
"$py" "$dir/live_audit.py"
```

В этом режиме semantic_search включён до первого сообщения. Обработчик Memory сам классифицирует ответы и разрешает явные поправки к music.instrument, learning.goal и learning.format. Адаптер не открывает course.sqlite и не запускает reconcile_profile. После каждых 15 пар стенд ждёт обработки окна и только читает версии User Profile. Вторая команда с тем же приложением перезапускает клиентов и процессы сервисов, сохраняя PostgreSQL и Hindsight. Парные вопросы используют один пакет. Для контроля исключаются только тексты с agent_statement. Проверка сравнивает журнал с событиями БД, снимками, подтверждениями и границами сцен. Ожидания по трём поправкам относятся к этому сценарию и могут выявить регрессию модели.

## Непрерывный диалог с фоновыми окнами

Выполните подготовку из раздела «Общий движок Persea» на отдельном чистом стенде. В обе команды запуска background.py добавьте --continuous.

```bash
umask 077
export PYTHONPATH="$PWD:$PWD/$dir"
unset PERSEA_VERIFY_APP
set -o pipefail
"$py" -u "$dir/background.py" --natural --live --engine --continuous | tee "$PERSEA_TEST_STATE/run.log"
export PERSEA_VERIFY_APP="$(awk '/^app /{print $2;exit}' "$PERSEA_TEST_STATE/run.log")"
"$py" -u "$dir/background.py" --natural --live --engine --continuous --questions --course
"$py" "$dir/live_audit.py"
```

Все 75 ходов выполняются с реальными ответами преподавателя, без ожидания готовности окон. При смене сценария сбрасывается история. Каждое чтение контекста сопровождают две диагностические выборки статуса окон и версии профиля. Это раздельные запросы к БД, состояние может измениться во время чтения. Поле trace указывает на packet_id, boundary-N фиксирует историю профиля на границе сценариев.

В ходе диалогов 15 дополнительных чтений в новых сессиях сохраняют контекст в frozen. Они занимают время сетевого запроса. После последнего хода тот же адаптер без истории отвечает на этих пакетах без повторного обращения к Memory. Только затем скрипт дожидается фоновых задач для итоговой сверки. После перезапуска запросы settled-* используют те же формулировки, пользователя и сцену со свежей памятью. Сравнивайте реальные тексты в пакетах и в ответах. Положительный ответ без цитаты может быть догадкой. Полное совпадение ответов модели между запусками не предполагается.
