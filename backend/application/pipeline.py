"""Only the fixed-capacity FINAL aggregate is returned by the single MPC plan."""
import hashlib
import importlib.metadata
import importlib.util
from pathlib import Path
import platform
import sys
import time

from .model import AppError, SCHEMAS, require, make_row

ROOT = Path(__file__).resolve().parents[2]


def load_adapter():
    spec = importlib.util.spec_from_file_location('member_b_adapter', ROOT / 'backend/integration/join_groupby_adapter.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def build_inputs(left, right, config):
    import numpy as np
    _, _, subject, group, _, amount, _ = SCHEMAS[config['scenario']]
    arrays = []
    for rows, fields, capacity in ((left, (subject, group), config['left_capacity']),
                                    (right, (subject, amount), config['right_capacity'])):
        arrays.extend(np.asarray([row[field] for row in rows] + [0] * (capacity - len(rows)),
                                 dtype=np.int32) for field in fields)
        arrays.append(np.asarray([1] * len(rows) + [0] * (capacity - len(rows)), dtype=np.int32))
    return tuple(arrays)


def decode_final(output, config):
    import numpy as np
    k = config['left_capacity'] * config['right_capacity']
    require(len(output) == 6 and all(x.shape == (k,) and x.dtype == np.int32 for x in output),
            'RESULT_INVALID', '最终输出类型或容量与约定不一致')
    rows, seen = [], set()
    for key, count, total, numerator, denominator, valid in zip(*output):
        key, count, total, numerator, denominator, valid = map(int, (key, count, total, numerator, denominator, valid))
        require(valid in (0, 1), 'RESULT_INVALID', '最终有效位不是 0/1')
        if not valid:
            require((key, count, total, numerator, denominator) == (0, 0, 0, 0, 1),
                    'RESULT_INVALID', '无效结果槽未按契约清零')
            continue
        require(key not in seen and 1 <= key <= SCHEMAS[config['scenario']][-1]
                and 1 <= count <= k and 0 <= total <= count * config['max_amount_cent']
                and numerator == total and denominator == count,
                'RESULT_INVALID', '最终聚合结果不满足契约')
        seen.add(key)
        rows.append(make_row(key, count, total))
    return sorted(rows, key=lambda row: row['group_code'])


def execute(left, right, config):
    try:
        import jax
        import numpy as np
        import spu
        from spu.utils import frontend
        from spu.utils.simulation import Simulator
        adapter = load_adapter()
    except (ImportError, OSError) as exc:
        raise AppError('ENVIRONMENT', '请使用 WSL Python 3.11/SPU 0.9.5 环境，并安装 libgomp1') from exc
    versions = {name: importlib.metadata.version(name) for name in ('spu', 'jax', 'jaxlib', 'numpy')}
    require(sys.version_info[:2] == (3, 11) and versions == {
        'spu': '0.9.5', 'jax': '0.4.34', 'jaxlib': '0.4.34', 'numpy': '1.26.4'},
        'ENVIRONMENT_VERSION', 'MPC 环境版本与已测试依赖不一致')
    arrays = build_inputs(left, right, config)
    dummy = tuple(np.zeros_like(value) for value in arrays)
    started = time.perf_counter()
    executable, shape = frontend.compile(
        frontend.Kind.JAX, adapter.secure_pipeline_kernel, dummy, {},
        ['left_ids', 'left_groups', 'left_valid', 'right_ids', 'right_amounts', 'right_valid'],
        [spu.Visibility.VIS_SECRET] * 6, lambda flat: [f'out{i}' for i in range(len(flat))])
    compile_seconds = time.perf_counter() - started
    require(len(executable.output_names) == 6, 'OUTPUT_POLICY', '编译计划必须只返回六列最终聚合')
    started = time.perf_counter()
    simulator = Simulator.simple(3, spu.ProtocolKind.ABY3, spu.FieldType.FM64)
    flat = simulator(executable, *arrays)
    execution_seconds = time.perf_counter() - started
    final = jax.tree_util.tree_unflatten(jax.tree_util.tree_structure(shape), flat)
    return decode_final(final, config), {
        'environment': {'python': platform.python_version(), **versions},
        'compile_seconds': compile_seconds, 'execution_seconds': execution_seconds,
        'executable_sha256': hashlib.sha256(executable.code).hexdigest(),
        'input_visibility': ['VIS_SECRET'] * 6, 'output_columns': 6,
        'intermediate_reconstructed': False, 'protocol': 'ABY3', 'field': 'FM64', 'parties': 3,
        'transport': 'in-memory simulator', 'communication_bytes': None,
    }
