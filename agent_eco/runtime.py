from __future__ import annotations

from typing import List, Optional, Sequence

from .agents import (
    ComplianceAgent,
    ExecutionAgent,
    MarketDataAgent,
    NewsResearchAgent,
    PortfolioAgent,
    ResearchAgent,
    RiskAgent,
    StrategyAgent,
)
from .agents.base import Agent
from .broker import AlpacaBrokerAdapter, PaperBrokerAdapter, RestBrokerAdapter
from .bus import RuntimeContext
from .config import TradingConfig
from .data import (
    AlpacaHistoricalFeed,
    AlphaVantageCsvFeed,
    CsvPriceFeed,
    FinnhubCandleFeed,
)
from .llm import (
    AnthropicMessagesNewsAnalyzer,
    AnthropicMessagesStrategyDecider,
    AnthropicMessagesStrategyInterpreter,
    HeuristicNewsAnalyzer,
    HeuristicStrategyDecider,
    HeuristicStrategyInterpreter,
    PassthroughStrategyDecider,
    PassthroughStrategyInterpreter,
)
from .models import BacktestResult, PortfolioState
from .news import CsvNewsFeed, FinnhubNewsFeed, NullNewsFeed
from .reporting import build_result


class MultiAgentRuntime:
    def __init__(
        self,
        market_data_agent: MarketDataAgent,
        agents: Sequence[Agent],
        config: TradingConfig,
        news_feed: Optional[object] = None,
        strategy_summary: str = "",
    ) -> None:
        self.market_data_agent = market_data_agent
        self.agents = list(agents)
        self.config = config
        self.news_feed = news_feed
        self.strategy_summary = strategy_summary

    def run(self) -> BacktestResult:
        portfolio = PortfolioState(cash=self.config.initial_cash)
        context = RuntimeContext(portfolio=portfolio, config=self.config)

        for snapshot in self.market_data_agent.snapshots():
            context.publish("market.snapshot", snapshot)
            self._drain(context)
            context.portfolio.mark_to_market(snapshot)
            context.portfolio.record_snapshot(snapshot.date)

        return build_result(
            context.portfolio,
            self.config.initial_cash,
            strategy_summary=self.strategy_summary,
            source_stats=self._collect_source_stats(),
        )

    def _drain(self, context: RuntimeContext) -> None:
        while context.has_messages():
            message = context.pop_message()
            if message is None:
                continue
            for agent in self.agents:
                if agent.handles(message.topic):
                    agent.handle(message, context)

    def _collect_source_stats(self) -> dict:
        source_stats = {}
        if self.news_feed is not None and hasattr(self.news_feed, "stats"):
            stats = self.news_feed.stats()
            if stats:
                source_stats["news"] = stats
        return source_stats


def build_demo_runtime(
    data_path: str = "data/sample_prices.csv",
    config: Optional[TradingConfig] = None,
) -> MultiAgentRuntime:
    runtime_config = config or TradingConfig(price_data_path=data_path)
    market_agent = MarketDataAgent(_build_market_data_feed(runtime_config).snapshots())
    news_feed = _build_news_feed(runtime_config)
    analyzer = _build_news_analyzer(runtime_config)
    strategy_profile = _build_strategy_profile(runtime_config)
    strategy_decider = _build_strategy_decider(runtime_config)
    broker = _build_broker(runtime_config)

    agents: List[Agent] = [
        ExecutionAgent(broker),
        PortfolioAgent(),
        ResearchAgent(),
        NewsResearchAgent(news_feed, analyzer),
        StrategyAgent(strategy_profile, strategy_decider),
        RiskAgent(),
        ComplianceAgent(),
    ]
    return MultiAgentRuntime(
        market_data_agent=market_agent,
        agents=agents,
        config=runtime_config,
        news_feed=news_feed,
        strategy_summary=strategy_profile.summary,
    )


def _build_market_data_feed(config: TradingConfig):
    if config.market_data_mode == "alpaca":
        return AlpacaHistoricalFeed(
            api_key=config.alpaca_api_key,
            secret_key=config.alpaca_secret_key,
            symbols=config.symbols,
            base_url=config.alpaca_data_base_url,
            feed=config.alpaca_data_feed,
            timeframe=config.alpaca_data_timeframe,
            lookback_days=config.alpaca_data_lookback_days,
            adjustment=config.alpaca_data_adjustment,
            limit=config.alpaca_data_limit,
        )
    if config.market_data_mode == "alphavantage":
        return AlphaVantageCsvFeed(
            api_key=config.alphavantage_api_key,
            symbols=config.symbols,
            function=config.alphavantage_function,
            interval=config.alphavantage_interval,
            outputsize=config.alphavantage_outputsize,
        )
    if config.market_data_mode == "finnhub":
        return FinnhubCandleFeed(
            api_key=config.finnhub_api_key,
            symbols=config.symbols,
            resolution=config.finnhub_resolution,
            lookback_days=config.finnhub_lookback_days,
        )
    return CsvPriceFeed(config.price_data_path, symbols=config.symbols)


def _build_news_feed(config: TradingConfig):
    if config.news_data_mode == "finnhub":
        return FinnhubNewsFeed(
            api_key=config.finnhub_api_key,
            cache_dir=config.news_cache_dir,
            cache_ttl_seconds=config.news_cache_ttl_seconds,
        )
    if config.news_data_mode == "csv":
        return CsvNewsFeed(config.news_data_path)
    return NullNewsFeed()


def _build_news_analyzer(config: TradingConfig):
    if config.llm_mode == "anthropic":
        return AnthropicMessagesNewsAnalyzer(
            api_key=config.anthropic_api_key,
            model=config.anthropic_model,
            base_url=config.anthropic_base_url,
            fallback=HeuristicNewsAnalyzer(),
        )
    return HeuristicNewsAnalyzer()


def _build_strategy_profile(config: TradingConfig):
    if config.strategy_mode == "anthropic":
        interpreter = AnthropicMessagesStrategyInterpreter(
            api_key=config.anthropic_api_key,
            model=config.anthropic_model,
            base_url=config.anthropic_base_url,
            fallback=HeuristicStrategyInterpreter(),
        )
        return interpreter.interpret(config.strategy_description)
    if config.strategy_mode == "heuristic":
        return HeuristicStrategyInterpreter().interpret(config.strategy_description)
    return PassthroughStrategyInterpreter().interpret(config.strategy_description)


def _build_strategy_decider(config: TradingConfig):
    if config.strategy_mode == "anthropic":
        return AnthropicMessagesStrategyDecider(
            api_key=config.anthropic_api_key,
            model=config.anthropic_model,
            base_url=config.anthropic_base_url,
            fallback=HeuristicStrategyDecider(),
        )
    if config.strategy_mode == "heuristic":
        return HeuristicStrategyDecider()
    return PassthroughStrategyDecider()


def _build_broker(config: TradingConfig):
    if config.broker_mode == "alpaca":
        return AlpacaBrokerAdapter(
            api_key=config.alpaca_api_key,
            secret_key=config.alpaca_secret_key,
            paper=config.alpaca_paper,
            base_url=config.alpaca_base_url,
            poll_attempts=config.alpaca_order_poll_attempts,
            poll_interval_seconds=config.alpaca_order_poll_interval_seconds,
        )
    if config.broker_mode == "rest":
        return RestBrokerAdapter(
            base_url=config.broker_base_url,
            api_key=config.broker_api_key,
        )
    return PaperBrokerAdapter()
