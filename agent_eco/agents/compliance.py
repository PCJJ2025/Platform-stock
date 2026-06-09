from __future__ import annotations

from ..bus import Message, RuntimeContext
from ..models import SignalBatch
from .base import Agent


class ComplianceAgent(Agent):
    name = "compliance"
    subscriptions = ("research.signals",)

    def handle(self, message: Message, context: RuntimeContext) -> None:
        batch = message.payload
        if not isinstance(batch, SignalBatch):
            return

        blocked = set(context.config.blocked_symbols)
        approved = [signal for signal in batch.signals if signal.symbol not in blocked]
        removed = [signal.symbol for signal in batch.signals if signal.symbol in blocked]

        if removed:
            context.record(
                "{} blocked symbols on {}: {}".format(
                    self.name, batch.date.isoformat(), ", ".join(sorted(removed))
                )
            )

        context.publish(
            "compliance.signals",
            SignalBatch(date=batch.date, signals=approved),
        )
