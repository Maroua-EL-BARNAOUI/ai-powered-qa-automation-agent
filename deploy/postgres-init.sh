#!/bin/sh
set -eu

psql --quiet --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
    --set=ON_ERROR_STOP=1 --set=app_password="$QA_POSTGRES_PASSWORD" <<'SQL'
CREATE ROLE qa_app LOGIN PASSWORD :'app_password';
ALTER DATABASE qa_agent OWNER TO qa_app;
REVOKE CONNECT, TEMPORARY ON DATABASE qa_agent FROM PUBLIC;
SQL
