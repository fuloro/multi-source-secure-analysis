"""Dependency-free configuration, owner input validation and final-result rules."""
from copy import deepcopy
import csv
from decimal import Decimal, ROUND_HALF_UP, localcontext
from fractions import Fraction
from pathlib import Path
import re

SCHEMAS = {
    'medical_insurance': ('insured_members.csv', 'medical_settlements.csv',
                         'person_id', 'product_code', 'settlement_id', 'total_expense_cent', 3),
    'consumer_analysis': ('customer_profiles.csv', 'purchase_records.csv',
                          'user_id', 'age_band', 'transaction_id', 'amount_cent', 4),
}
INT_MAX = 2_147_483_647


class AppError(ValueError):
    def __init__(self, code, message):
        self.code, self.message = code, message
        super().__init__(message)

    def as_dict(self):
        return {'code': self.code, 'message': self.message}


def require(condition, code, message):
    if not condition:
        raise AppError(code, message)


def validate_config(config):
    require(isinstance(config, dict), 'CONFIG_SCHEMA', '配置必须是 JSON 对象')
    cfg = deepcopy(config)
    required = {'scenario', 'mode', 'synthetic_only', 'left_path', 'right_path',
                'left_capacity', 'right_capacity', 'recipient'}
    optional = {'max_amount_cent', 'allow_duplicate_left_ids', 'compare_reference',
                'aggregates', 'join_type', 'protocol', 'field', 'parties'}
    require(required <= cfg.keys() and not cfg.keys() - required - optional,
            'CONFIG_SCHEMA', '配置缺少必填字段或包含未知字段')
    require(isinstance(cfg['scenario'], str) and cfg['scenario'] in SCHEMAS,
            'SCENARIO', '场景必须为 medical_insurance 或 consumer_analysis')
    require(isinstance(cfg['mode'], str) and cfg['mode'] in ('mpc_simulator', 'reference'),
            'MODE', '仅支持明确标记的 mpc_simulator 或 reference 模式')
    require(cfg['synthetic_only'] is True, 'SYNTHETIC_ONLY', '本地演示仅允许合成数据')
    for key, default in {'max_amount_cent': 100_000_000, 'allow_duplicate_left_ids': False,
                         'compare_reference': True, 'aggregates': ['count', 'sum', 'mean'],
                         'join_type': 'inner', 'protocol': 'ABY3', 'field': 'FM64', 'parties': 3}.items():
        cfg.setdefault(key, default)
    require(cfg['join_type'] == 'inner' and cfg['protocol'] == 'ABY3'
            and cfg['field'] == 'FM64' and type(cfg['parties']) is int and cfg['parties'] == 3,
            'UNSUPPORTED_RUNTIME', '当前仅支持 inner join / 三方 ABY3 / FM64')
    for key in ('left_capacity', 'right_capacity', 'max_amount_cent'):
        require(type(cfg[key]) is int and 1 <= cfg[key] <= INT_MAX,
                'CONFIG_RANGE', key + ' 必须为正整数')
    capacity = cfg['left_capacity'] * cfg['right_capacity']
    require(capacity <= 64, 'CAPACITY_LIMIT', '单机演示限制 N×M≤64，防止意外启动大规模计算')
    require(capacity * cfg['max_amount_cent'] <= INT_MAX,
            'SUM_OVERFLOW_BOUND', '公开容量×金额上限超过 int32 累加安全界限')
    require(type(cfg['allow_duplicate_left_ids']) is bool and type(cfg['compare_reference']) is bool,
            'CONFIG_SCHEMA', '布尔选项必须使用 JSON true/false')
    require(isinstance(cfg['aggregates'], list) and bool(cfg['aggregates'])
            and all(isinstance(x, str) and x in ('count', 'sum', 'mean') for x in cfg['aggregates'])
            and len(set(cfg['aggregates'])) == len(cfg['aggregates']),
            'AGGREGATES', '聚合项为 count、sum、mean 的非空无重复子集')
    for key in ('left_path', 'right_path', 'recipient'):
        require(isinstance(cfg[key], str) and bool(cfg[key].strip()),
                'CONFIG_SCHEMA', key + ' 必须为非空字符串')
    return cfg


def read_owner(path, columns, capacity, unique_column, duplicate_code,
               *, group_column=None, max_group=0, amount_column=None, amount_limit=100_000_000):
    rows, seen = [], set()
    try:
        with Path(path).open(encoding='utf-8-sig', newline='') as stream:
            reader = csv.reader(stream, strict=True)
            header = next(reader, [])
            require(len(header) == len(set(header)) and set(header) == set(columns),
                    'CSV_SCHEMA', 'CSV 字段与场景字典不一致')
            for raw in reader:
                require(len(rows) < capacity, 'CAPACITY_EXCEEDED', '输入行数超过公开容量')
                require(len(raw) == len(header), 'CSV_SCHEMA', 'CSV 行列数不一致')
                row = {}
                for name, text in zip(header, raw):
                    require(bool(text.strip()), 'MISSING_VALUE', 'CSV 包含缺失值')
                    require(re.fullmatch(r'-?[0-9]+', text) is not None and len(text) <= 12,
                            'INTEGER_FORMAT', '字段必须是十进制整数，不接受小数、空格或科学计数法')
                    value = int(text)
                    if name == amount_column:
                        require(0 <= value <= amount_limit, 'AMOUNT_RANGE', '金额超出允许范围')
                    elif name == group_column:
                        require(1 <= value <= max_group, 'GROUP_CODE', '分组编码超出场景字典')
                    else:
                        require(1 <= value <= INT_MAX, 'ID_RANGE', '标识符超出正 int32 范围')
                    row[name] = value
                if unique_column:
                    require(row[unique_column] not in seen, duplicate_code, '唯一键重复')
                    seen.add(row[unique_column])
                rows.append(row)
    except (OSError, UnicodeError, csv.Error) as exc:
        raise AppError('INPUT_READ', '无法读取有效的 UTF-8 CSV 文件') from exc
    return rows


def load_inputs(config):
    _, _, subject, group, record, amount, max_group = SCHEMAS[config['scenario']]
    left = read_owner(config['left_path'], (subject, group), config['left_capacity'],
                      None if config['allow_duplicate_left_ids'] else subject,
                      'DUPLICATE_LEFT_ID', group_column=group, max_group=max_group)
    right = read_owner(config['right_path'], (record, subject, amount), config['right_capacity'],
                       record, 'DUPLICATE_RECORD_ID', amount_column=amount,
                       amount_limit=config['max_amount_cent'])
    return left, right


def yuan_display(numerator, denominator):
    with localcontext() as context:
        context.prec = 60
        value = Decimal(numerator) / Decimal(denominator) / 100
        return format(value.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP), '.2f')


def reference_rows(left, right, config):
    """Synthetic oracle; independent of B's Join and A's aggregation modules."""
    _, _, subject, group, _, amount, _ = SCHEMAS[config['scenario']]
    groups = {}
    for a in left:
        for b in right:
            if a[subject] == b[subject]:
                count, total = groups.get(a[group], (0, 0))
                groups[a[group]] = count + 1, total + b[amount]
    return [make_row(key, count, total) for key, (count, total) in sorted(groups.items())]


def make_row(key, count, total):
    return dict(group_code=key, count=count, sum_cent=total,
                mean_numerator=total, mean_denominator=count,
                mean_yuan_display=yuan_display(total, count))


def compare_rows(actual, expected):
    def indexed(rows):
        result = {}
        for row in rows:
            require(row['group_code'] not in result, 'RESULT_INVALID', '最终结果存在重复分组')
            result[row['group_code']] = (row['count'], row['sum_cent'],
                                         Fraction(row['mean_numerator'], row['mean_denominator']))
        return result
    require(indexed(actual) == indexed(expected), 'RESULT_MISMATCH', 'MPC 与独立明文参考不一致')
    return {'passed': True, 'count_sum': 'exact', 'mean': 'exact rational', 'aligned_by': 'group_code'}


def business_rows(rows, config):
    medical = config['scenario'] == 'medical_insurance'
    key = 'product_code' if medical else 'age_band'
    count = 'record_count' if medical else 'transaction_count'
    total = 'sum_expense_cent' if medical else 'sum_amount_cent'
    mean = 'mean_expense_cent' if medical else 'mean_amount_cent'
    result = []
    for row in rows:
        item = {key: row['group_code']}
        if 'count' in config['aggregates']:
            item[count] = row['count']
        if 'sum' in config['aggregates']:
            item[total] = row['sum_cent']
        if 'mean' in config['aggregates']:
            item[mean] = {'numerator': row['mean_numerator'], 'denominator': row['mean_denominator']}
            item['mean_yuan_display'] = row['mean_yuan_display']
        result.append(item)
    return result
