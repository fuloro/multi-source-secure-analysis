"""python -m backend.application.cli --config CONFIG --output RESULT"""
import argparse
import json
from pathlib import Path
import sys
import traceback

from .model import AppError
from .service import run_application


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    try:
        try:
            config = json.loads(args.config.read_text(encoding='utf-8-sig'))
        except (OSError, ValueError) as exc:
            raise AppError('CONFIG_READ', '无法读取有效的配置文件') from exc
        for key in ('left_path', 'right_path'):
            if isinstance(config, dict) and isinstance(config.get(key), str):
                config[key] = str((args.config.resolve().parent / config[key]).resolve())
        result = run_application(config)
        code = 0
    except AppError as exc:
        result, code = {'status': 'FAILED', 'error': exc.as_dict()}, 1
    except Exception:
        traceback.print_exc()  # local developer terminal, never forwarded to the UI
        result, code = {'status': 'FAILED', 'error': {'code': 'EXECUTION_FAILED', 'message': '本地执行失败'}}, 1
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({'status': result['status'], 'mode': result.get('mode'), 'error': result.get('error')}, ensure_ascii=False))
    return code


if __name__ == '__main__':
    sys.exit(main())
