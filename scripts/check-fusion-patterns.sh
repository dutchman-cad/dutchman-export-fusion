#!/bin/bash
set -eu
export PYTHONDONTWRITEBYTECODE=1
python3 -m pytest -q tests/py/test_extract.py -k 'pattern or base_flange' -o cache_dir=.lane/pytest-cache
python3 scripts/check-oxford-comma.py
