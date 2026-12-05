.PHONY: setup check smoke

setup:
	uv sync --locked

check:
	uv run --locked ruff check .
	uv run --locked ruff format --check .
	uv run --locked basedpyright
	uv run --locked python -m unittest discover

smoke:
	uv --quiet run --locked --env-file .env python -m tests.smoke
