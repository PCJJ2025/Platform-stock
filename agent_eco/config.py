from __future__ import annotations

from dataclasses import dataclass
from typing import Tuple


@dataclass(frozen=True)
class TradingConfig:
    initial_cash: float = 100_000.0
    short_window: int = 3
    long_window: int = 5
    momentum_window: int = 5
    min_signal_score: float = 0.01
    max_position_weight: float = 0.35
    max_gross_leverage: float = 1.0
    min_rebalance_weight_change: float = 0.03
    slippage_bps: float = 5.0
    commission_bps: float = 1.0
    blocked_symbols: Tuple[str, ...] = ()
    symbols: Tuple[str, ...] = ()
    market_data_mode: str = "csv"
    price_data_path: str = "data/sample_prices.csv"
    alphavantage_api_key: str = ""
    alphavantage_function: str = "TIME_SERIES_DAILY"
    alphavantage_interval: str = "5min"
    alphavantage_outputsize: str = "compact"
    finnhub_api_key: str = ""
    finnhub_resolution: str = "D"
    finnhub_lookback_days: int = 60
    news_data_mode: str = "csv"
    news_data_path: str = "data/sample_news.csv"
    news_lookback_days: int = 3
    news_sentiment_weight: float = 0.35
    news_cache_dir: str = ".cache/finnhub_news"
    news_cache_ttl_seconds: int = 21_600
    strategy_mode: str = "disabled"
    strategy_description: str = ""
    llm_mode: str = "heuristic"
    anthropic_api_key: str = ""
    anthropic_base_url: str = "https://api.anthropic.com"
    anthropic_model: str = "claude-sonnet-4-20250514"
    broker_mode: str = "paper"
    alpaca_api_key: str = ""
    alpaca_secret_key: str = ""
    alpaca_paper: bool = True
    alpaca_base_url: str = ""
    alpaca_data_base_url: str = "https://data.alpaca.markets"
    alpaca_data_feed: str = "iex"
    alpaca_data_timeframe: str = "1Day"
    alpaca_data_lookback_days: int = 60
    alpaca_data_adjustment: str = "raw"
    alpaca_data_limit: int = 1000
    alpaca_order_poll_attempts: int = 3
    alpaca_order_poll_interval_seconds: float = 0.5
    broker_base_url: str = ""
    broker_api_key: str = ""
