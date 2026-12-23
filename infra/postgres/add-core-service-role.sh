#!/bin/bash
# Creates the role core_service in a database that was created without it. A new database gets it from init/.
# Run it once, before the migration c8e0a2b4d6f7 of Platform Core, which gives the role its rights:
#   docker compose up -d postgres
#   docker compose exec -T postgres bash -s < infra/postgres/add-core-service-role.sh
# A repeated run sets the password again.
set -eo pipefail

: "${POSTGRES_CORE_SERVICE_PASSWORD:?set it in .env and recreate the postgres container}"

psql --no-psqlrc --set ON_ERROR_STOP=1 --single-transaction \
  --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<'SQL'
\getenv core_service_password POSTGRES_CORE_SERVICE_PASSWORD

SELECT NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'core_service') AS is_missing \gset
\if :is_missing
CREATE ROLE core_service LOGIN;
\endif
ALTER ROLE core_service PASSWORD :'core_service_password';
GRANT CONNECT ON DATABASE :"DBNAME" TO core_service;
SQL
