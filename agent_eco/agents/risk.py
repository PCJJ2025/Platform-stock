from __future__ import annotations

from statistics import pstdev
from typing import Dict, List

from ..bus import Message, RuntimeContext
from ..models import MarketSnapshot, SignalBatch, TargetWeights
from .base import Agent


class RiskAgent(Agent):
    name = "risk"
    subscriptions = ("market.snapshot", "compliance.signals")

    def __init__(self) -> None:
        self.price_history: Dict[str, List[float]] = {}

    def handle(self, message: Message, context: RuntimeContext) -> None:
        if message.topic == "market.snapshot":
            snapshot = message.payload
            if not isinstance(snapshot, MarketSnapshot):
                return
            for symbol, price in snapshot.prices.items():
                self.price_history.setdefault(symbol, []).append(price)
            return

        batch = message.payload
        if not isinstance(batch, SignalBatch):
            return

        weights = self._build_target_weights(batch, context)
        context.record(
            "{} generated {} target weights on {}".format(
                self.name, len(weights), batch.date.isoformat()
            )
        )
        context.publish(
            "risk.targets",
            TargetWeights(
                date=batch.date,
                weights=weights,
                rationale="inverse-volatility sizing with single-name caps",
            ),
        )

    def _build_target_weights(
        self,
        batch: SignalBatch,
        context: RuntimeContext,
    ) -> Dict[str, float]:
        if not batch.signals:
            return {}

        raw_scores: Dict[str, float] = {}
        for signal in batch.signals:
            volatility = self._estimate_volatility(signal.symbol)
            raw_scores[signal.symbol] = max(signal.score, 0.0001) / max(volatility, 0.005)

        total_score = sum(raw_scores.values())
        if total_score <= 0:
            return {}

        normalized: Dict[str, float] = {}
        for symbol, score in raw_scores.items():
            weight = context.config.max_gross_leverage * (score / total_score)
            normalized[symbol] = min(weight, context.config.max_position_weight)
        return normalized

    def _estimate_volatility(self, symbol: str) -> float:
        history = self.price_history.get(symbol, [])
        if len(history) < 4:
            return 0.02

        returns = []
        for previous, current in zip(history[-6:-1], history[-5:]):
            if previous <= 0:
                continue
            returns.append((current / previous) - 1.0)

        if len(returns) < 2:
            return 0.02
        return max(pstdev(returns), 0.005)
