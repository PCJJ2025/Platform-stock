import json
import os
import tempfile
import unittest
from unittest import mock

from agent_eco.broker import AlpacaBrokerAdapter, OrderStateMachine, PaperBrokerAdapter
from agent_eco.cli import build_config_from_values, resolve_strategy_description
from agent_eco.config import TradingConfig
from agent_eco.data import (
    AlpacaHistoricalFeed,
    AlphaVantageCsvFeed,
    FinnhubCandleFeed,
    normalize_http_base_url,
    parse_timestamp,
)
from agent_eco.llm import (
    AnthropicMessagesNewsAnalyzer,
    AnthropicMessagesStrategyInterpreter,
    HeuristicNewsAnalyzer,
    HeuristicStrategyDecider,
    HeuristicStrategyInterpreter,
)
from agent_eco.news import FinnhubNewsFeed
from agent_eco.models import (
    EnrichedSignal,
    EnrichedSignalBatch,
    MarketSnapshot,
    NewsSentiment,
    Order,
    OrderBatch,
    Signal,
)
from agent_eco.runtime import build_demo_runtime
from agent_eco.web import default_form_values, merge_form_values, render_page, run_backtest_from_form


class FakeHTTPResponse:
    def __init__(self, payload: str) -> None:
        self.payload = payload

    def read(self) -> bytes:
        return self.payload.encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        return False


class BacktestTests(unittest.TestCase):
    def test_demo_runtime_produces_reports_fills_and_snapshots(self) -> None:
        runtime = build_demo_runtime()
        result = runtime.run()

        self.assertGreater(result.final_nav, 0.0)
        self.assertGreater(len(result.execution_reports), 0)
        self.assertGreater(len(result.fills), 0)
        self.assertGreater(len(result.daily_snapshots), 5)
        self.assertTrue(
            any("news-research fused" in decision for decision in result.decisions)
        )

    def test_blocked_symbol_is_not_traded(self) -> None:
        runtime = build_demo_runtime(
            config=TradingConfig(blocked_symbols=("ALPHA",))
        )
        result = runtime.run()

        traded_symbols = {fill.symbol for fill in result.fills}
        self.assertNotIn("ALPHA", traded_symbols)

    def test_single_name_exposure_stays_under_cap(self) -> None:
        config = TradingConfig(max_position_weight=0.35)
        runtime = build_demo_runtime(config=config)
        result = runtime.run()

        for snapshot in result.daily_snapshots:
            if snapshot.nav <= 0:
                continue
            for symbol, quantity in snapshot.positions.items():
                price = snapshot.prices.get(symbol, 0.0)
                weight = (quantity * price) / snapshot.nav
                self.assertLessEqual(weight, config.max_position_weight + 0.02)

    def test_paper_broker_and_state_machine(self) -> None:
        broker = PaperBrokerAdapter()
        state_machine = OrderStateMachine()
        order = Order(
            order_id="ord-1",
            symbol="ALPHA",
            quantity=10,
            reference_price=100.0,
            created_at=parse_timestamp("2026-01-09"),
        )
        batch = OrderBatch(date=parse_timestamp("2026-01-09"), orders=[order])
        snapshot = MarketSnapshot(
            date=parse_timestamp("2026-01-10"),
            prices={"ALPHA": 101.0},
            volumes={"ALPHA": 1000},
        )
        state_machine.register(order.order_id)

        reports = broker.execute(batch, snapshot, TradingConfig())
        statuses = []
        for report in reports:
            statuses.append(state_machine.apply(report))

        self.assertEqual(statuses, ["submitted", "accepted", "filled"])
        self.assertEqual(state_machine.get(order.order_id), "filled")

    def test_alpha_vantage_csv_parser(self) -> None:
        payload = (
            "timestamp,open,high,low,close,volume\n"
            "2026-01-10,100,101,99,100.5,10000\n"
            "2026-01-09,99,100,98,99.5,9500\n"
        )
        feed = AlphaVantageCsvFeed(api_key="demo", symbols=("IBM",))
        bars = feed._parse_csv_payload("IBM", payload)

        self.assertEqual(len(bars), 2)
        self.assertEqual(bars[0].symbol, "IBM")
        self.assertEqual(bars[0].close, 99.5)

    def test_anthropic_news_analyzer_falls_back_without_key(self) -> None:
        analyzer = AnthropicMessagesNewsAnalyzer(
            api_key="",
            model="claude-sonnet-4-20250514",
            fallback=HeuristicNewsAnalyzer(),
        )
        sentiment = analyzer.analyze(
            Signal(symbol="ALPHA", score=0.05, reason="trend up"),
            [],
        )
        self.assertEqual(sentiment.score, 0.0)
        self.assertEqual(sentiment.summary, "no recent news")

    @mock.patch("agent_eco.llm.request.urlopen")
    def test_anthropic_news_analyzer_parses_messages_response(self, mock_urlopen) -> None:
        mock_urlopen.return_value = FakeHTTPResponse(
            json.dumps(
                {
                    "content": [
                        {
                            "type": "text",
                            "text": '{"sentiment_score": 0.45, "summary": "positive catalyst"}',
                        }
                    ]
                }
            )
        )
        analyzer = AnthropicMessagesNewsAnalyzer(
            api_key="demo",
            model="claude-sonnet-4-20250514",
        )

        sentiment = analyzer.analyze(
            Signal(symbol="ALPHA", score=0.05, reason="trend up"),
            [
                mock.Mock(
                    headline="Alpha signs major contract",
                    summary="Revenue impact is material.",
                    source="DemoNews",
                )
            ],
        )

        self.assertEqual(sentiment.symbol, "ALPHA")
        self.assertAlmostEqual(sentiment.score, 0.45)
        self.assertEqual(sentiment.summary, "positive catalyst")

    def test_heuristic_strategy_interpreter_extracts_core_constraints(self) -> None:
        interpreter = HeuristicStrategyInterpreter()
        profile = interpreter.interpret(
            "保守型策略，最多持有2只股票，只在正面新闻下买入，出现负面新闻就卖出。"
        )

        self.assertEqual(profile.max_active_positions, 2)
        self.assertTrue(profile.require_positive_news_for_entry)
        self.assertTrue(profile.sell_on_negative_news)
        self.assertGreaterEqual(profile.minimum_conviction, 0.05)

    def test_heuristic_strategy_decider_filters_and_trims_positions(self) -> None:
        profile = HeuristicStrategyInterpreter().interpret(
            "保守型策略，最多持有1只股票，只在正面新闻下买入，出现负面新闻就卖出。"
        )
        decider = HeuristicStrategyDecider()
        batch = EnrichedSignalBatch(
            date=parse_timestamp("2026-01-10"),
            enriched_signals=[
                EnrichedSignal(
                    signal=Signal(symbol="ALPHA", score=0.08, reason="trend up"),
                    sentiment=NewsSentiment(
                        symbol="ALPHA",
                        score=0.6,
                        summary="positive coverage",
                        article_count=2,
                    ),
                ),
                EnrichedSignal(
                    signal=Signal(symbol="BETA", score=0.09, reason="trend up"),
                    sentiment=NewsSentiment(
                        symbol="BETA",
                        score=-0.5,
                        summary="negative coverage",
                        article_count=2,
                    ),
                ),
            ],
        )

        result = decider.decide(
            profile,
            batch,
            current_positions={"BETA": 10},
        )
        decisions = {item.symbol: item for item in result.decisions}

        self.assertEqual(decisions["ALPHA"].action, "buy")
        self.assertEqual(decisions["BETA"].action, "sell")

    def test_anthropic_strategy_interpreter_falls_back_without_key(self) -> None:
        interpreter = AnthropicMessagesStrategyInterpreter(
            api_key="",
            model="claude-sonnet-4-20250514",
            fallback=HeuristicStrategyInterpreter(),
        )
        profile = interpreter.interpret("最多持有3只，负面新闻卖出。")

        self.assertEqual(profile.max_active_positions, 3)
        self.assertTrue(profile.sell_on_negative_news)

    def test_parse_timestamp_supports_nanosecond_iso_strings(self) -> None:
        parsed = parse_timestamp("2026-06-08T17:35:19.613372089+00:00")
        self.assertEqual(parsed.isoformat(), "2026-06-08T17:35:19.613372+00:00")

    def test_resolve_strategy_description_prefers_inline_text(self) -> None:
        with tempfile.NamedTemporaryFile("w+", encoding="utf-8", delete=True) as handle:
            handle.write("file strategy")
            handle.flush()
            resolved = resolve_strategy_description("inline strategy", handle.name)
        self.assertEqual(resolved, "inline strategy")

    def test_build_config_from_values_uses_environment_fallbacks(self) -> None:
        with mock.patch.dict(
            os.environ,
            {
                "FINNHUB_API_KEY": "demo-finnhub",
                "ALPACA_API_KEY": "demo-alpaca",
                "ALPACA_SECRET_KEY": "demo-secret",
                "ANTHROPIC_API_KEY": "demo-anthropic",
            },
            clear=True,
        ):
            config = build_config_from_values(
                {
                    "symbols": "msft nvda",
                    "blocked_symbol": "tsla, gme",
                    "alpaca_live": "0",
                }
            )

        self.assertEqual(config.symbols, ("MSFT", "NVDA"))
        self.assertEqual(config.blocked_symbols, ("GME", "TSLA"))
        self.assertEqual(config.finnhub_api_key, "demo-finnhub")
        self.assertEqual(config.alpaca_api_key, "demo-alpaca")
        self.assertEqual(config.alpaca_secret_key, "demo-secret")
        self.assertEqual(config.anthropic_api_key, "demo-anthropic")
        self.assertTrue(config.alpaca_paper)

    def test_web_helpers_run_sample_backtest_and_render_page(self) -> None:
        values = merge_form_values(default_form_values())
        values["market_data_mode"] = "csv"
        values["news_data_mode"] = "csv"
        values["broker_mode"] = "paper"
        values["data"] = "data/sample_prices.csv"
        values["news_data"] = "data/sample_news.csv"

        _config, result = run_backtest_from_form(values)
        page = render_page(values, result=result)

        self.assertGreater(result.final_nav, 0.0)
        self.assertIn("结果面板", page)
        self.assertIn("NAV 曲线", page)
        self.assertIn("文本报告", page)

    def test_normalize_http_base_url_strips_trailing_v2(self) -> None:
        normalized = normalize_http_base_url(
            "https://paper-api.alpaca.markets/v2",
            "https://paper-api.alpaca.markets",
        )
        self.assertEqual(normalized, "https://paper-api.alpaca.markets")

    def test_finnhub_candle_parser(self) -> None:
        payload = {
            "c": [99.5, 100.5],
            "t": [1736467200, 1736553600],
            "v": [9500, 10000],
            "s": "ok",
        }
        feed = FinnhubCandleFeed(api_key="demo", symbols=("AAPL",))
        bars = feed._parse_candle_payload("AAPL", payload)

        self.assertEqual(len(bars), 2)
        self.assertEqual(bars[0].symbol, "AAPL")
        self.assertEqual(bars[1].close, 100.5)
        self.assertEqual(bars[1].volume, 10000)

    def test_alpaca_historical_bar_parser(self) -> None:
        payload = {
            "bars": [
                {"t": "2026-06-02T04:00:00Z", "c": 201.5, "v": 1001000},
                {"t": "2026-06-03T04:00:00Z", "c": 203.0, "v": 1002000},
            ],
            "symbol": "AAPL",
            "next_page_token": None,
        }
        feed = AlpacaHistoricalFeed(
            api_key="key",
            secret_key="secret",
            symbols=("AAPL",),
        )
        bars = feed._parse_bars_payload("AAPL", payload)

        self.assertEqual(len(bars), 2)
        self.assertEqual(bars[0].symbol, "AAPL")
        self.assertEqual(bars[1].close, 203.0)
        self.assertEqual(bars[1].volume, 1002000)

    @mock.patch("agent_eco.news.request.urlopen")
    def test_finnhub_news_feed_maps_articles(self, mock_urlopen) -> None:
        mock_urlopen.return_value = FakeHTTPResponse(
            json.dumps(
                [
                    {
                        "datetime": 1736467200,
                        "headline": "Alpha beats estimates",
                        "summary": "Demand remained strong.",
                        "source": "DemoNews",
                    }
                ]
            )
        )
        feed = FinnhubNewsFeed(api_key="demo", cache_dir="", cache_ttl_seconds=0)

        articles = feed.articles_for(
            as_of=parse_timestamp("2025-01-11"),
            symbols=("ALPHA",),
            lookback_days=3,
        )

        self.assertEqual(len(articles["ALPHA"]), 1)
        self.assertEqual(articles["ALPHA"][0].headline, "Alpha beats estimates")
        self.assertEqual(
            feed.stats(),
            {
                "queries": 1,
                "range_cache_hits": 0,
                "disk_cache_hits": 0,
                "network_requests": 1,
            },
        )

    @mock.patch("agent_eco.news.request.urlopen")
    def test_finnhub_news_feed_incrementally_caches_overlapping_ranges(self, mock_urlopen) -> None:
        requested_urls = []

        def fake_urlopen(http_request, timeout=20):
            requested_urls.append(http_request.full_url)
            if "from=2025-01-08&to=2025-01-11" in http_request.full_url:
                return FakeHTTPResponse(
                    json.dumps(
                        [
                            {
                                "datetime": 1736467200,
                                "headline": "Alpha Jan 10 update",
                                "summary": "Range one",
                                "source": "DemoNews",
                            }
                        ]
                    )
                )
            if "from=2025-01-07&to=2025-01-07" in http_request.full_url:
                return FakeHTTPResponse(
                    json.dumps(
                        [
                            {
                                "datetime": 1736294400,
                                "headline": "Alpha Jan 8 update",
                                "summary": "Left edge",
                                "source": "DemoNews",
                            }
                        ]
                    )
                )
            if "from=2025-01-12&to=2025-01-12" in http_request.full_url:
                return FakeHTTPResponse(
                    json.dumps(
                        [
                            {
                                "datetime": 1736640000,
                                "headline": "Alpha Jan 12 update",
                                "summary": "Right edge",
                                "source": "DemoNews",
                            }
                        ]
                    )
                )
            raise AssertionError("Unexpected Finnhub URL: {}".format(http_request.full_url))

        mock_urlopen.side_effect = fake_urlopen
        feed = FinnhubNewsFeed(api_key="demo", cache_dir="", cache_ttl_seconds=0)

        first = feed.articles_for(
            as_of=parse_timestamp("2025-01-11"),
            symbols=("ALPHA",),
            lookback_days=3,
        )
        second = feed.articles_for(
            as_of=parse_timestamp("2025-01-10"),
            symbols=("ALPHA",),
            lookback_days=3,
        )
        third = feed.articles_for(
            as_of=parse_timestamp("2025-01-12"),
            symbols=("ALPHA",),
            lookback_days=3,
        )

        self.assertEqual(len(requested_urls), 3)
        self.assertIn("from=2025-01-08&to=2025-01-11", requested_urls[0])
        self.assertIn("from=2025-01-07&to=2025-01-07", requested_urls[1])
        self.assertIn("from=2025-01-12&to=2025-01-12", requested_urls[2])
        self.assertEqual(first["ALPHA"][0].headline, "Alpha Jan 10 update")
        self.assertEqual(second["ALPHA"][-1].headline, "Alpha Jan 8 update")
        self.assertEqual(third["ALPHA"][0].headline, "Alpha Jan 12 update")
        self.assertEqual(
            feed.stats(),
            {
                "queries": 3,
                "range_cache_hits": 0,
                "disk_cache_hits": 0,
                "network_requests": 3,
            },
        )

    @mock.patch("agent_eco.news.request.urlopen")
    def test_finnhub_news_feed_reuses_disk_cache_across_instances(self, mock_urlopen) -> None:
        mock_urlopen.return_value = FakeHTTPResponse(
            json.dumps(
                [
                    {
                        "datetime": 1736467200,
                        "headline": "Alpha cached article",
                        "summary": "Persisted to disk.",
                        "source": "DemoNews",
                    }
                ]
            )
        )

        with tempfile.TemporaryDirectory() as cache_dir:
            first_feed = FinnhubNewsFeed(
                api_key="demo",
                cache_dir=cache_dir,
                cache_ttl_seconds=3600,
            )
            first = first_feed.articles_for(
                as_of=parse_timestamp("2025-01-11"),
                symbols=("ALPHA",),
                lookback_days=3,
            )
            self.assertEqual(mock_urlopen.call_count, 1)

            second_feed = FinnhubNewsFeed(
                api_key="demo",
                cache_dir=cache_dir,
                cache_ttl_seconds=3600,
            )
            second = second_feed.articles_for(
                as_of=parse_timestamp("2025-01-11"),
                symbols=("ALPHA",),
                lookback_days=3,
            )

        self.assertEqual(mock_urlopen.call_count, 1)
        self.assertEqual(first["ALPHA"][0].headline, "Alpha cached article")
        self.assertEqual(second["ALPHA"][0].headline, "Alpha cached article")
        self.assertEqual(
            second_feed.stats(),
            {
                "queries": 1,
                "range_cache_hits": 1,
                "disk_cache_hits": 1,
                "network_requests": 0,
            },
        )

    @mock.patch("agent_eco.news.request.urlopen")
    def test_finnhub_news_feed_refetches_when_disk_cache_is_stale(self, mock_urlopen) -> None:
        mock_urlopen.side_effect = [
            FakeHTTPResponse(
                json.dumps(
                    [
                        {
                            "datetime": 1736467200,
                            "headline": "Alpha first fetch",
                            "summary": "Fresh network response.",
                            "source": "DemoNews",
                        }
                    ]
                )
            ),
            FakeHTTPResponse(
                json.dumps(
                    [
                        {
                            "datetime": 1736467200,
                            "headline": "Alpha refreshed fetch",
                            "summary": "Refetched after TTL expiry.",
                            "source": "DemoNews",
                        }
                    ]
                )
            ),
        ]

        with tempfile.TemporaryDirectory() as cache_dir:
            first_feed = FinnhubNewsFeed(
                api_key="demo",
                cache_dir=cache_dir,
                cache_ttl_seconds=1,
            )
            first_feed.articles_for(
                as_of=parse_timestamp("2025-01-11"),
                symbols=("ALPHA",),
                lookback_days=3,
            )

            cache_path = first_feed._cache_path("ALPHA")
            payload = json.loads(cache_path.read_text(encoding="utf-8"))
            payload["fetched_at"] = "2024-01-01T00:00:00"
            cache_path.write_text(json.dumps(payload), encoding="utf-8")

            second_feed = FinnhubNewsFeed(
                api_key="demo",
                cache_dir=cache_dir,
                cache_ttl_seconds=1,
            )
            second = second_feed.articles_for(
                as_of=parse_timestamp("2025-01-11"),
                symbols=("ALPHA",),
                lookback_days=3,
            )

        self.assertEqual(mock_urlopen.call_count, 2)
        self.assertEqual(second["ALPHA"][0].headline, "Alpha refreshed fetch")
        self.assertEqual(
            second_feed.stats(),
            {
                "queries": 1,
                "range_cache_hits": 0,
                "disk_cache_hits": 0,
                "network_requests": 1,
            },
        )

    @mock.patch("agent_eco.broker.time.sleep", return_value=None)
    @mock.patch("agent_eco.broker.request.urlopen")
    def test_alpaca_broker_submits_and_polls_order(self, mock_urlopen, _mock_sleep) -> None:
        mock_urlopen.side_effect = [
            FakeHTTPResponse(
                json.dumps(
                    {
                        "id": "alpaca-1",
                        "status": "new",
                        "filled_qty": "0",
                        "submitted_at": "2026-01-10T14:30:00Z",
                    }
                )
            ),
            FakeHTTPResponse(
                json.dumps(
                    {
                        "id": "alpaca-1",
                        "status": "filled",
                        "filled_qty": "10",
                        "filled_avg_price": "101.25",
                        "filled_at": "2026-01-10T14:30:02Z",
                    }
                )
            ),
        ]
        adapter = AlpacaBrokerAdapter(
            api_key="key",
            secret_key="secret",
            poll_attempts=2,
            poll_interval_seconds=0.0,
        )
        order = Order(
            order_id="ord-1",
            symbol="AAPL",
            quantity=10,
            reference_price=101.0,
            created_at=parse_timestamp("2026-01-10T14:29:59"),
        )
        reports = adapter.execute(
            OrderBatch(date=parse_timestamp("2026-01-10T14:29:59"), orders=[order]),
            MarketSnapshot(
                date=parse_timestamp("2026-01-10T14:30:00"),
                prices={"AAPL": 101.0},
                volumes={"AAPL": 1000},
            ),
            TradingConfig(),
        )

        self.assertEqual([report.status for report in reports], ["submitted", "filled"])
        self.assertEqual(reports[-1].broker_order_id, "alpaca-1")
        self.assertEqual(reports[-1].filled_quantity, 10)
        self.assertEqual(reports[-1].average_fill_price, 101.25)


if __name__ == "__main__":
    unittest.main()
