# Проверка переключения сцены на локальном стенде

На PostgreSQL 17.6 с обработчиком Reference прошли 4 теста, 1 предупреждение, код pytest 0. Проверены восстановление переключения, полномочия после паузы и чужая сцена, а также запрет отправки незавершённого хода при смене преподавателя и сцены. Последний тест имеет два параметра.

Стенд использовал отдельные роль и базу, Unix-сокет в приватном временном каталоге 0700 и отключённый TCP PostgreSQL. HTTP проверялся через TestClient в процессе. Сетевые IP-соединения тестов и обработчика запрещены профилем sandbox-exec. Ключи созданы случайно для временного стенда. Внешние запросы и платные серии не запускались. После тестов собственный обработчик остановлен, PostgreSQL остановлен штатно, временный каталог удалён.

## Команды

Использовались следующие команды и параметры в изолированном окружении. Здесь TMP — приватный каталог `mktemp -d /tmp/pcs.XXXXXX`, PG — `$HOME/.local/share/persea-tts-pilot/ll5/build-pg17/install/bin` до смены HOME, PY — `$PWD/.venv/bin/python`. Временные HOME, COURSES_HOME и TMPDIR указывали внутрь TMP. Переменная COURSES_DSN указывала на `host=$TMP/sock port=5432 dbname=companion_courses user=companion_courses`. Установлены COURSES_PILOT=1, COURSES_MV_TEST=1, COURSES_ENGINE=reference, COURSES_ROUTES=reference, PYTHONDONTWRITEBYTECODE=1, PYTEST_DISABLE_PLUGIN_AUTOLOAD=1. PYTHONPATH включал корень проекта и `ll5/pydeps`.

~~~sh
"$PG/initdb" -D "$TMP/pg" -U postgres --auth-local=trust --auth-host=reject --no-locale -E UTF8
"$PG/pg_ctl" -D "$TMP/pg" -l "$TMP/pg.log" -o "-c listen_addresses='' -c unix_socket_directories=$TMP/sock -p 5432" -w start
"$PG/psql" -h "$TMP/sock" -U postgres -d postgres -v ON_ERROR_STOP=1 -c "CREATE ROLE companion_courses LOGIN"
"$PG/createdb" -h "$TMP/sock" -U postgres -O companion_courses companion_courses
~~~

После подготовки команды публикации, обработчика и тестов выполнялись с профилем `(version 1)(allow default)(deny network-outbound (remote ip "*:*"))(deny network-inbound (local ip "*:*"))`.

~~~sh
"$PY" -B -m services.courses.pilot --publish
"$PY" -B -m services.courses.worker
"$PY" -B -m pytest --noconftest -p no:cacheprovider --tb=no -q \
  services/courses/tests/test_interaction.py::test_switch_recovery \
  services/courses/tests/test_interaction.py::test_authority_after_pause_and_foreign_scene \
  services/courses/tests/test_interaction.py::test_switch_cannot_submit_an_unfinished_turn
"$PG/pg_ctl" -D "$TMP/pg" -m fast -w stop
~~~

Обработчик запускался в отдельной группе процессов и останавливался до PostgreSQL. Перед остановкой сверялись путь данных и порт в postmaster.pid. Результат относится к Reference и локальному PostgreSQL. Внешний голос, браузерный звук, задержка и полная приёмка этим прогоном не проверялись.
