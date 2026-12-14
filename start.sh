#!/usr/bin/env bash
# Karaoke Night launcher for macOS and Linux
cd "$(dirname "$0")" || exit 1
PY=$(command -v python3.12 || command -v python3.11 || command -v python3.13 || command -v python3.14 || command -v python3)
if [ -z "$PY" ]; then
  echo "Python isn't installed. Get it from https://www.python.org/downloads/"
  exit 1
fi
if [ ! -x .venv/bin/python ]; then
  echo "First run: setting up Karaoke Night (about 1 GB download, a few minutes)..."
  "$PY" -m venv .venv || exit 1
fi
while true; do
  if ! cmp -s requirements.txt .venv/requirements.txt || ! cmp -s requirements-nodeps.txt .venv/requirements-nodeps.txt; then
    .venv/bin/python -m pip install --upgrade pip
    .venv/bin/python -m pip install -r requirements.txt || { echo "Setup failed. Check the internet connection and try again."; exit 1; }
    .venv/bin/python -m pip install --no-deps -r requirements-nodeps.txt || exit 1
    cp requirements.txt .venv/requirements.txt
    cp requirements-nodeps.txt .venv/requirements-nodeps.txt
  fi
  .venv/bin/python main.py "$@"
  code=$?
  [ "$code" = "3" ] || exit "$code"   # 3 = restart after an in-app update
done
