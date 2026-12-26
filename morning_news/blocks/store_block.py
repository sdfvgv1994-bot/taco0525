"""存檔積木：每天的話題、送出過的晨報、執行狀態，都放在資料夾（GitHub 的 news-data 分支）。

資料是公開的，只放熱搜和新聞連結，不放 Telegram 的任何資料。
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from ..core.kernel import BaseBlock


class StoreBlock(BaseBlock):
    block_id, name, required = "store", "存檔", True

    def __init__(self, folder: Path):
        self.folder = Path(folder)

    def mount(self, kernel) -> None:
        self.kernel = kernel
        for d in ("days", "briefs", "weekly"):
            (self.folder / d).mkdir(parents=True, exist_ok=True)
        self.state = self._read(self.folder / "state.json", dict)
        self.usage = self._read(self.folder / "usage.json", dict)       # 每天翻譯用了多少，格式在 core/cost.py
        kernel.store = self

    def _read(self, path: Path, kind):
        """檔案不在或壞掉就當作空的；壞掉的先改名留著，不要直接蓋掉。"""
        if not path.exists():
            return kind()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, kind):
                return data
        except (OSError, ValueError):
            pass
        self.kernel.log(f"⚠ {path.name} 壞掉了，改名留著，重新開始")
        os.replace(path, path.with_name(path.name + ".broken"))
        return kind()

    def _write(self, path: Path, text: str) -> None:
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)       # 先寫暫存檔再換過去，中途斷掉也不會剩半個檔案

    def save_state(self) -> None:
        self._write(self.folder / "state.json", json.dumps(self.state, ensure_ascii=False, indent=1, sort_keys=True))
        if self.usage:
            self._write(self.folder / "usage.json", json.dumps(self.usage, ensure_ascii=False, indent=1, sort_keys=True))

    def topics(self, country: str, day: str) -> list[dict]:
        keys = {"title", "traffic", "started", "seen", "news"}
        return [t for t in self._read(self.folder / "days" / country / f"{day}.json", list)
                if isinstance(t, dict) and keys <= t.keys()]

    def save_topics(self, country: str, day: str, topics: list[dict]) -> None:
        path = self.folder / "days" / country / f"{day}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        self._write(path, json.dumps(topics, ensure_ascii=False, indent=1))

    def save_message(self, kind: str, day: str, text: str) -> None:
        """送出過的內容留一份，之後找影片題材可以直接翻。"""
        self._write(self.folder / {"daily": "briefs", "weekly": "weekly"}[kind] / f"{day}.html",
                    '<!doctype html><meta charset="utf-8">' + text.replace("\n", "<br>\n") + "\n")
