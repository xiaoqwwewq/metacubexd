"""Rule evaluation for the scheduler.

Condition tree:
  {"logic": "all" | "any", "conditions": [cond, ...]}
  cond = {"metric": "qualified_count", "op": "lt", "value": 2}
       | {"logic": ..., "conditions": [...]}   (nested, max 3 levels)
"""

MAX_DEPTH = 3

METRICS = [
    {
        "key": "group_avg_score",
        "label": "平均分（分）",
        "unit": "分",
        "scope": "组 / 集合 / 机场 / 全局",
        "desc": "作用域内所有叶子节点总分的平均值。",
        "example": "> 70",
    },
    {
        "key": "best_score",
        "label": "最佳分数（分）",
        "unit": "分",
        "scope": "组 / 集合 / 机场 / 全局",
        "desc": "作用域内最高分，只统计通过健康门槛的节点。",
        "example": "> 75",
    },
    {
        "key": "group_min_score",
        "label": "最低分（分）",
        "unit": "分",
        "scope": "组 / 集合 / 机场 / 全局",
        "desc": "作用域内最低分，只统计有评分的节点。",
        "example": "< 60",
    },
    {
        "key": "group_qualified_count",
        "label": "合格节点数（个）",
        "unit": "个",
        "scope": "组 / 集合",
        "desc": "总分达到合格线且通过最近健康门槛的节点数。",
        "example": "< 2",
    },
    {
        "key": "group_fail_rate",
        "label": "失败率（%）",
        "unit": "%",
        "scope": "组 / 集合 / 机场 / 全局",
        "desc": "评分窗口（或最近 N 次）内失败样本占比。",
        "example": "> 10",
    },
    {
        "key": "group_connections",
        "label": "组连接数（条）",
        "unit": "条",
        "scope": "组 / 集合",
        "desc": "该组叶子节点当前连接数合计。",
        "example": "> 50",
    },
    {
        "key": "connections",
        "label": "活跃连接数（条）",
        "unit": "条",
        "scope": "全局",
        "desc": "内核当前全局活跃连接数。",
        "example": "> 500",
    },
    {
        "key": "node_count",
        "label": "节点数（个）",
        "unit": "个",
        "scope": "组 / 集合 / 机场 / 全局",
        "desc": "作用域内叶子或集合成员数量。",
        "example": "< 1",
    },
    {
        "key": "avg_latency_ms",
        "label": "平均延迟（毫秒）",
        "unit": "毫秒",
        "scope": "组 / 集合 / 机场 / 全局",
        "desc": "作用域内各节点中位延迟的平均值。",
        "example": "< 200",
    },
    {
        "key": "best_latency_ms",
        "label": "最好延迟（毫秒）",
        "unit": "毫秒",
        "scope": "组 / 集合 / 机场 / 全局",
        "desc": "作用域内最小的节点中位延迟。",
        "example": "< 100",
    },
    {
        "key": "current_score",
        "label": "当前节点分数（分）",
        "unit": "分",
        "scope": "策略组",
        "desc": "该策略组当前正在使用节点的总分。",
        "example": "< 65",
    },
    {
        "key": "current_usable",
        "label": "当前节点是否可用（1/0）",
        "unit": "",
        "scope": "策略组",
        "desc": "该策略组当前实际路径的节点是否通过健康门槛；当前成员是子组时看该子组是否有可用叶子。0 表示当前不可用。",
        "example": "= 0",
    },
    {
        "key": "current_site_ok",
        "label": "当前 IP 组站点体检是否合格（1/0）",
        "unit": "",
        "scope": "策略组",
        "desc": "出口大组当前节点所在 IP 组的站点可达性体检：1=合格或未知，0=已知不合格（超期视为未知）。",
        "example": "= 0",
    },
    {
        "key": "group_site_ok_count",
        "label": "组内站点合格候选数",
        "unit": "个",
        "scope": "策略组",
        "desc": "出口大组里通过站点体检（或未知）且健康门槛通过的活跃叶子节点数。",
        "example": ">= 1",
    },
    {
        "key": "current_fail_streak",
        "label": "当前节点连续失败次数",
        "unit": "次",
        "scope": "策略组",
        "desc": "该策略组当前实际使用的叶子节点最近连续失败样本数（热探测和补测都会计入）。",
        "example": ">= 2",
    },
    {
        "key": "current_latest_ok",
        "label": "当前节点最新一次是否成功（1/0）",
        "unit": "",
        "scope": "策略组",
        "desc": "当前实际使用的叶子节点最新一条测速样本是否成功；没有样本时为空。",
        "example": "= 0",
    },
    {
        "key": "current_latest_age_sec",
        "label": "当前节点最新样本年龄（秒）",
        "unit": "秒",
        "scope": "策略组",
        "desc": "当前实际使用的叶子节点最新一条样本距离现在多少秒。",
        "example": "> 300",
    },
    {
        "key": "score_delta",
        "label": "推荐领先当前（分）",
        "unit": "分",
        "scope": "策略组",
        "desc": "同一策略组内：推荐节点分数 − 当前节点分数。正数表示推荐更好，负数表示当前更好。",
        "example": "> 5",
    },
    {
        "key": "best_score_delta",
        "label": "跨作用域最佳领先（分）",
        "unit": "分",
        "scope": "组 / 集合 / 机场 / 全局",
        "desc": "条件数据源的最佳分数 − 对比数据源的最佳分数。需要选择两个数据源。",
        "example": "> 0",
        "compare": True,
    },
    {
        "key": "avg_score_delta",
        "label": "跨作用域平均领先（分）",
        "unit": "分",
        "scope": "组 / 集合 / 机场 / 全局",
        "desc": "条件数据源的平均分数 − 对比数据源的平均分数。需要选择两个数据源。",
        "example": "> 5",
        "compare": True,
    },
    {
        "key": "group_usable_count",
        "label": "可用直接成员数（个）",
        "unit": "个",
        "scope": "策略组",
        "desc": "该组能直接选择、且通过健康门槛的成员数（直接叶子或可用的直接子组）。",
        "example": "< 1",
    },
    {
        "key": "group_healthy_count",
        "label": "健康叶子数（个）",
        "unit": "个",
        "scope": "策略组 / 集合",
        "desc": "整棵子树里通过健康门槛的叶子节点数。",
        "example": "< 1",
    },
    {
        "key": "group_direct_leaf_count",
        "label": "直接叶子数（个）",
        "unit": "个",
        "scope": "策略组",
        "desc": "该组直接包含的叶子节点数；为 0 时“最佳叶子”动作不可用。",
        "example": "< 1",
    },
    {
        "key": "group_child_count",
        "label": "直接子组数（个）",
        "unit": "个",
        "scope": "策略组",
        "desc": "该组直接包含的子策略组数量。",
        "example": "> 0",
    },
    {
        "key": "set_usable_count",
        "label": "集合可用节点数（个）",
        "unit": "个",
        "scope": "集合",
        "desc": "自定义集合内通过健康门槛的节点数。",
        "example": "< 1",
    },
    {
        "key": "set_healthy_count",
        "label": "集合健康节点数（个）",
        "unit": "个",
        "scope": "集合",
        "desc": "同集合可用节点数，按最近健康门槛统计。",
        "example": "< 1",
    },
    {
        "key": "traffic_used_gb",
        "label": "已用流量（GB）",
        "unit": "GB",
        "scope": "组 / 集合 / 机场 / 全局",
        "desc": "作用域今日或本月已用流量。",
        "example": "> 10",
    },
    {
        "key": "traffic_remaining_gb",
        "label": "剩余流量（GB）",
        "unit": "GB",
        "scope": "组 / 集合 / 机场 / 全局",
        "desc": "额度减去已用流量；需要先在“流量额度”里填额度。",
        "example": "< 5",
    },
    {
        "key": "traffic_remaining_pct",
        "label": "剩余流量（%）",
        "unit": "%",
        "scope": "组 / 集合 / 机场 / 全局",
        "desc": "剩余流量占额度的百分比；需要先填额度。",
        "example": "< 10",
    },
    {
        "key": "time_window",
        "label": "时间段（HH:MM）",
        "unit": "HH:MM",
        "scope": "全局",
        "desc": "当前时间落在指定起止区间时成立，支持跨午夜。值填 00:00-07:00。",
        "example": "00:00-07:00",
    },
    {
        "key": "provider_remaining_pct",
        "label": "机场剩余流量（%）",
        "unit": "%",
        "scope": "机场",
        "desc": "机场额度剩余百分比；需要先在“流量额度”里填额度。",
        "example": "< 15",
    },
    {
        "key": "provider_expire_days",
        "label": "机场剩余天数（天）",
        "unit": "天",
        "scope": "机场",
        "desc": "机场到期日还剩多少天；需要填到期日。",
        "example": "< 7",
    },
    {
        "key": "provider_connections",
        "label": "机场活跃连接数（条）",
        "unit": "条",
        "scope": "机场 / 组 / 集合",
        "desc": "作用域内节点当前活跃连接数合计（/connections 快照）。",
        "example": "> 100",
    },
    {
        "key": "set_connections",
        "label": "集合活跃连接数（条）",
        "unit": "条",
        "scope": "集合 / 组 / 机场",
        "desc": "作用域内节点当前活跃连接数合计。",
        "example": "> 100",
    },
    {
        "key": "connections_new_5m",
        "label": "最近 5 分钟新增连接（条，估算）",
        "unit": "条",
        "scope": "组 / 集合 / 机场 / 全局",
        "desc": "相邻两次 /connections 快照中出现的新连接 id 数，15 秒采样估算；短连接可能漏计。",
        "example": "> 50",
    },
    {
        "key": "connections_avg_5m",
        "label": "最近 5 分钟平均活跃连接（条）",
        "unit": "条",
        "scope": "组 / 集合 / 机场 / 全局",
        "desc": "最近 5 分钟各次采样活跃连接数的平均值。",
        "example": "> 80",
    },
    {
        "key": "cf_requests_today",
        "label": "CF 今日请求数（账户总量）",
        "unit": "次",
        "scope": "机场 / 组 / 集合",
        "desc": "作用域节点所属 CF 账户的今日（UTC 00:00 起）Workers/Pages 请求总量；数据超过 15 分钟未刷新时返回空、不触发规则。",
        "example": "> 80000",
    },
    {
        "key": "cf_used_pct",
        "label": "CF 今日已用额度（%）",
        "unit": "%",
        "scope": "机场 / 组 / 集合",
        "desc": "今日请求数 ÷ 每日额度（默认 10 万）；多账户作用域取最高已用比例；数据陈旧时不触发。",
        "example": ">= 80",
    },
    {
        "key": "cf_remaining_pct",
        "label": "CF 今日剩余额度（%）",
        "unit": "%",
        "scope": "机场 / 组 / 集合",
        "desc": "100% − 已用比例；多账户作用域取最低剩余比例；数据陈旧时不触发。",
        "example": "<= 20",
    },
    {
        "key": "cf_request_rate_5m",
        "label": "CF 最近 5 分钟新增请求（次）",
        "unit": "次",
        "scope": "机场 / 组 / 集合",
        "desc": "按最近一次与约 5 分钟前成功样本的请求数差值估算；受 300 秒轮询间隔影响。",
        "example": "> 1000",
    },
    {
        "key": "cf_errors_today",
        "label": "CF 今日错误请求数（次）",
        "unit": "次",
        "scope": "机场 / 组 / 集合",
        "desc": "Cloudflare Workers 统计里的今日 errors 合计。",
        "example": "> 100",
    },
    {
        "key": "cf_data_age_sec",
        "label": "CF 数据年龄（秒）",
        "unit": "秒",
        "scope": "机场 / 组 / 集合",
        "desc": "距离最近一次 CF 统计成功的秒数（多账户取最老）；超过 15 分钟即陈旧。",
        "example": "> 900",
    },
    {
        "key": "cf_data_fresh",
        "label": "CF 数据是否新鲜（1/0）",
        "unit": "",
        "scope": "机场 / 组 / 集合",
        "desc": "作用域内所有 CF 账户数据都在 15 分钟内为 1，否则为 0。",
        "example": "= 1",
    },
    {
        "key": "cf_used_pct_delta",
        "label": "CF 已用额度差值（百分点）",
        "unit": "百分点",
        "scope": "机场 / 组 / 集合",
        "desc": "条件数据源的 CF 今日已用比例 − 对比数据源的已用比例；正数表示条件数据源用得更多；任一数据源不新鲜时返回空、不触发规则。需要选择对比数据源。",
        "example": ">= 5",
        "compare": True,
    },
    {
        "key": "cf_requests_delta",
        "label": "CF 今日请求数差值（次）",
        "unit": "次",
        "scope": "机场 / 组 / 集合",
        "desc": "条件数据源的 CF 今日请求数 − 对比数据源的请求数；正数表示条件数据源请求更多；任一数据源不新鲜时返回空。需要选择对比数据源。",
        "example": ">= 5000",
        "compare": True,
    },
]

OPERATORS = [
    {"key": "gt", "label": "大于", "desc": "当前值 > 阈值时成立"},
    {"key": "gte", "label": "大于等于", "desc": "当前值 ≥ 阈值时成立"},
    {"key": "lt", "label": "小于", "desc": "当前值 < 阈值时成立"},
    {"key": "lte", "label": "小于等于", "desc": "当前值 ≤ 阈值时成立"},
    {"key": "eq", "label": "等于", "desc": "当前值 = 阈值时成立"},
    {"key": "neq", "label": "不等于", "desc": "当前值 ≠ 阈值时成立"},
    {
        "key": "in",
        "label": "在时间段内",
        "desc": "只用于时间段：当前时间落在 HH:MM-HH:MM 内时成立",
    },
]


def _to_number(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def compare(actual, op, expected):
    if actual is None:
        return False
    if op == "in" and isinstance(expected, str) and "-" in expected:
        start, end = expected.split("-", 1)
        now_hm = str(actual)[:5]
        if start <= end:
            return start <= now_hm <= end
        return now_hm >= start or now_hm <= end  # cross-midnight window
    a = _to_number(actual)
    b = _to_number(expected)
    if a is None or b is None:
        return False
    if op == "gt":
        return a > b
    if op == "gte":
        return a >= b
    if op == "lt":
        return a < b
    if op == "lte":
        return a <= b
    if op == "eq":
        return a == b
    if op == "neq":
        return a != b
    return False


def eval_condition(node, metrics, depth=1):
    if not isinstance(node, dict) or depth > MAX_DEPTH + 2:
        return False
    if "metric" in node:
        actual = metrics.get(node.get("metric"))
        return compare(actual, node.get("op", "lt"), node.get("value"))
    conditions = node.get("conditions") or []
    if not conditions:
        return False
    logic = node.get("logic", "all")
    results = [eval_condition(c, metrics, depth + 1) for c in conditions]
    if logic == "any":
        return any(results)
    return all(results)


def validate_rule(rule):
    if not isinstance(rule, dict):
        return "规则必须是对象"
    if not rule.get("action") or not isinstance(rule["action"], dict):
        return "缺少动作"
    cond = rule.get("condition")
    if not isinstance(cond, dict):
        return "缺少条件"
    if not _walk_depth(cond, 1):
        return "条件嵌套超过 3 层"
    return ""


def _walk_depth(node, depth):
    if not isinstance(node, dict):
        return True
    if "metric" in node:
        return True
    if depth > MAX_DEPTH:
        return False
    for child in node.get("conditions") or []:
        if not _walk_depth(child, depth + 1):
            return False
    return True
