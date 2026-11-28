"""Validate a predicate against its pinned public template."""

from .templates import scaled


def validate(body, template):
    if set(body) != {"metric", "group", "threshold"}:
        raise ValueError("检验参数不完整")
    metric, group, value = body["metric"], body["group"], body["threshold"]
    if (
        metric not in template["metrics"]
        or type(group) is not int
        or not 1 <= group <= len(template["groups"])
    ):
        raise ValueError("指标或分组未在该版本中启用")
    cap = template["capacity"]
    if metric == "count":
        n = scaled(value, 0)
        if not 1 <= n <= cap:
            raise ValueError(f"记录数阈值须为 1 至 {cap}")
    else:
        p = template["precision"]
        n = scaled(value, p)
        limit = scaled(template["maximum"], p) * (cap if metric == "sum" else 1)
        if n > limit:
            raise ValueError("阈值超过该模板的公开范围")
    return metric, group, n
