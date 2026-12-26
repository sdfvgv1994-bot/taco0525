"""翻譯用量換算成錢（純函式）。只是估計：照 config.toml 的付費價目算，金鑰在免費版時實際是 0 元。

usage 是 {日期: {模型: {"calls": 次數, "in": 送出的 token, "out": 收回的 token（含思考）, "lost": 沒回應的次數}}}
"""
from __future__ import annotations

KEYS = ("calls", "in", "out", "lost")


def add(usage: dict, day: str, model: str, **more: int) -> None:
    row = usage.setdefault(day, {}).setdefault(model, dict.fromkeys(KEYS, 0))
    for key, n in more.items():
        row[key] = row.get(key, 0) + n


def tokens(meta) -> tuple[int, int]:
    """Gemini 回應裡的 usageMetadata → （送出, 收回）。思考用的也照「收回」計價。"""
    def n(key: str) -> int:
        v = meta.get(key) if isinstance(meta, dict) else 0
        return v if isinstance(v, int) and not isinstance(v, bool) and v > 0 else 0
    return n("promptTokenCount"), n("candidatesTokenCount") + n("thoughtsTokenCount")


def price_on(prices: list[dict], day: str) -> dict | None:
    """那一天適用的價格：from 不晚於那天的裡面最新的。"""
    ok = [p for p in prices if p["from"] <= day]
    return max(ok, key=lambda p: p["from"]) if ok else None


def total(usage: dict, days: list[str], prices: dict) -> dict:
    out = {**dict.fromkeys(KEYS, 0), "usd": 0.0, "unknown": []}
    for day in days:
        for model, row in (usage.get(day) or {}).items():
            for key in KEYS:
                out[key] += row.get(key, 0)
            p = price_on(prices.get(model, []), day)
            if p:
                out["usd"] += (row.get("in", 0) * p["in"] + row.get("out", 0) * p["out"]) / 1_000_000
            elif model not in out["unknown"]:
                out["unknown"].append(model)
    return out


def _usd(x: float) -> str:
    if x < 0.001:
        return "不到 0.001 美元"
    return f"約 {x:.3f} 美元" if x < 1 else f"約 {x:.2f} 美元"


def line(t: dict) -> str:
    """一週大事最後那一行；這週沒用到就不寫。"""
    if not t["calls"] and not t["lost"]:
        return ""
    text = f"💰 這週翻譯：{t['calls']} 次、{t['in'] + t['out']:,} token，照付費價估計{_usd(t['usd'])}。金鑰在免費版就是 0 元。"
    if t["lost"]:
        text += f"另有 {t['lost']} 次沒回應，沒算進去。"
    if t["unknown"]:
        text += f"{'、'.join(t['unknown'])} 沒有設定價格，沒算進去。"
    return text
