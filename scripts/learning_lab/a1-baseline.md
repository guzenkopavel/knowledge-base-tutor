# A1 до подключения Learning Core

Контрольная ревизия `a685864229352db1df6fa3dd149e9c43d930ce90`. Повторять после изменения контрактов, движков, очередей, миграций и перед совместным выпуском. В рабочей ветке дополнительные миграции допустимы после `0008`.

## Наблюдения

- [Манифест](../../packages/courses-contracts/manifest.a1.json) задаёт `english-foundations`, редакцию 1 и упражнения `request.v1`. В кафе проверяется вежливая просьба, в гостинице добавляется количество. [Проверки правил](../../services/courses/tests/test_rules.py) сравнивают `criteria` и `credit` с [эталонами](../../KnowledgeBase/SDD/changes/archive/2026-12-22-persea-courses-core/inputs/a1-v1.json). Пропуск упражнения оставляет критерии пустыми.
- [Порт движка](../../services/courses/tests/test_engine_port.py) принимает Command, Result и Snapshot v1. Снимок проходит сериализацию без потерь во время занятия, на паузе, между занятиями и после завершения. Версия 2 в этих схемах отклоняется. [Ввод](../../services/courses/tests/test_interaction_contract.py) проверен по примерам Web и событиям `course.v1.start` и `course.v1.final`. Подмена ученика, автора финала и режима в финале отклонена.
- [Reference](../../services/courses/tests/test_reference.py) после успешного ответа в кафе открывает `hotel.towels`. Новый экземпляр с тем же хранилищем возвращает исходную квитанцию при повторе и сверке. Смена текста с тем же ключом даёт `key_reused`. Отмена первой попытки возвращает к `cafe.order`. Проверены точное и неточное восстановление и отзыв.
- [Очередь](../../services/courses/tests/test_queue.py) при потере подтверждения выдаёт вторую аренду и сохраняет одну запись inbox. После истечения аренды до отправки и последующей сверки остаётся одна попытка. Пересмотр кафе сохраняет срок повторения в гостинице. [Хранилище](../../services/courses/tests/test_storage.py) запрещает чтение чужого зачисления и запись чужой попытки.

## Как повторить

Из корня репозитория в отдельной сессии zsh с Docker, OpenSSL и uv. Контейнер и временные данные удаляются при выходе из сессии.

```zsh
zsh <<'A1_CHECK'
set -eu
export COURSES_HOME="$(mktemp -d)"
export POSTGRES_PASSWORD="$(openssl rand -hex 24)"
id=$(docker run --rm -d -p 127.0.0.1::5432 -e POSTGRES_PASSWORD postgres:16.4-alpine)
trap 'docker stop "$id" >/dev/null; rm -rf "$COURSES_HOME"' EXIT
port=$(docker port "$id" 5432/tcp | cut -d: -f2)
export COURSES_DSN="postgresql://companion_courses:$POSTGRES_PASSWORD@127.0.0.1:$port/companion_courses"
export COURSES_SERVER_A="$(openssl rand -hex 32)" COURSES_SERVER_B="$(openssl rand -hex 32)"
export COURSES_ORIGIN=http://127.0.0.1:18550
export COURSES_QUEUE_TEST=1 COURSES_PILOT=1 COURSES_ENGINE=reference COURSES_ROUTES=reference
unset COURSES_TRANSFER_TEST
for i in {1..45}; do
  docker exec "$id" pg_isready -h 127.0.0.1 -U postgres >/dev/null && break
  sleep 1
done
docker exec -i "$id" psql -U postgres -v ON_ERROR_STOP=1 <<SQL
CREATE ROLE companion_courses LOGIN PASSWORD '${POSTGRES_PASSWORD}';
CREATE DATABASE companion_courses OWNER companion_courses;
REVOKE CONNECT ON DATABASE companion_courses FROM PUBLIC;
SQL
uv run --isolated --python 3.13 --with-requirements services/courses/requirements.txt python -m pytest -q -rs \
  services/courses/tests/test_{manifest,rules,engine_port,interaction_contract,reference,storage,queue}.py \
  services/courses/tests/test_deeptutor.py::test_gateway_rejects_cross_question_and_unlisted_stream_calls
docker exec "$id" psql -U companion_courses -c 'SELECT name FROM schema_migrations ORDER BY name'
A1_CHECK
```

## Результат контрольного прогона

Python 3.13.14, PostgreSQL 16.4 Alpine, зависимости из `services/courses/requirements.txt`. Код выхода 0, **34 passed, 2 skipped** за 13,53 с. В журнале миграций девять строк, общий реестр и Courses 0001–0008. Одно предупреждение Starlette о будущем изменении TestClient с httpx.

Для DeepTutor здесь проверена только фильтрация потоковых вызовов инструмента в шлюзе. В очереди пропущены `test_claim_without_dispatch_is_not_a_send[deeptutor]` и `test_revisit_after_hotel_hint[transfer]`. Реальные ответы поставщика, голосовой звонок, смешанный выпуск клиентов и перенос между движками требуют отдельных прогонов. Текущий [шлюз](../../services/courses/engine/deeptutor/runtime.py) направляет запросы в OpenRouter. Платные вызовы в этой проверке отключены.
