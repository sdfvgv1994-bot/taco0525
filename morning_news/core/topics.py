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
MAX_URL = 1000
_CJK = r"\u3040-\u30ff\u3400-\u9fff"      # 中文字和日文假名
_WORD = {"TW": rf"[{_CJK}]", "JP": rf"[{_CJK}]", "US": r"[A-Za-z]{2}"}     # 標題至少要有這種字，才是當地看得懂的新聞
SPORTS = "運動"

# 由上往下比，先中的算。只看熱搜字和新聞標題，粗分就好（拿來限制運動則數、幫一週大事標類別）
CATEGORIES = [
    (SPORTS, r"(?<![A-Za-z])(?:NBA|MLB|WBC|PLG|TPBL|NFL|NHL|UFC|NCAA)(?![A-Za-z])|(?<!高)中職|(?<![今假])日職|棒球|籃球|足球|網球|羽球|桌球|英超|世界盃|"
             r"奧運|亞運|球員|球團|球隊|先發(?=投手|陣容|球員|名單)|三分球|湖人|塞爾提克|金州勇士|富邦勇士|大谷翔平|道奇|洋基|馬拉松|"
             r"野球|サッカー|バスケ|競馬|競輪|フィギュア|ボクシング|駅伝|Jリーグ|選手権|記念.*枠順|"
             r"\b(?:touchdown|quarterback|playoffs?|bowl game|boxing (?:event|bout)|knock(?:s|ed) out)\b"),
    ("天氣", r"天氣|寒流|颱風|低溫|特報|氣象|降雨|豪雨|地震|冷氣團|下雪|高溫"),
    ("財經", r"台股|美股|股市|股價|台積電|(?<![A-Za-z])ETF|匯率|升息|降息|央行|財報|外資|漲停|跌停|比特幣|黃金|房價|普發|津貼|"
             r"減稅|免稅"),
    ("政治", r"總統|立委|議長|議員|市長|縣長|選舉|民進黨|國民黨|民眾黨|立法院|行政院|部長|罷免|外交|國防"),
    ("影視娛樂", r"演唱會|歌手|演員|藝人|女星|男星|女神|電影|影集|韓劇|日劇|專輯|金曲|金鐘|金馬|網紅|直播主|實況|Twitch|YouTuber|"
                 r"緋聞|熱戀|離婚|結婚|搶票"),
    ("科技", r"iPhone|蘋果|三星|Galaxy|(?<![A-Za-z])AI(?![A-Za-z])|晶片|手機|Google|OpenAI|ChatGPT|Claude|Gemini|輝達|微軟|遊戲"),
    ("社會", r"警方|警察|殺警|法院|判刑|車禍|火警|火災|命案|詐騙|死刑|無期|身亡|起訴|逮捕|失蹤|墜落"),
]
_CATEGORIES = [(name, re.compile(p, re.I)) for name, p in CATEGORIES]
# 整個網站都是運動的。日本的體育報（日刊、Sponichi…）也登很多娛樂新聞，不能算進來
_SPORTS_SITE = re.compile(r"(?:^|\.)(?:sports?|sportsnavi|espn|(?:cbs|fox|nbc)sports|nfl|nba|mlb|nhl|bleacherreport)\.")
_VERSUS = re.compile(r"\bvs\b", re.I)       # 美國熱搜的「A vs B」幾乎都是比賽
_CITY = re.compile(r"台北|臺北|新北|基隆|桃園|新竹|苗栗|台中|臺中|彰化|南投|雲林|嘉義|台南|臺南|高雄|屏東|宜蘭|花蓮|台東|臺東|澎湖|金門|馬祖")


def clean_term(s: str) -> str:
    """「大 樂 透 開獎」→「大樂透開獎」：Google 會在中文字中間放空白；英文和數字旁邊的空白留著。"""
    s = re.sub(r"\s+", " ", s or "").strip()
    return re.sub(r"(?<=[\u3400-\u9fff]) (?=[\u3400-\u9fff])", "", s)


# 標題尾巴的媒體名或版面名：「 - 生活」「 - 中時新聞網」「｜東森新聞」「 - CBS News」「 | CNN」
_TAIL = re.compile(rf"[{_CJK}]{{1,4}}|.{{0,24}}(?:新聞網?|新聞雲|電子報|週刊|周刊|ニュース|オンライン|News|Sports|Online|\.com)|[A-Z][A-Za-z]{{1,7}}")


def clean_headline(s: str) -> str:
    """從尾巴往前去掉媒體名和版面名。前面的欄目名（「寒流來襲｜…」）留著，切錯會把重點切掉。"""
    s = re.sub(r"\s+", " ", s or "").strip()
    while True:
        m = re.match(r"(.{8,}?)(?:\s+[-–—|]\s+|\s*｜\s*)((?:(?!\s[-–—|]\s|｜).)+)$", s)
        if not m or not _TAIL.fullmatch(m.group(2).strip()):
            return s
        s = m.group(1).strip()


def media_name(url: str, media: dict) -> str | None:
    """連結是名單上的媒體 → 回傳顯示名稱；不是 → None。只看真正的網域，網址其他地方寫什麼都不算。"""
    if len(url) > MAX_URL or re.search(r"[\s<>\"'\\\x00-\x1f]", url):
        return None
    try:
        u = urlsplit(url)
        host = (u.hostname or "").lower().rstrip(".")
        if u.scheme not in ("http", "https") or u.username or u.password or u.port not in (None, 80, 443):
            return None
    except ValueError:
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


def parse_feed(xml_bytes: bytes, now: datetime, media: dict, country: str = "TW") -> list[dict]:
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
            if source and re.search(_WORD.get(country, r"\S"), head):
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
    hosts = [(urlsplit(n["url"]).hostname or "") for n in topic["news"]]
    if any(_SPORTS_SITE.search(h) for h in hosts):
        return SPORTS
    text = topic["title"] + " " + " ".join(n["title"] for n in topic["news"])
    for name, pattern in _CATEGORIES:
        if pattern.search(text):
            return name
    return SPORTS if _VERSUS.search(topic["title"]) else "其他"


def _tokens(s: str) -> set:
    """中日文拆成兩個字一組，英文和數字用整個單字。"""
    s = s.lower()
    out = set(re.findall(r"[a-z0-9]+", s))
    for run in re.findall(rf"[{_CJK}]+", s):
        out |= {run[i:i + 2] for i in range(len(run) - 1)}
    return out


def _similar(a: str, b: str) -> bool:
    x, y = _tokens(a), _tokens(b)
    if not x or not y or len(x & y) / len(x | y) < 0.6:
        return False
    return set(_CITY.findall(a)) == set(_CITY.findall(b))      # 只差縣市的是不同件事（台中停電、台南停電）


def same_story(a: dict, b: dict) -> bool:
    """兩個話題是不是同一件事：同一個字、同一篇新聞、標題很像，或三個字以上的熱搜字互相出現在對方的標題裡。"""
    x, y = a["title"].lower(), b["title"].lower()
    if x == y or {n["url"] for n in a["news"]} & {n["url"] for n in b["news"]}:
        return True
    if any(_similar(m["title"], n["title"]) for m in a["news"] for n in b["news"]):
        return True
    return (len(x) >= 3 and len(y) >= 3 and any(x in n["title"].lower() for n in b["news"])
            and any(y in n["title"].lower() for n in a["news"]))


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
    text = (topic["title"] + " " + " ".join(n["title"] for n in topic["news"][:1])).lower()
    return any(w.lower() in text for w in words)


def _mentions(term: str, headline: str) -> int:
    """標題有沒有提到熱搜字：0＝整個都有，1＝有提到其中一個英文字（姓或名），2＝沒有。"""
    if term.lower() in headline.lower():
        return 0
    words = {w for w in re.findall(r"[a-z]{3,}", term.lower())} - {"the", "and", "for", "new", "with"}
    return 1 if words & set(re.findall(r"[a-z]+", headline.lower())) else 2


def _entry(g: list[dict]) -> dict | None:
    """一組話題 → 晨報上的一則。沒有任何名單上的新聞就不放（只有一個字，看不懂在紅什麼）。"""
    news, seen = [], set()
    for n in [n for t in g for n in t["news"]]:
        if n["url"] not in seen:
            seen.add(n["url"])
            news.append(n)
    if not news:
        return None
    # 標題有提到熱搜字的優先，比較看得出在紅什麼
    word = g[0]["title"]
    news.sort(key=lambda n: _mentions(word, n["title"]))
    # 英文熱搜配到的英文新聞完全沒提到它（熱搜是 A 球員，新聞在講 B）：看不出 A 在紅什麼，排到後面
    unclear = _mentions(word, news[0]["title"]) == 2 and not re.search(rf"[{_CJK}]", word + news[0]["title"])
    e = {"title": word, "traffic": g[0]["traffic"], "news": news, "unclear": unclear}
    return {**e, "category": category(e)}


def candidates(days: dict[str, list[dict]], since: datetime, shown=(), skip=(), drop=lambda e: False,
               add_up: bool = False) -> list[dict]:
    """每天的話題 → 排好順序的候選。

    since  這個時間之後還在紅的才算
    shown  最近已經放過的（同一件事不再放）
    drop   額外的過濾規則（政治）
    add_up 一週大事用：分數＝每天最高搜尋次數加總，紅好幾天的排前面；不開就只看最高的一次
    """
    tagged = [{**t, "day": day} for day, ts in days.items() for t in ts
              if from_iso(t["seen"]) >= since and not skipped(t, skip)]
    out = []
    for g in group(tagged):
        e = _entry(g)
        if e is None or drop(e) or any(same_story(e, s) for s in shown):
            continue
        best: dict[str, int] = {}
        for t in g:
            best[t["day"]] = max(best.get(t["day"], 0), t["traffic"])
        out.append({**e, "days": sorted(best), "score": sum(best.values()) if add_up else e["traffic"]})
    out.sort(key=lambda e: (e["unclear"], -e["score"], -len({n["source"] for n in e["news"]}), e["title"]))
    return out


def pick(entries: list[dict], count: int, sports: int, used: set | None = None) -> list[dict]:
    """照順序挑，運動最多 sports 則。給了 used 就同一件事（story）只放一則，放過的記在 used。"""
    out, n_sports = [], 0
    for e in entries:
        if used is not None and e["story"] in used:
            continue
        if e["category"] == SPORTS:
            if n_sports >= sports:
                continue
            n_sports += 1
        out.append(e)
        if used is not None:
            used.add(e["story"])
        if len(out) == count:
            break
    return out
