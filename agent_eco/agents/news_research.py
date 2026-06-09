from __future__ import annotations

from typing import List

from ..bus import Message, RuntimeContext
from ..models import (
    EnrichedSignal,
    EnrichedSignalBatch,
    NewsAnalysisBatch,
    NewsSentiment,
    Signal,
    SignalBatch,
)
from .base import Agent


class NewsResearchAgent(Agent):
    name = "news-research"
    subscriptions = ("research.technical_signals",)

    def __init__(self, news_feed: object, analyzer: object) -> None:
        self.news_feed = news_feed
        self.analyzer = analyzer

    def handle(self, message: Message, context: RuntimeContext) -> None:
        batch = message.payload
        if not isinstance(batch, SignalBatch):
            return

        articles_by_symbol = self.news_feed.articles_for(
            as_of=batch.date,
            symbols=[signal.symbol for signal in batch.signals],
            lookback_days=context.config.news_lookback_days,
        )

        final_signals: List[Signal] = []
        sentiments: List[NewsSentiment] = []
        enriched_signals: List[EnrichedSignal] = []

        for signal in batch.signals:
            sentiment = self.analyzer.analyze(
                signal,
                articles_by_symbol.get(signal.symbol, []),
            )
            sentiments.append(sentiment)

            adjusted_score = signal.score * (
                1.0 + (sentiment.score * context.config.news_sentiment_weight)
            )
            if adjusted_score < context.config.min_signal_score:
                continue

            final_signal = Signal(
                symbol=signal.symbol,
                score=adjusted_score,
                reason="{}; news_score={:+.2f}; {}".format(
                    signal.reason,
                    sentiment.score,
                    sentiment.summary,
                ),
            )
            final_signals.append(final_signal)
            enriched_signals.append(
                EnrichedSignal(
                    signal=final_signal,
                    sentiment=sentiment,
                )
            )

        context.record(
            "{} fused {} technical signals into {} final signals on {}".format(
                self.name,
                len(batch.signals),
                len(final_signals),
                batch.date.isoformat(),
            )
        )
        context.publish(
            "news.analysis",
            NewsAnalysisBatch(date=batch.date, sentiments=sentiments),
        )
        context.publish(
            "research.news_signals",
            EnrichedSignalBatch(date=batch.date, enriched_signals=enriched_signals),
        )
