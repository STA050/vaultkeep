"""核心业务逻辑：自然日计算、到期分级、跨月末/闰年顺延。"""
import calendar
from datetime import date, datetime

CYCLE_MONTHS = {"monthly": 1, "quarterly": 3, "yearly": 12}
CYCLE_LABELS = {"once": "一次性", "monthly": "按月", "quarterly": "按季", "yearly": "按年"}

LEVEL_LABELS = {
    "expired": "已过期",
    "urgent": "7天内紧急",
    "upcoming": "临期提醒",
    "normal": "正常",
    "long_term": "长期有效",
    "archived": "已归档",
}


def today_local():
    """当前本地日期（自然日零点基准）。"""
    return date.today()


def parse_date(s):
    """解析 YYYY-MM-DD 字符串，非法或为空返回 None。"""
    if not s:
        return None
    try:
        return datetime.strptime(str(s).strip(), "%Y-%m-%d").date()
    except ValueError:
        return None


def add_months(d, months):
    """加 N 个月，妥善处理月末：1月31日+1月=2月28/29日；闰年 2月29日+1年=次年2月28日。"""
    total = (d.month - 1) + months
    year = d.year + total // 12
    month = total % 12 + 1
    day = min(d.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def next_expire_date(old, cycle_type):
    """按周期类型顺延一个周期。"""
    if cycle_type not in CYCLE_MONTHS:
        raise ValueError("不支持的周期类型: %s" % cycle_type)
    return add_months(old, CYCLE_MONTHS[cycle_type])


def status_of(expire_date_str, status, advance_alert_days, global_alert_days, today=None):
    """到期状态分级。

    返回 {level, days_left, label}：
    - expired  : days_left < 0（已过期 X 天）
    - urgent   : 0 <= days_left <= 7（今天到期 / 剩余 X 天）
    - upcoming : 7 < days_left <= 预警天数（剩余 X 天）
    - normal   : days_left > 预警天数（剩余 X 天）
    - long_term: 未设置到期日
    - archived : 已归档
    """
    today = today or today_local()
    if status == "archived":
        return {"level": "archived", "days_left": None, "label": "已归档"}
    exp = parse_date(expire_date_str)
    if exp is None:
        return {"level": "long_term", "days_left": None, "label": "长期有效"}
    days_left = (exp - today).days
    if days_left < 0:
        return {"level": "expired", "days_left": days_left, "label": "已过期 %d 天" % (-days_left)}
    if days_left == 0:
        return {"level": "urgent", "days_left": 0, "label": "今天到期"}
    if days_left <= 7:
        return {"level": "urgent", "days_left": days_left, "label": "剩余 %d 天" % days_left}
    alert = advance_alert_days if advance_alert_days is not None else global_alert_days
    try:
        alert = int(alert)
    except (TypeError, ValueError):
        alert = 30
    if days_left <= alert:
        return {"level": "upcoming", "days_left": days_left, "label": "剩余 %d 天" % days_left}
    return {"level": "normal", "days_left": days_left, "label": "剩余 %d 天" % days_left}
