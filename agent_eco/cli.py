from __future__ import annotations

import argparse
import os
from pathlib import Path
from typing import Any, Iterable, List, Mapping, Optional

from .config import TradingConfig
from .reporting import format_text_report, result_to_json
from .runtime import build_demo_runtime


def load_env_file(path: str = ".env") -> None:
    env_path = Path(path)
    if not env_path.exists():
        return

    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def resolve_strategy_description(inline_text: str, file_path: str) -> str:
    if inline_text.strip():
        return inline_text.strip()
    if not file_path.strip():
        return ""
    path = Path(file_path)
    if not path.exists():
        raise FileNotFoundError("Strategy description file not found: {}".format(file_path))
    return path.read_text(encoding="utf-8").strip()


def parse_token_list(value: Any) -> List[str]:
    if value is None:
        return []
    if isinstance(value, str):
        normalized = value.replace(",", " ").replace("\n", " ")
        return [item.strip().upper() for item in normalized.split() if item.strip()]
    if isinstance(value, Iterable) and not isinstance(value, (bytes, bytearray)):
        tokens: List[str] = []
        for item in value:
            tokens.extend(parse_token_list(item))
        return tokens
    rendered = str(value).strip()
    return [rendered.upper()] if rendered else []


def parse_text_list(value: Any) -> List[str]:
    if value is None:
        return []
    if isinstance(value, str):
        normalized = value.replace("\n", ",")
        return [item.strip() for item in normalized.split(",") if item.strip()]
    if isinstance(value, Iterable) and not isinstance(value, (bytes, bytearray)):
        values: List[str] = []
        for item in value:
            values.extend(parse_text_list(item))
        return values
    rendered = str(value).strip()
    return [rendered] if rendered else []


def parse_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    rendered = str(value).strip().lower()
    if not rendered:
        return default
    return rendered in {"1", "true", "yes", "on", "live", "checked"}


def normalize_model_mode(value: Any, default: str) -> str:
    rendered = str(value or default).strip().lower()
    if rendered == "openai":
        return "anthropic"
    return rendered or default


def build_config_from_values(values: Mapping[str, Any]) -> TradingConfig:
    strategy_description = resolve_strategy_description(
        str(values.get("strategy_description", "") or ""),
        str(values.get("strategy_file", "") or ""),
    )
    alpaca_live = parse_bool(values.get("alpaca_live"), False)
    strategy_mode = normalize_model_mode(
        values.get("strategy_mode", os.getenv("STRATEGY_MODE", "disabled")),
        "disabled",
    )
    llm_mode = normalize_model_mode(
        values.get("llm_mode", os.getenv("LLM_MODE", "heuristic")),
        "heuristic",
    )

    return TradingConfig(
        initial_cash=float(values.get("cash", 100_000.0)),
        blocked_symbols=tuple(sorted(set(parse_token_list(values.get("blocked_symbol", []))))),
        symbols=tuple(sorted(set(parse_token_list(values.get("symbols", []))))),
        market_data_mode=str(values.get("market_data_mode", "csv")),
        price_data_path=str(values.get("data", "data/sample_prices.csv")),
        alphavantage_api_key=str(
            values.get("alphavantage_api_key", os.getenv("ALPHAVANTAGE_API_KEY", "")) or ""
        ),
        alphavantage_function=str(values.get("alphavantage_function", "TIME_SERIES_DAILY")),
        alphavantage_interval=str(values.get("alphavantage_interval", "5min")),
        alphavantage_outputsize=str(values.get("alphavantage_outputsize", "compact")),
        finnhub_api_key=str(values.get("finnhub_api_key", os.getenv("FINNHUB_API_KEY", "")) or ""),
        finnhub_resolution=str(values.get("finnhub_resolution", "D")),
        finnhub_lookback_days=int(values.get("finnhub_lookback_days", 60)),
        alpaca_data_base_url=str(
            values.get(
                "alpaca_data_base_url",
                os.getenv("ALPACA_DATA_BASE_URL", "https://data.alpaca.markets"),
            )
        ),
        alpaca_data_feed=str(values.get("alpaca_data_feed", os.getenv("ALPACA_DATA_FEED", "iex"))),
        alpaca_data_timeframe=str(
            values.get("alpaca_data_timeframe", os.getenv("ALPACA_DATA_TIMEFRAME", "1Day"))
        ),
        alpaca_data_lookback_days=int(
            values.get("alpaca_data_lookback_days", os.getenv("ALPACA_DATA_LOOKBACK_DAYS", 60))
        ),
        alpaca_data_adjustment=str(
            values.get("alpaca_data_adjustment", os.getenv("ALPACA_DATA_ADJUSTMENT", "raw"))
        ),
        alpaca_data_limit=int(values.get("alpaca_data_limit", os.getenv("ALPACA_DATA_LIMIT", 1000))),
        news_data_mode=str(values.get("news_data_mode", "csv")),
        news_data_path=str(values.get("news_data", "data/sample_news.csv")),
        news_lookback_days=int(values.get("news_lookback_days", 3)),
        news_sentiment_weight=float(values.get("news_sentiment_weight", 0.35)),
        news_cache_dir=str(values.get("news_cache_dir", os.getenv("NEWS_CACHE_DIR", ".cache/finnhub_news"))),
        news_cache_ttl_seconds=int(
            values.get("news_cache_ttl_seconds", os.getenv("NEWS_CACHE_TTL_SECONDS", 21600))
        ),
        strategy_mode=strategy_mode,
        strategy_description=strategy_description,
        llm_mode=llm_mode,
        anthropic_api_key=str(
            values.get("anthropic_api_key", os.getenv("ANTHROPIC_API_KEY", "")) or ""
        ),
        anthropic_model=str(
            values.get("anthropic_model", os.getenv("ANTHROPIC_MODEL", "claude-sonnet-4-20250514"))
        ),
        anthropic_base_url=str(
            values.get(
                "anthropic_base_url",
                os.getenv("ANTHROPIC_BASE_URL", "https://api.anthropic.com"),
            )
        ),
        broker_mode=str(values.get("broker_mode", "paper")),
        alpaca_api_key=str(values.get("alpaca_api_key", os.getenv("ALPACA_API_KEY", "")) or ""),
        alpaca_secret_key=str(
            values.get("alpaca_secret_key", os.getenv("ALPACA_SECRET_KEY", "")) or ""
        ),
        alpaca_paper=not alpaca_live,
        alpaca_base_url=str(values.get("alpaca_base_url", os.getenv("ALPACA_BASE_URL", "")) or ""),
        alpaca_order_poll_attempts=int(values.get("alpaca_order_poll_attempts", 3)),
        alpaca_order_poll_interval_seconds=float(
            values.get("alpaca_order_poll_interval_seconds", 0.5)
        ),
        broker_base_url=str(values.get("broker_base_url", os.getenv("BROKER_BASE_URL", "")) or ""),
        broker_api_key=str(values.get("broker_api_key", os.getenv("BROKER_API_KEY", "")) or ""),
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run a multi-agent investment research and trading simulation."
    )
    parser.add_argument(
        "--data",
        default="data/sample_prices.csv",
        help="CSV price file with columns: date,symbol,close,volume",
    )
    parser.add_argument(
        "--market-data-mode",
        choices=("csv", "alphavantage", "finnhub", "alpaca"),
        default="csv",
        help="Market data source.",
    )
    parser.add_argument(
        "--symbols",
        nargs="*",
        default=[],
        help="Universe symbols. Required for Alpha Vantage, Finnhub, and Alpaca market-data modes.",
    )
    parser.add_argument(
        "--alphavantage-api-key",
        default=os.getenv("ALPHAVANTAGE_API_KEY", ""),
        help="Alpha Vantage API key. Can also come from ALPHAVANTAGE_API_KEY.",
    )
    parser.add_argument(
        "--alphavantage-function",
        default="TIME_SERIES_DAILY",
        help="Alpha Vantage time series function, e.g. TIME_SERIES_DAILY or TIME_SERIES_INTRADAY.",
    )
    parser.add_argument(
        "--alphavantage-interval",
        default="5min",
        help="Alpha Vantage interval for intraday mode.",
    )
    parser.add_argument(
        "--alphavantage-outputsize",
        default="compact",
        help="Alpha Vantage output size.",
    )
    parser.add_argument(
        "--finnhub-api-key",
        default=os.getenv("FINNHUB_API_KEY", ""),
        help="Finnhub API key. Can also come from FINNHUB_API_KEY.",
    )
    parser.add_argument(
        "--finnhub-resolution",
        default="D",
        help="Finnhub candle resolution, e.g. 1, 5, 15, 30, 60, D, W, M.",
    )
    parser.add_argument(
        "--finnhub-lookback-days",
        default=60,
        type=int,
        help="How many calendar days of Finnhub candles to request.",
    )
    parser.add_argument(
        "--alpaca-data-base-url",
        default=os.getenv("ALPACA_DATA_BASE_URL", "https://data.alpaca.markets"),
        help="Alpaca market data base URL.",
    )
    parser.add_argument(
        "--alpaca-data-feed",
        default=os.getenv("ALPACA_DATA_FEED", "iex"),
        help="Alpaca market data feed, e.g. iex, sip, or delayed_sip.",
    )
    parser.add_argument(
        "--alpaca-data-timeframe",
        default=os.getenv("ALPACA_DATA_TIMEFRAME", "1Day"),
        help="Alpaca historical bars timeframe, e.g. 1Day, 1Hour, 5Min.",
    )
    parser.add_argument(
        "--alpaca-data-lookback-days",
        default=int(os.getenv("ALPACA_DATA_LOOKBACK_DAYS", "60")),
        type=int,
        help="How many calendar days of Alpaca historical bars to request.",
    )
    parser.add_argument(
        "--alpaca-data-adjustment",
        default=os.getenv("ALPACA_DATA_ADJUSTMENT", "raw"),
        help="Alpaca historical bar adjustment mode, e.g. raw, split, all.",
    )
    parser.add_argument(
        "--alpaca-data-limit",
        default=int(os.getenv("ALPACA_DATA_LIMIT", "1000")),
        type=int,
        help="Page size for Alpaca historical bar requests.",
    )
    parser.add_argument(
        "--news-data-mode",
        choices=("csv", "finnhub", "none"),
        default="csv",
        help="News source for the news research agent.",
    )
    parser.add_argument(
        "--news-data",
        default="data/sample_news.csv",
        help="CSV news file with columns: published_at,symbol,headline,summary,source",
    )
    parser.add_argument(
        "--news-lookback-days",
        default=3,
        type=int,
        help="How many days of recent news to consider per signal.",
    )
    parser.add_argument(
        "--news-sentiment-weight",
        default=0.35,
        type=float,
        help="How strongly news sentiment should scale technical signal strength.",
    )
    parser.add_argument(
        "--news-cache-dir",
        default=os.getenv("NEWS_CACHE_DIR", ".cache/finnhub_news"),
        help="Directory for persistent Finnhub news cache files.",
    )
    parser.add_argument(
        "--news-cache-ttl-seconds",
        default=int(os.getenv("NEWS_CACHE_TTL_SECONDS", "21600")),
        type=int,
        help="TTL for Finnhub news disk cache in seconds. Use 0 to disable disk caching.",
    )
    parser.add_argument(
        "--strategy-mode",
        choices=("disabled", "heuristic", "anthropic", "openai"),
        default=os.getenv("STRATEGY_MODE", "disabled"),
        help="How to turn a natural-language strategy description into trade decisions.",
    )
    parser.add_argument(
        "--strategy-description",
        default=os.getenv("STRATEGY_DESCRIPTION", ""),
        help="Inline natural-language trading strategy description.",
    )
    parser.add_argument(
        "--strategy-file",
        default=os.getenv("STRATEGY_DESCRIPTION_FILE", ""),
        help="Path to a UTF-8 strategy description file.",
    )
    parser.add_argument(
        "--llm-mode",
        choices=("heuristic", "anthropic", "openai"),
        default=os.getenv("LLM_MODE", "heuristic"),
        help="News analysis mode.",
    )
    parser.add_argument(
        "--anthropic-api-key",
        default=os.getenv("ANTHROPIC_API_KEY", ""),
        help="Anthropic API key. Can also come from ANTHROPIC_API_KEY.",
    )
    parser.add_argument(
        "--anthropic-model",
        default=os.getenv("ANTHROPIC_MODEL", "claude-sonnet-4-20250514"),
        help="Anthropic Claude model for news analysis.",
    )
    parser.add_argument(
        "--anthropic-base-url",
        default=os.getenv("ANTHROPIC_BASE_URL", "https://api.anthropic.com"),
        help="Anthropic-compatible base URL.",
    )
    parser.add_argument(
        "--broker-mode",
        choices=("paper", "alpaca", "rest"),
        default="paper",
        help="Broker adapter mode.",
    )
    parser.add_argument(
        "--alpaca-api-key",
        default=os.getenv("ALPACA_API_KEY", ""),
        help="Alpaca API key. Can also come from ALPACA_API_KEY.",
    )
    parser.add_argument(
        "--alpaca-secret-key",
        default=os.getenv("ALPACA_SECRET_KEY", ""),
        help="Alpaca API secret key. Can also come from ALPACA_SECRET_KEY.",
    )
    parser.add_argument(
        "--alpaca-paper",
        action="store_true",
        default=True,
        help="Use Alpaca paper trading endpoint. Enabled by default.",
    )
    parser.add_argument(
        "--alpaca-live",
        action="store_true",
        help="Use Alpaca live trading endpoint instead of paper.",
    )
    parser.add_argument(
        "--alpaca-base-url",
        default=os.getenv("ALPACA_BASE_URL", ""),
        help="Optional explicit Alpaca trading base URL.",
    )
    parser.add_argument(
        "--alpaca-order-poll-attempts",
        default=3,
        type=int,
        help="How many times to poll Alpaca order status after submission.",
    )
    parser.add_argument(
        "--alpaca-order-poll-interval-seconds",
        default=0.5,
        type=float,
        help="Delay between Alpaca order status polls.",
    )
    parser.add_argument(
        "--broker-base-url",
        default=os.getenv("BROKER_BASE_URL", ""),
        help="REST broker gateway base URL.",
    )
    parser.add_argument(
        "--broker-api-key",
        default=os.getenv("BROKER_API_KEY", ""),
        help="REST broker gateway API key.",
    )
    parser.add_argument(
        "--cash",
        default=100_000.0,
        type=float,
        help="Initial cash balance for the paper portfolio.",
    )
    parser.add_argument(
        "--blocked-symbol",
        action="append",
        default=[],
        help="Repeatable symbol blacklist enforced by the compliance agent.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Render the backtest result as JSON.",
    )
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    load_env_file()
    parser = build_parser()
    args = parser.parse_args(argv)
    config = build_config_from_values(vars(args))
    runtime = build_demo_runtime(data_path=args.data, config=config)
    result = runtime.run()

    if args.json:
        print(result_to_json(result))
    else:
        print(format_text_report(result))
    return 0
