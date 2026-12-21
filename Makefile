.PHONY: install test doctor validate

install:
	python3 -m pip install --no-build-isolation --no-deps -e .

test:
	pytest -v

doctor:
	agyctl doctor --json

validate:
	agyctl validate --json
