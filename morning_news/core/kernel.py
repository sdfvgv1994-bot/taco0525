"""微核心：積木在這裡註冊、用事件互相溝通。一塊壞掉不會拖垮別塊。"""
from __future__ import annotations

from collections import defaultdict


class Bus:
    def __init__(self, on_error):
        self._handlers, self._on_error = defaultdict(list), on_error

    def on(self, event: str, handler, owner: str) -> None:
        self._handlers[event].append((owner, handler))

    def emit(self, event: str, *args) -> list:
        """依序通知所有訂閱的積木，回傳它們的結果（出錯的那塊記下來、跳過）。"""
        out = []
        for owner, handler in self._handlers[event]:
            try:
                out.append(handler(*args))
            except Exception as e:      # noqa: BLE001  一塊出錯，其他照常
                self._on_error(owner, e)
        return out


class BaseBlock:
    block_id = ""
    name = ""
    version = "1.0.0"
    required = False

    def mount(self, kernel: "BlockKernel") -> None:
        raise NotImplementedError


class BlockKernel:
    def __init__(self, config, now, env, log=print):
        self.config, self.now, self.env, self.log = config, now, env, log
        self.errors: list[tuple[str, str]] = []
        self.blocks: dict[str, BaseBlock] = {}
        self.bus = Bus(self._failed)

    def _failed(self, owner: str, e: Exception) -> None:
        self.errors.append((owner, f"{type(e).__name__}: {e}"))
        self.log(f"⚠ 積木「{owner}」出錯：{type(e).__name__}: {e}")

    def use(self, block: BaseBlock) -> "BlockKernel":
        try:
            block.mount(self)
            self.blocks[block.block_id] = block
        except Exception as e:      # noqa: BLE001
            if block.required:
                raise
            self._failed(block.name, e)
        return self
