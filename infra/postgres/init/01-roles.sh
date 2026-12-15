#!/bin/sh
# Chạy một lần khi volume pgdata rỗng (docker-entrypoint-initdb.d).
# Tạo role tối thiểu quyền + 4 DB cho các service khác.
set -e

psql -v ON_ERROR_STOP=1 <<EOF
CREATE ROLE cdc LOGIN REPLICATION PASSWORD '${CDC_PASSWORD}';
CREATE ROLE ingest LOGIN PASSWORD '${INGEST_DB_PASSWORD}';
CREATE ROLE agent_app LOGIN PASSWORD '${APP_DB_PASSWORD}';
CREATE ROLE airflow LOGIN PASSWORD '${AIRFLOW_DB_PASSWORD}';
CREATE ROLE litellm LOGIN PASSWORD '${LITELLM_DB_PASSWORD}';
CREATE ROLE langfuse LOGIN PASSWORD '${LANGFUSE_DB_PASSWORD}';
CREATE ROLE agent_state LOGIN PASSWORD '${AGENT_DB_PASSWORD}';
EOF

# DB riêng, owner đúng role (airflow, litellm, langfuse, agent_state -> db agent)
psql -v ON_ERROR_STOP=1 -c "CREATE DATABASE airflow OWNER airflow"
psql -v ON_ERROR_STOP=1 -c "CREATE DATABASE litellm OWNER litellm"
psql -v ON_ERROR_STOP=1 -c "CREATE DATABASE langfuse OWNER langfuse"
psql -v ON_ERROR_STOP=1 -c "CREATE DATABASE agent OWNER agent_state"
