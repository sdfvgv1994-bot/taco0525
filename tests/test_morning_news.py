"""每天晨報：網路大事（morning_news/）"""
import http.client
import io
import json
import urllib.error
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from morning_news import config, run
from morning_news.blocks.ai_block import AIBlock
from morning_news.blocks.telegram_block import TelegramBlock
from morning_news.core import clock, cost, message, politics, topics

DATA = Path(__file__).parent / "data"
CFG = config.load()
TW = CFG.countries["TW"].media
FEEDS = {c: (DATA / f"trends_{c.lower()}.xml").read_bytes() for c in ("TW", "JP", "US")}
ENV = {"NEWS_TELEGRAM_TOKEN": "111:news-secret", "TELEGRAM_CHAT_ID": "42"}
KEY = {**ENV, "GEMINI_API_KEY": "gem-secret"}


def tpe(day, hm, month=12, year=2026):
    """台灣時間；2026-12-25 是星期五"""
    h, m = map(int, hm.split(":"))
    return datetime(year, month, day, h, m, tzinfo=clock.TAIPEI).astimezone(timezone.utc)


def topic(title, traffic, when, *news):
    return {"title": title, "traffic": traffic, "started": topics.iso(when), "seen": topics.iso(when),
            "news": [{"title": t, "url": u, "source": "媒體"} for t, u in news]}


def feed(url):
    return FEEDS[url[-2:]]


def down(url):
    raise OSError("timeout")


class FakeTelegram:
    """頂替 urllib 的 urlopen：記下送了什麼，可以設定成出錯。"""

    def __init__(self, boom=None):
        self.sent, self.boom = [], boom

    def __call__(self, req, timeout=None):
        self.sent.append((req.full_url, json.loads(req.data.decode("utf-8"))))
        if self.boom:
            raise self.boom
        return io.BytesIO(b'{"ok":true}')

    def text(self, i=-1):
        return self.sent[i][1]["text"]


class FakeGemini:
    def __init__(self, answer=None, boom=None):
        self.calls, self.answer, self.boom = [], answer, boom

    def __call__(self, req, timeout=None):
        self.calls.append(req)
        if self.boom:
            raise self.boom
        prompt = json.loads(req.data.decode("utf-8"))["contents"][0]["parts"][0]["text"]
        rows = json.loads(prompt[prompt.rindex("\n\n") + 2:])
        out = self.answer(rows) if self.answer else [
            {"id": r["id"], "zh_title": "中" + r["term"], "zh_headline": "中文標題" + str(r["id"]), "politics": False, "same_as": -1} for r in rows]
        return io.BytesIO(json.dumps({"candidates": [{"content": {"parts": [{"text": json.dumps(out)}]}}],
                                      "usageMetadata": {"promptTokenCount": 2000, "candidatesTokenCount": 900, "thoughtsTokenCount": 100}}).encode())


def go(tmp_path, now, tg, *args, env=None, get=feed, ai=None, log=lambda *_: None):
    return run.main(["--state", str(tmp_path), *args], env=ENV if env is None else env, now=now, get=get,
                    sender=TelegramBlock(tg), ai=AIBlock(ai or FakeGemini()), log=log)


def put(tmp_path, country, day, *ts):
    p = tmp_path / "days" / country
    p.mkdir(parents=True, exist_ok=True)
    (p / f"{day}.json").write_text(json.dumps(list(ts), ensure_ascii=False), encoding="utf-8")


# ---------- 解析與去垃圾 ----------
def test_parse_real_feed():
    got = {t["title"]: t for t in topics.parse_feed(FEEDS["TW"], tpe(26, "10:00"), TW)}
    assert got["灰狼對雷霆"]["traffic"] == 1000
    assert [n["source"] for n in got["灰狼對雷霆"]["news"]] == ["Yahoo運動", "ETtoday"]
    assert got["奧美"]["started"] == "2026-12-26T00:30:00Z"
    assert got["福原愛"]["news"] == []                    # 日本媒體不在台灣的名單
    assert got["大樂透開獎"]["news"][0]["title"].endswith("一次對")   # 尾巴的「| 生活消費 | 生活」去掉
    assert got["nuggets vs warriors"]["news"] == []        # 假直播連結
    us = topics.parse_feed(FEEDS["US"], tpe(26, "10:00"), CFG.countries["US"].media, "US")
    assert us[0]["news"][0]["title"].endswith("dies at age 96")


def test_not_rss_raises():
    with pytest.raises(Exception):
        topics.parse_feed(b"<html><body>sorry</body></html>", tpe(26, "10:00"), TW)


@pytest.mark.parametrize("raw,want", [
    ("寒流發威！今晨急凍8度還會更冷 18縣市低溫特報 - 生活 - 中時新聞網", "寒流發威！今晨急凍8度還會更冷 18縣市低溫特報"),
    ("下探6度！寒流殺到18縣市低溫特報｜東森新聞", "下探6度！寒流殺到18縣市低溫特報"),
    ("2026九合一選舉｜陳宜宣布退黨參選基隆議長", "2026九合一選舉｜陳宜宣布退黨參選基隆議長"),
    ("iPhone 18 - 蘋果明年新機售價曝光", "iPhone 18 - 蘋果明年新機售價曝光"),
    ("Bills 24-20 Broncos Game Recap - ESPN", "Bills 24-20 Broncos Game Recap"),
    ("", "")])
def test_clean_headline(raw, want):
    assert topics.clean_headline(raw) == want


@pytest.mark.parametrize("url", [
    "https://udn.com.evil.com/a", "https://evil.com/udn.com", "https://notudn.com/a", "javascript:alert(1)",
    "https://udn.com@evil.com/a", "https://udn.com:8443/a", 'https://udn.com/a"><b>', "ftp://udn.com/a", "", "https://[bad",
    "https://udn.com/" + "a" * 2000])
def test_bad_links_rejected(url):
    assert topics.media_name(url, TW) is None


def test_media_longest_domain_wins():
    assert topics.media_name("https://tw.news.yahoo.com/x", TW) == "Yahoo新聞"
    assert topics.media_name("https://money.udn.com/x", TW) == "聯合新聞網"


@pytest.mark.parametrize("raw,want", [("100+", 100), ("1,000+", 1000), ("5K+", 5000), ("1M+", 1000000), ("", 0), ("+", 0)])
def test_traffic(raw, want):
    assert topics._traffic(raw) == want


def test_clean_term_keeps_latin_spaces():
    assert topics.clean_term("iu 演唱 會 搶 票") == "iu 演唱會搶票"
    assert topics.clean_term("lakers vs 76ers") == "lakers vs 76ers"
    assert topics.clean_term("ハリーポッター ドラマ") == "ハリーポッター ドラマ"


# ---------- 合併、分類、政治 ----------
def test_upsert_keeps_highest_and_adds_news():
    a = topic("寒流", 500, tpe(25, "14:00"), ("寒流來了", "https://a/1"))
    b = {**topic("寒流", 10000, tpe(25, "14:00"), ("寒流來了", "https://a/1"), ("寒流更冷", "https://a/2")),
         "seen": topics.iso(tpe(25, "15:00"))}
    got = topics.upsert([a], [b])
    assert len(got) == 1 and got[0]["traffic"] == 10000 and len(got[0]["news"]) == 2
    assert got[0]["seen"] == topics.iso(tpe(25, "15:00"))
    assert topics.upsert(got, [{**b, "traffic": 100}])[0]["traffic"] == 10000


@pytest.mark.parametrize("a,b,same", [
    (("車侑城", "車侑城被拍到跟李珠珢一起逛街"), ("李珠珢", "李珠珢爆熱戀車侑城 球團回應了"), True),
    (("A", "江宏傑平安夜曬兒女正面照 一家3口登日媒"), ("B", "江宏傑平安夜曬兒女正面照 一家3口登日媒熱搜"), True),
    (("A", "台中停電影響2千戶 台電搶修中"), ("B", "台南停電影響3千戶 台電搶修中"), False),
    (("統一", "統一獅拿下台灣大賽冠軍"), ("台灣", "台灣統一發票開獎"), False),
    (("A", "Bills beat Broncos on Christmas Day"), ("B", "Rams beat Seahawks on Christmas Day"), False)])
def test_same_story(a, b, same):
    now = tpe(25, "15:00")
    x, y = topic(a[0], 1, now, (a[1], "https://a/1")), topic(b[0], 1, now, (b[1], "https://a/2"))
    assert topics.same_story(x, y) is same and topics.same_story(y, x) is same


@pytest.mark.parametrize("text,want", [
    ("台北 Taiwan Main Street", "其他"), ("新 AI 模型上線", "科技"), ("湖人輸球", "運動"), ("IU 演唱會搶票", "影視娛樂"),
    ("台股重挫", "財經"), ("高中職免學費", "其他"), ("三星搶先發表新機", "科技"), ("停班停課率先發布 颱風", "天氣"),
    ("今日職場新聞", "其他"), ("bills vs broncos", "運動"), ("NFL playoffs", "運動"), ("inflation report", "其他"), ("influenza cases", "其他")])
def test_category(text, want):
    assert topics.category({"title": text, "news": []}) == want


@pytest.mark.parametrize("url,want", [
    ("https://www.cbssports.com/1", "運動"), ("https://www.nfl.com/1", "運動"), ("https://www.espn.com/1", "運動"),
    ("https://tw.sports.yahoo.com/1", "運動"), ("https://sportsnavi.yahoo.co.jp/1", "運動"), ("https://www.nikkansports.com/1", "其他"),
    ("https://www.cnn.com/sports.html", "其他")])
def test_sports_sites(url, want):
    assert topics.category({"title": "x", "news": [{"title": "y wins", "url": url}]}) == want


@pytest.mark.parametrize("row", json.loads((DATA / "politics_tw_20261226.json").read_text(encoding="utf-8")), ids=lambda r: r["term"])
def test_politics_on_real_topics(row):
    """2026-12-26 真的上熱搜的台灣話題，標題照抄。"""
    assert politics.is_politics({"title": row["term"], "news": row["news"]}) is row["politics"]


@pytest.mark.parametrize("title,want", [
    ("政院宣布颱風停班停課", False), ("市長批中央卡預算", True), ("選手村開幕", False), ("首相が会見", True),
    ("Senate passes bill", True), ("House of the Dragon season 4 trailer", False),
    ("衆議院解散へ", True), ("野党が不信任案を提出", True), ("大阪府知事が会見", True), ("House passes spending bill", True),
    ("President signs executive order", True), ("lawmakers vote to avert shutdown", True), ("Barcelona president sees new stadium", False),
    ("藍白拖熱賣", False), ("藍綠藻保健品", False), ("集中共享資源", False), ("藍白合破局", True), ("Mayor of Kingstown", True)])
def test_politics_words(title, want):       # 最後一個是已知的誤判：影集名稱裡有 Mayor
    assert politics.headline({"title": title, "url": "https://x.com/a"}) is want


def test_candidates_rules():
    now = tpe(25, "07:35")
    ts = [topic(f"NBA{i}", 9000 - i, now, ("NBA " + ["湖人輸給七六人", "尼克大勝馬刺", "灰狼險勝雷霆", "勇士逆轉金塊"][i], f"https://s/{i}")) for i in range(4)]
    ts += [topic("只有字沒新聞", 99999, now), topic("大樂透開獎", 88888, now, ("大樂透頭獎", "https://x/1")),
           topic("前天的事", 77777, now - timedelta(hours=30), ("舊聞舊聞舊聞", "https://x/2")),
           topic("放過了", 66666, now, ("放過的那一則", "https://x/9")),
           topic("議長", 55555, now, ("議長選舉結果", "https://x/8")), topic("寒流", 500, now, ("寒流今晚最冷", "https://x/3"))]
    got = topics.candidates({"2026-12-25": ts}, now - timedelta(hours=24), [topic("別的字", 1, now, ("放過的那一則", "https://x/9"))],
                            CFG.skip, politics.is_politics)
    assert [e["title"] for e in got] == ["NBA0", "NBA1", "NBA2", "NBA3", "寒流"]
    assert [e["title"] for e in topics.pick(got, 10, 2)] == ["NBA0", "NBA1", "寒流"]


# ---------- 訊息 ----------
def entry(**kw):
    return {"title": "字", "traffic": 100, "category": "其他", "days": ["2026-12-25"],
            "news": [{"title": "標題", "url": "https://udn.com/a", "source": "聯合"}], **kw}


def test_message_escapes_html():
    e = entry(title="a<b>&", news=[{"title": "標題<script>&測試", "url": "https://udn.com/a?x=1&y=2", "source": "聯合"}])
    text = message.daily_message([("台灣", [e])], tpe(25, "07:35"), tpe(24, "07:35"), None, None)
    assert "<script>" not in text and "a&lt;b&gt;&amp;" in text and 'href="https://udn.com/a?x=1&amp;y=2"' in text
    assert "12/25（五）" in text


@pytest.mark.parametrize("kind", ["daily", "weekly"])
@pytest.mark.parametrize("zh", [{}, {"zh_title": "克林<伊斯威特>", "zh_headline": "影壇傳奇 & 奧斯卡得主過世", "foreign": True}])
def test_topic_and_headline_open_the_article(kind, zh):
    e = entry(title="clint", news=[{"title": "Clint <dies> at 96", "url": "https://udn.com/a?x=1&y=2", "source": "聯合"},
                                   {"title": "另一則", "url": "https://cna.com.tw/b", "source": "中央社"}], **zh)
    now = tpe(26, "07:35")
    text = (message.daily_message([("美國", [e])], now, now, None, None) if kind == "daily" else
            message.weekly_message([("美國", [e])], ["2026-12-19", "2026-12-25"], now, now, None, None))
    opens = '<a href="https://udn.com/a?x=1&amp;y=2">'
    title, head = ("克林&lt;伊斯威特&gt;", "影壇傳奇 &amp; 奧斯卡得主過世") if zh else ("clint", "Clint &lt;dies&gt; at 96")
    assert f"<b>{opens}{title}</a></b>" in text and f"{opens}{head}</a>｜{opens}聯合</a>" in text
    assert ('<a href="https://cna.com.tw/b">中央社</a>' in text) is (kind == "weekly")


def test_message_never_too_long():
    e = entry(title="字" * 200, zh_title="中" * 200, foreign=True,
              news=[{"title": "題" * 500, "url": "https://udn.com/" + "a" * 900, "source": "🎬" * 100}])
    now = tpe(26, "07:35")
    parts = [("🇯🇵 日本", [e] * 20), ("🇺🇸 美國", [e] * 20)]
    for text in (message.daily_message(parts, now, now, None, None),
                 message.weekly_message(parts, ["2026-12-19", "2026-12-25"], now, now, None, None)):
        assert message.visible_length(text) <= 4096
        assert text.count("<a ") == text.count("</a>") >= 2 and "日本" in text and "美國" in text


# ---------- 時間 ----------
def test_due_window_and_once_a_day():
    assert not clock.due_daily({}, tpe(25, "07:29"), CFG)
    assert clock.due_daily({}, tpe(25, "07:30"), CFG)
    assert not clock.due_daily({}, tpe(25, "12:00"), CFG)
    assert not clock.due_daily({"last_daily": "2026-12-25"}, tpe(25, "08:00"), CFG)
    assert not clock.due_weekly({}, tpe(26, "09:30"), CFG)      # 星期六
    assert clock.due_weekly({}, tpe(27, "09:30"), CFG)


def test_plan_and_window():
    assert [clock.plan_of(tpe(d, "07:30")) for d in (24, 25, 26, 27, 28)] == ["weekday", "weekday", "weekend", "weekend", "weekday"]
    # 台灣時間星期一早上，UTC 還是星期日晚上 → 要算平日
    assert clock.plan_of(datetime(2026, 12, 27, 23, 30, tzinfo=timezone.utc)) == "weekday"
    monday = tpe(28, "07:33")
    assert clock.daily_since(monday, topics.iso(tpe(25, "07:33"))) == tpe(25, "07:33")      # 星期一往回看到星期五
    assert clock.daily_since(monday, None) == monday - timedelta(hours=24)
    assert clock.daily_since(monday, topics.iso(tpe(1, "07:33"))) == monday - timedelta(days=4)
    assert clock.last_days(tpe(1, "07:33", 1, 2027), 2) == ["2026-12-31", "2027-01-01"]


# ---------- 整個跑一次 ----------
def test_weekday_sends_taiwan_only_once(tmp_path):
    tg = FakeTelegram()
    now = tpe(25, "07:00")
    put(tmp_path, "TW", "2026-12-24", topic("寒流", 9000, tpe(24, "20:00"), ("寒流來襲 週末最冷", "https://udn.com/1")),
        topic("議長", 99999, tpe(24, "20:00"), ("議長選舉結果出爐", "https://udn.com/2")))
    assert go(tmp_path, now, tg) == 0 and tg.sent == []
    assert go(tmp_path, tpe(25, "07:33"), tg) == 0 and len(tg.sent) == 1
    assert go(tmp_path, tpe(25, "07:48"), tg) == 0 and len(tg.sent) == 1     # 同一天不重複
    url, body = tg.sent[0]
    assert url == "https://api.telegram.org/bot111:news-secret/sendMessage" and body["chat_id"] == "42"
    assert "寒流" in body["text"] and "議長" not in body["text"] and "タモリ" not in body["text"]
    everything = "".join(p.read_text(encoding="utf-8") for p in tmp_path.rglob("*") if p.is_file())
    assert "secret" not in everything and '"42"' not in everything      # 公開分支不能有金鑰、Chat ID
    assert (tmp_path / "briefs" / "2026-12-25.html").exists()
    assert (tmp_path / "days" / "JP" / "2026-12-25.json").exists()      # 平日也有默默收海外的


def test_weekend_overseas_translated_and_no_repeat(tmp_path):
    tg = FakeTelegram()
    extra = [topic(f"日本話題{'甲乙丙丁戊己庚辛'[i]}", 9000 - i, tpe(22, "12:00"),
                   (f"{'櫻梅桃李松竹菊蘭'[i] * 4}のニュース{i}", f"https://www.nikkei.com/{i}")) for i in range(8)]
    put(tmp_path, "JP", "2026-12-22", *extra)
    go(tmp_path, tpe(26, "07:35"), tg, env=KEY)
    go(tmp_path, tpe(27, "07:35"), tg, env=KEY)
    sat, sun = tg.text(0), tg.text(1)
    assert "海外大事" in sat and "🇯🇵 日本" in sat and "🇺🇸 美國" in sat and "中タモリ" in sat and "奧美" not in sat
    assert "首相" not in sat and "trump" not in sat and "walmart" not in sat      # 政治、不想看的都不放
    import re
    links = [set(re.findall(r'href="([^"]+)"', t)) for t in (sat, sun)]
    assert len(links[0]) >= 6 and links[1] and not links[0] & links[1]             # 星期日不重複星期六


def test_ai_marks_politics_and_duplicates(tmp_path):
    def answer(rows):
        first = next(r["id"] for r in rows if "イースト" in r["term"])
        return [{"id": r["id"], "zh_title": "克林伊斯威特" if "east" in r["term"] or "イースト" in r["term"] else r["term"],
                 "zh_headline": "翻譯好的標題", "politics": "broncos" in r["term"], "same_as": first if "eastwood" in r["term"] else -1} for r in rows]
    tg = FakeTelegram()
    go(tmp_path, tpe(26, "07:35"), tg, env=KEY, ai=FakeGemini(answer))
    text = tg.text()
    assert text.count("克林伊斯威特") == 1 and "broncos" not in text


@pytest.mark.parametrize("gemini", [
    FakeGemini(boom=urllib.error.HTTPError("https://x/?key=gem-secret", 429, "quota", {}, None)),
    FakeGemini(boom=OSError("gem-secret")), FakeGemini(lambda rows: {"oops": 1}), FakeGemini(lambda rows: [1, {"id": 99}, {"id": "0"}]),
    FakeGemini(lambda rows: [{"id": r["id"], "zh_title": "看這裡 https://evil.com", "zh_headline": "<b>x</b>", "politics": "no", "same_as": r["id"]} for r in rows])])
def test_bad_ai_falls_back_to_original(tmp_path, gemini):
    tg, logs = FakeTelegram(), []
    assert go(tmp_path, tpe(26, "07:35"), tg, env=KEY, ai=gemini, log=logs.append) == 0
    text = tg.text()
    assert "タモリ" in text and "Clint Eastwood" in text and "evil.com" not in text and "先放原文" in text
    assert "gem-secret" not in "\n".join(map(str, logs))


# ---------- AI 的「同一件事」 ----------
WORDS = "alpha bravo charlie delta echo foxtrot golf hotel india juliet kilo lima mike november".split()


def overseas(tmp_path, n=13):
    """日本、美國各 n 則互不相干的話題，排名照順序。"""
    put(tmp_path, "JP", "2026-12-22", *[topic(f"{c}{c}話題", 9000 - i * 10, tpe(22, "12:00"), (f"{c * 5}のニュース", f"https://www.nikkei.com/{i}"))
                                        for i, c in enumerate("櫻梅桃李松竹菊蘭柳楓桂杉檜"[:n])])
    put(tmp_path, "US", "2026-12-22", *[topic(w, 9000 - i * 10, tpe(22, "12:00"), (f"{w} headline {w}land", f"https://www.cnn.com/{w}"))
                                        for i, w in enumerate(WORDS[:n])])


def says(**same):
    """假 AI：只有指定的熱搜字有特別的回答，其他都正常。值是數字＝和第幾則一樣，"politics"＝政治。"""
    return FakeGemini(lambda rows: [{"id": r["id"], "zh_title": r["term"], "zh_headline": "譯：" + r["term"], "politics": same.get(r["term"]) == "politics",
                                     "same_as": same[r["term"]] if isinstance(same.get(r["term"]), int) else -1} for r in rows])


def test_merged_story_does_not_come_back_on_sunday(tmp_path):
    overseas(tmp_path)
    tg = FakeTelegram()
    for d in (26, 27):
        go(tmp_path, tpe(d, "07:35"), tg, env=KEY, ai=says(alpha=0) if d == 26 else says(), get=down)
    assert "櫻櫻話題" in tg.text(0) and "alpha" not in tg.text(0) and "alpha" not in tg.text(1)
    assert "foxtrot" in tg.text(0) and tg.text(1).count("譯：") == 10


def test_story_stays_when_its_twin_is_only_a_spare(tmp_path):
    overseas(tmp_path)
    tg = FakeTelegram()
    go(tmp_path, tpe(26, "07:35"), tg, env=KEY, ai=says(alpha=12), get=down)     # 日本第 13 名只是備用，沒有放
    assert "檜檜話題" not in tg.text() and "alpha" in tg.text()


@pytest.mark.parametrize("answer", [{"bravo": 13, "charlie": 14}, {"alpha": "politics", "bravo": 13, "charlie": 13}])
def test_same_story_chain_keeps_one(tmp_path, answer):
    overseas(tmp_path)
    tg = FakeTelegram()
    go(tmp_path, tpe(26, "07:35"), tg, env=KEY, ai=says(**answer), get=down)
    assert sum(f"譯：{w}" in tg.text() for w in ("alpha", "bravo", "charlie")) == 1 and tg.text().count("譯：") == 10


@pytest.mark.parametrize("field", [{"politics": True}, {"same_as": 0}])
def test_ai_deleting_everything_is_ignored(tmp_path, field):
    overseas(tmp_path)
    tg = FakeTelegram()
    go(tmp_path, tpe(26, "07:35"), tg, env=KEY, get=down,
       ai=FakeGemini(lambda rows: [{"id": r["id"], "zh_title": "中", "zh_headline": "譯文", "politics": False, "same_as": -1, **field} for r in rows]))
    assert tg.text().count("譯文") == 10


def test_ai_half_done_tries_next_model(tmp_path):
    overseas(tmp_path)
    g = FakeGemini(lambda rows: [{"id": 0, "zh_title": "中", "zh_headline": "譯文", "politics": False, "same_as": -1}])
    tg = FakeTelegram()
    go(tmp_path, tpe(26, "07:35"), tg, env=KEY, ai=g, get=down)
    assert len(g.calls) == len(CFG.models) and tg.text().count("譯文") == 1 and "先放原文" in tg.text()


@pytest.mark.parametrize("bad,want", [("中\ud83d文", "中文"), ("看 evil.com/x", ""), ("加 @scam_bot", ""), ("evil.com", ""), ("勝率 3.5 成\x00", "勝率 3.5 成"), (None, "")])
def test_ai_text_cleaned(bad, want):
    from morning_news.blocks.ai_block import _plain
    assert _plain(bad, 60) == want


def test_no_gemini_key_no_call(tmp_path):
    g, tg = FakeGemini(), FakeTelegram()
    go(tmp_path, tpe(26, "07:35"), tg, ai=g)
    assert g.calls == [] and "先放原文" in tg.text()


def test_same_topic_not_two_days_in_a_row(tmp_path):
    tg = FakeTelegram()
    t = topic("寒流", 50000, tpe(24, "05:00"), ("寒流來襲 週末最冷", "https://udn.com/1"))
    put(tmp_path, "TW", "2026-12-24", {**t, "seen": topics.iso(tpe(24, "08:03"))})
    def quiet(url):
        return down(url)
    go(tmp_path, tpe(24, "07:33"), tg, get=quiet)
    put(tmp_path, "TW", "2026-12-25", topic("寒流", 9000, tpe(25, "06:00"), ("合歡山下雪了", "https://udn.com/2")),
        topic("跨年", 100, tpe(25, "06:00"), ("跨年煙火懶人包", "https://udn.com/3")))
    go(tmp_path, tpe(25, "07:33"), tg, get=quiet)
    assert "寒流" in tg.text(0) and "寒流" not in tg.text(1) and "跨年" in tg.text(1)
    put(tmp_path, "TW", "2026-12-29", topic("寒流", 9000, tpe(29, "06:00"), ("第二波寒流報到", "https://udn.com/4")),
        topic("雪", 9999, tpe(29, "06:00"), ("寒流來襲 週末最冷", "https://udn.com/1")))
    go(tmp_path, tpe(29, "07:33"), tg, get=quiet)
    assert "第二波寒流" in tg.text() and "週末最冷" not in tg.text()       # 隔幾天新的一波可以放，舊的那則不行


def test_monday_does_not_repeat_friday_word(tmp_path):
    tg = FakeTelegram()
    put(tmp_path, "TW", "2026-12-24", topic("寒流", 9000, tpe(24, "20:00"), ("寒流來襲 週末最冷", "https://udn.com/1")))
    go(tmp_path, tpe(25, "07:33"), tg, get=down)
    put(tmp_path, "TW", "2026-12-26", topic("寒流", 9000, tpe(26, "12:00"), ("合歡山下雪了", "https://udn.com/2")),
        topic("跨年", 100, tpe(26, "12:00"), ("跨年煙火懶人包", "https://udn.com/3")))
    go(tmp_path, tpe(28, "07:33"), tg, get=down)
    assert "寒流" in tg.text(0) and "寒流" not in tg.text(1) and "跨年" in tg.text(1)


def test_collect_interval(tmp_path):
    calls = []
    def get(url):
        calls.append(url)
        return feed(url)
    for hm in ("13:00", "13:15", "13:30"):
        go(tmp_path, tpe(25, hm), FakeTelegram(), get=get)
    assert len(calls) == 6      # 三個地方各兩次


def test_one_country_down_others_still_collected(tmp_path):
    def get(url):
        return down(url) if url.endswith("JP") else feed(url)
    assert go(tmp_path, tpe(25, "13:00"), FakeTelegram(), get=get) == 0
    assert (tmp_path / "days" / "US").exists() and not (tmp_path / "days" / "JP").exists()
    tg = FakeTelegram()
    go(tmp_path, tpe(26, "07:35"), tg, get=get)
    assert "🇯🇵 日本抓不到，還沒有資料" in tg.text() and "美國抓不到" not in tg.text()


def test_no_token_collects_only(tmp_path):
    tg = FakeTelegram()
    assert go(tmp_path, tpe(26, "07:40"), tg, env={"TELEGRAM_TOKEN": "office", "TELEGRAM_CHAT_ID": "42"}) == 0
    assert tg.sent == []                                   # 不會誤用辦公室機器人
    assert go(tmp_path, tpe(26, "07:55"), tg) == 0 and len(tg.sent) == 1     # 設好金鑰後當天就會送


def test_google_down_still_sends_with_note(tmp_path):
    tg = FakeTelegram()
    go(tmp_path, tpe(25, "23:00"), tg)
    assert go(tmp_path, tpe(26, "07:40"), tg, get=down) == 0
    assert "資料只到 12/25 23:00" in tg.text()


def test_empty_waits_then_says_so(tmp_path):
    tg = FakeTelegram()
    assert go(tmp_path, tpe(26, "07:40"), tg, get=down) == 0 and tg.sent == []      # 先等，說不定等一下就好了
    go(tmp_path, tpe(26, "11:30"), tg, get=down)
    assert "一直抓不到" in tg.text() and len(tg.sent) == 1


def test_telegram_errors_hide_token_and_stop_after_three(tmp_path):
    logs = []
    tg = FakeTelegram(urllib.error.HTTPError("https://api.telegram.org/bot111:news-secret/x", 403, "Forbidden", {}, None))
    codes = [go(tmp_path, tpe(26, f"07:{m}"), tg, log=logs.append) for m in range(30, 60, 5)]
    assert len(tg.sent) == 3 and codes[:3] == [1, 1, 1]
    text = "\n".join(map(str, logs))
    assert "news-secret" not in text and "按 Start" in text
    tg.boom = None
    assert go(tmp_path, tpe(27, "07:30"), tg) == 0 and len(tg.sent) == 4     # 隔天重新開始


@pytest.mark.parametrize("boom", [TimeoutError(), http.client.RemoteDisconnected("closed")])
def test_telegram_timeout_is_not_sent_twice(tmp_path, boom):
    tg = FakeTelegram(boom)
    go(tmp_path, tpe(26, "07:30"), tg)
    go(tmp_path, tpe(26, "07:45"), tg)
    assert len(tg.sent) == 1


def test_manual_send_does_not_use_up_today(tmp_path):
    tg = FakeTelegram()
    assert go(tmp_path, tpe(26, "06:00"), tg, "--send", "daily") == 0 and len(tg.sent) == 1
    assert go(tmp_path, tpe(26, "07:40"), tg) == 0 and len(tg.sent) == 2
    assert go(tmp_path, tpe(26, "15:00"), tg, "--send", "weekly") == 0 and "一週大事" in tg.text()
    assert go(tmp_path, tpe(26, "15:00"), tg, "--send", "daily", env={}) == 1       # 沒金鑰要講，不要假裝成功


def test_sunday_weekly_covers_everything(tmp_path):
    tg = FakeTelegram()
    for d in (22, 23):
        put(tmp_path, "TW", f"2026-12-{d}", topic("殺警案", 5000, tpe(d, "12:00"), ("殺警案二審改判無期", "https://udn.com/1")))
    go(tmp_path, tpe(26, "12:30"), tg, env=KEY)
    go(tmp_path, tpe(27, "07:40"), tg, env=KEY)
    go(tmp_path, tpe(27, "09:10"), tg, env=KEY)
    go(tmp_path, tpe(27, "09:25"), tg, env=KEY)
    assert ["一週大事" in b["text"] for _, b in tg.sent] == [False, True]
    text = tg.text()
    assert "12/20～12/26" in text and "【社會】" in text and "紅了 2 天" in text
    assert "🇹🇼 台灣" in text and "中タモリ" in text and "clint eastwood" in text
    assert "從 12/26 12:30 才開始收集" in text


def test_preview_sends_nothing_and_cannot_fake_commands(tmp_path):
    evil = FEEDS["US"].replace(b"Josh Allen's late", b"::error::fake")
    tg, logs = FakeTelegram(), []
    assert go(tmp_path, tpe(26, "07:40"), tg, "--preview", log=logs.append, get=lambda u: evil if u.endswith("US") else feed(u)) == 0
    text = "\n".join(map(str, logs))
    assert tg.sent == [] and "海外大事" in text and "::error::fake" in text
    assert not any(line.startswith("::") for line in text.splitlines())


def test_broken_files_are_kept_aside(tmp_path):
    (tmp_path / "days" / "JP").mkdir(parents=True)
    (tmp_path / "state.json").write_text("{壞掉", encoding="utf-8")
    (tmp_path / "days" / "JP" / "2026-12-25.json").write_text("[1, {}]", encoding="utf-8")
    tg = FakeTelegram()
    assert go(tmp_path, tpe(26, "09:40"), tg) == 0 and len(tg.sent) == 1
    assert (tmp_path / "state.json.broken").exists()


# ---------- 翻譯用量 ----------
def test_cost_uses_price_of_that_day():
    use = {}
    cost.add(use, "2026-12-31", "gemini-3.8-flash", calls=1, **{"in": 1_000_000, "out": 1_000_000})
    cost.add(use, "2027-01-01", "gemini-3.8-flash", calls=1, **{"in": 1_000_000, "out": 1_000_000})
    cost.add(use, "2027-01-02", "gemini-3.5-flash-lite", calls=2, **{"in": 1_000_000, "out": 1_000_000})
    def usd(*days):
        return round(cost.total(use, list(days), CFG.prices)["usd"], 6)
    assert (usd("2026-12-31"), usd("2027-01-01"), usd("2027-01-02")) == (4.5, 9.0, 2.8)
    assert usd("2026-12-31", "2027-01-01", "2027-01-02") == 16.3
    assert cost.line(cost.total(use, ["2026-12-01"], CFG.prices)) == ""
    assert "沒有設定價格" in cost.line(cost.total(use, ["2027-01-02"], {}))


@pytest.mark.parametrize("meta,want", [
    ({"promptTokenCount": 5, "candidatesTokenCount": 3, "thoughtsTokenCount": 2}, (5, 5)), ({"promptTokenCount": "x"}, (0, 0)), (None, (0, 0)), ([], (0, 0))])
def test_tokens(meta, want):
    assert cost.tokens(meta) == want


def test_hangul_falls_back_to_original(tmp_path):
    overseas(tmp_path)
    tg = FakeTelegram()
    go(tmp_path, tpe(26, "07:35"), tg, env=KEY, get=down, ai=FakeGemini(
        lambda rows: [{"id": r["id"], "zh_title": "中", "zh_headline": "奧辛헨" if r["id"] == 0 else "譯文", "politics": False, "same_as": -1} for r in rows]))
    assert "헨" not in tg.text() and "のニュース" in tg.text() and tg.text().count("譯文") == 9


@pytest.mark.parametrize("text,odd", [
    ("八木亞希子曬出明石家 სანტა 服裝", True), ("奧辛헨", True), ("Привет", True), ("Beyoncé 演唱會 🎤 〜々ー ㄅ ＡＢＣ β版", False), ("Panasonic時隔18年推出！", False), ("", False)])
def test_odd_letters(text, odd):
    from morning_news.blocks.ai_block import _odd_letters
    assert _odd_letters(text) is odd


def test_every_model_has_a_price():
    assert set(CFG.models) <= set(CFG.prices)


def test_weekly_shows_translation_cost(tmp_path):
    tg = FakeTelegram()
    overseas(tmp_path)
    for d, hm in ((26, "07:35"), (27, "07:35"), (27, "09:10")):
        go(tmp_path, tpe(d, hm), tg, env=KEY)
    # 3 次、每次送出 2000 收回 1000 → 3 ×(2000×0.3 + 1000×2.5)÷100 萬 = 0.0093
    assert "這週翻譯：3 次、9,000 token，照付費價估計約 0.009 美元。金鑰在免費版就是 0 元。" in tg.text() and "這週翻譯" not in tg.text(0)
    assert json.loads((tmp_path / "usage.json").read_text(encoding="utf-8"))["2026-12-26"][CFG.models[0]] == {"calls": 1, "in": 2000, "out": 1000, "lost": 0}


def test_lost_calls_are_mentioned(tmp_path):
    tg = FakeTelegram()
    overseas(tmp_path)
    go(tmp_path, tpe(27, "09:10"), tg, env=KEY, ai=FakeGemini(boom=TimeoutError()))
    assert "另有 4 次沒回應" in tg.text()        # 晨報和一週大事各試了兩個模型


def test_unrelated_english_headline_goes_last():
    now = tpe(26, "07:35")
    ts = [topic("christian braun", 9000, now, ("Luka Doncic to miss Christmas clash", "https://e/1")),
          topic("nikola jokic", 500, now, ("Jokic scores 40 in win", "https://e/2")),
          topic("stephen curry", 400, now, ("柯瑞三分球破紀錄", "https://e/3"))]
    assert [e["title"] for e in topics.candidates({"2026-12-26": ts}, now - timedelta(days=1))] == ["nikola jokic", "stephen curry", "christian braun"]


# ---------- 設定 ----------
def test_config_errors_are_clear():
    ok = {"country": {"TW": {"media": {"udn.com": "聯合"}}}, "count": {k: {"TW": 1} for k in config.KINDS}}
    assert config.parse(ok).daily == "07:30" and config.parse(ok).politics is False
    for bad in ({"time": {"daily": "7:30"}}, {"time": {"daily": "13:00"}}, {"count": {"weekday": {"TW": 0}}}, {"count": {}},
                {"count": {**ok["count"], "weekend": {"KR": 3}}}, {"filter": {"skip": "大樂透"}}, {"filter": {"politics": "no"}}, {"country": {}},
                {"ai": {"price": {"m": [{"from": "2026-01-01", "in": "x", "out": 1}]}}}, {"ai": {"price": {"m": []}}}):
        with pytest.raises(ValueError):
            config.parse({**ok, **bad})


def test_politics_switch(tmp_path, monkeypatch):
    import dataclasses
    monkeypatch.setattr(run.config, "load", lambda: dataclasses.replace(CFG, politics=True))
    tg = FakeTelegram()
    go(tmp_path, tpe(26, "07:40"), tg)
    assert "高市首相" in tg.text() and "trump accounts" in tg.text()


def test_settings_taco_asked_for():
    assert CFG.count["weekday"] == {"TW": 10} and CFG.count["weekend"] == {"JP": 5, "US": 5} and CFG.politics is False
