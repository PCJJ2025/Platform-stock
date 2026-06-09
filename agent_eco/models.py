from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, List


@dataclass(frozen=True)
class Bar:
    date: datetime
    symbol: str
    close: float
    volume: int


@dataclass(frozen=True)
class MarketSnapshot:
    date: datetime
    prices: Dict[str, float]
    volumes: Dict[str, int]


@dataclass(frozen=True)
class Signal:
    symbol: str
    score: float
    reason: str


@dataclass(frozen=True)
class SignalBatch:
    date: datetime
    signals: List[Signal]


@dataclass(frozen=True)
class NewsArticle:
    published_at: datetime
    symbol: str
    headline: str
    summary: str
    source: str


@dataclass(frozen=True)
class NewsSentiment:
    symbol: str
    score: float
    summary: str
    article_count: int


@dataclass(frozen=True)
class NewsAnalysisBatch:
    date: datetime
    sentiments: List[NewsSentiment]


@dataclass(frozen=True)
class StrategyProfile:
    raw_description: str
    summary: str
    max_active_positions: int
    require_positive_news_for_entry: bool
    sell_on_negative_news: bool
    minimum_conviction: float


@dataclass(frozen=True)
class EnrichedSignal:
    signal: Signal
    sentiment: NewsSentiment


@dataclass(frozen=True)
class EnrichedSignalBatch:
    date: datetime
    enriched_signals: List[EnrichedSignal]


@dataclass(frozen=True)
class StrategyDecision:
    symbol: str
    action: str
    conviction: float
    rationale: str


@dataclass(frozen=True)
class StrategyDecisionBatch:
    date: datetime
    summary: str
    decisions: List[StrategyDecision]


@dataclass(frozen=True)
class TargetWeights:
    date: datetime
    weights: Dict[str, float]
    rationale: str


@dataclass(frozen=True)
class Order:
    order_id: str
    symbol: str
    quantity: int
    reference_price: float
    created_at: datetime


@dataclass(frozen=True)
class OrderBatch:
    date: datetime
    orders: List[Order]


@dataclass(frozen=True)
class ExecutionReport:
    order_id: str
    symbol: str
    status: str
    quantity: int
    filled_quantity: int
    average_fill_price: float
    fee: float
    reported_at: datetime
    broker_order_id: str
    message: str = ""


@dataclass(frozen=True)
class ExecutionReportBatch:
    date: datetime
    reports: List[ExecutionReport]


@dataclass(frozen=True)
class Fill:
    symbol: str
    quantity: int
    fill_price: float
    traded_notional: float
    fee: float
    filled_at: datetime


@dataclass(frozen=True)
class FillBatch:
    date: datetime
    fills: List[Fill]


@dataclass(frozen=True)
class PortfolioSnapshot:
    date: datetime
    nav: float
    cash: float
    positions: Dict[str, int]
    prices: Dict[str, float]


@dataclass
class PortfolioState:
    cash: float
    positions: Dict[str, int] = field(default_factory=dict)
    last_prices: Dict[str, float] = field(default_factory=dict)
    execution_reports: List[ExecutionReport] = field(default_factory=list)
    fills: List[Fill] = field(default_factory=list)
    daily_snapshots: List[PortfolioSnapshot] = field(default_factory=list)
    decisions: List[str] = field(default_factory=list)

    def nav(self) -> float:
        gross = sum(
            quantity * self.last_prices.get(symbol, 0.0)
            for symbol, quantity in self.positions.items()
        )
        return self.cash + gross

    def mark_to_market(self, snapshot: MarketSnapshot) -> None:
        self.last_prices.update(snapshot.prices)

    def record_snapshot(self, as_of: datetime) -> PortfolioSnapshot:
        snapshot = PortfolioSnapshot(
            date=as_of,
            nav=self.nav(),
            cash=self.cash,
            positions=dict(self.positions),
            prices=dict(self.last_prices),
        )
        self.daily_snapshots.append(snapshot)
        return snapshot


@dataclass(frozen=True)
class BacktestResult:
    final_nav: float
    total_return: float
    max_drawdown: float
    strategy_summary: str
    source_stats: Dict[str, Dict[str, int]]
    execution_reports: List[ExecutionReport]
    fills: List[Fill]
    daily_snapshots: List[PortfolioSnapshot]
    decisions: List[str]
