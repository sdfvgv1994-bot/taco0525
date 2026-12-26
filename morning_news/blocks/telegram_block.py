"""推播積木：把排好的訊息送到「晨報專用」的 Telegram 機器人。

環境變數（在 GitHub 的 Secrets 設定）：
    NEWS_TELEGRAM_TOKEN     晨報機器人的金鑰（BotFather 給的），和辦公室機器人分開
    NEWS_TELEGRAM_CHAT_ID   要送給誰；不設就用原本的 TELEGRAM_CHAT_ID
                            （一對一聊天時，同一個人對每個機器人的 Chat ID 都一樣）
"""
from __future__ import annotations

import http.client
import json
import urllib.error
import urllib.request

from ..core.kernel import BaseBlock

WHY = {401: "金鑰錯了或已經作廢", 404: "金鑰格式不對",
       403: "機器人不能主動傳給你：先在 Telegram 點開它按 Start", 400: "Chat ID 不對、還沒按過 Start，或訊息格式有問題"}


class TelegramBlock(BaseBlock):
    block_id, name = "telegram", "Telegram 推播"

    def __init__(self, opener=urllib.request.urlopen):
        self.opener = opener

    def mount(self, kernel) -> None:
        self.token = (kernel.env.get("NEWS_TELEGRAM_TOKEN") or "").strip()
        self.chat = (kernel.env.get("NEWS_TELEGRAM_CHAT_ID") or kernel.env.get("TELEGRAM_CHAT_ID") or "").strip()
        kernel.sender = self

    def ready(self) -> bool:
        return bool(self.token and self.chat)

    def send(self, text: str) -> bool:
        """送出去了回傳 True；Telegram 沒回應、不知道有沒有收到回傳 False；確定沒送出就丟錯誤。"""
        body = json.dumps({"chat_id": self.chat, "text": text, "parse_mode": "HTML",
                           "disable_web_page_preview": True}, ensure_ascii=False).encode("utf-8")
        try:
            req = urllib.request.Request(f"https://api.telegram.org/bot{self.token}/sendMessage", data=body,
                                         headers={"Content-Type": "application/json"}, method="POST")
            with self.opener(req, timeout=20) as r:
                ok = json.loads(r.read().decode("utf-8")).get("ok")
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"Telegram 回應 {e.code}（{WHY.get(e.code, '晚點會再試')}）") from None
        except (TimeoutError, ConnectionResetError, http.client.IncompleteRead):      # 送過去之後才斷的，可能已經收到
            return False
        except Exception as e:      # noqa: BLE001  原本的錯誤訊息可能帶著網址（裡面有金鑰），只留種類
            raise RuntimeError(f"連不上 Telegram：{type(e).__name__}") from None
        if ok is not True:
            raise RuntimeError("Telegram 沒有收下這則訊息")
        return True
