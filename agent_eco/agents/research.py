from __future__ import annotations

from statistics import mean
from typing import Dict, List

from ..bus import Message, RuntimeContext
from ..models import MarketSnapshot, Signal, SignalBatch
from .base import Agent


class ResearchAgent(Agent):
    name = "research"
    subscriptions = ("market.snapshot",)

    def __init__(self) -> None:
        self.price_history: Dict[str, List[float]] = {}

    def handle(self, message: Message, context: RuntimeContext) -> None:
        snapshot = message.payload
        if not isinstance(snapshot, MarketSnapshot):
            return

        for symbol, price in snapshot.prices.items():
            self.price_history.setdefault(symbol, []).append(price)

        signals: List[Signal] = []
        required = max(context.config.long_window, context.config.momentum_window + 1)
        for symbol, history in self.price_history.items():
            if len(history) < required:
                continue

            short_ma = mean(history[-context.config.short_window :])
            long_ma = mean(history[-context.config.long_window :])
            prior_price = history[-(context.config.momentum_window + 1)]
            momentum = (history[-1] / prior_price) - 1.0
            trend_bonus = 0.02 if short_ma > long_ma else -0.02
            score = momentum + trend_bonus

            if short_ma > long_ma and score >= context.config.min_signal_score:
                signals.append(
                    Signal(
                        symbol=symbol,
                        score=score,
                        reason=(
                            "positive momentum and trend "
                            "(short_ma={:.2f}, long_ma={:.2f}, momentum={:.2%})"
                        ).format(short_ma, long_ma, momentum),
                    )
                )

        context.record(
            "{} produced {} candidate signals on {}".format(
                self.name, len(signals), snapshot.date.isoformat()
            )
        )
        context.publish(
            "research.technical_signals",
            SignalBatch(date=snapshot.date, signals=signals),
        )
