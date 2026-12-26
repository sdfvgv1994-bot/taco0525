"""把挑好的話題排成 Telegram 訊息（純函式）。外來文字一律跳脫，不會被當成格式或連結。"""
from __future__ import annotations

import html
import re
from datetime import datetime

from .clock import TAIPEI, local
from .topics import from_iso

LIMIT = 3900        # Telegram 一則上限 4096 字（不含連結網址），留一點空間
WEEK = "一二三四五六日"


def traffic_text(n: int) -> str:
    if n >= 10000:
        return f"{n // 10000}萬+"
    return f"{n // 1000}千+" if n >= 1000 else f"{n}+"


def _esc(s: str) -> str:
    return html.escape(s, quote=False)


def _short(s: str, n: int = 60) -> str:
    return s if len(s) <= n else s[:n - 1] + "…"


def _link(n: dict) -> str:
    return f'<a href="{html.escape(n["url"], quote=True)}">{_esc(n["source"])}</a>'


def visible_length(text: str) -> int:
    """Telegram 算字數時不算標籤；用 UTF-16 計（表情符號算 2）。"""
    return len(html.unescape(re.sub(r"<[^>]+>", "", text)).encode("utf-16-le")) // 2


def _join(head: str, items: list[str], foot: str) -> str:
    """太長就整則整則從後面拿掉，不會切壞連結。"""
    while items and visible_length("\n\n".join([head, *items, foot])) > LIMIT:
        items = items[:-1]
    return "\n\n".join(x for x in [head, *items, foot] if x)


def _date(now: datetime) -> str:
    d = local(now)
    return f"{d.month}/{d.day}（{WEEK[d.weekday()]}）"


def daily_message(entries: list[dict], now: datetime, first_seen: str | None, last_collect: str | None) -> str:
    head = f"<b>🌅 每天晨報：網路大事</b>\n{_date(now)}｜過去 24 小時台灣熱門搜尋"
    if not entries:
        return head + "\n\n今天沒有收到熱搜資料，可能是 Google 那邊暫時抓不到。明天早上會再試。"
    items = [f"{i}. <b>{_esc(_short(e['title'], 30))}</b>（{traffic_text(e['traffic'])}）\n"
             f"{_esc(_short(e['news'][0]['title']))}｜{_link(e['news'][0])}" for i, e in enumerate(entries, 1)]
    notes = []
    if first_seen and (now - from_iso(first_seen)).total_seconds() < 20 * 3600:
        notes.append("剛開始收集，還不滿一整天，明天會比較完整。")
    if last_collect and (now - from_iso(last_collect)).total_seconds() > 3 * 3600:
        at = from_iso(last_collect).astimezone(TAIPEI)
        notes.append(f"Google 後來抓不到，資料只到 {at.month}/{at.day} {at:%H:%M}。")
    return _join(head, items, "\n".join(notes))


def weekly_message(entries: list[dict], days: list[str]) -> str:
    def md(day: str) -> str:
        return f"{int(day[5:7])}/{int(day[8:10])}"

    head = f"<b>📅 一週大事</b>\n{md(days[0])}～{md(days[-1])}｜這週台灣最紅的話題，找影片題材用"
    if not entries:
        return head + "\n\n這週還沒有收到資料。"
    items = []
    for i, e in enumerate(entries, 1):
        when = f"紅了 {len(e['days'])} 天" if len(e["days"]) > 1 else md(e["days"][0])
        # 同一家媒體只放一個連結，最多兩個
        links, seen = [], set()
        for n in e["news"]:
            if n["source"] not in seen:
                seen.add(n["source"])
                links.append(_link(n))
        items.append(f"{i}. 【{e['category']}】<b>{_esc(_short(e['title'], 30))}</b>（最高 {traffic_text(e['traffic'])}，{when}）\n"
                     f"{_esc(_short(e['news'][0]['title']))}｜{'、'.join(links[:2])}")
    return _join(head, items, "")
