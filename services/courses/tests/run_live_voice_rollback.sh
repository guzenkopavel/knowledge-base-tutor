#!/bin/bash
# Opt-in, disposable socket-only PG17 and synthetic Voice transport.
set -euo pipefail
umask 077
: "${ROLLBACK_PG_BIN:?Set ROLLBACK_PG_BIN to the PostgreSQL 17 bin directory with vector installed}"
root="$(cd "$(dirname "$0")/../../.." && pwd -P)"
pg="$ROLLBACK_PG_BIN"
[[ "$("$pg/postgres" --version)" == *" 17."* ]] || { echo 'PostgreSQL 17 required' >&2; exit 2; }
study="$(mktemp -d /tmp/rv.XXXXXX)"
study="$(cd "$study" && pwd -P)"
data="$study/data"
cleanup() {
  if [[ -f "$data/postmaster.pid" ]]; then
    "$pg/pg_ctl" -D "$data" -m fast -w stop >/dev/null
  fi
  case "$study" in /private/tmp/rv.??????|/tmp/rv.??????) rm -rf -- "$study";; *) echo 'Unexpected temporary path' >&2; exit 1;; esac
}
trap cleanup EXIT
mkdir "$study/s" "$study/home"
uuid="$(uuidgen)"
printf '%s\n' "$uuid" > "$study/marker"
"$pg/initdb" -D "$data" -U study_admin --auth=trust --no-locale -E UTF8 >"$study/init.log"
"$pg/pg_ctl" -D "$data" -l "$study/server.log" -o "-c listen_addresses= -p 20609 -c unix_socket_directories=$study/s -c unix_socket_permissions=0700 -c track_commit_timestamp=on -c max_prepared_transactions=32" -w start >/dev/null
"$pg/psql" -h "$study/s" -p 20609 -U study_admin -d postgres -v ON_ERROR_STOP=1 -q <<SQL
CREATE ROLE companion_courses LOGIN;
CREATE ROLE companion_memory LOGIN;
CREATE DATABASE companion_courses OWNER companion_courses;
CREATE DATABASE companion_memory OWNER companion_memory;
SQL
"$pg/psql" -h "$study/s" -p 20609 -U study_admin -d companion_memory -v ON_ERROR_STOP=1 -q -c "CREATE EXTENSION vector"
for name in companion_courses companion_memory; do
  "$pg/psql" -h "$study/s" -p 20609 -U "$name" -d "$name" -v ON_ERROR_STOP=1 -q -c "CREATE TABLE rollback_study_guard (token text NOT NULL)"
  "$pg/psql" -h "$study/s" -p 20609 -U "$name" -d "$name" -v ON_ERROR_STOP=1 -q -c "INSERT INTO rollback_study_guard VALUES ('$uuid')"
done
export COURSES_DSN="host=$study/s port=20609 dbname=companion_courses user=companion_courses"
export DATABASE_URL="host=$study/s port=20609 dbname=companion_memory user=companion_memory"
export ROLLBACK_STUDY_ISOLATED=1 ROLLBACK_STUDY_ROOT="$study" ROLLBACK_STUDY_REPO="$root" TEST_MEMORY_DSN="$DATABASE_URL"
export COURSES_HOME="$study/home" COURSES_ORIGIN=http://localhost:8123
export COURSES_SERVER_A=synthetic-study-a COURSES_SERVER_B=synthetic-study-b
export COURSES_PILOT=1 COURSES_FEEDBACK_TEST=1 COMPANION_SERVICE=memory PYTHONDONTWRITEBYTECODE=1 TSX_DISABLE_CACHE=1
export PYTHONPATH="$root${ROLLBACK_PYDEPS:+:$ROLLBACK_PYDEPS}"
unset COURSES_ROUTER_ENV OPENROUTER_API_KEY XAI_API_KEY
cd "$root"
"${ROLLBACK_PYTHON:-$root/.venv/bin/python}" -m pytest -p no:cacheprovider -q services/courses/tests/test_live_voice_rollback.py services/courses/tests/test_live_rollback.py services/courses/tests/test_live_rollback_extended.py "$@"
