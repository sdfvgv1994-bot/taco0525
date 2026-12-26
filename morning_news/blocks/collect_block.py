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
        k, state = self.kernel, self.kernel.store.state
        if not force and not clock.should_collect(state, k.now, k.config.collect_minutes):
            k.log("還沒到下次收集的時間")
            return None
        total, failed = 0, []
        for c in k.config.countries.values():       # 平日也收海外的，週末才能從整個星期裡挑
            try:
                total += self._one(c)
                state.setdefault("last_by_country", {})[c.code] = topics.iso(k.now)
            except Exception as e:      # noqa: BLE001  一個地方抓不到，其他照收
                failed.append(f"{c.code}（{type(e).__name__}）")
        if total:
            state["last_collect"] = topics.iso(k.now)
            state.setdefault("first_collect", topics.iso(k.now))
        if failed:
            raise RuntimeError("Google 熱搜抓不到：" + "、".join(failed))
        return total

    def _one(self, c) -> int:
        k = self.kernel
        new = topics.parse_feed(self.get(c.url), k.now, c.media, c.code)
        if not new:
            raise ValueError("這次是空的")
        # 話題放在「開始變熱」那天的檔案；跨午夜時才不會同一個話題分成兩天
        by_day: dict[str, list[dict]] = {}
        for t in new:
            by_day.setdefault(clock.day_of(topics.from_iso(t["started"])), []).append(t)
        for day, ts in by_day.items():
            k.store.save_topics(c.code, day, topics.upsert(k.store.topics(c.code, day), ts))
        k.log(f"收到 {c.code} {len(new)} 個熱搜，其中 {sum(bool(t['news']) for t in new)} 個有可以放的新聞")
        return len(new)
