from __future__ import annotations

import json
import time
from abc import ABC, abstractmethod
from typing import Dict, List, Optional
from urllib import error, parse, request

from .config import TradingConfig
from .data import normalize_http_base_url, parse_timestamp
from .models import ExecutionReport, MarketSnapshot, OrderBatch


class BrokerAdapter(ABC):
    @abstractmethod
    def execute(
        self,
        batch: OrderBatch,
        snapshot: MarketSnapshot,
        config: TradingConfig,
    ) -> List[ExecutionReport]:
        raise NotImplementedError


class PaperBrokerAdapter(BrokerAdapter):
    def __init__(self) -> None:
        self._sequence = 0

    def execute(
        self,
        batch: OrderBatch,
        snapshot: MarketSnapshot,
        config: TradingConfig,
    ) -> List[ExecutionReport]:
        reports: List[ExecutionReport] = []
        slippage = config.slippage_bps / 10_000.0
        fee_rate = config.commission_bps / 10_000.0

        for order in batch.orders:
            broker_order_id = self._next_broker_order_id()
            reports.append(
                ExecutionReport(
                    order_id=order.order_id,
                    symbol=order.symbol,
                    status="submitted",
                    quantity=order.quantity,
                    filled_quantity=0,
                    average_fill_price=0.0,
                    fee=0.0,
                    reported_at=snapshot.date,
                    broker_order_id=broker_order_id,
                    message="submitted to paper broker",
                )
            )

            market_price = snapshot.prices.get(order.symbol)
            if market_price is None:
                reports.append(
                    ExecutionReport(
                        order_id=order.order_id,
                        symbol=order.symbol,
                        status="rejected",
                        quantity=order.quantity,
                        filled_quantity=0,
                        average_fill_price=0.0,
                        fee=0.0,
                        reported_at=snapshot.date,
                        broker_order_id=broker_order_id,
                        message="no market price available",
                    )
                )
                continue

            reports.append(
                ExecutionReport(
                    order_id=order.order_id,
                    symbol=order.symbol,
                    status="accepted",
                    quantity=order.quantity,
                    filled_quantity=0,
                    average_fill_price=0.0,
                    fee=0.0,
                    reported_at=snapshot.date,
                    broker_order_id=broker_order_id,
                    message="accepted by paper broker",
                )
            )

            fill_price = (
                market_price * (1 + slippage)
                if order.quantity > 0
                else market_price * (1 - slippage)
            )
            traded_notional = order.quantity * fill_price
            fee = abs(traded_notional) * fee_rate
            reports.append(
                ExecutionReport(
                    order_id=order.order_id,
                    symbol=order.symbol,
                    status="filled",
                    quantity=order.quantity,
                    filled_quantity=order.quantity,
                    average_fill_price=fill_price,
                    fee=fee,
                    reported_at=snapshot.date,
                    broker_order_id=broker_order_id,
                    message="filled by paper broker",
                )
            )

        return reports

    def _next_broker_order_id(self) -> str:
        self._sequence += 1
        return "paper-{:06d}".format(self._sequence)


class RestBrokerAdapter(BrokerAdapter):
    def __init__(self, base_url: str, api_key: str, timeout: int = 20) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout

    def execute(
        self,
        batch: OrderBatch,
        snapshot: MarketSnapshot,
        config: TradingConfig,
    ) -> List[ExecutionReport]:
        if not self.base_url:
            raise ValueError("broker_base_url is required when broker_mode=rest")

        payload = {
            "submitted_at": batch.date.isoformat(),
            "orders": [
                {
                    "order_id": order.order_id,
                    "symbol": order.symbol,
                    "quantity": order.quantity,
                    "reference_price": order.reference_price,
                    "created_at": order.created_at.isoformat(),
                }
                for order in batch.orders
            ],
            "market_snapshot": {
                "date": snapshot.date.isoformat(),
                "prices": snapshot.prices,
                "volumes": snapshot.volumes,
            },
            "config": {
                "slippage_bps": config.slippage_bps,
                "commission_bps": config.commission_bps,
            },
        }

        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = "Bearer {}".format(self.api_key)

        http_request = request.Request(
            "{}/orders/batch".format(self.base_url),
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        with request.urlopen(http_request, timeout=self.timeout) as response:
            raw = json.loads(response.read().decode("utf-8"))

        reports: List[ExecutionReport] = []
        for item in raw.get("reports", []):
            reports.append(
                ExecutionReport(
                    order_id=item["order_id"],
                    symbol=item["symbol"],
                    status=item["status"],
                    quantity=int(item["quantity"]),
                    filled_quantity=int(item.get("filled_quantity", 0)),
                    average_fill_price=float(item.get("average_fill_price", 0.0)),
                    fee=float(item.get("fee", 0.0)),
                    reported_at=parse_timestamp(item["reported_at"]),
                    broker_order_id=item.get("broker_order_id", item["order_id"]),
                    message=item.get("message", ""),
                )
            )
        return reports


class AlpacaBrokerAdapter(BrokerAdapter):
    def __init__(
        self,
        api_key: str,
        secret_key: str,
        paper: bool = True,
        base_url: str = "",
        poll_attempts: int = 3,
        poll_interval_seconds: float = 0.5,
        timeout: int = 20,
    ) -> None:
        self.api_key = api_key
        self.secret_key = secret_key
        self.paper = paper
        self.base_url = normalize_http_base_url(
            base_url,
            "https://paper-api.alpaca.markets" if paper else "https://api.alpaca.markets",
        )
        self.poll_attempts = poll_attempts
        self.poll_interval_seconds = poll_interval_seconds
        self.timeout = timeout

    def execute(
        self,
        batch: OrderBatch,
        snapshot: MarketSnapshot,
        config: TradingConfig,
    ) -> List[ExecutionReport]:
        if not self.api_key or not self.secret_key:
            raise ValueError(
                "Alpaca API key and secret key are required when broker_mode=alpaca"
            )

        reports: List[ExecutionReport] = []
        for order in batch.orders:
            reports.extend(self._submit_and_track_order(order, snapshot))
        return reports

    def _submit_and_track_order(self, order, snapshot: MarketSnapshot) -> List[ExecutionReport]:
        side = "buy" if order.quantity > 0 else "sell"
        submitted_at = snapshot.date
        payload = {
            "symbol": order.symbol,
            "qty": abs(order.quantity),
            "side": side,
            "type": "market",
            "time_in_force": "day",
            "client_order_id": order.order_id,
        }

        try:
            created = self._request_json("POST", "/v2/orders", payload=payload)
        except error.HTTPError as exc:
            message = self._read_error_message(exc)
            return [
                ExecutionReport(
                    order_id=order.order_id,
                    symbol=order.symbol,
                    status="rejected",
                    quantity=order.quantity,
                    filled_quantity=0,
                    average_fill_price=0.0,
                    fee=0.0,
                    reported_at=submitted_at,
                    broker_order_id=order.order_id,
                    message=message,
                )
            ]

        submitted_at = self._parse_reported_at(created, submitted_at)
        broker_order_id = str(created.get("id", order.order_id))
        reports = [
            ExecutionReport(
                order_id=order.order_id,
                symbol=order.symbol,
                status="submitted",
                quantity=order.quantity,
                filled_quantity=0,
                average_fill_price=0.0,
                fee=0.0,
                reported_at=submitted_at,
                broker_order_id=broker_order_id,
                message="submitted to alpaca",
            )
        ]

        current = created
        for attempt in range(self.poll_attempts):
            normalized = self._normalize_status(str(current.get("status", "")))
            if normalized in ("filled", "rejected", "cancelled", "expired", "partially_filled"):
                break
            if attempt < self.poll_attempts - 1:
                time.sleep(self.poll_interval_seconds)
                current = self._request_json(
                    "GET",
                    "/v2/orders:by_client_order_id",
                    query={"client_order_id": order.order_id},
                )

        final_report = self._build_report_from_order(order, current, broker_order_id, submitted_at)
        if final_report.status != "submitted":
            reports.append(final_report)
        return reports

    def _build_report_from_order(
        self,
        order,
        raw: dict,
        broker_order_id: str,
        fallback_timestamp,
    ) -> ExecutionReport:
        normalized = self._normalize_status(str(raw.get("status", "")))
        filled_qty = int(float(raw.get("filled_qty", 0) or 0))
        signed_filled_qty = filled_qty if order.quantity >= 0 else -filled_qty
        fill_price_raw = raw.get("filled_avg_price")
        fill_price = float(fill_price_raw) if fill_price_raw not in (None, "") else 0.0
        reported_at = self._parse_reported_at(raw, fallback_timestamp)

        message = "alpaca status={}".format(raw.get("status", "unknown"))
        if normalized == "accepted":
            message = "accepted by alpaca"
        elif normalized == "partially_filled":
            message = "partially filled by alpaca"
        elif normalized == "filled":
            message = "filled by alpaca"

        return ExecutionReport(
            order_id=order.order_id,
            symbol=order.symbol,
            status=normalized,
            quantity=order.quantity,
            filled_quantity=signed_filled_qty,
            average_fill_price=fill_price,
            fee=0.0,
            reported_at=reported_at,
            broker_order_id=str(raw.get("id", broker_order_id)),
            message=message,
        )

    def _normalize_status(self, raw_status: str) -> str:
        status = raw_status.strip().lower()
        if status in ("fill", "filled"):
            return "filled"
        if status in ("partial_fill", "partially_filled"):
            return "partially_filled"
        if status in ("accepted", "new", "pending_new", "accepted_for_bidding", "pending_replace", "pending_cancel", "replaced", "done_for_day", "stopped", "suspended", "calculated"):
            return "accepted"
        if status in ("canceled", "cancelled"):
            return "cancelled"
        if status in ("rejected", "order_replace_rejected", "order_cancel_rejected"):
            return "rejected"
        if status == "expired":
            return "expired"
        return "accepted"

    def _request_json(
        self,
        method: str,
        path: str,
        payload: Optional[dict] = None,
        query: Optional[dict] = None,
    ) -> dict:
        url = "{}{}".format(self.base_url, path)
        if query:
            url = "{}?{}".format(url, parse.urlencode(query))

        data = None
        headers = {
            "accept": "application/json",
            "APCA-API-KEY-ID": self.api_key,
            "APCA-API-SECRET-KEY": self.secret_key,
        }
        if payload is not None:
            headers["content-type"] = "application/json"
            data = json.dumps(payload).encode("utf-8")

        http_request = request.Request(
            url,
            data=data,
            headers=headers,
            method=method,
        )
        with request.urlopen(http_request, timeout=self.timeout) as response:
            return json.loads(response.read().decode("utf-8"))

    def _parse_reported_at(self, raw: dict, fallback):
        for field in ("filled_at", "updated_at", "submitted_at", "created_at"):
            value = raw.get(field)
            if value:
                return parse_timestamp(str(value))
        return fallback

    def _read_error_message(self, exc: error.HTTPError) -> str:
        try:
            payload = json.loads(exc.read().decode("utf-8"))
        except Exception:
            return "alpaca request failed with status {}".format(exc.code)
        return str(payload.get("message", "alpaca request failed"))


class OrderStateMachine:
    valid_transitions = {
        "created": ("submitted", "rejected", "cancelled", "expired"),
        "submitted": ("accepted", "partially_filled", "filled", "rejected", "cancelled", "expired"),
        "accepted": ("partially_filled", "filled", "cancelled", "rejected", "expired"),
        "partially_filled": ("partially_filled", "filled", "cancelled", "rejected", "expired"),
        "filled": (),
        "rejected": (),
        "cancelled": (),
        "expired": (),
    }

    def __init__(self) -> None:
        self._states: Dict[str, str] = {}

    def register(self, order_id: str) -> None:
        self._states[order_id] = "created"

    def apply(self, report: ExecutionReport) -> str:
        current = self._states.get(report.order_id, "created")
        allowed = self.valid_transitions.get(current, ())
        if report.status not in allowed and report.status != current:
            raise ValueError(
                "Invalid transition for {}: {} -> {}".format(
                    report.order_id, current, report.status
                )
            )
        self._states[report.order_id] = report.status
        return report.status

    def get(self, order_id: str) -> str:
        return self._states.get(order_id, "created")
