from __future__ import annotations

from typing import Iterable, List

from ..bus import RuntimeContext
from ..models import MarketSnapshot


class MarketDataAgent:
    name = "market-data"

    def __init__(self, snapshots: Iterable[MarketSnapshot]) -> None:
        self._snapshots: List[MarketSnapshot] = list(snapshots)

    def snapshots(self) -> List[MarketSnapshot]:
        return list(self._snapshots)

    def stream(self, context: RuntimeContext) -> None:
        for snapshot in self._snapshots:
            context.publish("market.snapshot", snapshot)
