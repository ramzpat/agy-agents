.PHONY: validate verify-live lint sync

validate:
	python3 scripts/validate_agents.py

verify-live:
	python3 scripts/validate_agents.py --live

lint:
	ruff check scripts/

sync:
	python3 scripts/sync_agents.py
