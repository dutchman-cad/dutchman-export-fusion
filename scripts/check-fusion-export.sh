#!/bin/bash
set -e
export PYTHONDONTWRITEBYTECODE=1
python3 -m pytest -q tests/py/test_extract.py tests/py/test_trim_to_bend.py -o cache_dir=.lane/pytest-cache
python3 scripts/check-oxford-comma.py
