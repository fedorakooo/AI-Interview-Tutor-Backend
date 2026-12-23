#!/bin/bash
# Creates the database roles and schemas. The postgres image runs this only when the data volume is empty.
# The migrator role owns every table, so row-level security applies to the application roles.
set -eo pipefail

: "${POSTGRES_MIGRATOR_PASSWORD:?}" "${POSTGRES_CORE_APP_PASSWORD:?}"
: "${POSTGRES_CORE_SERVICE_PASSWORD:?}" "${POSTGRES_INTERVIEW_APP_PASSWORD:?}" "${POSTGRES_NOTIFICATION_APP_PASSWORD:?}"

psql --no-psqlrc --set ON_ERROR_STOP=1 --single-transaction \
  --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<'SQL'
\getenv migrator_password POSTGRES_MIGRATOR_PASSWORD
\getenv core_app_password POSTGRES_CORE_APP_PASSWORD
\getenv core_service_password POSTGRES_CORE_SERVICE_PASSWORD
\getenv interview_app_password POSTGRES_INTERVIEW_APP_PASSWORD
\getenv notification_app_password POSTGRES_NOTIFICATION_APP_PASSWORD

CREATE ROLE migrator LOGIN PASSWORD :'migrator_password';
CREATE ROLE core_app LOGIN PASSWORD :'core_app_password';
CREATE ROLE core_service LOGIN PASSWORD :'core_service_password';
CREATE ROLE interview_app LOGIN PASSWORD :'interview_app_password';
CREATE ROLE notification_app LOGIN PASSWORD :'notification_app_password';

REVOKE ALL ON DATABASE :"DBNAME" FROM PUBLIC;
GRANT CONNECT ON DATABASE :"DBNAME" TO migrator, core_app, core_service, interview_app, notification_app;

ALTER SCHEMA public OWNER TO migrator;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
CREATE SCHEMA interview AUTHORIZATION migrator;
CREATE SCHEMA notification AUTHORIZATION migrator;

GRANT USAGE ON SCHEMA public TO core_app;
GRANT USAGE ON SCHEMA interview TO interview_app;
GRANT USAGE ON SCHEMA notification TO notification_app;

-- Tables and sequences that migrations create later. The migrations of Platform Core give core_service its rights.
ALTER DEFAULT PRIVILEGES FOR ROLE migrator IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO core_app;
ALTER DEFAULT PRIVILEGES FOR ROLE migrator IN SCHEMA public
  GRANT USAGE, SELECT ON SEQUENCES TO core_app;
ALTER DEFAULT PRIVILEGES FOR ROLE migrator IN SCHEMA interview
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO interview_app;
ALTER DEFAULT PRIVILEGES FOR ROLE migrator IN SCHEMA interview
  GRANT USAGE, SELECT ON SEQUENCES TO interview_app;
ALTER DEFAULT PRIVILEGES FOR ROLE migrator IN SCHEMA notification
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO notification_app;
ALTER DEFAULT PRIVILEGES FOR ROLE migrator IN SCHEMA notification
  GRANT USAGE, SELECT ON SEQUENCES TO notification_app;
SQL
