# 🌅 每天晨報：網路大事

每天早上 7:30 之後，把過去 24 小時台灣最多人搜的話題整理成 8 則，推到**晨報專用**的 Telegram 機器人。
每個星期日早上 9 點之後，再多送一則「一週大事」：把這 7 天的話題合起來排名，拿來找影片題材。

全部免費：資料來自 Google 熱搜公開的 RSS，不用任何付費 API，也不用 AI 摘要。

## 第一次設定（只要做一次）

1. 在 Telegram 點開新的晨報機器人，按 **Start**（沒按的話機器人不能主動傳給你）
2. 到這個倉庫的 **Settings → Secrets and variables → Actions → New repository secret**
3. Name 填 `NEWS_TELEGRAM_TOKEN`，Secret 貼上 BotFather 給的金鑰，按 **Add secret**

Chat ID 不用再設：一對一聊天時，同一個人對每個機器人的 Chat ID 都一樣，會沿用原本的 `TELEGRAM_CHAT_ID`。
（想送到別的地方，再加一個 `NEWS_TELEGRAM_CHAT_ID`。）

想馬上試：**Actions → 每天晨報 → Run workflow**，選 `daily` 或 `weekly`，會立刻送一則，不影響隔天的正式晨報。

## 改設定

都在 [`config.toml`](config.toml)：幾點送、每天幾則、運動最多幾則、不想看的字、可以放哪些媒體。

## 🧱 積木

| 積木 | 做什麼 |
| --- | --- |
| `blocks/collect_block.py` | 收集：約每 30 分鐘抓一次熱搜 |
| `blocks/store_block.py` | 存檔：每天的話題、送出過的晨報 |
| `blocks/brief_blocks.py` | 每天晨報、一週大事兩塊，互不相干，可以只留一塊 |
| `blocks/telegram_block.py` | 推播：用晨報自己的金鑰送出 |
| `core/kernel.py` | 微核心：積木在這裡註冊、用事件溝通，一塊壞掉不影響別塊 |
| `core/topics.py`、`clock.py`、`message.py` | 規則（純函式）：去垃圾、合併同一件事、排名、時間、排版 |

要加新來源：照 `collect_block.py` 再寫一塊，在 `run.py` 的清單加進去就好。

## 資料放哪裡

`news-data` 分支：`days/` 是每天的話題，`briefs/` 和 `weekly/` 是送出過的內容，之後找題材可以翻。
這個倉庫是公開的，所以裡面只放熱搜和新聞連結，不放金鑰和 Chat ID。

## 要知道的事

- **搜尋次數是剛紅起來時的數字**。Google 的 RSS 一次只給最新 10 個，話題被擠下去之後就看不到後來又漲多少。
- **只有熱搜字、沒有台灣媒體報導的話題不會放**，不然看不出在紅什麼。
- **只放名單上的媒體連結**。熱搜裡偶爾混進假直播網站，所以不在名單上的一律不放。
- 沒有 PTT 和 Dcard：PTT 不開放程式讀，Dcard 沒有找到可以用的公開來源。
- 時間跟著「更新雲端看板」走（cron-job.org 每 15 分鐘叫醒一次）。那邊停掉的話會改用 GitHub 的排程，可能晚好幾個小時；
  超過中午 12 點就不補送。
