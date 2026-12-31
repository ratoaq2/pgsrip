#!/bin/bash

set -ex

uv run ruff check .
uv run ruff format --check .
uv run mypy pgsrip
uv run pytest --cov-report term --cov-report html --cov pgsrip -vv tests
# uv.lock has babelfish 0.6. When it has 0.7, test 0.6 here
uv run --with "babelfish>=0.7.0rc1,<0.8" pytest -vv tests
# no coverage here: it makes the decode of the large samples slow
uv run pytest -vv tests/test_real_samples.py --real-samples
