# 策略回測工具

Windows：雙擊 `stock_backtest\啟動回測.bat`，照問題輸入代號、選策略（選最後一項「全部比較」會把所有策略排名次），圖表存在 `stock_backtest\output`。

```bash
python stock_backtest/backtest.py 2330                          # 均線交叉 MA5/MA20、近 2 年
python stock_backtest/backtest.py 2330 -s macd                  # 換成 MACD
python stock_backtest/backtest.py 2330 -s rsi -p low=25 -p high=75
python stock_backtest/backtest.py 2330 --compare                # 8 種策略一起比，排名次
python stock_backtest/backtest.py 2330 --compare --with-forecast  # 加上「預測區間」一起比（要先裝 sktime）
python stock_backtest/backtest.py --list                        # 列出所有策略與預設參數
python stock_backtest/backtest.py AAPL -s kd --stop-loss 8 --trailing 12
python stock_backtest/backtest.py                               # 互動模式，一題一題問
python stock_backtest/backtest.py 2330 --demo                   # 示範資料，不連網
```

## 策略（`-s 代號`，`-p 名稱=值` 調參數）

| 代號 | 策略 | 買進 | 賣出 | 預設參數 |
| --- | --- | --- | --- | --- |
| `ma` | 均線交叉 | 短均線往上穿過長均線 | 往下穿過 | short=5 long=20（也可用 `--short` `--long`） |
| `macd` | MACD | DIF 往上穿過訊號線 | 往下穿過 | fast=12 slow=26 signal=9 |
| `rsi` | RSI 超買超賣 | RSI 從 low 以下回升 | RSI 衝上 high | n=14 low=30 high=70 |
| `kd` | KD 指標 | D < low 時 K 往上穿過 D | D > high 時 K 往下穿過 D | n=9 low=30 high=70 |
| `bbands` | 布林通道 | 收盤跌破下軌後收回 | 收盤突破上軌 | n=20 k=2 |
| `breakout` | 突破新高（海龜） | 收盤創 entry 日新高 | 收盤跌破 exit 日新低 | entry=20 exit=10 |
| `smc` | SMC 市場結構 | 空頭時收盤突破前波高點（結構轉多 CHoCH） | 多頭時收盤跌破前波低點（結構轉空） | swing=5 |
| `orderflow` | 訂單流（日 K 估算） | 累積量差（CVD）快線上穿慢線 | 快線下穿慢線 | fast=5 slow=20 |

- 趨勢型：`ma`、`macd`、`breakout`、`smc`；抄底 / 反轉型：`rsi`、`kd`、`bbands`；量能型：`orderflow`。
- `smc` 的擺動高低點 = 前後各 swing 根 K 棒裡最高 / 最低的，要等右邊 swing 根走完才確認，不會偷看未來。
- `orderflow` 不是真正的逐筆訂單流（需要內外盤成交資料）：用每根 K 棒收在高低區間的位置 × 成交量估算買賣量差，
  沒有成交量的代號（部分指數）不能用。
  反轉型策略遇到長期下跌容易被套，建議搭配停損。
- KD 用台灣常見算法（RSV 9 日、1/3 平滑）。低高檔預設 30/70，想更嚴格可用 `-p low=20 -p high=80`。

## 額外策略：預測區間 `forecast`（要另外安裝）

用 sktime 的 AutoETS（指數平滑）每 `refit` 天重算一次，預估接下來幾天的價格區間；
收盤**跌破區間下緣買**、**漲破上緣賣**。積木在 [`common/forecast.py`](../common/forecast.py)。

```bash
pip install -r requirements-forecast.txt                                  # 只要裝一次，約 500 MB
python stock_backtest/backtest.py 2801 --compare --with-forecast --period 5y   # 和 8 種策略一起比
python stock_backtest/backtest.py 2801 -s forecast -p level=90            # 單獨跑、區間改 90%
```

| 參數 | 預設 | 意思 |
| --- | --- | --- |
| `window` | 250 | 每次用最近幾天的收盤價來算（250 ≈ 一年） |
| `refit` | 5 | 幾天重算一次（也就是一次預測幾天） |
| `level` | 80 | 區間的機率 %，越大區間越寬、訊號越少 |

- 前 `window` 天資料不夠算，不會交易，所以期間建議用 `--period 5y`。
- **不保證賺錢**：股價很接近隨機漫步，預估價通常就跟「明天＝今天」差不多；有用的是區間（最近的正常波動範圍）。
  這個策略本質上是「跌太多就買、漲太多就賣」的反轉型，跟布林通道類似，遇到長期下跌一樣容易被套。
- 不在 `requirements.txt` 裡，自動更新不會自己安裝；沒裝時跑它會提示安裝指令，其他策略照常。
- 只給回測用，雲端看盤和電腦看盤的策略清單不會出現它。

## 共同規則
- 出現買進訊號時全部資金買進，出現賣出訊號時全部賣出（以收盤價成交）
- **固定停損** `--stop-loss X`：收盤價比買價跌超過 X% 就賣
- **移動停損** `--trailing X`：收盤價從買進後的最高點回落超過 X% 就賣
- 停損出場後要等下一次買進訊號才會再買
- 成本：手續費 0.1425%（買賣都收），賣出台股收證交稅 0.3%
- 會和「第一天全部買進、一路持有」比較總報酬、年化報酬、最大回撤、持股時間

## 輸出
- 終端機：績效對照表＋每筆交易明細（`--compare` 則是所有策略的排名表）
- 圖表存在 `stock_backtest/output/`
  - 單一策略：價格與指標線、買賣點（綠▲ 買進、紅▼ 訊號賣出、**紫▼ 固定停損**、**青▼ 移動停損**）、
    MACD / RSI / KD 會另外畫在副圖，最下面是資產曲線
  - `--compare`：所有策略的資產曲線疊在一起，和買進持有比較
