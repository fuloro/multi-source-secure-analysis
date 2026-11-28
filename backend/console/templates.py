"""Immutable, public task definitions shared by the catalog, owners and MPC nodes."""

import csv
import hashlib
import io
import json
import re
from decimal import Decimal
from backend.application.model import SCHEMAS

INT_MAX = 2**31 - 1
CAPACITIES = (4, 8, 16)  # Qualified by benchmark.py; see capacity-report.json.
METRICS = ("count", "sum", "avg")


def scaled(text, precision):
    if (
        not isinstance(text, str)
        or len(text) > 16
        or not re.fullmatch(
            r"[0-9]+" + (rf"(?:\.[0-9]{{1,{precision}}})?" if precision else ""), text
        )
    ):
        raise ValueError(f"请输入非负数，最多 {precision} 位小数")
    return int(Decimal(text) * 10**precision)


def definition(body, capacities=CAPACITIES):
    keys = {
        "name",
        "object_label",
        "group_label",
        "groups",
        "value_label",
        "unit",
        "precision",
        "maximum",
        "capacity",
        "metrics",
    }
    if not isinstance(body, dict) or set(body) != keys:
        raise ValueError("模板字段不完整")

    def label(v):
        return (
            isinstance(v, str)
            and 0 < len(v) <= 64
            and v.strip() == v
            and v.isprintable()
        )

    if not all(
        label(body[k])
        for k in ("name", "object_label", "group_label", "value_label", "unit")
    ):
        raise ValueError("请填写简短名称与单位")
    groups = body["groups"]
    if (
        not isinstance(groups, list)
        or not 1 <= len(groups) <= 64
        or not all(map(label, groups))
        or len(set(groups)) != len(groups)
    ):
        raise ValueError("请提供 1 至 64 个不重复的公开分组")
    metrics = body["metrics"]
    if (
        not isinstance(metrics, list)
        or not metrics
        or any(m not in METRICS for m in metrics)
        or len(set(metrics)) != len(metrics)
    ):
        raise ValueError("请选择可用检验且不要重复")
    c, p = body["capacity"], body["precision"]
    if type(c) is not int or c not in capacities or type(p) is not int or p not in (0, 1, 2):
        raise ValueError("容量或精度无效")
    if scaled(body["maximum"], p) * c * c > INT_MAX:
        raise ValueError(
            f"此档单笔上限最多为 {Decimal(INT_MAX // (c * c)) / 10**p} {body['unit']}，也可以选择更小容量"
        )
    return dict(body)


def digest(content):
    raw = json.dumps(content, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


def seal(key, version, body):
    content = dict(body, key=key, version=version)
    return dict(content, digest=digest(content))


def check(t):
    content = t.copy()
    expected = content.pop("digest")
    if digest(content) != expected:
        raise ValueError("模板摘要不一致")
    for field in ("key", "version", "legacy"):
        content.pop(field, None)
    definition(content)
    return t


def builtins():
    result = []
    for key, (_, _, subject, group, record, value, _) in SCHEMAS.items():
        medical = key == "medical_insurance"
        body = dict(
            object_label="参保人" if medical else "用户",
            name="医保商保费用统计" if medical else "客群消费分析",
            group_label="产品" if medical else "年龄段",
            groups=["产品 A", "产品 B", "产品 C"]
            if medical
            else ["18–29 岁", "30–44 岁", "45–59 岁", "60 岁及以上"],
            value_label="费用" if medical else "消费金额",
            unit="元",
            precision=2,
            maximum="1000000",
            capacity=4,
            metrics=list(METRICS),
        )
        result.append(
            seal(
                key,
                1,
                dict(
                    definition(body),
                    legacy=dict(
                        subject=subject, group=group, record=record, value=value
                    ),
                ),
            )
        )
    return result


def parse_input(raw, t, left, mapping=None):
    fields = ("subject", "group") if left else ("record", "subject", "value")
    legacy = t.get("legacy", {})
    if mapping is None:
        mapping = {k: legacy.get(k, k) for k in fields}
    if (
        not isinstance(mapping, dict)
        or set(mapping) != set(fields)
        or not all(isinstance(v, str) and v for v in mapping.values())
        or len(set(mapping.values())) != len(fields)
    ):
        raise ValueError("请为每项用途选择不同的列")
    reader = csv.DictReader(io.StringIO(raw, newline=""), strict=True)
    if (
        not reader.fieldnames
        or set(reader.fieldnames) != set(mapping.values())
        or len(reader.fieldnames) != len(fields)
    ):
        raise ValueError("所选 CSV 表头与映射不符")
    rows, seen = [], set()
    for row in reader:
        line = reader.line_num
        if len(rows) >= t["capacity"] or None in row:
            raise ValueError(f"第 {line} 行超出容量或列数有误")
        parsed = {}
        for field, col in mapping.items():
            v = row[col]
            try:
                if field == "group":
                    if v in t["groups"]:
                        n = t["groups"].index(v) + 1
                    elif legacy and v in [str(i + 1) for i in range(len(t["groups"]))]:
                        n = int(v)
                    else:
                        raise ValueError("未知公开分组")
                elif field == "value":
                    n = scaled(v, 0 if legacy else t["precision"])
                    if n > scaled(t["maximum"], t["precision"]):
                        raise ValueError("超过单笔上限")
                else:
                    n = scaled(v, 0)
                    if not 1 <= n <= INT_MAX:
                        raise ValueError("ID 须为正 int32 整数")
                parsed[field] = n
            except ValueError as exc:
                raise ValueError(f"第 {line} 行「{col}」：{exc}") from exc
        unique = "subject" if left else "record"
        if parsed[unique] in seen:
            raise ValueError(f"第 {line} 行「{mapping[unique]}」：ID 重复")
        seen.add(parsed[unique])
        rows.append(parsed)
    return rows
