"""每天晨報：網路大事（morning_news/）"""
import io
import json
import urllib.error
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from morning_news import config, run
from morning_news.blocks.telegram_block import TelegramBlock
from morning_news.core import clock, message, topics

CFG = config.load()
FEED = (Path(__file__).parent / "data" / "trends_tw.xml").read_bytes()
ENV = {"NEWS_TELEGRAM_TOKEN": "111:news-secret", "TELEGRAM_CHAT_ID": "42"}


def tpe(day, hm):
    """台灣時間 2026-12-<day> HH:MM"""
    h, m = map(int, hm.split(":"))
    return datetime(2026, 12, day, h, m, tzinfo=clock.TAIPEI).astimezone(timezone.utc)


def topic(title, traffic, when, *news):
    return {"title": title, "traffic": traffic, "started": topics.iso(when), "seen": topics.iso(when),
            "news": [{"title": t, "url": u, "source": "媒體"} for t, u in news]}


class FakeTelegram:
    """頂替 urllib 的 urlopen：記下送了什麼，可以設定成出錯。"""

    def __init__(self, boom=None, reply=b'{"ok":true}'):
        self.sent, self.boom, self.reply = [], boom, reply

    def __call__(self, req, timeout=None):
        self.sent.append((req.full_url, json.loads(req.data.decode("utf-8"))))
        if self.boom:
            raise self.boom
        return io.BytesIO(self.reply)


def go(tmp_path, now, tg, *args, env=None, get=lambda url: FEED, log=lambda *_: None):
    return run.main(["--state", str(tmp_path), *args], env=ENV if env is None else env, now=now, get=get,
                    sender=TelegramBlock(tg), log=log)


# ---------- 解析與去垃圾 ----------
def test_parse_real_feed():
    got = {t["title"]: t for t in topics.parse_feed(FEED, tpe(26, "10:00"), CFG.media)}
    assert got["灰狼對雷霆"]["traffic"] == 1000
    assert [n["source"] for n in got["灰狼對雷霆"]["news"]] == ["Yahoo運動", "ETtoday"]
    assert got["奧美"]["started"] == "2026-12-26T00:30:00Z"
    assert got["福原愛"]["news"] == []                    # 日本媒體不在名單
    assert got["大樂透開獎"]["news"][0]["title"].endswith("一次對")   # 尾巴的「| 生活消費 | 生活」去掉
    assert got["nuggets vs warriors"]["news"] == []        # 假直播連結


def test_not_rss_raises():
    with pytest.raises(Exception):
        topics.parse_feed(b"<html><body>sorry</body></html>", tpe(26, "10:00"), CFG.media)


@pytest.mark.parametrize("url", [
    "https://udn.com.evil.com/a", "https://evil.com/udn.com", "https://notudn.com/a", "javascript:alert(1)",
    "https://udn.com@evil.com/a", "https://udn.com:8443/a", 'https://udn.com/a"><b>', "ftp://udn.com/a", "", "https://[bad"])
def test_bad_links_rejected(url):
    assert topics.media_name(url, CFG.media) is None


def test_media_longest_domain_wins():
    assert topics.media_name("https://tw.news.yahoo.com/x", CFG.media) == "Yahoo新聞"
    assert topics.media_name("https://money.udn.com/x", CFG.media) == "聯合新聞網"


@pytest.mark.parametrize("raw,want", [("100+", 100), ("1,000+", 1000), ("5K+", 5000), ("1M+", 1000000), ("", 0), ("+", 0)])
def test_traffic(raw, want):
    assert topics._traffic(raw) == want


def test_clean_term_keeps_latin_spaces():
    assert topics.clean_term("iu 演唱 會 搶 票") == "iu 演唱會搶票"
    assert topics.clean_term("lakers vs 76ers") == "lakers vs 76ers"


# ---------- 合併與排名 ----------
def test_upsert_keeps_highest_and_adds_news():
    a = topic("陳宜", 500, tpe(25, "14:00"), ("陳宜退黨", "https://a/1"))
    b = {**topic("陳宜", 10000, tpe(25, "14:00"), ("陳宜退黨", "https://a/1"), ("陳宜回應", "https://a/2")),
         "seen": topics.iso(tpe(25, "15:00"))}
    got = topics.upsert([a], [b])
    assert len(got) == 1 and got[0]["traffic"] == 10000 and len(got[0]["news"]) == 2
    assert got[0]["seen"] == topics.iso(tpe(25, "15:00"))
    assert topics.upsert(got, [{**b, "traffic": 100}])[0]["traffic"] == 10000


def test_same_story_grouped_but_not_unrelated():
    now = tpe(25, "15:00")
    a = topic("陳宜", 10000, now, ("基隆議長選舉跑票！陳宜宣布退黨", "https://a/1"))
    b = topic("基隆議長", 5000, now, ("基隆議長選舉跑票 陳宜宣布退出民進黨", "https://a/2"))
    c = topic("車侑城", 9000, now, ("車侑城被拍到跟李珠珢逛街", "https://a/3"))
    assert sorted(len(g) for g in topics.group([a, b, c])) == [1, 2]


def test_daily_top_rules():
    now = tpe(26, "07:35")
    ts = [topic(f"NBA{i}", 9000 - i, now, ("NBA " + ["湖人輸給七六人", "尼克大勝馬刺", "灰狼險勝雷霆", "勇士逆轉金塊"][i], f"https://s/{i}")) for i in range(4)]
    ts += [topic("只有字沒新聞", 99999, now), topic("大樂透開獎", 88888, now, ("大樂透頭獎", "https://x/1")),
           topic("昨天早上的事", 77777, now - timedelta(hours=25), ("舊聞舊聞舊聞", "https://x/2")),
           topic("寒流", 500, now, ("寒流今晚最冷", "https://x/3"))]
    got = topics.daily_top(ts, now, 8, 2, CFG.skip)
    assert [e["title"] for e in got] == ["NBA0", "NBA1", "寒流"]
    assert got[2]["category"] == "天氣"


def test_weekly_adds_up_days():
    def at(d):
        return tpe(d, "12:00")
    days = {"2026-12-23": [topic("殺警案", 5000, at(23), ("殺警案二審改判無期", "https://x/1"))],
            "2026-12-24": [topic("殺警案", 5000, at(24), ("殺警案家屬陳情抗議", "https://x/2")),
                           topic("寒流", 8000, at(24), ("寒流週末報到", "https://x/3"))]}
    got = topics.weekly_top(days, 10, 3)
    assert [(e["title"], e["days"]) for e in got] == [("殺警案", ["2026-12-23", "2026-12-24"]), ("寒流", ["2026-12-24"])]
    text = message.weekly_message(got, list(days))
    assert "紅了 2 天" in text and "【天氣】" in text and "12/23～12/24" in text


@pytest.mark.parametrize("text,want", [("台北 Taiwan Main Street", "其他"), ("新 AI 模型上線", "科技"), ("湖人輸球", "運動"),
                                       ("IU 演唱會搶票", "影視娛樂"), ("基隆議長選舉", "政治"), ("台股重挫", "財經")])
def test_category(text, want):
    assert topics.category({"title": text, "news": []}) == want


# ---------- 訊息 ----------
def test_message_escapes_html():
    now = tpe(26, "07:35")
    e = topics.daily_top([topic("a<b>&", 100, now, ("標題<script>&測試", "https://udn.com/a?x=1&y=2"))], now, 8, 2)
    text = message.daily_message(e, now, None, None)
    assert "<script>" not in text and "a&lt;b&gt;&amp;" in text and 'href="https://udn.com/a?x=1&amp;y=2"' in text
    assert "12/26（六）" in text


def test_message_never_too_long():
    now = tpe(26, "07:35")
    entries = [{"title": "字" * 200, "traffic": 100, "category": "其他", "days": ["2026-12-25"],
                "news": [{"title": "題" * 500, "url": "https://udn.com/" + "a" * 900, "source": "🎬" * 200}]}] * 20
    for text in (message.daily_message(entries, now, None, None), message.weekly_message(entries, ["2026-12-19", "2026-12-25"])):
        assert message.visible_length(text) <= 4096
        assert text.count("<a ") == text.count("</a>") >= 1


# ---------- 時間 ----------
def test_due_window_and_once_a_day():
    assert not clock.due_daily({}, tpe(26, "07:29"), CFG)
    assert clock.due_daily({}, tpe(26, "07:30"), CFG)
    assert not clock.due_daily({}, tpe(26, "12:00"), CFG)
    assert not clock.due_daily({"last_daily": "2026-12-26"}, tpe(26, "08:00"), CFG)
    assert clock.due_daily({"last_daily": "2026-12-25"}, tpe(26, "08:00"), CFG)
    assert not clock.due_weekly({}, tpe(26, "09:30"), CFG)      # 12/26 是星期六
    assert clock.due_weekly({}, tpe(27, "09:30"), CFG)


# ---------- 整個跑一次 ----------
def test_collect_then_send_once(tmp_path):
    tg = FakeTelegram()
    assert go(tmp_path, tpe(26, "07:00"), tg) == 0 and tg.sent == []
    assert go(tmp_path, tpe(26, "07:33"), tg) == 0 and len(tg.sent) == 1
    assert go(tmp_path, tpe(26, "07:48"), tg) == 0 and len(tg.sent) == 1     # 同一天不重複
    url, body = tg.sent[0]
    assert url == "https://api.telegram.org/bot111:news-secret/sendMessage" and body["chat_id"] == "42"
    assert "奧美" in body["text"] and "三星" in body["text"] and "大樂透" not in body["text"]
    assert "不滿一整天" in body["text"]
    everything = "".join(p.read_text(encoding="utf-8") for p in tmp_path.rglob("*") if p.is_file())
    assert "news-secret" not in everything and '"42"' not in everything      # 公開分支不能有金鑰、Chat ID
    assert (tmp_path / "briefs" / "2026-12-26.html").exists()


def test_collect_interval(tmp_path):
    calls = []
    def get(url):
        calls.append(url)
        return FEED
    for hm in ("09:00", "09:15", "09:30"):
        go(tmp_path, tpe(26, hm), FakeTelegram(), get=get, env={})
    assert len(calls) == 2


def test_no_token_collects_only(tmp_path):
    tg = FakeTelegram()
    assert go(tmp_path, tpe(26, "07:40"), tg, env={"TELEGRAM_TOKEN": "office", "TELEGRAM_CHAT_ID": "42"}) == 0
    assert tg.sent == []                                   # 不會誤用辦公室機器人
    assert json.loads((tmp_path / "state.json").read_text())["last_collect"]
    assert go(tmp_path, tpe(26, "07:55"), tg) == 0 and len(tg.sent) == 1     # 設好金鑰後當天就會送


def test_google_down_still_sends_with_note(tmp_path):
    tg = FakeTelegram()
    go(tmp_path, tpe(25, "23:00"), tg)
    def down(url):
        raise OSError("timeout")
    assert go(tmp_path, tpe(26, "07:40"), tg, get=down) == 0
    assert "資料只到 12/25 23:00" in tg.sent[0][1]["text"]


def test_google_never_answers(tmp_path):
    tg = FakeTelegram()
    def down(url):
        raise OSError("timeout")
    go(tmp_path, tpe(26, "07:40"), tg, get=down)
    assert "沒有收到熱搜資料" in tg.sent[0][1]["text"]


def test_telegram_errors_hide_token_and_stop_after_three(tmp_path):
    logs = []
    boom = urllib.error.HTTPError("https://api.telegram.org/bot111:news-secret/x", 403, "Forbidden", {}, None)
    tg = FakeTelegram(boom)
    for m in range(30, 60, 5):
        go(tmp_path, tpe(26, f"07:{m}"), tg, log=logs.append)
    assert len(tg.sent) == 3
    text = "\n".join(map(str, logs))
    assert "news-secret" not in text and "按 Start" in text
    tg.boom = None
    assert go(tmp_path, tpe(27, "07:30"), tg) == 0 and len(tg.sent) == 4     # 隔天重新開始


def test_url_error_hides_token(tmp_path):
    logs = []
    assert go(tmp_path, tpe(26, "07:40"), FakeTelegram(OSError("bot111:news-secret")), log=logs.append) == 1
    assert "news-secret" not in "\n".join(map(str, logs))


def test_manual_send_does_not_use_up_today(tmp_path):
    tg = FakeTelegram()
    assert go(tmp_path, tpe(26, "06:00"), tg, "--send", "daily") == 0 and len(tg.sent) == 1
    assert go(tmp_path, tpe(26, "07:40"), tg) == 0 and len(tg.sent) == 2
    assert go(tmp_path, tpe(26, "15:00"), tg, "--send", "weekly") == 0 and "一週大事" in tg.sent[2][1]["text"]
    assert go(tmp_path, tpe(26, "15:00"), tg, "--send", "daily", env={}) == 1       # 沒金鑰要講，不要假裝成功


def test_sunday_sends_both(tmp_path):
    tg = FakeTelegram()
    go(tmp_path, tpe(26, "12:00"), tg)
    go(tmp_path, tpe(27, "07:40"), tg)
    go(tmp_path, tpe(27, "09:10"), tg)
    go(tmp_path, tpe(27, "09:25"), tg)
    assert ["一週大事" in b["text"] for _, b in tg.sent] == [False, True]


def test_preview_sends_nothing(tmp_path):
    tg, logs = FakeTelegram(), []
    assert go(tmp_path, tpe(26, "07:40"), tg, "--preview", log=logs.append) == 0
    assert tg.sent == [] and any("網路大事" in str(x) for x in logs)


def test_broken_files_are_kept_aside(tmp_path):
    (tmp_path / "days").mkdir()
    (tmp_path / "state.json").write_text("{壞掉", encoding="utf-8")
    (tmp_path / "days" / "2026-12-26.json").write_text("[1, {}]", encoding="utf-8")
    tg = FakeTelegram()
    assert go(tmp_path, tpe(26, "09:40"), tg) == 0 and len(tg.sent) == 1
    assert (tmp_path / "state.json.broken").exists()


def test_config_errors_are_clear():
    ok = {"media": {"udn.com": "聯合"}}
    assert config.parse(ok).daily == "07:30"
    for bad in ({"time": {"daily": "7:30"}}, {"time": {"daily": "13:00"}}, {"pick": {"daily_count": 0}},
                {"source": {"url": "http://x"}}):
        with pytest.raises(ValueError):
            config.parse({**ok, **bad})
    with pytest.raises(ValueError):
        config.parse({})
