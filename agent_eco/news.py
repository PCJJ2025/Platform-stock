from __future__ import annotations

import csv
import json
from datetime import date, datetime, timedelta
from pathlib import Path
import re
from typing import Dict, Iterable, List, Optional, Tuple
from urllib import parse, request

from .data import parse_timestamp
from .models import NewsArticle


class NullNewsFeed:
    def articles_for(
        self,
        as_of: datetime,
        symbols: Iterable[str],
        lookback_days: int,
    ) -> Dict[str, List[NewsArticle]]:
        return {symbol: [] for symbol in symbols}

    def stats(self) -> Dict[str, int]:
        return {}


class CsvNewsFeed:
    def __init__(self, path: str) -> None:
        self.path = Path(path)
        self._articles = self._load_articles()

    def articles_for(
        self,
        as_of: datetime,
        symbols: Iterable[str],
        lookback_days: int,
    ) -> Dict[str, List[NewsArticle]]:
        requested = set(symbols)
        lower_bound = as_of - timedelta(days=lookback_days)
        articles: Dict[str, List[NewsArticle]] = {symbol: [] for symbol in requested}

        for article in self._articles:
            if article.symbol not in requested:
                continue
            if lower_bound <= article.published_at <= as_of:
                articles[article.symbol].append(article)

        for symbol in articles:
            articles[symbol].sort(key=lambda item: item.published_at, reverse=True)
        return articles

    def _load_articles(self) -> List[NewsArticle]:
        if not self.path.exists():
            return []

        articles: List[NewsArticle] = []
        with self.path.open("r", encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            for row in reader:
                articles.append(
                    NewsArticle(
                        published_at=parse_timestamp(row["published_at"]),
                        symbol=row["symbol"],
                        headline=row["headline"].strip(),
                        summary=row["summary"].strip(),
                        source=row["source"].strip(),
                    )
                )
        articles.sort(key=lambda item: (item.published_at, item.symbol))
        return articles

    def stats(self) -> Dict[str, int]:
        return {}


class FinnhubNewsFeed:
    base_url = "https://finnhub.io/api/v1"

    def __init__(
        self,
        api_key: str,
        timeout: int = 20,
        cache_dir: str = ".cache/finnhub_news",
        cache_ttl_seconds: int = 21_600,
    ) -> None:
        self.api_key = api_key
        self.timeout = timeout
        self.cache_dir = Path(cache_dir) if cache_dir and cache_ttl_seconds > 0 else None
        self.cache_ttl_seconds = cache_ttl_seconds
        self._coverage_by_symbol: Dict[str, Tuple[date, date]] = {}
        self._articles_by_symbol: Dict[str, Dict[Tuple[str, str, str, str], NewsArticle]] = {}
        self._loaded_symbols: set[str] = set()
        self._stats: Dict[str, int] = {
            "queries": 0,
            "range_cache_hits": 0,
            "disk_cache_hits": 0,
            "network_requests": 0,
        }

    def articles_for(
        self,
        as_of: datetime,
        symbols: Iterable[str],
        lookback_days: int,
    ) -> Dict[str, List[NewsArticle]]:
        if not self.api_key:
            raise ValueError("Finnhub API key is required when news_data_mode=finnhub")

        result: Dict[str, List[NewsArticle]] = {}
        requested_from = (as_of - timedelta(days=lookback_days)).date()
        requested_to = as_of.date()

        for symbol in symbols:
            self._stats["queries"] += 1
            requests_before = self._stats["network_requests"]
            self._ensure_cached(symbol, requested_from, requested_to)
            if self._stats["network_requests"] == requests_before:
                self._stats["range_cache_hits"] += 1
            articles = self._articles_in_range(symbol, requested_from, requested_to, as_of)
            articles.sort(key=lambda item: item.published_at, reverse=True)
            result[symbol] = articles
        return result

    def _ensure_cached(
        self,
        symbol: str,
        requested_from: date,
        requested_to: date,
    ) -> None:
        self._load_symbol_cache(symbol)
        cache_updated = False
        coverage = self._coverage_by_symbol.get(symbol)
        if coverage is None:
            self._store_articles(
                symbol,
                self._fetch_company_news(
                    symbol,
                    requested_from.isoformat(),
                    requested_to.isoformat(),
                ),
            )
            self._coverage_by_symbol[symbol] = (requested_from, requested_to)
            cache_updated = True
            if cache_updated:
                self._persist_symbol_cache(symbol)
            return

        covered_from, covered_to = coverage
        if requested_from < covered_from:
            missing_to = min(requested_to, covered_from - timedelta(days=1))
            if requested_from <= missing_to:
                self._store_articles(
                    symbol,
                    self._fetch_company_news(
                        symbol,
                        requested_from.isoformat(),
                        missing_to.isoformat(),
                    ),
                )
                covered_from = requested_from
                cache_updated = True

        if requested_to > covered_to:
            missing_from = max(requested_from, covered_to + timedelta(days=1))
            if missing_from <= requested_to:
                self._store_articles(
                    symbol,
                    self._fetch_company_news(
                        symbol,
                        missing_from.isoformat(),
                        requested_to.isoformat(),
                    ),
                )
                covered_to = requested_to
                cache_updated = True

        self._coverage_by_symbol[symbol] = (covered_from, covered_to)
        if cache_updated:
            self._persist_symbol_cache(symbol)

    def _articles_in_range(
        self,
        symbol: str,
        requested_from: date,
        requested_to: date,
        as_of: datetime,
    ) -> List[NewsArticle]:
        articles: List[NewsArticle] = []
        for article in self._articles_by_symbol.get(symbol, {}).values():
            published_date = article.published_at.date()
            if requested_from <= published_date <= requested_to and article.published_at <= as_of:
                articles.append(article)
        return articles

    def _store_articles(self, symbol: str, articles: List[NewsArticle]) -> None:
        cache = self._articles_by_symbol.setdefault(symbol, {})
        for article in articles:
            cache[self._cache_key(article)] = article

    def _cache_key(self, article: NewsArticle) -> Tuple[str, str, str, str]:
        return (
            article.published_at.isoformat(),
            article.symbol,
            article.headline,
            article.source,
        )

    def _load_symbol_cache(self, symbol: str) -> None:
        if symbol in self._loaded_symbols:
            return
        self._loaded_symbols.add(symbol)

        if self.cache_dir is None:
            return

        cache_path = self._cache_path(symbol)
        if not cache_path.exists():
            return

        try:
            payload = json.loads(cache_path.read_text(encoding="utf-8"))
            fetched_at = parse_timestamp(str(payload["fetched_at"]))
            if datetime.utcnow() - fetched_at > timedelta(seconds=self.cache_ttl_seconds):
                return

            coverage_from = date.fromisoformat(payload["coverage_from"])
            coverage_to = date.fromisoformat(payload["coverage_to"])
            articles = []
            for item in payload.get("articles", []):
                articles.append(
                    NewsArticle(
                        published_at=parse_timestamp(str(item["published_at"])),
                        symbol=str(item["symbol"]),
                        headline=str(item["headline"]),
                        summary=str(item["summary"]),
                        source=str(item["source"]),
                    )
                )
        except Exception:
            return

        self._coverage_by_symbol[symbol] = (coverage_from, coverage_to)
        self._store_articles(symbol, articles)
        self._stats["disk_cache_hits"] += 1

    def _persist_symbol_cache(self, symbol: str) -> None:
        if self.cache_dir is None:
            return

        coverage = self._coverage_by_symbol.get(symbol)
        if coverage is None:
            return

        self.cache_dir.mkdir(parents=True, exist_ok=True)
        articles = sorted(
            self._articles_by_symbol.get(symbol, {}).values(),
            key=lambda item: item.published_at,
        )
        payload = {
            "fetched_at": datetime.utcnow().isoformat(),
            "coverage_from": coverage[0].isoformat(),
            "coverage_to": coverage[1].isoformat(),
            "articles": [
                {
                    "published_at": article.published_at.isoformat(),
                    "symbol": article.symbol,
                    "headline": article.headline,
                    "summary": article.summary,
                    "source": article.source,
                }
                for article in articles
            ],
        }
        cache_path = self._cache_path(symbol)
        temp_path = cache_path.with_suffix(".tmp")
        temp_path.write_text(json.dumps(payload, ensure_ascii=True), encoding="utf-8")
        temp_path.replace(cache_path)

    def _cache_path(self, symbol: str) -> Path:
        assert self.cache_dir is not None
        safe_symbol = re.sub(r"[^A-Za-z0-9._-]+", "_", symbol)
        return self.cache_dir / "{}.json".format(safe_symbol)

    def _fetch_company_news(
        self,
        symbol: str,
        from_date: str,
        to_date: str,
    ) -> List[NewsArticle]:
        params = {
            "symbol": symbol,
            "from": from_date,
            "to": to_date,
            "token": self.api_key,
        }
        url = "{}/company-news?{}".format(self.base_url, parse.urlencode(params))
        http_request = request.Request(
            url,
            headers={
                "User-Agent": "agent-eco/0.1",
                "X-Finnhub-Token": self.api_key,
            },
        )
        self._stats["network_requests"] += 1
        with request.urlopen(http_request, timeout=self.timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))

        articles: List[NewsArticle] = []
        for item in payload:
            published_at = datetime.utcfromtimestamp(int(item["datetime"]))
            articles.append(
                NewsArticle(
                    published_at=published_at,
                    symbol=symbol,
                    headline=str(item.get("headline", "")).strip(),
                    summary=str(item.get("summary", "")).strip(),
                    source=str(item.get("source", "Finnhub")).strip() or "Finnhub",
                )
            )
        return articles

    def stats(self) -> Dict[str, int]:
        return dict(self._stats)
