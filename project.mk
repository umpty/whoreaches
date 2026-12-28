
.PHONY: bench prove

prove:
	uv run python -m tests.prove

bench:
	uv run python -m tests.bench
