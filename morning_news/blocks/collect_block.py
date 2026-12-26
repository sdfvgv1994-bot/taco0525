"""收集積木：定時抓 Google 熱搜，併進當天的檔案。抓不到就跳過，下一次再抓。"""
from __future__ import annotations

import urllib.request

from ..core import clock, topics
from ..core.kernel import BaseBlock

MAX_BYTES = 2_000_000


def fetch(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; morning-news/1.0; RSS reader)"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.read(MAX_BYTES)


class CollectBlock(BaseBlock):
    block_id, name = "collect", "收集熱搜"

    def __init__(self, get=fetch):
        self.get = get

    def mount(self, kernel) -> None:
        self.kernel = kernel
        kernel.bus.on("collect", self.collect, self.name)

    def collect(self, force: bool = False) -> int | None:
        k = self.kernel
        if not force and not clock.should_collect(k.store.state, k.now, k.config.collect_minutes):
            k.log("還沒到下次收集的時間")
            return None
        new = topics.parse_feed(self.get(k.config.url), k.now, k.config.media)
        if not new:
            raise ValueError("Google 熱搜這次是空的")
        # 話題放在「開始變熱」那天的檔案；跨午夜時才不會同一個話題分成兩天
        by_day: dict[str, list[dict]] = {}
        for t in new:
            by_day.setdefault(clock.day_of(topics.from_iso(t["started"])), []).append(t)
        for day, ts in by_day.items():
            k.store.save_topics(day, topics.upsert(k.store.topics(day), ts))
        k.store.state["last_collect"] = topics.iso(k.now)
        k.store.state.setdefault("first_collect", topics.iso(k.now))
        k.log(f"收到 {len(new)} 個熱搜，其中 {sum(bool(t['news']) for t in new)} 個有可以放的新聞")
        return len(new)
