"""把挑好的話題排成 Telegram 訊息（純函式）。外來文字一律跳脫，不會被當成格式或連結。

parts 是 [(地方名稱, [一則, …]), …]；一則有 zh_title／zh_headline 就用中文，沒有就放原文。
"""
from __future__ import annotations

import html
import re
from datetime import datetime

from .clock import TAIPEI, local, plan_of
from .topics import from_iso

LIMIT = 3900        # Telegram 一則上限 4096 字（不含連結網址），留一點空間
WEEK = "一二三四五六日"


def traffic_text(n: int) -> str:
    if n >= 10000:
        return f"{n // 10000}萬+"
    return f"{n // 1000}千+" if n >= 1000 else f"{n}+"


def _esc(s: str) -> str:
    return html.escape(s, quote=False)


def _short(s: str, n: int) -> str:
    return s if len(s) <= n else s[:n - 1] + "…"


def _link(n: dict, text: str) -> str:
    return f'<a href="{html.escape(n["url"], quote=True)}">{_esc(text)}</a>'


def visible_length(text: str) -> int:
    """Telegram 算字數時不算標籤；用 UTF-16 計（表情符號算 2）。"""
    return len(html.unescape(re.sub(r"<[^>]+>", "", text)).encode("utf-16-le")) // 2


def _md(day: str) -> str:
    return f"{int(day[5:7])}/{int(day[8:10])}"


def _name(e: dict) -> str:
    """「塔摩利 タモリ」：有中文名就放前面，原文放後面，之後找影片題材好搜尋。粗體的字點下去開第一則新聞。"""
    n = e["news"][0]
    zh = e.get("zh_title")
    if zh and zh.lower() != e["title"].lower():
        return f"<b>{_link(n, _short(zh, 30))}</b> {_esc(_short(e['title'], 40))}"
    return f"<b>{_link(n, _short(e['title'], 40))}</b>"


def _headline(e: dict) -> str:
    """標題整句都可以點，開的就是這句標題的那則新聞。"""
    n = e["news"][0]
    return _link(n, _short(e.get("zh_headline") or n["title"], 90))


def _links(e: dict, most: int) -> str:
    """同一家媒體只放一個連結。"""
    out, seen = [], set()
    for n in e["news"]:
        if n["source"] not in seen:
            seen.add(n["source"])
            out.append(_link(n, n["source"]))
    return "、".join(out[:most])


def _body(head: str, parts, line, notes: list[str]) -> str:
    """排成一則訊息。太長就把最長的那一段從後面整則拿掉，不會切壞連結。"""
    parts = [(name, list(es)) for name, es in parts if es]
    while True:
        blocks, i = [head], 0
        for name, es in parts:
            if len(parts) > 1:
                blocks.append(f"<b>{_esc(name)}</b>")
            for e in es:
                i += 1
                blocks.append(f"{i}. {line(e)}")
        if notes:
            blocks.append("\n".join(notes))
        text = "\n\n".join(blocks)
        if visible_length(text) <= LIMIT or not parts:
            return text
        longest = max(parts, key=lambda p: len(p[1]))
        longest[1].pop()
        parts = [p for p in parts if p[1]]


def _notes(parts, now: datetime, since: datetime, first: str | None, last: str | None, late=()) -> list[str]:
    notes = []
    foreign = [e for _, es in parts for e in es if e.get("foreign")]
    if foreign and not all(e.get("zh_headline") for e in foreign):
        notes.append("有些標題這次沒翻成中文，先放原文。")
    if first and from_iso(first) > since:
        at = local(from_iso(first))
        notes.append(f"從 {at.month}/{at.day} {at:%H:%M} 才開始收集，還不完整。")
    if last and (now - from_iso(last)).total_seconds() > 3 * 3600:
        at = from_iso(last).astimezone(TAIPEI)
        notes.append(f"Google 後來抓不到，資料只到 {at.month}/{at.day} {at:%H:%M}。")
    elif last:
        for name, when in late:         # 其他地方正常，只有這裡抓不到
            at = local(from_iso(when)) if when else None
            notes.append(f"{name}抓不到，" + (f"資料只到 {at.month}/{at.day} {at:%H:%M}。" if at else "還沒有資料。"))
    return notes


def daily_message(parts, now: datetime, since: datetime, first: str | None, last: str | None, late=()) -> str:
    d = local(now)
    date = f"{d.month}/{d.day}（{WEEK[d.weekday()]}）"
    if plan_of(now) == "weekend":
        head = f"<b>🌏 每天晨報：海外大事</b>\n{date}｜最近 7 天日本和美國最紅的話題"
    else:
        s = local(since)
        span = "過去 24 小時" if (now - since).total_seconds() < 25 * 3600 else f"{s.month}/{s.day}（{WEEK[s.weekday()]}）早上到現在"
        head = f"<b>🌅 每天晨報：網路大事</b>\n{date}｜{span}台灣最多人搜"
    if not any(es for _, es in parts):
        why = "Google 熱搜一直抓不到。" if not last or (now - from_iso(last)).total_seconds() > 3 * 3600 else "這段時間沒有適合放的話題。"
        return f"{head}\n\n今天沒有內容：{why}"
    return _body(head, parts, lambda e: f"{_name(e)}（{traffic_text(e['traffic'])}）\n{_headline(e)}｜{_links(e, 1)}",
                 _notes(parts, now, since, first, last, late))


def weekly_message(parts, days: list[str], now: datetime, since: datetime, first: str | None, last: str | None, late=(),
                   cost: str = "") -> str:
    head = f"<b>📅 一週大事</b>\n{_md(days[0])}～{_md(days[-1])}｜這週最紅的話題，找影片題材用"
    if not any(es for _, es in parts):
        return head + "\n\n這週還沒有收到資料。"

    def line(e: dict) -> str:
        when = f"紅了 {len(e['days'])} 天" if len(e["days"]) > 1 else _md(e["days"][0])
        tag = "" if e.get("foreign") else f"【{e['category']}】"
        return f"{tag}{_name(e)}（最高 {traffic_text(e['traffic'])}，{when}）\n{_headline(e)}｜{_links(e, 2)}"

    return _body(head, parts, line, _notes(parts, now, since, first, last, late) + ([_esc(cost)] if cost else []))
