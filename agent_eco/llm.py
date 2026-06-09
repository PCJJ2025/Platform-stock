from __future__ import annotations

import json
import re
from typing import Iterable, List, Optional
from urllib import request

from .models import (
    EnrichedSignalBatch,
    NewsArticle,
    NewsSentiment,
    Signal,
    StrategyDecision,
    StrategyDecisionBatch,
    StrategyProfile,
)


def anthropic_messages_url(base_url: str) -> str:
    normalized = base_url.rstrip("/")
    if normalized.endswith("/v1"):
        return normalized + "/messages"
    return normalized + "/v1/messages"


def extract_anthropic_text(payload: dict) -> str:
    chunks: List[str] = []
    for content in payload.get("content", []):
        if content.get("type") != "text":
            continue
        text = content.get("text")
        if isinstance(text, str):
            chunks.append(text)
    joined = "".join(chunks).strip()
    if joined:
        return joined
    raise ValueError("No text content returned from Anthropic Messages API")


class HeuristicNewsAnalyzer:
    positive_terms = (
        "beat",
        "upgrade",
        "growth",
        "surge",
        "expands",
        "record",
        "strong",
        "profit",
        "partnership",
        "guidance raised",
    )
    negative_terms = (
        "probe",
        "lawsuit",
        "downgrade",
        "miss",
        "cuts guidance",
        "fraud",
        "delay",
        "decline",
        "warning",
        "recall",
    )

    def analyze(
        self,
        signal: Signal,
        articles: Iterable[NewsArticle],
    ) -> NewsSentiment:
        collected = list(articles)
        if not collected:
            return NewsSentiment(
                symbol=signal.symbol,
                score=0.0,
                summary="no recent news",
                article_count=0,
            )

        score = 0.0
        for article in collected:
            text = "{} {}".format(article.headline.lower(), article.summary.lower())
            for term in self.positive_terms:
                if term in text:
                    score += 0.2
            for term in self.negative_terms:
                if term in text:
                    score -= 0.2

        bounded_score = max(-1.0, min(1.0, score))
        lead_headline = collected[0].headline
        return NewsSentiment(
            symbol=signal.symbol,
            score=bounded_score,
            summary="heuristic news sentiment from headline: {}".format(lead_headline),
            article_count=len(collected),
        )


class AnthropicMessagesNewsAnalyzer:
    def __init__(
        self,
        api_key: str,
        model: str,
        base_url: str = "https://api.anthropic.com",
        timeout: int = 20,
        max_tokens: int = 512,
        fallback: Optional[HeuristicNewsAnalyzer] = None,
    ) -> None:
        self.api_key = api_key
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.max_tokens = max_tokens
        self.fallback = fallback or HeuristicNewsAnalyzer()

    def analyze(
        self,
        signal: Signal,
        articles: Iterable[NewsArticle],
    ) -> NewsSentiment:
        collected = list(articles)
        if not self.api_key or not collected:
            return self.fallback.analyze(signal, collected)

        prompt = self._build_prompt(signal, collected)
        payload = {
            "model": self.model,
            "max_tokens": self.max_tokens,
            "messages": [{"role": "user", "content": prompt}],
        }
        http_request = request.Request(
            anthropic_messages_url(self.base_url),
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "x-api-key": self.api_key,
                "anthropic-version": "2023-06-01",
                "Content-Type": "application/json",
            },
            method="POST",
        )

        try:
            with request.urlopen(http_request, timeout=self.timeout) as response:
                raw = json.loads(response.read().decode("utf-8"))
            text = extract_anthropic_text(raw)
            parsed = json.loads(text)
            score = float(parsed["sentiment_score"])
            summary = str(parsed["summary"])
            return NewsSentiment(
                symbol=signal.symbol,
                score=max(-1.0, min(1.0, score)),
                summary=summary,
                article_count=len(collected),
            )
        except Exception:
            return self.fallback.analyze(signal, collected)

    def _build_prompt(self, signal: Signal, articles: List[NewsArticle]) -> str:
        rendered_articles = []
        for article in articles[:5]:
            rendered_articles.append(
                "[{}] {} | {}".format(
                    article.source,
                    article.headline,
                    article.summary,
                )
            )

        return (
            "You are a conservative securities research analyst. "
            "Assess the near-term directional impact of the following news on the symbol {}. "
            "Return only compact JSON with keys sentiment_score and summary. "
            "sentiment_score must be a number between -1 and 1. "
            "The summary should be under 25 words.\n\n"
            "Technical signal:\n"
            "{}\n\n"
            "News:\n"
            "{}"
        ).format(signal.symbol, signal.reason, "\n".join(rendered_articles))


class PassthroughStrategyInterpreter:
    def interpret(self, description: str) -> StrategyProfile:
        return StrategyProfile(
            raw_description=description.strip(),
            summary="No natural-language strategy override applied.",
            max_active_positions=5,
            require_positive_news_for_entry=False,
            sell_on_negative_news=False,
            minimum_conviction=0.02,
        )


class HeuristicStrategyInterpreter:
    max_positions_pattern = re.compile(
        r"(?:max(?:imum)?\s+(?:positions|holdings)|最多(?:持有)?|持仓上限)\D*(\d+)",
        re.IGNORECASE,
    )

    def interpret(self, description: str) -> StrategyProfile:
        raw = description.strip()
        if not raw:
            return PassthroughStrategyInterpreter().interpret(raw)

        lowered = raw.lower()
        require_positive = (
            any(token in raw for token in ("正面新闻", "利好"))
            and any(token in raw for token in ("仅", "只", "只在", "只有", "才", "必须"))
        ) or "positive news only" in lowered
        sell_negative = (
            any(token in raw for token in ("负面新闻", "利空"))
            and any(token in raw for token in ("卖出", "清仓", "离场"))
        ) or any(
            token in lowered for token in ("sell on negative news", "exit on bad news")
        )
        is_conservative = any(token in raw for token in ("保守", "低风险")) or (
            "conservative" in lowered
        )
        minimum_conviction = 0.05 if is_conservative else 0.03
        max_active_positions = 3 if is_conservative else 5

        matched = self.max_positions_pattern.search(raw)
        if matched:
            max_active_positions = max(1, int(matched.group(1)))

        return StrategyProfile(
            raw_description=raw,
            summary=raw[:200],
            max_active_positions=max_active_positions,
            require_positive_news_for_entry=require_positive,
            sell_on_negative_news=sell_negative,
            minimum_conviction=minimum_conviction,
        )


class AnthropicMessagesStrategyInterpreter:
    def __init__(
        self,
        api_key: str,
        model: str,
        base_url: str = "https://api.anthropic.com",
        timeout: int = 20,
        max_tokens: int = 512,
        fallback: Optional[HeuristicStrategyInterpreter] = None,
    ) -> None:
        self.api_key = api_key
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.max_tokens = max_tokens
        self.fallback = fallback or HeuristicStrategyInterpreter()

    def interpret(self, description: str) -> StrategyProfile:
        raw = description.strip()
        if not self.api_key or not raw:
            return self.fallback.interpret(raw)

        payload = {
            "model": self.model,
            "max_tokens": self.max_tokens,
            "messages": [{"role": "user", "content": self._build_prompt(raw)}],
        }
        http_request = request.Request(
            anthropic_messages_url(self.base_url),
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "x-api-key": self.api_key,
                "anthropic-version": "2023-06-01",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with request.urlopen(http_request, timeout=self.timeout) as response:
                raw_payload = json.loads(response.read().decode("utf-8"))
            parsed = json.loads(extract_anthropic_text(raw_payload))
            return StrategyProfile(
                raw_description=raw,
                summary=str(parsed["summary"]),
                max_active_positions=max(1, int(parsed["max_active_positions"])),
                require_positive_news_for_entry=bool(
                    parsed["require_positive_news_for_entry"]
                ),
                sell_on_negative_news=bool(parsed["sell_on_negative_news"]),
                minimum_conviction=max(0.0, min(1.0, float(parsed["minimum_conviction"]))),
            )
        except Exception:
            return self.fallback.interpret(raw)

    def _build_prompt(self, description: str) -> str:
        return (
            "You are translating a user's discretionary equity trading instructions into a "
            "small normalized policy. Return only compact JSON with keys "
            "summary, max_active_positions, require_positive_news_for_entry, "
            "sell_on_negative_news, and minimum_conviction. minimum_conviction must be "
            "a number between 0 and 1. Keep the summary under 40 words.\n\n"
            "User strategy description:\n"
            "{}"
        ).format(description)


class PassthroughStrategyDecider:
    def decide(
        self,
        profile: StrategyProfile,
        batch: EnrichedSignalBatch,
        current_positions: dict,
        _context: object = None,
    ) -> StrategyDecisionBatch:
        decisions = []
        for item in batch.enriched_signals:
            action = "hold" if item.signal.symbol in current_positions else "buy"
            decisions.append(
                StrategyDecision(
                    symbol=item.signal.symbol,
                    action=action,
                    conviction=max(0.25, min(1.0, item.signal.score * 10.0)),
                    rationale="passthrough strategy preserved the news-adjusted signal",
                )
            )
        return StrategyDecisionBatch(
            date=batch.date,
            summary=profile.summary,
            decisions=decisions,
        )


class HeuristicStrategyDecider:
    def decide(
        self,
        profile: StrategyProfile,
        batch: EnrichedSignalBatch,
        current_positions: dict,
        _context: object = None,
    ) -> StrategyDecisionBatch:
        current_symbols = set(current_positions)
        decisions = []

        for item in batch.enriched_signals:
            signal = item.signal
            sentiment = item.sentiment
            action = "hold"
            rationale = "signal below strategy threshold"

            if (
                profile.sell_on_negative_news
                and sentiment.score <= -0.15
                and signal.symbol in current_symbols
            ):
                action = "sell"
                rationale = "negative news triggered the exit rule"
            elif (
                profile.require_positive_news_for_entry
                and signal.symbol not in current_symbols
                and sentiment.score <= 0
            ):
                action = "hold"
                rationale = "entry blocked until the news tone turns positive"
            elif signal.score >= profile.minimum_conviction:
                action = "hold" if signal.symbol in current_symbols else "buy"
                rationale = "signal cleared the strategy conviction threshold"
            elif signal.symbol in current_symbols:
                action = "sell"
                rationale = "existing position no longer meets the conviction threshold"

            decisions.append(
                StrategyDecision(
                    symbol=signal.symbol,
                    action=action,
                    conviction=max(0.0, min(1.0, signal.score * 10.0)),
                    rationale=rationale,
                )
            )

        return StrategyDecisionBatch(
            date=batch.date,
            summary=profile.summary,
            decisions=self._enforce_max_positions(
                profile,
                decisions,
                current_symbols,
            ),
        )

    def _enforce_max_positions(
        self,
        profile: StrategyProfile,
        decisions: List[StrategyDecision],
        current_symbols: set,
    ) -> List[StrategyDecision]:
        keepers = [
            item
            for item in decisions
            if item.action in ("buy", "hold")
            and (item.symbol in current_symbols or item.action == "buy")
        ]
        ranked = sorted(
            keepers,
            key=lambda item: (
                0 if item.symbol in current_symbols else 1,
                -item.conviction,
                item.symbol,
            ),
        )
        allowed = {item.symbol for item in ranked[: profile.max_active_positions]}
        adjusted = []
        for item in decisions:
            if item.symbol in allowed or item.action == "sell":
                adjusted.append(item)
                continue
            replacement_action = "sell" if item.symbol in current_symbols else "hold"
            adjusted.append(
                StrategyDecision(
                    symbol=item.symbol,
                    action=replacement_action,
                    conviction=item.conviction,
                    rationale=item.rationale
                    + "; trimmed by max_active_positions={}".format(
                        profile.max_active_positions
                    ),
                )
            )
        return adjusted


class AnthropicMessagesStrategyDecider:
    def __init__(
        self,
        api_key: str,
        model: str,
        base_url: str = "https://api.anthropic.com",
        timeout: int = 20,
        max_tokens: int = 1024,
        fallback: Optional[HeuristicStrategyDecider] = None,
    ) -> None:
        self.api_key = api_key
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.max_tokens = max_tokens
        self.fallback = fallback or HeuristicStrategyDecider()

    def decide(
        self,
        profile: StrategyProfile,
        batch: EnrichedSignalBatch,
        current_positions: dict,
        context: object = None,
    ) -> StrategyDecisionBatch:
        if not self.api_key or not batch.enriched_signals or not profile.raw_description:
            return self.fallback.decide(profile, batch, current_positions, context)

        payload = {
            "model": self.model,
            "max_tokens": self.max_tokens,
            "messages": [
                {
                    "role": "user",
                    "content": self._build_prompt(profile, batch, current_positions),
                }
            ],
        }
        http_request = request.Request(
            anthropic_messages_url(self.base_url),
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "x-api-key": self.api_key,
                "anthropic-version": "2023-06-01",
                "Content-Type": "application/json",
            },
            method="POST",
        )

        try:
            with request.urlopen(http_request, timeout=self.timeout) as response:
                raw_payload = json.loads(response.read().decode("utf-8"))
            parsed = json.loads(extract_anthropic_text(raw_payload))
            decisions = self._parse_decisions(parsed)
            return StrategyDecisionBatch(
                date=batch.date,
                summary=str(parsed.get("summary", profile.summary)),
                decisions=self.fallback._enforce_max_positions(
                    profile,
                    decisions,
                    set(current_positions),
                ),
            )
        except Exception:
            return self.fallback.decide(profile, batch, current_positions, context)

    def _build_prompt(
        self,
        profile: StrategyProfile,
        batch: EnrichedSignalBatch,
        current_positions: dict,
    ) -> str:
        rendered_signals = []
        for item in batch.enriched_signals:
            rendered_signals.append(
                "- {symbol}: technical_score={score:.4f}, news_score={news:+.2f}, reason={reason}".format(
                    symbol=item.signal.symbol,
                    score=item.signal.score,
                    news=item.sentiment.score,
                    reason=item.signal.reason,
                )
            )

        return (
            "You are a conservative trade-decision agent for a long-only equity portfolio. "
            "Read the user strategy description and decide buy, hold, or sell for each candidate. "
            "Return only compact JSON with keys summary and decisions. "
            "decisions must be a list of objects with keys symbol, action, conviction, rationale. "
            "action must be one of buy, hold, sell. conviction must be between 0 and 1. "
            "Never propose short selling. Respect max_active_positions={max_positions}. \n\n"
            "Strategy summary:\n"
            "{summary}\n\n"
            "Original strategy description:\n"
            "{description}\n\n"
            "Current positions:\n"
            "{positions}\n\n"
            "Candidate signals:\n"
            "{signals}"
        ).format(
            max_positions=profile.max_active_positions,
            summary=profile.summary,
            description=profile.raw_description,
            positions=", ".join(sorted(current_positions)) or "none",
            signals="\n".join(rendered_signals),
        )

    def _parse_decisions(self, payload: dict) -> List[StrategyDecision]:
        decisions = []
        for item in payload.get("decisions", []):
            action = str(item["action"]).strip().lower()
            if action not in ("buy", "hold", "sell"):
                raise ValueError("Unsupported strategy action: {}".format(action))
            decisions.append(
                StrategyDecision(
                    symbol=str(item["symbol"]).strip().upper(),
                    action=action,
                    conviction=max(0.0, min(1.0, float(item["conviction"]))),
                    rationale=str(item["rationale"]).strip(),
                )
            )
        if not decisions:
            raise ValueError("No strategy decisions returned from Anthropic")
        return decisions
