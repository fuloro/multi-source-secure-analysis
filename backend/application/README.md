# 成员 C：参数化后端与前端调用入口

本模块整合 A 的 Group-By 和 B 在 `secure_join_deliverables.zip` 中交付的安全 Join。
计算模式是**三方 ABY3 的单机内存模拟**：一次 SPU 执行计划接收六列秘密输入，Join 中间结果保持在计划内部，仅输出最终六列聚合。
这是可运行的合成数据研究原型，不是已部署的真实多机构服务。

## 环境与运行

在 Ubuntu 22.04 / Python 3.11 环境中，从仓库根目录运行：

```bash
source ~/secrecy-project/.venv311/bin/activate
python -m backend.application.cli \
  --config backend/application/configs/medical-demo.json \
  --output outputs/medical-demo.json
python -m backend.application.cli \
  --config backend/application/configs/consumer-demo.json \
  --output outputs/consumer-demo.json
```

全量验收（不重新安装依赖）：

```bash
bash scripts/verify-member-c.sh
```

脚本默认将日志与报告存入仓库 `outputs/member-c-validation`；可将报告目录路径作为第一个参数。
`MEMBER_C_PYTHON` 可指定另一套 Python 路径。Linux 临时目录也放在报告目录下。
全量检查包含标准库单元测试、原有 30 个业务样例、2 个额外边界样例以及 CLI 实测。
正常结果：32/32 通过，其中 16 个执行 MPC，16 个输入在 MPC 前被拒绝。
这里的数字是**验收目标**；实际结论以报告及退出码为准。

依赖固定于 `backend/groupby/requirements-py311-tested.txt`。
若从干净环境部署：Ubuntu 侧先安装 `curl ca-certificates libgomp1`，用 uv 安装 Python 3.11 并创建虚拟环境，再运行
`python -m pip install --only-binary=:all: -r backend/groupby/requirements-py311-tested.txt`。
`libgomp.so.1` 缺失时安装 Ubuntu 包 `libgomp1`。

## 配置 v0.2

示例见 `configs/`，不依赖原验收器固定的月份与 4×4 容量。

| 参数 | 约定 |
|---|---|
| scenario | medical_insurance / consumer_analysis |
| mode | mpc_simulator / reference；没有自动降级 |
| synthetic_only | 必须为 true，限制本应用为合成数据驱动 |
| left_path / right_path | CLI 相对配置文件定位；Python API 接受绝对路径或当前目录相对路径 |
| left_capacity / right_capacity | 正整数，公开 N、M；K=N×M≤64 |
| max_amount_cent | 默认 100000000；必须 K×上限≤2147483647 |
| allow_duplicate_left_ids | 默认 false，符合原业务样例；true 显式启用多对多语义 |
| aggregates | count/sum/mean 的非空子集；只控制 business_rows 的展示投影 |
| compare_reference | 默认 true；仅对本地合成数据启用独立明文对照 |
| recipient | 本地接收方标签，不是已认证身份 |
| join_type / protocol / field / parties | 固定 inner / ABY3 / FM64 / 3，其他值明确拒绝 |

通用 `rows` 始终包含完整最终聚合，故 aggregates 不是输出权限策略。
N、M 为正；空表以全零有效位填充到公开容量，绝不根据匹配数改变编译形状。
业务 CSV 的列名沿用 A 的两套字段字典。十进制整数先用 Python int 检查再转 int32；两侧 ID 的前导零按整数统一。
拒绝空值、科学计数法、小数、空格、越界 ID、非法组码、负金额、超额金额、重复记录键以及容量超限。
本版本不提供日期过滤、字符串 ID 编码、多列分组、外连接或自动扩容。

## 返回值

`status / mode / synthetic_only / production_ready / mpc_executed` 明确区分模拟参考和 MPC 计算。
`rows` 的字段是 group_code、count、sum_cent、mean_numerator、mean_denominator、mean_yuan_display。
均值分子为总分、分母为计数，保留精确分数；最终显示以元为单位 ROUND_HALF_UP 至两位。
按分组键对齐比较，不依赖行顺序；COUNT、SUM 和有理数 MEAN 均精确比较。
`business_rows` 映射为医保 product_code/record_count/sum_expense_cent/mean_expense_cent，
或消费 age_band/transaction_count/sum_amount_cent/mean_amount_cent；均值字段是 numerator/denominator 对象，不能当浮点数直接相加。
运行信息包括真实编译/执行耗时、库版本、执行计划摘要、代码摘要及公开容量；未测量通信量，保持 null。
reference 模式不执行 SPU，comparison.independent_mpc_comparison=false，不能据此宣称 MPC 通过。

## 函数接口

不需要新增 Web 框架依赖。前端可导入本地 API，并保留同一个 JobService 实例。

```python
from pathlib import Path
from backend.application.service import JobService
from backend.application.verify import fixture_config

jobs = JobService()  # 应用生命周期内创建一次，不要每次界面重绘都创建
config = fixture_config('medical_insurance')  # 演示场景；实际上传用各自 CSV 路径
config['left_path'] = str(Path(config['left_path']).resolve())
config['right_path'] = str(Path(config['right_path']).resolve())
jobs.validate_config(config)
job_id = jobs.submit(config, caller='analyst')
state = jobs.get_status(job_id, caller='analyst')
# 由界面刷新查询；不要在 UI 主线程无限循环
if state['status'] == 'SUCCEEDED':
    result = jobs.get_result(job_id, caller='analyst')
    # 显示 result['business_rows']、comparison、runtime 与模式标签
# 应用退出时调用 jobs.close()
```

状态转换：QUEUED → RUNNING → SUCCEEDED 或 FAILED。
配置/输入不合法时 submit 同步抛出 AppError，尚未创建任务；执行中失败记录为 FAILED。
错误格式：`{code, message}`，get_status 不包含输入或部分结果，get_result 只在 SUCCEEDED 后可调用，返回深拷贝。
输入在提交时校验并快照，避免排队期间上传文件被覆盖影响任务；单个 worker 顺序执行，最多保存 100 个任务。
任务状态仅在内存中，不提供跨进程恢复、取消、高并发或 HTTP 服务。

caller/recipient 只是防止界面误取其他标签结果的本地路由检查，调用者可以自行填写标签，**不构成身份认证**。
整个模拟驱动仍持有双方 CSV 与最终结果，不能上传真实隐私数据或对外开放服务。
真实部署所需的独立拥有方输入、计算节点、TLS、认证和结果接收方定向恢复尚未实现。

## 常见错误

| code | 处理 |
|---|---|
| CONFIG_SCHEMA / CONFIG_RANGE | 检查字段、类型和正整数容量 |
| CAPACITY_EXCEEDED / CAPACITY_LIMIT | 输入超过容量或演示工作量限制；不可静默扩容 |
| SUM_OVERFLOW_BOUND | 减少容量或公开金额上限后重新验收 |
| CSV_SCHEMA / MISSING_VALUE / INTEGER_FORMAT | 按场景字典整理 UTF-8 CSV |
| ID_RANGE / GROUP_CODE / AMOUNT_RANGE | 检查数值范围 |
| DUPLICATE_LEFT_ID / DUPLICATE_RECORD_ID | 检查唯一键；仅左侧可显式启用重复键 |
| ENVIRONMENT / ENVIRONMENT_VERSION | 使用锁定的 WSL Python/SPU 环境 |
| RESULT_MISMATCH / RESULT_INVALID | 不展示为成功，保留本地验证记录排查 |
| RECIPIENT_MISMATCH | 检查本地标签；此检查不代替认证 |

架构与交接详见 `docs/member-c-architecture.md` 和 `docs/member-c-handoff.md`。
