"""讀設定檔並檢查：寫錯時講清楚是哪一格，不要讓晨報默默不送。"""
from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_PATH = Path(__file__).with_name("config.toml")


@dataclass(frozen=True)
class Config:
    daily: str = "07:30"
    daily_until: str = "12:00"
    weekly_day: int = 7
    weekly: str = "09:00"
    weekly_until: str = "21:00"
    collect_minutes: int = 25
    daily_count: int = 8
    weekly_count: int = 10
    sports_daily: int = 2
    sports_weekly: int = 3
    skip: tuple = ()
    url: str = "https://trends.google.com/trending/rss?geo=TW"
    media: dict = field(default_factory=dict)


def _clock(section: dict, key: str, default: str) -> str:
    v = str(section.get(key, default))
    if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", v):
        raise ValueError(f"設定檔 [time] {key} 要寫成像 07:30 這樣（24 小時制），現在是「{v}」")
    return v


def _number(section: dict, key: str, default: int, low: int, high: int) -> int:
    v = section.get(key, default)
    if isinstance(v, bool) or not isinstance(v, int) or not low <= v <= high:
        raise ValueError(f"設定檔 {key} 要是 {low}～{high} 的整數，現在是「{v}」")
    return v


def parse(data: dict) -> Config:
    t, p, s = data.get("time", {}), data.get("pick", {}), data.get("source", {})
    cfg = Config(
        daily=_clock(t, "daily", "07:30"), daily_until=_clock(t, "daily_until", "12:00"),
        weekly_day=_number(t, "weekly_day", 7, 1, 7),
        weekly=_clock(t, "weekly", "09:00"), weekly_until=_clock(t, "weekly_until", "21:00"),
        collect_minutes=_number(t, "collect_minutes", 25, 10, 180),
        daily_count=_number(p, "daily_count", 8, 1, 20), weekly_count=_number(p, "weekly_count", 10, 1, 20),
        sports_daily=_number(p, "sports_daily", 2, 0, 20), sports_weekly=_number(p, "sports_weekly", 3, 0, 20),
        skip=tuple(str(x) for x in p.get("skip", []) if str(x).strip()),
        url=str(s.get("url", Config.url)),
        media={str(k).lower(): str(v) for k, v in data.get("media", {}).items()},
    )
    if cfg.daily >= cfg.daily_until or cfg.weekly >= cfg.weekly_until:
        raise ValueError("設定檔 [time]：最晚時間（until）要比開始時間晚")
    if not cfg.url.startswith("https://"):
        raise ValueError("設定檔 [source] url 要用 https:// 開頭")
    if not cfg.media:
        raise ValueError("設定檔 [media] 是空的，晨報會沒有任何連結可以放")
    return cfg


def load(path: Path = DEFAULT_PATH) -> Config:
    return parse(tomllib.loads(Path(path).read_text(encoding="utf-8")))
