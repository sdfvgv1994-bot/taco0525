"""時間規則（純函式）：現在該不該收資料、該不該送、今天是平日還是週末。一律用台灣時間。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from .topics import from_iso

TAIPEI = timezone(timedelta(hours=8))
MAX_TRIES = 3       # 同一則最多試送幾次（Telegram 一直出錯時不要每 15 分鐘撞一次）


def local(now: datetime) -> datetime:
    return now.astimezone(TAIPEI)


def day_of(now: datetime) -> str:
    return local(now).strftime("%Y-%m-%d")


def last_days(now: datetime, n: int) -> list[str]:
    """含今天在內往回數 n 天，舊的在前。"""
    return [(local(now) - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(n - 1, -1, -1)]


def plan_of(now: datetime) -> str:
    return "weekend" if local(now).isoweekday() >= 6 else "weekday"


def daily_since(now: datetime, last_weekday: str | None) -> datetime:
    """這次晨報要從什麼時候開始算。

    週末（海外）：最近 7 天。平日（台灣）：上一次平日晨報之後，星期一會往回看到星期五；第一次就看 24 小時。
    """
    if plan_of(now) == "weekend":
        return now - timedelta(days=7)
    day = now - timedelta(hours=24)
    if last_weekday:
        return max(min(day, from_iso(last_weekday)), now - timedelta(days=4))
    return day


def should_collect(state: dict, now: datetime, minutes: int) -> bool:
    last = state.get("last_collect")
    return not last or (now - from_iso(last)).total_seconds() >= minutes * 60


def _due(state: dict, kind: str, now: datetime, start: str, until: str) -> bool:
    today = day_of(now)
    if state.get(f"last_{kind}") == today or not start <= local(now).strftime("%H:%M") < until:
        return False
    tries = state.get(f"{kind}_tries") or {}
    return tries.get("day") != today or tries.get("count", 0) < MAX_TRIES


def due_daily(state: dict, now: datetime, cfg) -> bool:
    return _due(state, "daily", now, cfg.daily, cfg.daily_until)


def due_weekly(state: dict, now: datetime, cfg) -> bool:
    return local(now).isoweekday() == cfg.weekly_day and _due(state, "weekly", now, cfg.weekly, cfg.weekly_until)


def last_chance(now: datetime, until: str) -> bool:
    """離最晚時間不到 40 分鐘：沒有東西可以送的話，這時候才送「今天沒有」，之前先等下一次收集。"""
    return local(now + timedelta(minutes=40)).strftime("%H:%M") >= until
