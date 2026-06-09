from __future__ import annotations

from typing import Optional

from ..broker import BrokerAdapter, OrderStateMachine
from ..bus import Message, RuntimeContext
from ..models import (
    ExecutionReportBatch,
    Fill,
    FillBatch,
    MarketSnapshot,
    OrderBatch,
)
from .base import Agent


class ExecutionAgent(Agent):
    name = "execution"
    subscriptions = ("market.snapshot", "portfolio.orders")

    def __init__(self, broker: BrokerAdapter) -> None:
        self.broker = broker
        self.state_machine = OrderStateMachine()
        self.pending_orders: Optional[OrderBatch] = None

    def handle(self, message: Message, context: RuntimeContext) -> None:
        if message.topic == "portfolio.orders":
            batch = message.payload
            if isinstance(batch, OrderBatch):
                for order in batch.orders:
                    self.state_machine.register(order.order_id)
                    context.record(
                        "{} created order {} for {} {}".format(
                            self.name,
                            order.order_id,
                            order.symbol,
                            order.quantity,
                        )
                    )
                self.pending_orders = batch
            return

        snapshot = message.payload
        if not isinstance(snapshot, MarketSnapshot):
            return

        if self.pending_orders is None or not self.pending_orders.orders:
            return

        reports = self.broker.execute(self.pending_orders, snapshot, context.config)
        fills = []
        for report in reports:
            state = self.state_machine.apply(report)
            context.portfolio.execution_reports.append(report)
            context.record(
                "{} transitioned {} to {} on {}".format(
                    self.name,
                    report.order_id,
                    state,
                    snapshot.date.isoformat(),
                )
            )
            if state not in ("filled", "partially_filled"):
                continue
            if report.filled_quantity == 0:
                continue

            traded_notional = report.filled_quantity * report.average_fill_price
            context.portfolio.cash -= traded_notional + report.fee
            updated_quantity = (
                context.portfolio.positions.get(report.symbol, 0) + report.filled_quantity
            )
            if updated_quantity == 0:
                context.portfolio.positions.pop(report.symbol, None)
            else:
                context.portfolio.positions[report.symbol] = updated_quantity
            fills.append(
                Fill(
                    symbol=report.symbol,
                    quantity=report.filled_quantity,
                    fill_price=report.average_fill_price,
                    traded_notional=traded_notional,
                    fee=report.fee,
                    filled_at=report.reported_at,
                )
            )

        if reports:
            context.publish(
                "broker.reports",
                ExecutionReportBatch(date=snapshot.date, reports=reports),
            )

        if fills:
            context.portfolio.fills.extend(fills)
            context.record(
                "{} filled {} orders on {}".format(
                    self.name, len(fills), snapshot.date.isoformat()
                )
            )
            context.publish("execution.fills", FillBatch(date=snapshot.date, fills=fills))

        self.pending_orders = None
