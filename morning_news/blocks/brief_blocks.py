"""晨報積木、一週大事積木：到時間就挑話題、排版，交給推播積木送。兩塊互不相干，可以只留一塊。"""
from __future__ import annotations

from ..core import clock, message, topics
from ..core.kernel import BaseBlock


class _Brief(BaseBlock):
    kind = ""

    def mount(self, kernel) -> None:
        self.kernel = kernel
        kernel.bus.on("send_due", self.send_due, self.name)
        kernel.bus.on(f"build_{self.kind}", self.build, self.name)

    def due(self) -> bool:
        raise NotImplementedError

    def build(self) -> str:
        raise NotImplementedError

    def send_due(self, force: str | None = None) -> bool:
        """force 是這塊的代號時不管時間直接送（手動測試用），而且不算今天的份。"""
        k, state = self.kernel, self.kernel.store.state
        if force is None and not self.due():
            return False
        if force is not None and force != self.kind:
            return False
        if not getattr(k, "sender", None) or not k.sender.ready():
            k.log(f"{self.name}：還沒設定 Telegram 金鑰，不送")
            return False
        today = clock.day_of(k.now)
        if force is None:
            tries = state.get(f"{self.kind}_tries") or {}
            state[f"{self.kind}_tries"] = {"day": today, "count": tries.get("count", 0) + 1 if tries.get("day") == today else 1}
            k.store.save_state()
        text = self.build()
        k.sender.send(text)
        if force is None:
            state[f"last_{self.kind}"] = today
            k.store.save_state()
            k.store.save_message(self.kind, today, text)
        k.log(f"{self.name}：已送出")
        return True


class DailyBlock(_Brief):
    block_id, name, kind = "daily", "每天晨報", "daily"

    def due(self) -> bool:
        return clock.due_daily(self.kernel.store.state, self.kernel.now, self.kernel.config)

    def build(self) -> str:
        k, c = self.kernel, self.kernel.config
        found = [t for d in clock.last_days(k.now, 3) for t in k.store.topics(d)]
        entries = topics.daily_top(found, k.now, c.daily_count, c.sports_daily, c.skip)
        return message.daily_message(entries, k.now, k.store.state.get("first_collect"), k.store.state.get("last_collect"))


class WeeklyBlock(_Brief):
    block_id, name, kind = "weekly", "一週大事", "weekly"

    def due(self) -> bool:
        return clock.due_weekly(self.kernel.store.state, self.kernel.now, self.kernel.config)

    def build(self) -> str:
        k, c = self.kernel, self.kernel.config
        days = clock.last_days(k.now, 8)[:-1]       # 送出那天不算，拿前面完整的 7 天
        return message.weekly_message(
            topics.weekly_top({d: k.store.topics(d) for d in days}, c.weekly_count, c.sports_weekly, c.skip), days)
