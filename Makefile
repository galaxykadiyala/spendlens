# SpendLens convenience targets. `make run` is the one-command start.
.PHONY: run build test

run:
	./run.sh

build:
	cd frontend && npm run build

test:
	python3 -m pytest
