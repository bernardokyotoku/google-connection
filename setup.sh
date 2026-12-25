#!/usr/bin/env bash
# One-time setup: create the virtualenv and install dependencies.
# Handles systems where python3-venv lacks ensurepip (like this box)
# by bootstrapping pip via get-pip.py.
set -euo pipefail
cd "$(dirname "$0")"

if [ ! -d .venv ]; then
  python3 -m venv --without-pip .venv
fi
if [ ! -x .venv/bin/pip ]; then
  echo "pip missing from .venv — bootstrapping via get-pip.py…"
  curl -fsS -o /tmp/get-pip.py https://bootstrap.pypa.io/get-pip.py
  .venv/bin/python /tmp/get-pip.py -q
fi
.venv/bin/python -m pip install -q -r requirements.txt
echo "OK — dependencies installed. See README.md for the one-time consent steps."
