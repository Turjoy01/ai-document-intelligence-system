.PHONY: up down logs migrate lint test test-int eval report seed

up:
	docker compose up -d --build

down:
	docker compose down

logs:
	docker compose logs -f

migrate:
	docker compose exec api alembic upgrade head

lint:
	docker compose exec api ruff check app tests
	docker compose exec api mypy app/services

test:
	docker compose exec api pytest tests/unit -v

test-int:
	docker compose exec api pytest tests/integration -v

eval:
	docker compose exec api python -m evaluation.run_eval --dataset evaluation/datasets/v1 --provider $${LLM_PROVIDER:-mock} --api http://localhost:8000

report:
	docker compose exec api python ../scripts/generate_test_report.py

seed:
	python scripts/seed.py --api http://localhost:8000
