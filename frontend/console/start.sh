#!/usr/bin/env bash
set -eu
cd "$(dirname "$0")/../.."
runtime="${MEMBER_C_PYTHON:-$HOME/secrecy-project/.venv311/bin/python}"
if [ ! -x "$runtime" ]; then
    echo "找不到项目 Python。请通过 MEMBER_C_PYTHON 指定 SPU 3.11 环境的 python 路径。" >&2
    exit 1
fi
"$runtime" -c 'import spu'
if ! "$runtime" -c 'from importlib.metadata import version; import fastapi, uvicorn; assert [version(k) for k in ("fastapi","uvicorn")]==["0.115.12","0.34.2"]' 2>/dev/null; then
    "$runtime" -m pip install -r backend/console/requirements.txt
fi
exec "$runtime" -B -m backend.console.start "$@"
