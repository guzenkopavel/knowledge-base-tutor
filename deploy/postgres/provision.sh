#!/bin/sh
# Run as the PostgreSQL administrator, on both fresh and existing clusters.
set -eu
: "${POSTGRES_USER:?}" "${MEMORY_DB_PASSWORD:?}" "${USER_PROFILE_DB_PASSWORD:?}" "${AGENT_PROFILE_DB_PASSWORD:?}" "${HINDSIGHT_DB_PASSWORD:?}"
psql --username "$POSTGRES_USER" --dbname postgres --set ON_ERROR_STOP=1 <<'SQL'
\getenv memory_password MEMORY_DB_PASSWORD
\getenv user_password USER_PROFILE_DB_PASSWORD
\getenv agent_password AGENT_PROFILE_DB_PASSWORD
\getenv hindsight_password HINDSIGHT_DB_PASSWORD
SELECT format('CREATE ROLE %I LOGIN PASSWORD %L', role_name, password)
FROM (VALUES ('companion_memory', :'memory_password'),
             ('companion_user_profile', :'user_password'),
             ('companion_agent_profile', :'agent_password'),
             ('companion_hindsight', :'hindsight_password')) AS desired(role_name, password)
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_name)
\gexec
SELECT format('CREATE DATABASE %I OWNER %I', db_name, role_name)
FROM (VALUES ('companion_memory', 'companion_memory'),
             ('companion_user_profile', 'companion_user_profile'),
             ('companion_agent_profile', 'companion_agent_profile'),
             ('companion_hindsight', 'companion_hindsight')) AS desired(db_name, role_name)
WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = db_name)
\gexec
-- Fail closed if a pre-existing resource does not have the expected ownership
-- or a service role has administrative privileges or membership in another role.
DO $check$
DECLARE item record;
BEGIN
  FOR item IN
    SELECT db.datname, owner.rolname AS actual_owner
    FROM pg_database db JOIN pg_roles owner ON owner.oid = db.datdba
    WHERE db.datname IN ('companion_memory', 'companion_user_profile',
                         'companion_agent_profile', 'companion_hindsight')
  LOOP
    IF item.datname <> item.actual_owner THEN
      RAISE EXCEPTION 'unexpected database owner for %', item.datname;
    END IF;
  END LOOP;
  IF EXISTS (
    SELECT FROM pg_roles r
    WHERE r.rolname IN ('companion_memory', 'companion_user_profile',
                        'companion_agent_profile', 'companion_hindsight')
      AND (r.rolsuper OR r.rolcreatedb OR r.rolcreaterole OR r.rolreplication OR r.rolbypassrls OR NOT r.rolcanlogin
           OR EXISTS (SELECT FROM pg_auth_members m WHERE m.member = r.oid))
  ) THEN
    RAISE EXCEPTION 'service role has unsafe privileges or membership';
  END IF;
END
$check$;
SELECT format('REVOKE ALL ON DATABASE %I FROM PUBLIC', db_name)
FROM (VALUES ('companion_memory'), ('companion_user_profile'),
             ('companion_agent_profile'), ('companion_hindsight')) AS desired(db_name)
\gexec
SQL
for service_db in companion_memory companion_user_profile companion_agent_profile companion_hindsight; do
    psql --username "$POSTGRES_USER" --dbname "$service_db" --set ON_ERROR_STOP=1 \
      --set "owner=$service_db" <<'SQL'
REVOKE ALL ON SCHEMA public FROM PUBLIC;
ALTER SCHEMA public OWNER TO :"owner";
SQL
    case "$service_db" in
        companion_memory|companion_hindsight)
            psql --username "$POSTGRES_USER" --dbname "$service_db" --set ON_ERROR_STOP=1 \
                -c 'CREATE EXTENSION IF NOT EXISTS vector' >/dev/null
            ;;
    esac
done
