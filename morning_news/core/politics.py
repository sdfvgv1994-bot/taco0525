"""政治話題的判斷（純函式）。要不要用在 config.toml 的 [filter] politics。

一則新聞標題算政治：
  1. 媒體自己放在政治版（網址看得出來），或
  2. 有「一定是政治」的字（政黨、選舉、議員、總統、政治人物…），或
  3. 有「政府」這類的字，而且不是在講停班停課、津貼、減稅這種跟生活有關的事。
一個話題算政治：熱搜字本身就是，或至少一半的新聞標題是。
"""
from __future__ import annotations

import re
from urllib.parse import urlsplit

STRONG = re.compile(
    # 台灣
    r"總統|立委|立法院|立院|議長|議員|議會|選舉|參選|候選人|罷免|公投|民進黨|國民黨|民眾黨|時代力量|藍綠(?!藻|色)|藍營|綠營|藍白(?!拖|球衣|條紋|相間|色)|黨中央|"
    r"黨籍|退黨|黨主席|政黨|政治|統獨|台獨|共匪|(?<!集)中共|國台辦|陸委會|外交部|復交|斷交|宣誓就職|市長就職|縣長就職|"
    r"賴清德|蕭美琴|卓榮泰|鄭麗文|盧秀燕|蔣萬安|柯文哲|韓國瑜|黃國昌|朱立倫|侯友宜|陳其邁|劉世芳|川普|習近平|普丁|澤倫斯基|"
    # 日本
    r"首相|国会|自民党|自民・|立憲|日本維新|維新の会|参政党|公明党|共産党|国民民主|選挙|衆院|参院|衆議院|参議院|与党|野党|大臣|内閣|官房長官|外相|防衛相|"
    r"総裁選|都知事|府知事|道知事|県知事|トランプ|習近平|プーチン|"
    # 美國
    r"\b(?:trump|biden|vance|newsom|desantis|obama|kamala|congress(?:man|woman)?|senat(?:e|or|ors)|white house|"
    r"house (?:speaker|republicans?|democrats?|passes|votes)|presidential|president(?:-elect| signs| says| vows| orders)|"
    r"executive orders?|lawmakers?|republicans?|democrats?|gop|maga|elections?|midterms?|governor|mayor|supreme court|"
    r"impeach\w*|government shutdown|tariffs?|attorney general|pentagon|zelensky|putin|netanyahu)\b", re.I)
WEAK = re.compile(r"行政院|政院|部長|市長|縣長|市府|縣府|政府|內閣|閣揆|國防部|解放軍|共機|法案")
DAILY_LIFE = re.compile(r"停班|停課|颱風|地震|寒流|低溫|大雨|豪雨|津貼|普發|補助|紅包|減稅|免稅|扣除額|連假|票價|疫苗|疫情|食安")
SECTION = re.compile(r"/politics?(?:/|$)|chinatimes\.com/.*-260407|udn\.com/news/story/6656/", re.I)


def headline(n: dict) -> bool:
    u = urlsplit(n["url"])
    if SECTION.search(f"{u.hostname}{u.path}") or STRONG.search(n["title"]):
        return True
    return bool(WEAK.search(n["title"])) and not DAILY_LIFE.search(n["title"])


def is_politics(topic: dict) -> bool:
    if STRONG.search(topic["title"]):
        return True
    hits = sum(headline(n) for n in topic["news"])
    return bool(hits) and hits * 2 >= len(topic["news"])
