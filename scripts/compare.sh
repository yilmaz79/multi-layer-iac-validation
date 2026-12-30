#!/usr/bin/env bash
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
export IACVAL_ROOT="$(dirname "$here")"
export PYTHONPATH="$IACVAL_ROOT" GOMAXPROCS=2
mkdir -p "$IACVAL_ROOT/.work"
work=$(mktemp -d "$IACVAL_ROOT/.work/comparison.XXXXXXXX")
echo "Working directory: $work"
cd "$work"
if [[ -n "${IACVAL_PYTHON:-}" && -n "${IACVAL_CHECKOV:-}" ]]; then
  py="$IACVAL_PYTHON"
  ln -s "$IACVAL_CHECKOV" ck
else
  python3.13 -m venv v
  python3.12 -m venv ck
  py="$work/v/bin/python"
  "$py" -m pip install -r "$here/scanners/requirements.txt"
  ck/bin/python -m pip install -r "$here/scanners/checkov.txt"
fi
"$py" "$here/scanners/prepare.py"
export PATH="$work/tools:$PATH" TRIVY_CACHE_DIR="$work/trivy-cache"
for script in run ext hk; do "$py" "$here/scanners/$script.py"; done
bash "$here/scanners/scan.sh"
for script in conrun extparse score collect; do "$py" "$here/scanners/$script.py"; done
"$py" "$here/verify_results.py" --archive "$work/evidence.zip"
