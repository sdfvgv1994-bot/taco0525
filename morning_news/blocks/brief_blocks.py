"""晨報積木、一週大事積木：到時間就挑話題、排版，交給推播積木送。兩塊互不相干，可以只留一塊。"""
from __future__ import annotations

from datetime import timedelta

from ..core import clock, cost, message, topics
from ..core.kernel import BaseBlock
from ..core.politics import is_politics

SPARE = 8           # 每個地方多準備幾則，被 AI 判斷成政治或重複時遞補
REMEMBER = 8        # 放過的新聞記幾天（同一則不再放）
SAME_WORD = 2       # 熱搜字一樣就不放，只管最近兩天；「天氣」這種字隔幾天又紅，通常是新的事


class _Brief(BaseBlock):
    kind = ""

    def mount(self, kernel) -> None:
        self.kernel = kernel
        kernel.bus.on("send_due", self.send_due, self.name)
        kernel.bus.on(f"build_{self.kind}", lambda: self.build()[0], self.name)

    def due(self) -> bool:
        raise NotImplementedError

    def until(self) -> str:
        raise NotImplementedError

    def build(self) -> tuple[str, list[dict]]:
        """回傳（訊息, 放了哪幾則）。"""
        raise NotImplementedError

    def choose(self, plan: str, days: list[str], since, shown=(), add_up=False) -> list[tuple[str, list[dict]]]:
        """照設定的則數，每個地方挑好：關鍵字過濾 → AI 翻譯並再檢查一次 → 遞補。"""
        k, c = self.kernel, self.kernel.config
        pool = []
        for code, n in c.count[plan].items():
            found = topics.candidates({d: k.store.topics(code, d) for d in days}, since, shown, c.skip,
                                      (lambda e: False) if c.politics else is_politics, add_up)
            for e in topics.pick(found, n + SPARE, c.sports_max[plan] + 2):
                pool.append({**e, "country": code, "foreign": code != "TW"})
        k.bus.emit("review", pool)
        story: list[int] = []           # 每一則屬於哪件事；AI 說「和前面某則一樣」就跟著那一則
        for i, e in enumerate(pool):
            story.append(story[e["ai_same"]] if "ai_same" in e else i)
            e["story"] = story[i]
        ok = [e for e in pool if c.politics or not e.get("ai_politics")]
        parts, used = [], set()
        for code, n in c.count[plan].items():
            # 真的放上去的才佔位子：對方只是備用、最後沒放的話，這則就不能跟著消失
            es = topics.pick([e for e in ok if e["country"] == code], n, c.sports_max[plan], used)
            parts.append((c.countries[code].name, es))
        for _, es in parts:
            for e in es:
                e["also"] = [x for x in pool if x["story"] == e["story"] and x is not e]
        return parts

    def late(self, plan: str) -> list[tuple[str, str | None]]:
        """超過 3 小時沒收到資料的地方：（名稱, 最後收到的時間）。"""
        k = self.kernel
        got = k.store.state.get("last_by_country") or {}
        return [(k.config.countries[c].name, got.get(c)) for c in k.config.count[plan]
                if not got.get(c) or (k.now - topics.from_iso(got[c])).total_seconds() > 3 * 3600]

    def send_due(self, force: str | None = None) -> bool:
        """force 是這塊的代號時不管時間直接送（手動測試用），而且不算今天的份。"""
        k, state = self.kernel, self.kernel.store.state
        if (force is None and not self.due()) or force not in (None, self.kind):
            return False
        if not getattr(k, "sender", None) or not k.sender.ready():
            k.log(f"{self.name}：還沒設定 Telegram 金鑰，不送")
            return False
        text, used = self.build()
        if force is not None:
            k.sender.send(text)
            k.log(f"{self.name}：已送出（測試）")
            return True
        if not used and not clock.last_chance(k.now, self.until()):
            k.log(f"{self.name}：現在沒有內容，等下一次收集")
            return False
        today = clock.day_of(k.now)
        tries = state.get(f"{self.kind}_tries") or {}
        state[f"{self.kind}_tries"] = {"day": today, "count": tries.get("count", 0) + 1 if tries.get("day") == today else 1}
        k.store.save_state()
        sure = k.sender.send(text)
        state[f"last_{self.kind}"] = today
        self.after(used)
        k.store.save_state()
        k.store.save_message(self.kind, today, text)
        k.log(f"{self.name}：" + ("已送出" if sure else "Telegram 沒有回覆收到沒有，今天先當作送了，避免重複"))
        return True

    def after(self, used: list[dict]) -> None:
        pass


class DailyBlock(_Brief):
    block_id, name, kind = "daily", "每天晨報", "daily"

    def due(self) -> bool:
        return clock.due_daily(self.kernel.store.state, self.kernel.now, self.kernel.config)

    def until(self) -> str:
        return self.kernel.config.daily_until

    def build(self) -> tuple[str, list[dict]]:
        k, state = self.kernel, self.kernel.store.state
        since = clock.daily_since(k.now, state.get("weekday_sent_at"))
        plan = clock.plan_of(k.now)
        recent = clock.last_days(k.now, SAME_WORD)[0]
        if plan == "weekday":           # 星期一的「上一份」是星期五
            recent = min(recent, clock.day_of(since))
        shown = [s if s["day"] >= recent else {**s, "title": ""} for s in state.get("shown", [])]
        parts = self.choose(plan, clock.last_days(k.now, 9), since, shown)
        text = message.daily_message(parts, k.now, since, state.get("first_collect"), state.get("last_collect"), self.late(plan))
        return text, [e for _, es in parts for e in es]

    def after(self, used: list[dict]) -> None:
        k, state = self.kernel, self.kernel.store.state
        today, keep = clock.day_of(k.now), clock.last_days(k.now, REMEMBER)[0]
        state["shown"] = [s for s in state.get("shown", []) if s.get("day", "") >= keep] + [
            {"day": today, "title": e["title"], "news": [{"title": n["title"], "url": n["url"]} for n in e["news"][:3]]}
            for u in used for e in [u, *u.get("also", [])]]      # 被合併掉的那幾則也算放過，隔天才不會換個名字又出現
        if clock.plan_of(k.now) == "weekday":
            state["weekday_sent_at"] = topics.iso(k.now)


class WeeklyBlock(_Brief):
    block_id, name, kind = "weekly", "一週大事", "weekly"

    def due(self) -> bool:
        return clock.due_weekly(self.kernel.store.state, self.kernel.now, self.kernel.config)

    def until(self) -> str:
        return self.kernel.config.weekly_until

    def build(self) -> tuple[str, list[dict]]:
        k, state = self.kernel, self.kernel.store.state
        days = clock.last_days(k.now, 8)[:-1]       # 送出那天不算，拿前面完整的 7 天
        since = clock.local(k.now).replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=7)
        parts = self.choose("weekly", days, since, add_up=True)
        text = message.weekly_message(parts, days, k.now, since, state.get("first_collect"), state.get("last_collect"), self.late("weekly"),
                                      cost.line(cost.total(k.store.usage, clock.last_days(k.now, 7), k.config.prices)))
        return text, [e for _, es in parts for e in es]
