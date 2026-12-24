#!/bin/sh
# Standalone disposable pilot. Source the printed path in each process.
set -eu
umask 077
dir=${COURSES_HOME:-"$HOME/.local/share/persea-courses"}
mkdir -p "$dir"
if [ ! -f "$dir/local.env" ]; then
  pw=$(openssl rand -hex 24)
  cat > "$dir/local.env" <<EOF
export COURSES_HOME='$dir'
export COURSES_DSN='postgresql://companion_courses:$pw@127.0.0.1:${COURSES_DB_PORT:-18549}/companion_courses'
export COURSES_ORIGIN='http://127.0.0.1:18550'
export COURSES_PILOT=1
export COURSES_SERVER_A=$(openssl rand -hex 32)
export COURSES_SERVER_B=$(openssl rand -hex 32)
EOF
fi
. "$dir/local.env"
pw=${COURSES_DSN#*courses:}
pw=${pw%%@*}
port=${COURSES_DSN##*:}
port=${port%%/*}
name=persea-courses-pg-$port
wait_postgres() {
  i=0
  until docker exec "$name" pg_isready -h 127.0.0.1 -U postgres >/dev/null; do
    i=$((i+1)); [ "$i" -lt 45 ] || exit 1; sleep 1
  done
}
if docker container inspect "$name" >/dev/null 2>&1; then
  docker start "$name" >/dev/null
  wait_postgres
else
  export POSTGRES_PASSWORD=$(openssl rand -hex 32)
  docker run -d --name "$name" -p "127.0.0.1:$port:5432" -e POSTGRES_PASSWORD postgres:16.4-alpine >/dev/null
  wait_postgres
  docker exec -i "$name" psql -U postgres -v ON_ERROR_STOP=1 >/dev/null <<EOF
CREATE ROLE companion_courses LOGIN PASSWORD '$pw';
CREATE DATABASE companion_courses OWNER companion_courses;
REVOKE CONNECT ON DATABASE companion_courses FROM PUBLIC;
EOF
fi
printf '. "%s/local.env"\n' "$dir"
