from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Deque, List, Optional

from .config import TradingConfig
from .models import PortfolioState


@dataclass(frozen=True)
class Message:
    topic: str
    payload: object


class RuntimeContext:
    def __init__(self, portfolio: PortfolioState, config: TradingConfig) -> None:
        self.portfolio = portfolio
        self.config = config
        self._queue: Deque[Message] = deque()

    def publish(self, topic: str, payload: object) -> None:
        self._queue.append(Message(topic=topic, payload=payload))

    def pop_message(self) -> Optional[Message]:
        if not self._queue:
            return None
        return self._queue.popleft()

    def has_messages(self) -> bool:
        return bool(self._queue)

    def record(self, text: str) -> None:
        self.portfolio.decisions.append(text)

    def tail_decisions(self, limit: int = 5) -> List[str]:
        return self.portfolio.decisions[-limit:]
