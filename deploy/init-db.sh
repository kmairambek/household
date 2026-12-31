#!/bin/sh
set -eu
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" --set=app_password="$APP_DB_PASSWORD" <<'SQL'
CREATE ROLE household_app LOGIN PASSWORD :'app_password';
ALTER ROLE household_app SET statement_timeout = '15s';
GRANT CONNECT ON DATABASE household TO household_app;
GRANT USAGE ON SCHEMA public TO household_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO household_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO household_app;
SQL
