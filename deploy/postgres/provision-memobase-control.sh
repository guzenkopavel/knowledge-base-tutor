#!/bin/sh
# Optional AC-13 control extractor. Run with PostgreSQL administrator rights.
set -eu
: "${POSTGRES_USER:?}" "${MEMOBASE_CONTROL_DB_PASSWORD:?}"
psql --username "$POSTGRES_USER" --dbname postgres --set ON_ERROR_STOP=1 <<'SQL'
\getenv control_password MEMOBASE_CONTROL_DB_PASSWORD
SELECT format('CREATE ROLE %I LOGIN PASSWORD %L','companion_memobase_control',:'control_password')
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname='companion_memobase_control')
\gexec
SELECT format('CREATE DATABASE %I OWNER %I','companion_memobase_control','companion_memobase_control')
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname='companion_memobase_control')
\gexec
DO $check$
BEGIN
  IF NOT EXISTS (SELECT FROM pg_database d JOIN pg_roles r ON r.oid=d.datdba
                 WHERE d.datname='companion_memobase_control' AND r.rolname='companion_memobase_control')
     OR EXISTS (SELECT FROM pg_roles r WHERE r.rolname='companion_memobase_control'
       AND (r.rolsuper OR r.rolcreatedb OR r.rolcreaterole OR r.rolreplication OR r.rolbypassrls
            OR NOT r.rolcanlogin OR EXISTS (SELECT FROM pg_auth_members m WHERE m.member=r.oid))) THEN
    RAISE EXCEPTION 'unsafe control database owner or role';
  END IF;
END
$check$;
REVOKE ALL ON DATABASE companion_memobase_control FROM PUBLIC;
SQL
psql --username "$POSTGRES_USER" --dbname companion_memobase_control --set ON_ERROR_STOP=1 <<'SQL'
REVOKE ALL ON SCHEMA public FROM PUBLIC;
ALTER SCHEMA public OWNER TO companion_memobase_control;
CREATE EXTENSION IF NOT EXISTS vector;
SQL
