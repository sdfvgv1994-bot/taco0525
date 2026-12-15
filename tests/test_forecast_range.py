"""雲端看盤「未來 5 天可能範圍」積木（cloud_monitor/forecast_range.py）的測試。

大部分測試用假的預測函式，不需要裝 sktime；最後有一個用真的 sktime 算的（沒裝就跳過）。
"""
import json
import math
import re
import shutil
import subprocess
import time
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from cloud_monitor import forecast_range as fr
from cloud_monitor import run as cm
from stock_monitor.storage import Store
from tests.test_cloud_monitor import BASE, TW_OPEN, TW_NIGHT, Feed, run_once, write_config

ROOT = Path(__file__).resolve().parent.parent


def closes(n=60, end="2026-10-07", start=100.0, step=0.5):
    return pd.Series([start + i * step for i in range(n)], dtype=float,
                     index=pd.bdate_range(end=end, periods=n))


class FakeModel:
    """假的預測：範圍＝最後收盤 ±10%，記下被叫了幾次。"""
    def __init__(self, fail=()):
        self.calls = []
        self.fail = set(fail)

    def __call__(self, c):
        self.calls.append(float(c.iloc[-1]))
        last = float(c.iloc[-1])
        if last in self.fail:
            raise ValueError("模型算失敗")
        return {"lower": last * 0.9, "upper": last * 1.1, "pred": last}


# ---------------------------------------------------------------- 只用已收盤的 K 棒
def test_complete_closes_drops_todays_bar_until_the_market_closes():
    c = closes(end="2026-10-08")
    df = pd.DataFrame({"Close": c})
    assert len(fr.complete_closes(df, today="2026-10-08", finished=False)) == len(c) - 1
    assert len(fr.complete_closes(df, today="2026-10-08", finished=True)) == len(c)   # 收盤後：今天那根算完整
    old = pd.DataFrame({"Close": closes(end="2026-10-07")})                          # 還沒有今天的 K 棒
    assert len(fr.complete_closes(old, today="2026-10-08", finished=False)) == len(old)


@pytest.mark.parametrize("code,now,done", [
    ("2330", datetime(2026, 10, 8, 8, 45), False),   # 開盤前試撮：已經有今天的報價，但還沒收盤
    ("2330", datetime(2026, 10, 8, 10, 0), False),   # 盤中
    ("2330", datetime(2026, 10, 8, 13, 30), True),   # 13:30 收盤
    ("AAPL", datetime(2026, 10, 8, 10, 0), True),    # 台北 10:00＝紐約前一天 22:00，那天已經收盤
    ("AAPL", datetime(2026, 10, 8, 23, 0), False),   # 紐約盤中
    ("BTC", datetime(2026, 10, 8, 23, 0), False),    # 加密貨幣不收盤：今天那根永遠還沒完
    ("7203.T", datetime(2026, 10, 8, 15, 0), True),  # 東京 16:00，已收盤
])
def test_day_finished(code, now, done):
    assert fr.day_finished(code, now) is done


def test_closes_from_fetched_handles_errors_per_stock():
    c = closes(end="2026-10-08")
    data = {"2330": ("2330", pd.DataFrame({"Close": c}), 1.0), "AAPL": RuntimeError("抓不到"),
            "BAD": ("BAD", "不是表格", 1.0)}
    out = fr.closes_from_fetched(data, ["2330", "AAPL", "BAD", "NEW"], TW_OPEN,
                                 lambda code, now: "2026-10-08", lambda code, now: False)
    assert len(out["2330"]) == len(c) - 1
    assert out["AAPL"] is None and out["BAD"] is None and out["NEW"] is None


# ---------------------------------------------------------------- 存檔：每根新 K 棒只算一次
def test_same_bar_is_computed_once_and_new_bar_recomputes(tmp_path):
    store, model = Store(tmp_path), FakeModel()
    data = {"2330": closes(), "AAPL": closes(start=200)}
    out, info = fr.update(store, data, log=lambda *_: None, compute=model)
    assert len(model.calls) == 2 and info["status"] == "ok"
    assert info["horizon"] == 5 and info["level"] == 80
    r = out["2330"]
    assert r["lower"] < r["pred"] < r["upper"] and r["base_date"] == "2026-10-07"
    assert r["base_close"] == float(data["2330"].iloc[-1])

    again, _ = fr.update(store, data, log=lambda *_: None, compute=model)
    assert len(model.calls) == 2 and again == out              # 同一根 K 棒：直接沿用，不重算

    data["2330"] = closes(end="2026-10-08")                     # 2330 多了一根新的收盤 K 棒
    fr.update(store, data, log=lambda *_: None, compute=model)
    assert len(model.calls) == 3


def test_cache_drops_removed_stocks_and_resets_on_version_change(tmp_path):
    store, model = Store(tmp_path), FakeModel()
    fr.update(store, {"2330": closes(), "AAPL": closes()}, log=lambda *_: None, compute=model)
    fr.update(store, {"2330": closes()}, log=lambda *_: None, compute=model)
    assert set(store.load(fr.CACHE_FILE, {})["codes"]) == {"2330"}

    store.save(fr.CACHE_FILE, {"v": fr.VERSION - 1, "codes": {"2330": {"key": "x", "range": {"lower": 1}}}})
    out, _ = fr.update(store, {"2330": closes()}, log=lambda *_: None, compute=model)
    assert out["2330"]["lower"] != 1                            # 舊版本的存檔作廢、重算

    (tmp_path / fr.CACHE_FILE).write_text("壞掉的檔案{", encoding="utf-8")
    out, _ = fr.update(store, {"2330": closes()}, log=lambda *_: None, compute=model)
    assert out["2330"] is not None


# ---------------------------------------------------------------- 出錯都只讓那一欄變「—」
def test_missing_sktime_shows_dash_and_does_not_save(tmp_path, monkeypatch):
    monkeypatch.setattr(fr, "_sktime_ready", lambda: False)
    store, logs = Store(tmp_path), []
    out, info = fr.update(store, {"2330": closes()}, log=logs.append)
    assert out == {"2330": None} and info["status"] == "missing" and "sktime" in info["message"]
    assert store.load(fr.CACHE_FILE, {})["codes"] == {}         # 沒存「算不出來」：裝好後下次就會算
    assert logs


def test_missing_sktime_still_uses_saved_ranges(tmp_path, monkeypatch):
    store = Store(tmp_path)
    fr.update(store, {"2330": closes()}, log=lambda *_: None, compute=FakeModel())
    monkeypatch.setattr(fr, "_sktime_ready", lambda: False)
    out, info = fr.update(store, {"2330": closes()}, log=lambda *_: None)
    assert out["2330"] is not None and info["status"] == "ok"   # 不用重算就不需要套件


def test_one_failing_stock_does_not_affect_others_and_is_not_retried_same_bar(tmp_path):
    store = Store(tmp_path)
    bad = closes(start=50)
    model = FakeModel(fail={float(bad.iloc[-1])})
    data = {"2330": closes(), "BAD": bad}
    out, info = fr.update(store, data, log=lambda *_: None, compute=model)
    assert out["BAD"] is None and out["2330"] is not None and info["status"] == "ok"
    assert "模型算失敗" in store.load(fr.CACHE_FILE, {})["codes"]["BAD"]["error"]
    fr.update(store, data, log=lambda *_: None, compute=model)
    assert len(model.calls) == 2                                 # 同一根 K 棒失敗過就不每 15 分鐘重試


def test_environment_errors_are_retried_next_run(tmp_path):
    """套件裝一半、import 失敗、模型超時：不記下來，下一次（環境好了）就會重算，不會整天都是「—」。"""
    store = Store(tmp_path)

    def broken(c):
        raise ImportError("No module named 'sktime.forecasting.ets'")
    out, info = fr.update(store, {"2330": closes()}, log=lambda *_: None, compute=broken)
    assert out["2330"] is None and info["status"] == "partial" and "2330" in info["message"]
    assert "2330" not in store.load(fr.CACHE_FILE, {})["codes"]
    model = FakeModel()
    out, info = fr.update(store, {"2330": closes()}, log=lambda *_: None, compute=model)
    assert out["2330"] is not None and len(model.calls) == 1 and info["status"] == "ok"


def test_a_stuck_fit_is_cut_off(tmp_path):
    import signal
    if not hasattr(signal, "setitimer"):
        pytest.skip("這個系統沒有鬧鐘訊號（Windows）")

    def stuck(c):
        time.sleep(5)
        return {"lower": 1.0, "upper": 2.0, "pred": 1.5}
    t = time.monotonic()
    out, info = fr.update(Store(tmp_path), {"X": closes(), "Y": closes(start=7)}, log=lambda *_: None,
                          compute=lambda c: stuck(c) if c.iloc[-1] > 100 else FakeModel()(c), fit_timeout=0.2)
    assert time.monotonic() - t < 2
    assert out["X"] is None and out["Y"] is not None and info["status"] == "partial"


@pytest.mark.parametrize("bad", [
    {"lower": float("nan"), "upper": 1.0, "pred": 1.0},
    {"lower": 5.0, "upper": 4.0, "pred": 4.5},
    {"lower": 1.0, "upper": float("inf"), "pred": 1.0},
    {"lower": "1", "upper": 2.0, "pred": 1.5},
])
def test_strange_numbers_are_rejected(tmp_path, bad):
    out, _ = fr.update(Store(tmp_path), {"X": closes()}, log=lambda *_: None, compute=lambda c: bad)
    assert out["X"] is None


def test_negative_lower_is_clamped_to_zero(tmp_path):
    out, _ = fr.update(Store(tmp_path), {"X": closes(start=1, step=0.01)}, log=lambda *_: None,
                       compute=lambda c: {"lower": -0.3, "upper": 2.0, "pred": 1.5})
    assert out["X"]["lower"] == 0.0


def test_short_or_missing_history_shows_dash_without_computing(tmp_path):
    model = FakeModel()
    out, _ = fr.update(Store(tmp_path), {"NEW": closes(n=10), "ERR": None}, log=lambda *_: None, compute=model)
    assert out == {"NEW": None, "ERR": None} and model.calls == []


def test_time_budget_leaves_the_rest_for_next_run(tmp_path):
    store, model = Store(tmp_path), FakeModel()
    ticks = iter([0, 0, 50, 200, 200, 200])                     # 第 3 檔開始已經超過 90 秒
    data = {c: closes(start=100 + i) for i, c in enumerate(["A", "B", "C"])}
    out, info = fr.update(store, data, log=lambda *_: None, compute=model, clock=lambda: next(ticks))
    assert out["A"] and out["B"] and out["C"] is None
    assert info["status"] == "partial" and "C" in info["message"]
    assert "C" not in store.load(fr.CACHE_FILE, {})["codes"]
    out, info = fr.update(store, data, log=lambda *_: None, compute=model)
    assert out["C"] is not None and info["status"] == "ok"


def test_for_watchlist_never_raises(tmp_path):
    out, info = fr.for_watchlist(Store(tmp_path), {"data": None}, ["2330"], TW_OPEN,
                                 lambda *a: "2026-10-08", log=lambda *_: None)
    assert out == {} and info["status"] == "error"


# ---------------------------------------------------------------- 接到雲端看盤
def _run(tmp_path, monkeypatch, now, model=None, ready=True, feed=None):
    monkeypatch.setattr(fr, "_sktime_ready", lambda: ready)
    if model is not None:
        monkeypatch.setattr(fr, "_compute", model)
    feed = feed or Feed()
    tmp_path.mkdir(parents=True, exist_ok=True)
    feed.data.setdefault("2330", [100.0 + i for i in range(40)])
    feed.data.setdefault("AAPL", [200.0 + i for i in range(40)])
    cfg = write_config(tmp_path / "c.toml", BASE)
    return run_once(tmp_path, cfg, feed, now)


def test_run_puts_range_on_each_stock(tmp_path, monkeypatch):
    model = FakeModel()
    data = _run(tmp_path, monkeypatch, TW_OPEN, model)
    rows = {w["code"]: w for w in data["watch"]}
    # 台股盤中：今天的 K 棒還沒收完，用到昨天（139）為止；美股休市：用最後一根（239）
    assert rows["2330"]["forecast_range"]["base_close"] == 138.0
    assert rows["AAPL"]["forecast_range"]["base_close"] == 239.0
    assert data["forecast"]["status"] == "ok"
    saved = json.loads((tmp_path / "site" / "data.json").read_text(encoding="utf-8"))
    assert saved["watch"][0]["forecast_range"] == rows["2330"]["forecast_range"]
    assert saved["forecast"]["horizon"] == 5


def test_run_without_sktime_still_works_and_shows_dash(tmp_path, monkeypatch):
    data = _run(tmp_path, monkeypatch, TW_OPEN, ready=False)
    assert all(w["forecast_range"] is None for w in data["watch"])
    assert data["forecast"]["status"] == "missing"
    assert data["watch"][0]["price"] is not None                # 其他照常


def test_range_does_not_change_signals_trades_or_alerts(tmp_path, monkeypatch):
    """只顯示：有沒有範圍，訊號、提醒、成交、帳戶都一模一樣。"""
    def strip(d):
        d = json.loads(json.dumps(d))
        d.pop("forecast")
        for w in d["watch"]:
            w.pop("forecast_range")
        return d

    def feed():
        f = Feed()
        f.data["AAPL"] = [200.0] * 30 + [190, 190, 190, 190, 185, 185, 185, 185, 185, 185, 260]
        return f
    with_range = _run(tmp_path / "a", monkeypatch, TW_NIGHT, FakeModel(), feed=feed())
    without = _run(tmp_path / "b", monkeypatch, TW_NIGHT, ready=False, feed=feed())
    assert with_range["trades"], "測試資料應該要有一筆成交"
    assert strip(with_range) == strip(without)


def test_run_survives_block_crash(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("壞掉")
    monkeypatch.setattr(fr, "update", boom)
    data = _run(tmp_path, monkeypatch, TW_OPEN, FakeModel())
    assert data["forecast"]["status"] == "error"
    assert all(w["forecast_range"] is None for w in data["watch"])


# ---------------------------------------------------------------- GitHub Actions
def test_workflow_installs_forecast_packages_optionally():
    yaml = pytest.importorskip("yaml")
    wf = yaml.safe_load((ROOT / ".github/workflows/board.yml").read_text(encoding="utf-8"))
    steps = wf["jobs"]["build"]["steps"]
    ids = [s.get("id") or s.get("name") or s.get("uses") for s in steps]
    dep = steps[ids.index("forecast_deps")]
    assert dep["continue-on-error"] is True and "requirements-forecast.txt" in dep["run"]
    assert "pip freeze" in dep["run"] and " -c " in dep["run"]   # 不能偷換看板在用的 pandas／numpy
    assert dep.get("timeout-minutes")
    assert ids.index("forecast_deps") < ids.index("monitor")
    py = next(s for s in steps if str(s.get("uses", "")).startswith("actions/setup-python"))
    assert "requirements-forecast.txt" in py["with"]["cache-dependency-path"]


# ---------------------------------------------------------------- 網頁
def _page_fn(name):
    html = (ROOT / "cloud_monitor/index.html").read_text(encoding="utf-8")
    m = re.search(rf"^function {name}\(.*?^}}$", html, re.S | re.M)
    assert m, name
    return m.group(0)


def test_page_shows_range_line(tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("沒有 node")
    js = tmp_path / "t.js"
    js.write_text("""
const el = (tag, attrs, text) => ({ tag, attrs, text });
""" + _page_fn("fmt") + "\n" + _page_fn("forecastLine") + """
let data = { forecast: { horizon: 5, level: 80, status: "ok", message: "" } };
const out = [
  forecastLine({ forecast_range: { lower: 1712.5, upper: 1890, pred: 1800, base_date: "2026-12-14", base_close: 1800 } }),
  forecastLine({ forecast_range: { lower: 2.3456, upper: 2.6, pred: 2.5, base_date: "2026-12-14", base_close: 2.5 } }),
  forecastLine({ forecast_range: { lower: 9.5, upper: 11.1, pred: 10.3, base_close: 10.3 } }),
  forecastLine({ forecast_range: null }),
];
data = { };
out.push(forecastLine({ forecast_range: null }));   // 舊的 data.json：沒有這一行
console.log(JSON.stringify(out));
""", encoding="utf-8")
    r = subprocess.run([node, str(js)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    big, small, ten, dash, old = json.loads(r.stdout)
    assert ten["text"] == "未來 5 天 80% 範圍 9.50～11.10"       # 小數位數看收盤價；沒有 base_date 也不會壞
    assert big["text"] == "未來 5 天 80% 範圍 1,712.50～1,890.00" and "12/14" in big["attrs"]["title"]
    assert small["text"] == "未來 5 天 80% 範圍 2.3456～2.6000"
    assert dash["text"] == "未來 5 天 80% 範圍 —"
    assert old is None


def test_page_script_syntax(tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("沒有 node")
    html = (ROOT / "cloud_monitor/index.html").read_text(encoding="utf-8")
    js = tmp_path / "page.js"
    js.write_text("\n".join(re.findall(r"<script>(.*?)</script>", html, re.S)), encoding="utf-8")
    r = subprocess.run([node, "--check", str(js)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


# ---------------------------------------------------------------- 真的用 sktime 算（沒裝就跳過）
def test_real_sktime_range_on_demo_like_prices(tmp_path):
    pytest.importorskip("sktime")
    pytest.importorskip("statsmodels")
    rng = np.random.default_rng(0)
    c = pd.Series(600 * np.exp(np.cumsum(rng.normal(0, 0.015, 245))),
                  index=pd.bdate_range(end="2026-12-14", periods=245))
    flat = pd.Series([50.0] * 60, index=pd.bdate_range(end="2026-12-14", periods=60))
    out, info = fr.update(Store(tmp_path), {"2330": c, "STOP": flat}, log=lambda *_: None)
    r = out["2330"]
    assert info["status"] == "ok" and out["STOP"] is None       # 停牌價格沒動：顯示「—」
    assert r["lower"] < float(c.iloc[-1]) < r["upper"]
    width = (r["upper"] - r["lower"]) / float(c.iloc[-1])
    assert 0.02 < width < 0.3 and math.isfinite(r["pred"])
