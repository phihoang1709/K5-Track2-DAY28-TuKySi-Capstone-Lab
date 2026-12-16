.PHONY: init models up stop down status verify verify-p3

export PYTHONUTF8 := 1

init:
	python scripts/init_env.py

models:
	python scripts/download_models.py

up:
	python scripts/init_env.py
	docker compose up -d postgres minio minio-init qdrant vllm-embedding litellm
	python scripts/wait_ready.py
	python scripts/litellm_keys.py
	docker image inspect python:3.12-slim --format "{{.Id}}" || docker pull python:3.12-slim
	docker compose up -d --build
	docker compose up -d --wait --no-deps mcp-data mcp-knowledge mcp-actions research-agent sandbox-runner

stop:
	docker compose stop

down:
	docker compose down -v

status:
	docker compose ps

verify:
	python scripts/verify_cp1.py

verify-p3:
	python scripts/verify_gateway.py
	docker compose exec -T sandbox-runner python - < scripts/verify_sandbox.py
