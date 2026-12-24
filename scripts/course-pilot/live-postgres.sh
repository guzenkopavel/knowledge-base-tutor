#!/bin/bash
# Start/stop the optional pair of standalone, synthetic benchmark clusters.
set -euo pipefail
umask 077
root="$HOME/.local/share/persea-live-dialogue"
bin="$root/native/pg/bin"
case "${1:-}" in start|stop) ;; *) exit 2 ;; esac
for v in base candidate; do
  port=18749
  if [[ $v == candidate ]]; then port=18849; fi
  data="$root/native/$v"
  if [[ $1 == stop ]]; then
    if "$bin/pg_ctl" -D "$data" status >/dev/null; then
      "$bin/pg_ctl" -D "$data" -m fast -w stop
    fi
    continue
  fi
  [[ -f "$root/$v/local.env" ]]
  if "$bin/pg_ctl" -D "$data" status >/dev/null 2>&1; then continue; fi
  if lsof -nP -iTCP:"$port" -sTCP:LISTEN -t >/dev/null; then echo "Busy port $port" >&2; exit 1; fi
  if [[ ! -d "$data" ]]; then
    openssl rand -hex 32 | "$bin/initdb" -D "$data" --locale=C -E UTF8 \
      --auth-host=scram-sha-256 --auth-local=peer --pwfile=/dev/stdin >/dev/null
    # Only the local cluster owner can traverse the socket directory.
    printf 'local all all peer\nhost all all 127.0.0.1/32 scram-sha-256\n' > "$data/pg_hba.conf"
    printf "port=%s\nlisten_addresses='127.0.0.1'\nunix_socket_directories='%s'\n" "$port" "$data" >> "$data/postgresql.conf"
  fi
  "$bin/pg_ctl" -D "$data" -l "$data/server.log" -w start
  if [[ ! -e "$data/.provisioned" ]]; then
    (
      source "$root/$v/local.env"
      pw=${COURSES_DSN#*courses:}
      pw=${pw%%@*}
      [[ "$pw" =~ ^[a-f0-9]{48}$ ]]
      unset PGUSER PGPASSWORD
      "$bin/psql" -X -h "$data" -p "$port" -d postgres -v ON_ERROR_STOP=1 >/dev/null <<SQL
SET log_statement = 'none';
SET log_min_error_statement = 'panic';
CREATE ROLE companion_courses LOGIN PASSWORD '$pw';
CREATE DATABASE companion_courses OWNER companion_courses;
REVOKE CONNECT ON DATABASE companion_courses FROM PUBLIC;
SQL
    )
    touch "$data/.provisioned"
  fi
done
