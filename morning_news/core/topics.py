"""熱搜話題的規則（純函式，不連網、不碰檔案）：解析、去垃圾、合併同一件事、排名。

一個話題是這樣的 dict：
  {"title": 熱搜字, "traffic": 搜尋次數下限, "started": 開始變熱的時間(ISO), "seen": 最後看到的時間(ISO),
   "news": [{"title": 標題, "url": 連結, "source": 媒體名稱}]}
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit

HT = "{https://trends.google.com/trending/rss}"
MAX_NEWS = 5
_CJK = r"\u3400-\u9fff"
SPORTS = "運動"

# 由上往下比，先中的算。只看熱搜字和新聞標題，粗分就好（拿來限制運動則數、幫一週大事標類別）
CATEGORIES = [
    (SPORTS, r"NBA|MLB|WBC|PLG|TPBL|中職|日職|棒球|籃球|足球|網球|羽球|桌球|英超|世界盃|奧運|亞運|球員|球團|先發|三分球|"
             r"湖人|勇士|啦啦隊|大谷|道奇|洋基|馬拉松"),
    ("天氣", r"天氣|寒流|颱風|低溫|特報|氣象|降雨|豪雨|地震|冷氣團|下雪|高溫"),
    ("財經", r"台股|美股|股市|股價|台積電|(?<![A-Za-z])ETF|匯率|升息|降息|央行|財報|外資|漲停|跌停|比特幣|黃金|房價|普發|津貼"),
    ("政治", r"總統|立委|議長|議員|市長|縣長|選舉|民進黨|國民黨|民眾黨|立法院|行政院|部長|罷免|外交|國防|川普|習近平"),
    ("影視娛樂", r"演唱會|歌手|演員|藝人|女星|男星|女神|電影|影集|韓劇|日劇|專輯|金曲|金鐘|金馬|網紅|直播主|實況|YouTuber|"
                 r"緋聞|熱戀|離婚|結婚|搶票"),
    ("科技", r"iPhone|蘋果|三星|Galaxy|(?<![A-Za-z])AI(?![A-Za-z])|晶片|手機|Google|OpenAI|ChatGPT|Claude|Gemini|輝達|微軟|遊戲"),
    ("社會", r"警方|法院|判刑|車禍|火警|火災|命案|詐騙|死刑|身亡|起訴|逮捕|失蹤"),
]
_CATEGORIES = [(name, re.compile(p, re.I)) for name, p in CATEGORIES]


def clean_term(s: str) -> str:
    """「大 樂 透 開獎」→「大樂透開獎」：Google 會在中文字中間放空白；英文和數字旁邊的空白留著。"""
    s = re.sub(r"\s+", " ", s or "").strip()
    return re.sub(rf"(?<=[{_CJK}]) (?=[{_CJK}])", "", s)


def clean_headline(s: str) -> str:
    """去掉標題尾巴的「 - 生活 - 中時新聞網」「 | 生活」「｜東森新聞」。"""
    s = re.sub(r"\s+", " ", s or "").strip()
    head = re.split(r"\s+[-–|]\s+|\s*｜\s*", s)[0].strip()
    return head if len(head) >= 8 else s


def media_name(url: str, media: dict) -> str | None:
    """連結是名單上的媒體 → 回傳顯示名稱；不是 → None。只看真正的網域，網址其他地方寫什麼都不算。"""
    try:
        u = urlsplit(url)
        host = (u.hostname or "").lower().rstrip(".")
        if u.scheme not in ("http", "https") or u.username or u.password or u.port not in (None, 80, 443):
            return None
    except ValueError:
        return None
    if re.search(r"[\s<>\"'\\\x00-\x1f]", url):
        return None
    parts = host.split(".")
    for i in range(len(parts) - 1):         # 先比最長的（tw.news.yahoo.com 比 yahoo.com 優先）
        name = media.get(".".join(parts[i:]))
        if name:
            return name
    return None


def _traffic(s: str) -> int:
    m = re.search(r"([\d,]+)\s*([KMkm萬])?", s or "")
    if not m or not m.group(1).replace(",", ""):
        return 0
    return int(m.group(1).replace(",", "")) * {"k": 1000, "m": 1000000, "萬": 10000}.get((m.group(2) or "").lower(), 1)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def from_iso(s: str) -> datetime:
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def parse_feed(xml_bytes: bytes, now: datetime, media: dict) -> list[dict]:
    """Google 熱搜的 RSS → 話題清單。壞掉的單筆跳過；整份不是 RSS 就丟錯誤。"""
    root = ET.fromstring(xml_bytes)
    if root.tag != "rss":
        raise ValueError("Google 熱搜回來的內容不是 RSS")
    out = []
    for it in root.iter("item"):
        title = clean_term(it.findtext("title"))
        if not title:
            continue
        try:
            started = iso(parsedate_to_datetime(it.findtext("pubDate") or ""))
        except (TypeError, ValueError):
            started = iso(now)
        news = []
        for n in it.iter(HT + "news_item"):
            url = (n.findtext(HT + "news_item_url") or "").strip()
            head = clean_headline(n.findtext(HT + "news_item_title"))
            source = media_name(url, media)
            if source and head and re.search(rf"[{_CJK}]", head):
                news.append({"title": head, "url": url, "source": source})
        out.append({"title": title, "traffic": _traffic(it.findtext(HT + "approx_traffic")),
                    "started": started, "seen": iso(now), "news": news[:MAX_NEWS]})
    return out


def upsert(old: list[dict], new: list[dict]) -> list[dict]:
    """把新收到的併進已經存的：同一個字、同一次變熱算同一筆，搜尋次數取最高、新聞補進去。"""
    out = [dict(t) for t in old]
    index = {(t["title"], t["started"]): t for t in out}
    for t in new:
        cur = index.get((t["title"], t["started"]))
        if cur is None:
            cur = dict(t)
            index[(t["title"], t["started"])] = cur
            out.append(cur)
            continue
        cur["traffic"] = max(cur["traffic"], t["traffic"])
        cur["seen"] = max(cur["seen"], t["seen"])
        have = {n["url"] for n in cur["news"]}
        cur["news"] = (cur["news"] + [n for n in t["news"] if n["url"] not in have])[:MAX_NEWS]
    return out


def category(topic: dict) -> str:
    text = topic["title"] + " " + " ".join(n["title"] for n in topic["news"])
    if any((urlsplit(n["url"]).hostname or "").startswith(("sports.", "tw.sports.")) for n in topic["news"]):
        return SPORTS
    for name, pattern in _CATEGORIES:
        if pattern.search(text):
            return name
    return "其他"


def _bigrams(s: str) -> set:
    s = re.sub(rf"[^\w{_CJK}]", "", s.lower())
    return {s[i:i + 2] for i in range(len(s) - 1)}


def _similar(a: str, b: str) -> bool:
    x, y = _bigrams(a), _bigrams(b)
    return bool(x and y) and len(x & y) / len(x | y) >= 0.45


def same_story(a: dict, b: dict) -> bool:
    """兩個熱搜是不是同一件事：同一個字、同一篇新聞、標題很像，或互相出現在對方的標題裡。"""
    if a["title"].lower() == b["title"].lower():
        return True
    if {n["url"] for n in a["news"]} & {n["url"] for n in b["news"]}:
        return True
    if any(_similar(x["title"], y["title"]) for x in a["news"] for y in b["news"]):
        return True
    return (len(a["title"]) > 1 and len(b["title"]) > 1
            and any(a["title"].lower() in n["title"].lower() for n in b["news"])
            and any(b["title"].lower() in n["title"].lower() for n in a["news"]))


def group(topics: list[dict]) -> list[list[dict]]:
    """同一件事放一組；每組裡搜尋次數最多的排第一個。只跟每組的第一個比，避免 A 像 B、B 像 C 一路黏成一大組。"""
    groups: list[list[dict]] = []
    for t in sorted(topics, key=lambda t: (-t["traffic"], t["started"], t["title"])):
        for g in groups:
            if same_story(g[0], t):
                g.append(t)
                break
        else:
            groups.append([t])
    return groups


def skipped(topic: dict, words) -> bool:
    text = clean_term(topic["title"]) + " " + " ".join(n["title"] for n in topic["news"][:1])
    return any(w in text for w in words)


def _entry(g: list[dict]) -> dict | None:
    """一組話題 → 晨報上的一則。沒有任何名單上的新聞就不放（只有一個字，看不懂在紅什麼）。"""
    lead = next((t for t in g if t["news"]), None)
    if lead is None:
        return None
    news, seen = [], set()
    for n in [n for t in g for n in t["news"]]:
        if n["url"] not in seen:
            seen.add(n["url"])
            news.append(n)
    # 標題有提到熱搜字的優先，比較看得出在紅什麼
    word = g[0]["title"].lower()
    news.sort(key=lambda n: word not in n["title"].lower())
    return {"title": g[0]["title"], "traffic": g[0]["traffic"], "news": news,
            "category": category({"title": g[0]["title"], "news": news}),
            "seen": max(t["seen"] for t in g)}


def pick(entries: list[dict], count: int, sports: int) -> list[dict]:
    """照順序挑，運動最多 sports 則。"""
    out, n_sports = [], 0
    for e in entries:
        if e["category"] == SPORTS:
            if n_sports >= sports:
                continue
            n_sports += 1
        out.append(e)
        if len(out) == count:
            break
    return out


def daily_top(topics: list[dict], now: datetime, count: int, sports: int, skip=()) -> list[dict]:
    """過去 24 小時的話題 → 晨報要放的那幾則。"""
    recent = [t for t in topics if 0 <= (now - from_iso(t["seen"])).total_seconds() <= 86400 and not skipped(t, skip)]
    entries = [e for e in map(_entry, group(recent)) if e]
    entries.sort(key=lambda e: (-e["traffic"], -len({n["source"] for n in e["news"]}), e["title"]))
    return pick(entries, count, sports)


def weekly_top(days: dict[str, list[dict]], count: int, sports: int, skip=()) -> list[dict]:
    """一週每天的話題 → 一週大事。分數＝每天最高搜尋次數加總，紅好幾天的會排前面。"""
    tagged = [{**t, "day": day} for day, ts in days.items() for t in ts if not skipped(t, skip)]
    entries = []
    for g in group(tagged):
        e = _entry(g)
        if e is None:
            continue
        best: dict[str, int] = {}
        for t in g:
            best[t["day"]] = max(best.get(t["day"], 0), t["traffic"])
        entries.append({**e, "days": sorted(best), "score": sum(best.values())})
    entries.sort(key=lambda e: (-e["score"], -len(e["days"]), e["title"]))
    return pick(entries, count, sports)
