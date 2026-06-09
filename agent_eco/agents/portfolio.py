from __future__ import annotations

from math import floor
from typing import Optional, Set

from ..bus import Message, RuntimeContext
from ..models import MarketSnapshot, Order, OrderBatch, TargetWeights
from .base import Agent


class PortfolioAgent(Agent):
    name = "portfolio"
    subscriptions = ("market.snapshot", "risk.targets")

    def __init__(self) -> None:
        self.latest_snapshot: Optional[MarketSnapshot] = None
        self.order_sequence = 0

    def handle(self, message: Message, context: RuntimeContext) -> None:
        if message.topic == "market.snapshot":
            snapshot = message.payload
            if not isinstance(snapshot, MarketSnapshot):
                return
            self.latest_snapshot = snapshot
            context.portfolio.mark_to_market(snapshot)
            return

        targets = message.payload
        if not isinstance(targets, TargetWeights) or self.latest_snapshot is None:
            return

        nav = context.portfolio.nav()
        if nav <= 0:
            return

        prices = self.latest_snapshot.prices
        symbols: Set[str] = set(context.portfolio.positions) | set(targets.weights)
        orders = []

        for symbol in sorted(symbols):
            price = prices.get(symbol)
            if not price or price <= 0:
                continue

            current_quantity = context.portfolio.positions.get(symbol, 0)
            current_weight = (current_quantity * price) / nav if nav else 0.0
            target_weight = targets.weights.get(symbol, 0.0)

            if abs(target_weight - current_weight) < context.config.min_rebalance_weight_change:
                continue

            target_notional = nav * target_weight
            target_quantity = floor(target_notional / price)
            quantity_delta = target_quantity - current_quantity

            if quantity_delta == 0:
                continue

            orders.append(
                Order(
                    order_id=self._next_order_id(targets.date),
                    symbol=symbol,
                    quantity=quantity_delta,
                    reference_price=price,
                    created_at=targets.date,
                )
            )

        context.record(
            "{} proposed {} orders on {}".format(
                self.name, len(orders), targets.date.isoformat()
            )
        )
        context.publish("portfolio.orders", OrderBatch(date=targets.date, orders=orders))

    def _next_order_id(self, timestamp) -> str:
        self.order_sequence += 1
        return "ord-{}-{:05d}".format(timestamp.strftime("%Y%m%d%H%M%S"), self.order_sequence)
