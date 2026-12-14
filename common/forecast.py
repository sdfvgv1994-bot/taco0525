"""預測區間積木：用 sktime 的 AutoETS（指數平滑）算「未來幾天價格大概落在哪個範圍」。

只做一件事：給一段收盤價，回傳未來 N 天的預估價和區間（例如 80% 的機率落在 lower～upper 之間）。
回測、看盤要用都呼叫這裡，其他積木不用改。

⚠ 先講清楚它能做什麼、不能做什麼：
    股價很接近「隨機漫步」，模型算出來的預估價通常跟「明天＝今天」差不多，不能拿來猜漲跌。
    真正有用的是「區間」：它根據最近的波動告訴你，接下來幾天正常會在多大的範圍裡晃。
    可以拿來當設上下限提醒的參考；跑出區間外，代表這幾天的波動比平常大。

需要另外安裝（不在 requirements.txt 裡，自動更新不會自己裝，約 500 MB）：
    pip install -r requirements-forecast.txt
沒裝的話，呼叫這裡會拿到一個說明怎麼安裝的錯誤訊息，其他功能照常。
"""
from __future__ import annotations

import warnings

import pandas as pd

from .strategies import Output, Strategy

INSTALL_HINT = "預測積木需要 sktime：請執行 pip install -r requirements-forecast.txt"


def available() -> bool:
    """有沒有裝 sktime 和 statsmodels（AutoETS 要用）。"""
    try:
        import sktime  # noqa: F401
        import statsmodels  # noqa: F401
    except ImportError:
        return False
    return True


def _model():
    if not available():
        raise RuntimeError(INSTALL_HINT)
    from sktime.forecasting.ets import AutoETS
    # auto=True：自己挑最合適的指數平滑模型（有沒有趨勢、有沒有阻尼）。
    # additive_only=True：只用「加法誤差」的模型，區間有公式可以直接算，結果固定、速度快；
    # 乘法誤差的模型要靠亂數模擬算區間，每次跑結果不一樣，而且 statsmodels 0.15 這條路有 bug 會出錯。
    return AutoETS(auto=True, additive_only=True, n_jobs=1)


class FlatPriceError(ValueError):
    """這段期間價格完全沒動（例如停牌），模型沒辦法估波動。"""


def _fit_predict(values: pd.Series, horizon: int, level: float) -> pd.DataFrame:
    """用 values 這一段資料訓練，回傳未來 1～horizon 天的 pred / lower / upper（索引 1..horizon）。"""
    y = pd.Series(values.astype(float).to_numpy())   # sktime 用 0,1,2… 的整數索引最單純，不用管假日
    if y.nunique() <= 1:
        raise FlatPriceError("這段期間收盤價完全沒變（可能停牌），沒辦法估計波動範圍")
    f = _model()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")              # statsmodels 收斂警告很吵，不影響結果
        try:
            f.fit(y)
        except ValueError as e:
            if "aic" not in str(e).lower():
                raise
            raise FlatPriceError("這段期間價格幾乎沒動，模型算不出波動範圍") from e
        fh = list(range(1, int(horizon) + 1))
        pred = f.predict(fh=fh)
        pi = f.predict_interval(fh=fh, coverage=level / 100)
    out = pd.DataFrame({
        "pred": pred.to_numpy(),
        "lower": pi.iloc[:, 0].to_numpy(),
        "upper": pi.iloc[:, 1].to_numpy(),
    }, index=pd.RangeIndex(1, int(horizon) + 1, name="days_ahead"))
    return out


def _check(close: pd.Series, window: int, horizon: int, level: float) -> pd.Series:
    if not 1 <= level < 100:
        raise ValueError("level 是區間的機率，用百分比寫，介於 1 和 100 之間，例如 80（不是 0.8）")
    for name, v in (("horizon", horizon), ("window", window)):
        if float(v) != int(v):
            raise ValueError(f"{name} 是天數，要寫整數，收到 {v:g}")
    if int(horizon) < 1:
        raise ValueError("horizon（預測幾天）至少要 1")
    if int(window) < 30:
        raise ValueError("window（用幾天資料來算）至少要 30 天")
    c = close.dropna()
    if (c <= 0).any():
        raise ValueError("收盤價有 0 或負數，不能預測")
    if len(c) < 30:
        raise ValueError(f"資料只有 {len(c)} 天，預測至少需要 30 天")
    return c


def forecast_range(close: pd.Series, horizon: int = 5, level: float = 80,
                   window: int = 250) -> pd.DataFrame:
    """用最近 window 天的收盤價，預測未來 horizon 天。

    回傳 DataFrame，一列一天（索引 1 = 下一個交易日），欄位：
        pred   預估價（通常很接近最後一天的收盤價）
        lower  區間下緣
        upper  區間上緣（level=80 代表大約 80% 的機率落在 lower～upper 之間）
    """
    c = _check(close, window, horizon, level)
    return _fit_predict(c.iloc[-int(window):], int(horizon), float(level))


def rolling_bands(close: pd.Series, window: int = 250, refit: int = 5,
                  level: float = 80) -> pd.DataFrame:
    """回測用：一路往前走，每 refit 天用「當天以前」的資料重算一次，預測接下來 refit 天的區間。

    不偷看未來：第 i 天的區間只用到第 i 天之前的收盤價。
    前面資料還不夠 window 天的部分是空值（NaN）。
    回傳和 close 同索引的 DataFrame：pred / lower / upper。
    """
    if float(refit) != int(refit):
        raise ValueError(f"refit 是天數，要寫整數，收到 {refit:g}")
    window, refit = int(window), int(refit)
    if refit < 1:
        raise ValueError("refit（幾天重算一次）至少要 1")
    c = _check(close, window, refit, level)
    out = pd.DataFrame(index=c.index, columns=["pred", "lower", "upper"], dtype=float)
    # start = 用 [start-window, start) 這段資料，預測 start, start+1, … start+refit-1
    for start in range(window, len(c), refit):
        try:
            fc = _fit_predict(c.iloc[start - window:start], refit, float(level))
        except FlatPriceError:
            continue          # 這段價格沒動（停牌等）：這幾天沒有區間，不出訊號
        end = min(start + refit, len(c))
        out.iloc[start:end] = fc.iloc[: end - start].to_numpy()
    return out.reindex(close.index)


def _forecast_strategy(df, window, refit, level):
    c = df["Close"].astype(float)
    bands = rolling_bands(c, window, refit, level)
    sig = pd.Series(0, index=df.index)
    sig[c < bands["lower"]] = 1    # 跌出預估區間下緣：比平常波動跌得多，賭它彈回來
    sig[c > bands["upper"]] = -1   # 漲出預估區間上緣：比平常波動漲得多，先賣
    return Output(sig, overlays={"Forecast": bands["pred"], "Lower": bands["lower"],
                                 "Upper": bands["upper"]},
                  buy_reason=f"跌破預估區間下緣（{level:g}%）",
                  sell_reason=f"漲破預估區間上緣（{level:g}%）")


# 第 9 種策略，只給回測用（雲端看盤、電腦看盤的策略清單不包含它）
STRATEGY = Strategy(
    "forecast", "預測區間",
    "AutoETS 預估未來幾天的價格區間，收盤跌破區間下緣買、漲破上緣賣（需要另外安裝 sktime）",
    {"window": 250, "refit": 5, "level": 80}, _forecast_strategy,
    lambda p: p["window"] + 1)
