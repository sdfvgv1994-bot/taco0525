"""讀設定檔並檢查：寫錯時講清楚是哪一格，不要讓晨報默默不送。"""
from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_PATH = Path(__file__).with_name("config.toml")
FEED = "https://trends.google.com/trending/rss?geo="     # Google 熱搜「匯出 → RSS 動態消息」給的網址
KINDS = ("weekday", "weekend", "weekly")


@dataclass(frozen=True)
class Country:
    code: str
    name: str
    media: dict

    @property
    def url(self) -> str:
        return FEED + self.code


@dataclass(frozen=True)
class Config:
    countries: dict
    count: dict
    sports_max: dict
    daily: str = "07:30"
    daily_until: str = "12:00"
    weekly_day: int = 7
    weekly: str = "09:00"
    weekly_until: str = "21:00"
    collect_minutes: int = 25
    politics: bool = False
    skip: tuple = ()
    models: tuple = field(default_factory=tuple)
    prices: dict = field(default_factory=dict)


def _clock(section: dict, key: str, default: str) -> str:
    v = str(section.get(key, default))
    if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", v):
        raise ValueError(f"設定檔 [time] {key} 要寫成像 07:30 這樣（24 小時制），現在是「{v}」")
    return v


def _number(where: str, v, low: int, high: int) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or not low <= v <= high:
        raise ValueError(f"設定檔 {where} 要是 {low}～{high} 的整數，現在是「{v}」")
    return v


def _words(where: str, v) -> tuple:
    if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
        raise ValueError(f'設定檔 {where} 要寫成 ["甲", "乙"] 這樣的清單')
    return tuple(x for x in v if x.strip())


def _prices(v) -> dict:
    where = "設定檔 [ai.price]"
    if not isinstance(v, dict):
        raise ValueError(f"{where} 要是一個模型一行")
    for model, rows in v.items():
        for p in rows if isinstance(rows, list) and rows else [None]:
            if not (isinstance(p, dict) and re.fullmatch(r"\d{4}-\d\d-\d\d", str(p.get("from")))
                    and all(isinstance(p.get(k), (int, float)) and not isinstance(p[k], bool) and p[k] >= 0 for k in ("in", "out"))):
                raise ValueError(f'{where} {model} 要寫成 [{{ from = "2026-01-01", in = 0.3, out = 2.5 }}] 這樣')
    return {m: list(rows) for m, rows in v.items()}


def parse(data: dict) -> Config:
    t, f = data.get("time", {}), data.get("filter", {})
    countries = {}
    for code, c in data.get("country", {}).items():
        if not re.fullmatch(r"[A-Z]{2}", code):
            raise ValueError(f"設定檔 [country.{code}] 要用兩個大寫字母的國碼，像 TW")
        if not c.get("media"):
            raise ValueError(f"設定檔 [country.{code}.media] 是空的，會沒有任何連結可以放")
        countries[code] = Country(code, str(c.get("name", code)), {str(k).lower(): str(v) for k, v in c["media"].items()})
    count = {}
    for kind in KINDS:
        plan = data.get("count", {}).get(kind, {})
        if not isinstance(plan, dict) or not plan:
            raise ValueError(f"設定檔 [count] {kind} 要寫成 {{ TW = 10 }} 這樣")
        for code, n in plan.items():
            if code not in countries:
                raise ValueError(f"設定檔 [count] {kind} 的 {code} 沒有對應的 [country.{code}]")
            _number(f"[count] {kind} {code}", n, 1, 20)
        count[kind] = dict(plan)
    politics = f.get("politics", False)
    if not isinstance(politics, bool):
        raise ValueError("設定檔 [filter] politics 只能是 true 或 false")
    cfg = Config(
        countries=countries, count=count,
        sports_max={k: _number(f"[sports_max] {k}", data.get("sports_max", {}).get(k, 2), 0, 20) for k in KINDS},
        daily=_clock(t, "daily", "07:30"), daily_until=_clock(t, "daily_until", "12:00"),
        weekly_day=_number("[time] weekly_day", t.get("weekly_day", 7), 1, 7),
        weekly=_clock(t, "weekly", "09:00"), weekly_until=_clock(t, "weekly_until", "21:00"),
        collect_minutes=_number("[time] collect_minutes", t.get("collect_minutes", 25), 10, 180),
        politics=politics, skip=_words("[filter] skip", f.get("skip", [])),
        models=_words("[ai] models", data.get("ai", {}).get("models", [])),
        prices=_prices(data.get("ai", {}).get("price", {})),
    )
    if cfg.daily >= cfg.daily_until or cfg.weekly >= cfg.weekly_until:
        raise ValueError("設定檔 [time]：最晚時間（until）要比開始時間晚")
    return cfg


def load(path: Path = DEFAULT_PATH) -> Config:
    return parse(tomllib.loads(Path(path).read_text(encoding="utf-8")))
