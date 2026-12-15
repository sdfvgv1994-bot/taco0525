"""雲端看盤的「未來 5 天可能範圍」積木：每檔自選股多顯示一行「未來 5 天、80% 機率大概落在哪個價格範圍」。

只負責「顯示」：不產生買賣訊號、不影響自動交易、不推播。算法在 common/forecast.py（PR #18 的預測積木），
這裡只決定「什麼時候算、算哪一段資料、結果存哪裡」。

為什麼這樣設計：
- 只用「已經收盤的日 K」：盤中那根 K 棒每 15 分鐘都在變，拿它來算範圍會一直跳；
  所以今天的市場還沒收盤（包括開盤前的試撮、加密貨幣這種不收盤的），就先拿掉今天那一根，
  用到上一個收盤為止的資料算。
- 每檔每個交易日只算一次：結果存在 monitor-data 分支的 forecast.json，
  最後一根收盤 K 棒（日期＋收盤價）沒變就直接沿用，不重算。一天 96 次更新，只有新收盤後那一次要算。
- 出錯就顯示「—」：沒裝預測套件（sktime）、資料太少、停牌價格沒動、模型算失敗……
  都只讓這一欄變成「—」，看盤的其他部分照常。
- 有時間上限：一次最多算 TIME_BUDGET 秒、每檔最多 FIT_TIMEOUT 秒，算不完的下一次（15 分鐘後）再算，
  不會拖垮整個看板。
- 只有「這段資料本身算不出來」（停牌價格沒動、數字怪）才記下來、這根 K 棒不再重試；
  套件壞掉、超時這類「環境問題」不記，下一次會再試。
"""
from __future__ import annotations

import math
import signal
import threading
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd

HORIZON = 5          # 預測幾個交易日
LEVEL = 80           # 區間機率（%）：大約 80% 的機率落在 下緣～上緣 之間
WINDOW = 250         # 用最近幾天的收盤價來估（雲端抓的是一年資料，大約 245 天，全部都用）
MIN_BARS = 30        # 少於這麼多天就不算（common/forecast.py 的下限）
TIME_BUDGET = 90     # 一次最多花幾秒算；超過的留到下一次
FIT_TIMEOUT = 30     # 一檔最多算幾秒（正常不到 1 秒；萬一模型卡住才會用到）
CACHE_FILE = "forecast.json"
VERSION = 1          # 改了算法或參數就加 1，舊的存檔會作廢、全部重算


def info(status: str = "ok", message: str = "") -> dict:
    """給網頁的說明：預測幾天、幾 % 區間、這次的狀態。"""
    return {"horizon": HORIZON, "level": LEVEL, "status": status, "message": message}


def day_finished(code: str, now: datetime) -> bool:
    """這檔所屬市場「今天」收盤了沒（now 是台北時間、不帶時區）。
    開盤前（台股 8:30～9:00 試撮時已經有今天的報價）、盤中都算還沒收；
    加密貨幣這種不收盤的永遠算還沒收；不知道是哪個市場的，當作已經收盤（K 棒都用）。"""
    from cloud_monitor.exchange import exchange_of
    from world_market.markets import EXCHANGES
    ex = exchange_of(code)
    if ex is None:
        return True
    e = EXCHANGES[ex]
    if e.always or not e.sessions:
        return False
    local = now.replace(tzinfo=ZoneInfo("Asia/Taipei")).astimezone(ZoneInfo(e.tz))
    return local.time() >= max(b for _, b in e.sessions)


def complete_closes(df: pd.DataFrame, today: str | None, finished: bool) -> pd.Series:
    """只留已經收盤的日 K 收盤價。最後一根是今天、今天的市場又還沒收盤，就拿掉那一根。"""
    c = df["Close"].dropna().astype(float)
    if not finished and today and len(c) and f"{c.index[-1]:%Y-%m-%d}" >= today:
        c = c.iloc[:-1]
    return c


def closes_from_fetched(data: dict, codes, now, session_date, finished=day_finished) -> dict:
    """從看盤這次抓到的資料（fetch_all 的 data）取出每檔的收盤價。抓失敗的那檔是 None。"""
    out = {}
    for code in codes:
        got = data.get(code)
        if got is None or isinstance(got, Exception):
            out[code] = None
            continue
        try:
            _, df, _ = got
            out[code] = complete_closes(df, session_date(code, now), finished(code, now))
        except Exception:  # noqa: BLE001 - 一檔格式怪怪的不影響其他檔
            out[code] = None
    return out


def _key(c: pd.Series) -> str:
    """這段資料的「身分證」：最後一根收盤 K 棒的日期＋收盤價。一樣就代表不用重算。"""
    return f"{c.index[-1]:%Y-%m-%d}|{float(c.iloc[-1]):.8g}"


def _compute(c: pd.Series) -> dict:
    """真的去算：用 common/forecast.py，取第 HORIZON 天那一列的區間。"""
    from common import forecast
    fc = forecast.forecast_range(c, horizon=HORIZON, level=LEVEL, window=WINDOW)
    last = fc.iloc[-1]
    return {"lower": float(last["lower"]), "upper": float(last["upper"]), "pred": float(last["pred"])}


def _clean(r, base: pd.Series) -> dict:
    """檢查算出來的數字合理才用：都是有限數字、下緣不大於上緣。股價不會是負的，下緣最低到 0。"""
    vals = [r.get(k) for k in ("lower", "upper", "pred")]
    if not all(isinstance(v, (int, float)) and math.isfinite(v) for v in vals):
        raise ValueError("算出來的範圍不是正常數字")
    lower, upper, pred = vals
    if lower > upper:
        raise ValueError("算出來的下緣比上緣高")
    nd = 4 if base.iloc[-1] < 10 else 2
    return {"lower": round(max(lower, 0.0), nd), "upper": round(upper, nd), "pred": round(pred, nd),
            "base_date": f"{base.index[-1]:%Y-%m-%d}", "base_close": float(base.iloc[-1])}


class FitTimeout(Exception):
    """一檔算太久（模型卡住）。"""


def _with_timeout(fn, arg, seconds: float):
    """在 Linux 主執行緒（GitHub Actions 就是）用鬧鐘訊號限制時間；其他情況（Windows、測試的子執行緒）就不限制。"""
    if not seconds or not hasattr(signal, "setitimer") or threading.current_thread() is not threading.main_thread():
        return fn(arg)

    def ring(*_):
        raise FitTimeout(f"算超過 {seconds:g} 秒，先跳過")
    old = signal.signal(signal.SIGALRM, ring)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        return fn(arg)
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, old)


def _sktime_ready() -> bool:
    try:
        from common import forecast
        return forecast.available()
    except Exception:  # noqa: BLE001
        return False


def update(store, closes: dict, log=print, compute=None, clock=time.monotonic,
           budget: float = TIME_BUDGET, fit_timeout: float = FIT_TIMEOUT) -> tuple[dict, dict]:
    """算（或從存檔沿用）每檔的範圍。

    closes：代號 → 已收盤的收盤價 Series（抓不到是 None）。
    compute：測試用，換掉真正的預測函式；不給就用 sktime（沒裝就全部「—」）。
    回傳 (代號 → 範圍 dict 或 None, 給網頁的說明 info)。
    """
    saved = store.load(CACHE_FILE, {})
    if not isinstance(saved, dict) or saved.get("v") != VERSION or not isinstance(saved.get("codes"), dict):
        saved = {"v": VERSION, "codes": {}}
    cache = saved["codes"]
    out, todo = {}, []
    for code, c in closes.items():
        if c is None or len(c) < MIN_BARS:
            out[code] = None
            continue
        key = _key(c)
        hit = cache.get(code)
        if isinstance(hit, dict) and hit.get("key") == key:
            out[code] = hit.get("range")
        else:
            todo.append((code, c, key))

    status, message = "ok", ""
    if todo and compute is None:
        if _sktime_ready():
            compute = _compute
        else:
            # 沒裝套件：這幾檔先顯示「—」，不存檔，裝好之後的下一次就會算
            for code, _, _ in todo:
                out[code] = None
            todo = []
            status, message = "missing", "預測套件（sktime）這次沒裝好，範圍先顯示「—」"
            log(f"  ⚠ 未來 {HORIZON} 天範圍：{message}")

    start, late, retry = clock(), [], []
    for code, c, key in todo:
        if clock() - start > budget:
            out[code] = None          # 時間到了：不存檔，下一次再算
            late.append(code)
            continue
        try:
            r = _clean(_with_timeout(compute, c, fit_timeout), c)
        except ValueError as e:       # 這段資料本身算不出來（停牌價格沒動、數字怪）：記下來，這根 K 棒不再重試
            out[code] = None
            cache[code] = {"key": key, "range": None, "error": str(e)[:200]}
            log(f"  ⚠ {code} 未來 {HORIZON} 天範圍算不出來：{str(e)[:200]}")
            continue
        except Exception as e:  # noqa: BLE001 - 套件壞掉、超時等環境問題：不記，下一次再試
            out[code] = None
            retry.append(code)
            log(f"  ⚠ {code} 未來 {HORIZON} 天範圍這次失敗，下次再試：{type(e).__name__}: {str(e)[:200]}")
            continue
        cache[code] = {"key": key, "range": r}
        out[code] = r
    if late or retry:
        parts = ([f"{'、'.join(retry)} 這次算失敗"] if retry else []) + \
                ([f"時間不夠，{'、'.join(late)} 還沒算"] if late else [])
        status, message = "partial", "；".join(parts) + "，下次更新再算"
        log(f"  ・未來 {HORIZON} 天範圍：{message}")

    saved["codes"] = {k: v for k, v in cache.items() if k in closes}   # 已經移出自選股的不留
    store.save(CACHE_FILE, saved)
    return out, info(status, message)


def for_watchlist(store, fetched: dict, codes, now, session_date, log=print,
                  compute=None, finished=day_finished) -> tuple[dict, dict]:
    """看盤（run.py）呼叫的入口：任何意外都吞下來，回傳空的結果，網頁那一欄顯示「—」。"""
    try:
        closes = closes_from_fetched(fetched.get("data", {}), list(codes), now, session_date, finished)
        return update(store, closes, log=log, compute=compute)
    except Exception as e:  # noqa: BLE001 - 預測只是顯示用，壞了也不能影響看盤
        log(f"  ⚠ 未來 {HORIZON} 天範圍這次處理失敗：{e}")
        return {}, info("error", f"這次處理失敗：{str(e)[:200]}")
