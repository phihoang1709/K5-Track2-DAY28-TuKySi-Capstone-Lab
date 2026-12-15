.PHONY: init models up stop down status verify

init:
	python scripts/init_env.py

models:
	python scripts/download_models.py

up:
	python scripts/init_env.py
	docker compose up -d
	python scripts/wait_ready.py
	python scripts/litellm_keys.py

stop:
	docker compose stop

down:
	docker compose down -v

status:
	docker compose ps

verify:
	python scripts/verify_cp1.py
