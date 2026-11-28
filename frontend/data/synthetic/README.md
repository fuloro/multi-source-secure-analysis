# 项目模拟数据集 v0.1

全部记录为手工设计并按固定种子 20261103 打乱行序的合成数据，不含真实患者、客户、产品或交易。用途为算法联调、前端展示和错误处理验证，不代表真实费用分布或业务统计结论。

## 文件组织

```text
medical_insurance/             # 主应用
  demo/                       # 首选演示
    owner_a/insured_members.csv
    owner_b/medical_settlements.csv
    public_config.json
    reference_only/expected_join.csv
    reference_only/expected_result.csv
    reference_only/expected.json
  其他用例/
consumer_analysis/             # 扩展应用
  demo/
    owner_a/customer_profiles.csv
    owner_b/purchase_records.csv
    public_config.json
    reference_only/...
reference_only/case_index.json # 完整用例清单，含预期成功/拒绝状态
```

每个用例分别提供双方输入。`owner_a` 和 `owner_b` 表示目标数据归属，不是已经实现的访问权限或物理隔离；当前本地演示者可以读取所有合成文件。

`public_config.json` 只包含场景、约定期间、币种、单位和左右公开容量。真实行数、匹配数、精确结果与拒绝预期放在 `reference_only`，不能作为真实部署向计算方公开的配置。

`expected_join.csv` 是手工样例说明用的明文连接参考，含身份、记录及金额，只允许用于合成数据的开发对照，不作为 MPC 输入，不由真实业务界面展示，也不从安全流水线恢复生成。`expected_result.csv` 是明文预期最终结果；`expected.json` 保存 mean 的精确分数分子/分母及展示参考，避免循环小数被 CSV 截断后当作精确值。

## 主演示数据与预期结果

两场景 demo 均有 A 侧 4 条、B 侧 4 条记录：第一名主体在 B 侧有两条记录，第二名有一条；第三、四名仅 A 侧存在，另有一条仅 B 侧记录。因此各有 3 条有效匹配，Join 仍按公开 4×4 容量运行。

### 医保商保主应用

| 产品类别 | 结算记录数 | 费用总额 分 | 每条平均费用 分 |
| --- | --- | --- | --- |
| 1 产品 A | 2 | 2000 | 1000 |
| 2 产品 B | 1 | 3000 | 3000 |

产品 C 没有匹配记录，不产生有效结果组；2000 分等于 20.00 元，不能误标为 2000 元。这是低金额数值验证样例，不宣称模拟真实住院费用。

### 消费扩展应用

| 年龄段 | 消费记录数 | 总金额 分 | 每笔平均金额 分 |
| --- | --- | --- | --- |
| 1 即 18—29 岁 | 2 | 299 | 149.5 |
| 2 即 30—44 岁 | 1 | 1999 | 1999 |

第一组包含 299 分和 0 分两笔有效交易，因此 count=2，不能忽略零金额。149.5 分等于 1.495 元，精确十进制四舍五入应显示 1.50 元；这还是刻意设置的舍入边界。现有 MPC 近似均值若略低于边界，可能显示成 1.49 元，需要单独验证并制定误差/舍入方案，不能以相对误差通过代替最终金额展示验收。

## 每个场景的用例

| 用例目录 | 验证意图 | 预期 |
| --- | --- | --- |
| demo | 单方独有主体、一对多、多组 | 成功 |
| repeated_amount | 不同记录 ID 的相同金额均保留 | 成功，2 条记录，总额 500 分 |
| fractional_mean | 1、2、5 分三条记录 | 成功，count=3，sum=8，mean=8/3 分 |
| no_overlap | 无共同主体 | 成功，最终结果仅有表头，无有效组 |
| empty_left | 左侧业务 CSV 只有表头 | 成功，适配后应填充为全无效表 |
| empty_right | 右侧业务 CSV 只有表头 | 同上 |
| zero_amount | 零金额的有效记录 | 成功，count=1，sum=0，mean=0 |
| reject_duplicate_subject | 左表 ID 重复 | 拒绝 DUPLICATE_LEFT_ID |
| reject_duplicate_record | 右表记录 ID 重复 | 拒绝 DUPLICATE_RECORD_ID |
| reject_missing_amount | 金额为空 | 拒绝 MISSING_VALUE |
| reject_negative_amount | 负金额 | 拒绝 AMOUNT_RANGE |
| reject_unknown_group | 非法分组编码 | 拒绝 GROUP_CODE |
| reject_capacity | 左表有 5 条，容量为 4 | 拒绝 CAPACITY_EXCEEDED |
| reject_scientific_amount | 金额采用 1e3 写法 | 拒绝 INTEGER_FORMAT |
| reject_amount_limit | 金额大于 100000000 分 | 拒绝 AMOUNT_RANGE |

“预期拒绝”表示校验器应当拦截，不能直接把异常记录投入 MPC。仓库生成脚本实现的是数据夹具的本地检查，不代表应用后端的独立输入校验服务已开发完成。

## 数值与批次约定

- 期间统一为 2026-10-01（含）至 2026-11-01（不含），CSV 无日期列；这是数据集构造约定，不是从 CSV 验证出的事实。
- 左右公开容量均为 4，适配时生成秘密有效位；业务 CSV 不携带填充位或用户自填 valid 列。
- 每个成功用例真实行数不超过 4；初版数据使用低金额正整数及零金额，业务负值为拒绝用例。
- 业务 ID 不是真实身份标识。医疗主体位于 1000 段，消费主体位于 2000 段，避免误把两场景当作同一批人。
- 金额字段单位是分；只有最终授权结果可换算成元。精确明文 mean 与 MPC 近似 mean 的差异应单列报告。

## 生成与校验

脚本仅依赖 Python 标准库，可在项目 Python 3.11 环境运行。进入 Windows 项目对应的 WSL 目录后执行：

```bash
python frontend/scripts/generate_synthetic_data.py
```

脚本重生成本数据目录中同名夹具文件；不要手动修改生成的 CSV 作为新的权威数据源，应修改脚本后再生成。数据值为手工设计，种子仅控制行序。

本次生成检查结果：2 个场景、30 个用例，14 个成功夹具与 16 个拒绝夹具；CSV 往返读写、格式/范围/唯一性等夹具校验通过；成功用例的嵌套循环+Fraction/Decimal 预期结果与独立 SQLite Join/Group-By 对照通过。

尚未对本数据包全部执行 MPC；先前算法用例通过不能自动替代本数据包的 4×4 形状、金额尺度和显示舍入验收。下一步应加输入适配、秘密填充并与最终聚合预期值对照。

结果可见范围参见 [数据及结果可见范围](../../../docs/result-visibility.md)。
