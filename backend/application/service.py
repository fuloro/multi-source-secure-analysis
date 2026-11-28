"""Local front-end API. Caller labels are routing guards, NOT authentication."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timezone
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import threading
import time
import uuid

from .model import (AppError, validate_config, load_inputs, reference_rows,
                    compare_rows, business_rows, require)


@lru_cache(maxsize=1)
def source_manifest():
    """Fingerprint the immutable source tree once per application process."""
    root = Path(__file__).resolve().parents[2]
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted((root / 'backend').rglob('*.py'))}


def run_application(config, *, _validated_inputs=None):
    started = time.perf_counter()
    cfg = validate_config(config)
    left, right = load_inputs(cfg) if _validated_inputs is None else _validated_inputs
    if cfg['mode'] == 'mpc_simulator':
        from .pipeline import execute
        rows, runtime = execute(left, right, cfg)
        mpc_executed = True
    else:
        rows, runtime, mpc_executed = reference_rows(left, right, cfg), {}, False
    comparison = None
    if cfg['compare_reference']:
        comparison = compare_rows(rows, reference_rows(left, right, cfg))
        comparison['independent_mpc_comparison'] = mpc_executed
    fingerprint = hashlib.sha256(json.dumps(cfg, sort_keys=True).encode()).hexdigest()
    return {'status': 'SUCCEEDED', 'mode': cfg['mode'], 'synthetic_only': True,
            'production_ready': False, 'mpc_executed': mpc_executed,
            'scenario': cfg['scenario'], 'recipient': cfg['recipient'],
            'public_join_capacity': cfg['left_capacity'] * cfg['right_capacity'],
            'rows': rows, 'business_rows': business_rows(rows, cfg),
            'comparison': comparison, 'runtime': runtime,
            'config_sha256': fingerprint,
            'source_sha256': dict(source_manifest()),
            'completed_at': datetime.now(timezone.utc).isoformat(),
            'elapsed_seconds': time.perf_counter() - started,
            'limitations': ['单机合成数据模拟；驱动持有两侧明文输入和最终输出',
                            'recipient 为本地应用路由标记，不是身份认证或密码学定向恢复',
                            '未实现真实多节点部署、TLS、恶意安全或远程访问控制']}


class JobService:
    """One serialized worker, max_jobs bounded; store this instance across UI reruns."""
    def __init__(self, max_jobs=100):
        self._executor = ThreadPoolExecutor(max_workers=1)
        self._lock = threading.RLock()
        self._jobs = {}
        self._max_jobs = max_jobs

    @staticmethod
    def validate_config(config):
        return validate_config(config)

    def submit(self, config, caller):
        cfg = validate_config(config)
        require(caller == cfg['recipient'], 'RECIPIENT_MISMATCH', '调用者标签与接收方不一致')
        # Snapshot validated input values so UI uploads cannot change a queued job.
        inputs = load_inputs(cfg)
        with self._lock:
            require(len(self._jobs) < self._max_jobs, 'JOB_LIMIT', '本地任务数已达上限')
            job_id = uuid.uuid4().hex
            self._jobs[job_id] = {'status': 'QUEUED', 'recipient': caller, 'result': None, 'error': None}
            self._executor.submit(self._run, job_id, cfg, inputs)
            return job_id

    def _run(self, job_id, config, inputs):
        with self._lock:
            self._jobs[job_id]['status'] = 'RUNNING'
        try:
            result = run_application(config, _validated_inputs=inputs)
            with self._lock:
                self._jobs[job_id].update(status='SUCCEEDED', result=result)
        except Exception as exc:
            error = exc.as_dict() if isinstance(exc, AppError) else {
                'code': 'EXECUTION_FAILED', 'message': '执行失败，请在本地终端检查环境或运行回归测试'}
            with self._lock:
                self._jobs[job_id].update(status='FAILED', error=error)

    def _job(self, job_id, caller):
        require(job_id in self._jobs, 'JOB_NOT_FOUND', '任务不存在')
        job = self._jobs[job_id]
        require(caller == job['recipient'], 'RECIPIENT_MISMATCH', '调用者标签与接收方不一致')
        return job

    def get_status(self, job_id, caller):
        with self._lock:
            job = self._job(job_id, caller)
            return {'job_id': job_id, 'status': job['status'], 'error': deepcopy(job['error'])}

    def get_result(self, job_id, caller):
        with self._lock:
            job = self._job(job_id, caller)
            require(job['status'] == 'SUCCEEDED', 'RESULT_NOT_READY', '任务尚未成功完成')
            return deepcopy(job['result'])

    def close(self):
        self._executor.shutdown(wait=True)
