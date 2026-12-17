.PHONY: init models up stop down status verify verify-data

init:
	python scripts/init_env.py

models:
	python scripts/download_models.py

up:
	python scripts/init_env.py
	docker compose up -d --build
	python scripts/wait_ready.py
	python scripts/litellm_keys.py
	python scripts/wait_data.py

stop:
	docker compose stop

down:
	docker compose down -v

status:
	docker compose ps

verify:
	python scripts/verify_cp1.py

verify-data:
	python scripts/verify_data.py
