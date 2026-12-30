#!/usr/bin/env bash
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
export RQ3_ROOT="$(dirname "$here")"
export PYTHONPATH="$RQ3_ROOT" GOMAXPROCS=2
mkdir -p "$RQ3_ROOT/.work"
work=$(mktemp -d "$RQ3_ROOT/.work/rq3.XXXXXXXX")
echo "Working directory: $work"
cd "$work"
if [[ -n "${RQ3_PYTHON:-}" && -n "${RQ3_CHECKOV:-}" ]]; then
  py="$RQ3_PYTHON"
  ln -s "$RQ3_CHECKOV" ck
else
  python3.13 -m venv v
  python3.12 -m venv ck
  py="$work/v/bin/python"
  "$py" -m pip install -r "$here/requirements.txt"
  ck/bin/python -m pip install -r "$here/checkov.txt"
fi
"$py" "$here/scripts/prepare.py"
export PATH="$work/tools:$PATH" TRIVY_CACHE_DIR="$work/trivy-cache"
for script in run ext hk; do "$py" "$here/scripts/$script.py"; done
bash "$here/scripts/scan.sh"
for script in conrun extparse score collect; do "$py" "$here/scripts/$script.py"; done
"$py" "$here/verify.py" --archive "$work/evidence.zip"
