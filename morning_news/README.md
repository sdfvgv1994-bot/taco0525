# 🌅 每天晨報：網路大事

每天早上 7:30 之後，把最多人搜的話題推到**晨報專用**的 Telegram 機器人，附新聞連結。不放政治。

| 什麼時候 | 放什麼 |
| --- | --- |
| 星期一到五 | 台灣 10 則（過去 24 小時；星期一會往回看到星期五） |
| 星期六、日 | 海外 10 則：日本 5、美國 5，標題翻成中文。從最近 7 天裡挑，星期日不重複星期六放過的 |
| 星期日 9 點多 | 再多一則「一週大事」：台灣 6、日本 2、美國 2，找影片題材用 |

全部免費：話題來自 Google 熱搜公開的 RSS，翻譯用 Google Gemini 的免費額度。

## 第一次設定（只要做一次）

1. 在 Telegram 點開新的晨報機器人，按 **Start**（沒按的話機器人不能主動傳給你）
2. 到這個倉庫的 **Settings → Secrets and variables → Actions → New repository secret**，加兩個：

| Name | Secret 貼什麼 | 沒加會怎樣 |
| --- | --- | --- |
| `NEWS_TELEGRAM_TOKEN` | BotFather 給的金鑰 | 只收資料，不送訊息 |
| `GEMINI_API_KEY` | Google AI Studio 的 API 金鑰 | 海外標題放日文、英文原文 |

Chat ID 不用再設：一對一聊天時，同一個人對每個機器人的 Chat ID 都一樣，會沿用原本的 `TELEGRAM_CHAT_ID`。
（想送到別的地方，再加一個 `NEWS_TELEGRAM_CHAT_ID`。）

想馬上試：**Actions → 每天晨報 → Run workflow**，選 `daily` 或 `weekly`，會立刻送一則，不影響正式的晨報。

## 改設定

都在 [`config.toml`](config.toml)：

- **幾點送**：`[time]`
- **每天哪裡放幾則**：`[count]`，例如 `weekday = { TW = 10 }`
- **要不要放政治**：`[filter] politics`，改成 `true` 就會放
- **不想看的字**：`[filter] skip`
- **可以放哪些媒體**：`[country.TW.media]` 這幾段

## 🧱 積木

| 積木 | 做什麼 |
| --- | --- |
| `blocks/collect_block.py` | 收集：約每 30 分鐘抓一次台灣、日本、美國的熱搜（平日也收海外的，週末才能從整個星期裡挑） |
| `blocks/store_block.py` | 存檔：每天的話題、送出過的晨報 |
| `blocks/ai_block.py` | AI 幫手：翻譯海外標題，再檢查一次政治和重複。壞掉時晨報照送 |
| `blocks/brief_blocks.py` | 每天晨報、一週大事兩塊，互不相干，可以只留一塊 |
| `blocks/telegram_block.py` | 推播：用晨報自己的金鑰送出 |
| `core/cost.py` | 規則：把翻譯用量換算成錢 |
| `core/kernel.py` | 微核心：積木在這裡註冊、用事件溝通，一塊壞掉不影響別塊 |
| `core/topics.py`、`politics.py`、`clock.py`、`message.py` | 規則（純函式）：去垃圾、合併同一件事、排名、政治判斷、時間、排版 |

要加新國家：在 `config.toml` 加一段 `[country.KR]`（國碼）和它的媒體名單，再寫進 `[count]` 就好。

## 資料放哪裡

`news-data` 分支：`days/` 是每天的話題，`briefs/` 和 `weekly/` 是送出過的內容，之後找題材可以翻；`usage.json` 是翻譯用量。
這個倉庫是公開的，所以裡面只放熱搜和新聞連結，不放金鑰和 Chat ID。

## 怎麼判斷政治

一則新聞標題算政治，是因為：媒體把它放在政治版，或有政黨、選舉、議員、總統、政治人物這類字，
或有「市長、部長、政府」這類字而且不是在講停班停課、津貼、減稅。一個話題有一半以上的標題算政治就拿掉，由下一個遞補。
有設 Gemini 金鑰時，會再讓它看一次標題。

- **會漏掉的**：標題只有人名、沒寫黨派或職稱，而且媒體沒分在政治版（例如地方政治人物的私事）
- **會誤刪的**：標題剛好有那些字的非政治話題（例如總統去探視災區的意外事故、影集《Mayor of Kingstown》）

詞庫在 `core/politics.py`，看到漏的或誤刪的，加一個字就好。

## 翻譯用了多少、要不要錢

每次請 Gemini 翻譯，都會把 Google 回報的 token 數記在 `news-data` 分支的 `usage.json`。
星期日的一週大事最後有一行：這週幾次、多少 token、照付費價估計多少美元。

- **這是估計，不是帳單**。金鑰在免費版時就是 0 元；價格寫在 `config.toml` 的 `[ai.price]`，Google 改價要跟著改
- **只算這個程式用的**，同一把金鑰在別的地方用掉的不在裡面
- **怎麼看有沒有開付費**：到 Google AI Studio 的 API keys 頁，看那把金鑰的專案，Plan 寫 Paid 就是付費版，會真的收錢；
  寫 Set up billing 就是還沒綁帳單，是免費版

## 要知道的事

- **搜尋次數是剛紅起來時的數字**。Google 的 RSS 一次只給最新 10 個，話題被擠下去之後就看不到後來又漲多少。
- **沒有名單上媒體報導的話題不會放**，不然看不出在紅什麼。熱搜裡偶爾混進假直播網站，所以不在名單上的連結一律不放。
- 沒有 PTT 和 Dcard：PTT 不開放程式讀，Dcard 沒有找到可以用的公開來源。
- 時間跟著「更新雲端看板」走（cron-job.org 每 15 分鐘叫醒一次）。那邊停掉的話會改用 GitHub 的排程，可能晚好幾個小時；
  超過中午 12 點就不補送。
- Gemini 免費版會把送過去的內容拿去改進 Google 的產品；送的只有公開的熱搜字和新聞標題。
