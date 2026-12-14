"""預測區間積木（common/forecast.py）。

沒裝 sktime 的電腦：只跑「沒裝也要正常」的測試，其他自動略過。
"""
import numpy as np
import pandas as pd
import pytest

from common import forecast, strategies as strat
from common.market import demo_history
from stock_backtest import backtest as cli
from stock_backtest.engine import compare, run_backtest

needs_sktime = pytest.mark.skipif(not forecast.available(), reason="沒有安裝 sktime")


def walk(n=300, seed=0, start=100.0):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2024-01-01", periods=n)
    return pd.Series(start * np.exp(np.cumsum(rng.normal(0, 0.015, n))), index=idx)


# ---------- 沒裝 sktime 也要成立 ----------

def test_eight_strategies_unchanged_and_forecast_is_extra():
    # 雲端看盤、電腦看盤用的清單不變，forecast 只在額外清單
    assert "forecast" not in strat.STRATEGIES
    assert strat.OPTIONAL_KEYS == ("forecast",)
    assert strat.get_any("FORECAST") is forecast.STRATEGY


def test_missing_sktime_gives_install_hint(monkeypatch):
    monkeypatch.setattr(forecast, "available", lambda: False)
    with pytest.raises(RuntimeError, match="requirements-forecast.txt"):
        forecast.forecast_range(walk())


def test_cli_without_sktime_prints_hint(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(forecast, "available", lambda: False)
    monkeypatch.setattr(cli, "OUT_DIR", tmp_path)
    assert cli.main(["2330", "--demo", "--compare", "--with-forecast", "--no-plot"]) == 1
    assert "requirements-forecast.txt" in capsys.readouterr().out
    assert cli.main(["2330", "--demo", "-s", "forecast", "--no-plot"]) == 1


def test_compare_without_extra_still_eight():
    results = compare(demo_history("2330.TW", 500))
    assert len(results) == len(strat.STRATEGIES)


@pytest.mark.parametrize("kwargs, msg", [
    ({"level": 0}, "level"), ({"level": 100}, "level"),
    ({"horizon": 0}, "horizon"), ({"window": 10}, "window"),
])
def test_bad_arguments(kwargs, msg):
    with pytest.raises(ValueError, match=msg):
        forecast.forecast_range(walk(), **kwargs)


def test_too_little_or_bad_data():
    with pytest.raises(ValueError, match="至少需要 30 天"):
        forecast.forecast_range(walk(20))
    s = walk(100)
    s.iloc[5] = 0
    with pytest.raises(ValueError, match="0 或負數"):
        forecast.forecast_range(s)


# ---------- 有裝 sktime 才跑 ----------

@needs_sktime
def test_forecast_range_shape_and_order():
    fc = forecast.forecast_range(walk(), horizon=5, level=80)
    assert list(fc.index) == [1, 2, 3, 4, 5]
    assert list(fc.columns) == ["pred", "lower", "upper"]
    assert (fc["lower"] < fc["pred"]).all() and (fc["pred"] < fc["upper"]).all()
    # 越遠的日子越不確定，區間越寬
    width = fc["upper"] - fc["lower"]
    assert width.is_monotonic_increasing


@needs_sktime
def test_wider_level_gives_wider_range():
    s = walk()
    w80 = forecast.forecast_range(s, level=80).eval("upper - lower")
    w95 = forecast.forecast_range(s, level=95).eval("upper - lower")
    assert (w95 > w80).all()


@needs_sktime
def test_forecast_ignores_missing_values():
    s = walk()
    s.iloc[[10, 50]] = np.nan
    fc = forecast.forecast_range(s, horizon=3)
    assert fc.notna().all().all()


@needs_sktime
def test_rolling_bands_do_not_peek_into_future():
    s = walk(200)
    a = forecast.rolling_bands(s, window=60, refit=5)
    changed = s.copy()
    changed.iloc[150:] *= 3          # 改掉後面的價格
    b = forecast.rolling_bands(changed, window=60, refit=5)
    # 第 150 天（含）以前的區間只用得到 150 天以前的資料，必須一模一樣
    pd.testing.assert_frame_equal(a.iloc[:151], b.iloc[:151])
    assert a.iloc[:60].isna().all().all()            # 資料還不夠 window 天：空值
    assert a.iloc[60:].notna().all().all()
    assert not a.iloc[151:].equals(b.iloc[151:])


@needs_sktime
def test_forecast_strategy_backtests_on_demo():
    df = demo_history("2454.TW", 500)
    res = run_backtest(df, "forecast", {"window": 120, "refit": 10}, stop_loss_pct=8)
    assert (res.data["equity"] > 0).all()
    sig = res.output.signal
    lower, upper = res.output.overlays["Lower"], res.output.overlays["Upper"]
    assert (df["Close"][sig == 1] < lower[sig == 1]).all()
    assert (df["Close"][sig == -1] > upper[sig == -1]).all()


@needs_sktime
def test_compare_with_forecast_adds_ninth(monkeypatch, capsys, tmp_path):
    results = compare(demo_history("2330.TW", 400), extra=("forecast",))
    assert len(results) == len(strat.STRATEGIES) + 1
    assert "forecast" in {r.strategy.key for r in results}
    monkeypatch.setattr(cli, "OUT_DIR", tmp_path)
    assert cli.main(["2330", "--demo", "--period", "2y", "--compare", "--with-forecast", "--no-plot"]) == 0
    assert "預測區間" in capsys.readouterr().out


# ---------- 小修除錯補的測試 ----------

def test_monitor_side_cannot_pick_forecast():
    # 看盤（雲端、電腦）用 strat.get，選不到額外策略
    with pytest.raises(ValueError):
        strat.get("forecast")
    assert strat.get_any("forecast") is forecast.STRATEGY
    assert strat.get_any("ma") is strat.STRATEGIES["ma"]
    with pytest.raises(ValueError, match="forecast"):
        strat.get_any("nope")


def test_cloud_config_rejects_forecast(tmp_path):
    from cloud_monitor.config import load_config
    p = tmp_path / "config.toml"
    p.write_text('watchlist = ["2330"]\n[settings]\nstrategies = ["ma", "forecast"]\n'
                 '[strategy_params]\nforecast = { window = 60 }\n', encoding="utf-8")
    cfg, warnings = load_config(p)
    assert cfg["settings"]["strategies"] == ["ma"]
    assert any("forecast" in w for w in warnings)


@pytest.mark.parametrize("kwargs, msg", [
    ({"level": 0.8}, "不是 0.8"), ({"window": 60.5}, "整數"), ({"horizon": 2.5}, "整數"),
])
def test_fractional_or_ratio_arguments(kwargs, msg):
    with pytest.raises(ValueError, match=msg):
        forecast.forecast_range(walk(), **kwargs)


def test_rolling_refit_must_be_integer():
    with pytest.raises(ValueError, match="整數"):
        forecast.rolling_bands(walk(), window=60, refit=2.7)


@needs_sktime
def test_flat_prices_do_not_crash_backtest():
    df = demo_history("2454.TW", 300).copy()
    df.loc[df.index[100:140], ["Open", "High", "Low", "Close"]] = 500.0
    res = run_backtest(df, "forecast", {"window": 30, "refit": 5})
    lower = res.output.overlays["Lower"]
    assert lower.iloc[135:140].isna().all()          # 停牌那段沒有區間
    assert lower.iloc[-20:].notna().all()            # 之後恢復
    with pytest.raises(ValueError, match="沒變"):
        forecast.forecast_range(pd.Series([10.0] * 60))


@needs_sktime
def test_compare_tells_when_forecast_dropped(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(cli, "OUT_DIR", tmp_path)
    assert cli.main(["2330", "--demo", "--period", "6mo", "--compare", "--with-forecast", "--no-plot"]) == 0
    assert "預測區間沒有列入比較" in capsys.readouterr().out
