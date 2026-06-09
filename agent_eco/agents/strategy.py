from __future__ import annotations

from typing import Dict, List

from ..bus import Message, RuntimeContext
from ..models import (
    EnrichedSignalBatch,
    Signal,
    SignalBatch,
    StrategyDecisionBatch,
    StrategyProfile,
)
from .base import Agent


class StrategyAgent(Agent):
    name = "strategy"
    subscriptions = ("research.news_signals",)

    def __init__(self, strategy_profile: StrategyProfile, decider: object) -> None:
        self.strategy_profile = strategy_profile
        self.decider = decider

    def handle(self, message: Message, context: RuntimeContext) -> None:
        batch = message.payload
        if not isinstance(batch, EnrichedSignalBatch):
            return

        decision_batch = self.decider.decide(
            self.strategy_profile,
            batch,
            context.portfolio.positions,
            context,
        )
        if not isinstance(decision_batch, StrategyDecisionBatch):
            return

        current_positions = set(context.portfolio.positions)
        enriched_by_symbol = {
            item.signal.symbol: item for item in batch.enriched_signals
        }
        final_signals: List[Signal] = []

        for decision in decision_batch.decisions:
            enriched = enriched_by_symbol.get(decision.symbol)
            if enriched is None:
                continue

            should_keep = decision.action == "buy" or (
                decision.action == "hold" and decision.symbol in current_positions
            )
            if not should_keep:
                continue

            scaled_score = max(
                enriched.signal.score * max(decision.conviction, 0.25),
                context.config.min_signal_score,
            )
            final_signals.append(
                Signal(
                    symbol=decision.symbol,
                    score=scaled_score,
                    reason="{}; strategy_action={}; {}".format(
                        enriched.signal.reason,
                        decision.action,
                        decision.rationale,
                    ),
                )
            )

        buy_count = sum(1 for item in decision_batch.decisions if item.action == "buy")
        hold_count = sum(1 for item in decision_batch.decisions if item.action == "hold")
        sell_count = sum(1 for item in decision_batch.decisions if item.action == "sell")
        context.record(
            "{} applied strategy on {}: buy={}, hold={}, sell={}".format(
                self.name,
                batch.date.isoformat(),
                buy_count,
                hold_count,
                sell_count,
            )
        )
        context.publish("strategy.decisions", decision_batch)
        context.publish("research.signals", SignalBatch(date=batch.date, signals=final_signals))
