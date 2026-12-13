#!/bin/sh
set -eu

script_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
python3 -m pip install -r "$script_dir/requirements-dev.txt"
