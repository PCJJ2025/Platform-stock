from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Sequence

from ..bus import Message, RuntimeContext


class Agent(ABC):
    name = "agent"
    subscriptions: Sequence[str] = ()

    def handles(self, topic: str) -> bool:
        return topic in self.subscriptions

    @abstractmethod
    def handle(self, message: Message, context: RuntimeContext) -> None:
        raise NotImplementedError
