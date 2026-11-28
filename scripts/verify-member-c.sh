#!/usr/bin/env bash
set -euo pipefail
PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_ROOT"
REPORT_DIR="${1:-$PROJECT_ROOT/outputs/member-c-validation}"
mkdir -p "$REPORT_DIR"
REPORT_DIR="$(cd "$REPORT_DIR" && pwd)"
PYTHON="${MEMBER_C_PYTHON:-$HOME/secrecy-project/.venv311/bin/python}"
if [[ ! -x "$PYTHON" ]]; then
  echo '找不到 Python 3.11 环境，请设置 MEMBER_C_PYTHON 为已安装环境的 python 路径。'
  exit 1
fi
export PYTHONDONTWRITEBYTECODE=1
export JAX_PLATFORMS=cpu
export TMPDIR="$REPORT_DIR/tmp"
mkdir -p "$TMPDIR"
"$PYTHON" -c "import sys, spu; from importlib.metadata import version; print(sys.version); print('SPU', version('spu'))" 2>&1 | tee "$REPORT_DIR/environment.txt"
"$PYTHON" -B -m unittest discover -s backend/application/tests -v 2>&1 | tee "$REPORT_DIR/unit-tests.log"
"$PYTHON" -B -m backend.application.verify --output "$REPORT_DIR/mpc-results.json" 2>&1 | tee "$REPORT_DIR/mpc-run.log"
"$PYTHON" -B -m backend.application.cli --config backend/application/configs/medical-demo.json --output "$REPORT_DIR/medical-cli.json" 2>&1 | tee "$REPORT_DIR/cli.log"
echo 'MEMBER_C_VALIDATION_COMPLETE'
echo "报告目录：$REPORT_DIR"
