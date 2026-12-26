"""每天晨報：網路大事 —— 組裝所有積木。

    python -m morning_news.run --state 資料夾               平常的排程：該收就收、該送就送
    python -m morning_news.run --state 資料夾 --send daily   現在就送一則（daily 晨報／weekly 一週大事）
    python -m morning_news.run --state 資料夾 --preview      只印出來看，不送
"""
from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from . import config
from .blocks.ai_block import AIBlock
from .blocks.brief_blocks import DailyBlock, WeeklyBlock
from .blocks.collect_block import CollectBlock, fetch
from .blocks.store_block import StoreBlock
from .blocks.telegram_block import TelegramBlock
from .core.kernel import BlockKernel


def build(state: Path, now: datetime, env, cfg=None, get=fetch, sender=None, ai=None, log=print) -> BlockKernel:
    k = BlockKernel(cfg or config.load(), now, env, log)
    for block in (StoreBlock(state), CollectBlock(get), ai or AIBlock(), sender or TelegramBlock(),
                  DailyBlock(), WeeklyBlock()):
        k.use(block)
    return k


def main(argv=None, env=None, now=None, get=fetch, sender=None, ai=None, log=print) -> int:
    ap = argparse.ArgumentParser(description="每天晨報：網路大事")
    ap.add_argument("--state", required=True, type=Path, help="存資料的資料夾")
    ap.add_argument("--send", choices=["daily", "weekly"], help="不管時間，現在就送一則")
    ap.add_argument("--preview", action="store_true", help="只印出來看，不送")
    a = ap.parse_args(argv)
    k = build(a.state, now or datetime.now(timezone.utc), os.environ if env is None else env, get=get,
              sender=sender, ai=ai, log=log)
    k.bus.emit("collect", bool(a.send or a.preview))
    if a.preview:
        for kind in ("daily", "weekly"):
            for text in k.bus.emit(f"build_{kind}"):
                # 每行前面加「│」：標題是外面來的字，不能讓它在 GitHub 的紀錄裡冒充指令
                log("\n" + "\n".join("│ " + line for line in text.splitlines()))
    else:
        sent = k.bus.emit("send_due", a.send)
        if a.send and not any(sent):
            log("⚠ 沒有送出去，看上面的原因")
            k.store.save_state()
            return 1
    k.store.save_state()
    # 收集偶爾抓不到很正常（下次會補，太久沒收到晨報上會寫），只提醒；送不出去才算失敗，GitHub 會亮紅燈
    return 1 if any(owner not in (CollectBlock.name, AIBlock.name) for owner, _ in k.errors) else 0


if __name__ == "__main__":
    sys.exit(main())
