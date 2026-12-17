.PHONY: init models up stop down status verify verify-p3 verify-data verify-obs test

export PYTHONUTF8 := 1

init:
	python scripts/init_env.py

models:
	python scripts/download_models.py

up:
	python scripts/init_env.py
	docker compose up -d --wait postgres minio qdrant vllm-embedding litellm
	python scripts/litellm_keys.py
	docker image inspect python:3.12-slim --format "{{.Id}}" || docker pull python:3.12-slim
	docker compose up -d --build
	python scripts/wait_ready.py
	python scripts/wait_data.py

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

verify-data:
	python scripts/verify_data.py

verify-obs:
	python scripts/verify_observability.py

test:
	python tests/run_acceptance.py --evidence-dir evidence
