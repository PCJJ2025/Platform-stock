from __future__ import annotations

import csv
import json
import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, Iterable, List, Optional
from urllib import error, parse, request

from .models import Bar, MarketSnapshot


def normalize_iso_fractional_seconds(value: str) -> str:
    return re.sub(r"(\.\d{6})\d+(?=(?:[+-]\d\d:\d\d)?$)", r"\1", value)


def normalize_http_base_url(value: str, default: str) -> str:
    candidate = (value or default).strip()
    if not candidate:
        raise ValueError("Base URL cannot be empty")
    if not candidate.startswith(("http://", "https://")):
        raise ValueError("Base URL must start with http:// or https://")
    normalized = candidate.rstrip("/")
    if normalized.endswith("/v2"):
        normalized = normalized[:-3]
    return normalized


def parse_timestamp(raw: str) -> datetime:
    value = raw.strip()
    if value.endswith("Z"):
        parsed = datetime.fromisoformat(
            normalize_iso_fractional_seconds(value.replace("Z", "+00:00"))
        )
        return parsed.astimezone(timezone.utc).replace(tzinfo=None)
    try:
        return datetime.fromisoformat(normalize_iso_fractional_seconds(value))
    except ValueError:
        if " " in value:
            return datetime.strptime(value, "%Y-%m-%d %H:%M:%S")
        return datetime.strptime(value, "%Y-%m-%d")


class CsvPriceFeed:
    def __init__(self, path: str, symbols: Optional[Iterable[str]] = None) -> None:
        self.path = Path(path)
        self.symbols = set(symbols or ())

    def load_bars(self) -> List[Bar]:
        bars: List[Bar] = []
        with self.path.open("r", encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            for row in reader:
                if self.symbols and row["symbol"] not in self.symbols:
                    continue
                bars.append(
                    Bar(
                        date=parse_timestamp(row["date"]),
                        symbol=row["symbol"],
                        close=float(row["close"]),
                        volume=int(row["volume"]),
                    )
                )
        bars.sort(key=lambda bar: (bar.date, bar.symbol))
        return bars

    def snapshots(self) -> List[MarketSnapshot]:
        prices_by_date: Dict[datetime, Dict[str, float]] = defaultdict(dict)
        volumes_by_date: Dict[datetime, Dict[str, int]] = defaultdict(dict)
        for bar in self.load_bars():
            prices_by_date[bar.date][bar.symbol] = bar.close
            volumes_by_date[bar.date][bar.symbol] = bar.volume

        snapshots: List[MarketSnapshot] = []
        for snapshot_date in sorted(prices_by_date):
            snapshots.append(
                MarketSnapshot(
                    date=snapshot_date,
                    prices=dict(prices_by_date[snapshot_date]),
                    volumes=dict(volumes_by_date[snapshot_date]),
                )
            )
        return snapshots


class AlphaVantageCsvFeed:
    base_url = "https://www.alphavantage.co/query"

    def __init__(
        self,
        api_key: str,
        symbols: Iterable[str],
        function: str = "TIME_SERIES_DAILY",
        interval: str = "5min",
        outputsize: str = "compact",
        timeout: int = 20,
    ) -> None:
        self.api_key = api_key
        self.symbols = tuple(symbols)
        self.function = function
        self.interval = interval
        self.outputsize = outputsize
        self.timeout = timeout

    def snapshots(self) -> List[MarketSnapshot]:
        if not self.api_key:
            raise ValueError("Alpha Vantage API key is required when market_data_mode=alphavantage")
        if not self.symbols:
            raise ValueError("At least one symbol is required for Alpha Vantage feeds")

        prices_by_date: Dict[datetime, Dict[str, float]] = defaultdict(dict)
        volumes_by_date: Dict[datetime, Dict[str, int]] = defaultdict(dict)

        for symbol in self.symbols:
            for bar in self._fetch_symbol_bars(symbol):
                prices_by_date[bar.date][bar.symbol] = bar.close
                volumes_by_date[bar.date][bar.symbol] = bar.volume

        snapshots: List[MarketSnapshot] = []
        for snapshot_date in sorted(prices_by_date):
            snapshots.append(
                MarketSnapshot(
                    date=snapshot_date,
                    prices=dict(prices_by_date[snapshot_date]),
                    volumes=dict(volumes_by_date[snapshot_date]),
                )
            )
        return snapshots

    def _fetch_symbol_bars(self, symbol: str) -> List[Bar]:
        params = {
            "function": self.function,
            "symbol": symbol,
            "apikey": self.api_key,
            "datatype": "csv",
            "outputsize": self.outputsize,
        }
        if self.function == "TIME_SERIES_INTRADAY":
            params["interval"] = self.interval

        url = "{}?{}".format(self.base_url, parse.urlencode(params))
        http_request = request.Request(
            url,
            headers={"User-Agent": "agent-eco/0.1"},
        )
        with request.urlopen(http_request, timeout=self.timeout) as response:
            payload = response.read().decode("utf-8")

        stripped = payload.lstrip()
        if stripped.startswith("{"):
            raise ValueError(
                "Alpha Vantage returned a non-CSV response for {}: {}".format(
                    symbol, stripped[:200]
                )
            )

        return self._parse_csv_payload(symbol, payload)

    def _parse_csv_payload(self, symbol: str, payload: str) -> List[Bar]:
        reader = csv.DictReader(payload.splitlines())
        bars: List[Bar] = []
        for row in reader:
            close_value = row.get("close") or row.get("adjusted_close")
            volume_value = row.get("volume") or "0"
            timestamp = row.get("timestamp")
            if not timestamp or close_value is None:
                continue
            bars.append(
                Bar(
                    date=parse_timestamp(timestamp),
                    symbol=symbol,
                    close=float(close_value),
                    volume=int(float(volume_value)),
                )
            )
        bars.sort(key=lambda item: (item.date, item.symbol))
        return bars


class FinnhubCandleFeed:
    base_url = "https://finnhub.io/api/v1"

    def __init__(
        self,
        api_key: str,
        symbols: Iterable[str],
        resolution: str = "D",
        lookback_days: int = 60,
        timeout: int = 20,
    ) -> None:
        self.api_key = api_key
        self.symbols = tuple(symbols)
        self.resolution = resolution
        self.lookback_days = lookback_days
        self.timeout = timeout

    def snapshots(self) -> List[MarketSnapshot]:
        if not self.api_key:
            raise ValueError("Finnhub API key is required when market_data_mode=finnhub")
        if not self.symbols:
            raise ValueError("At least one symbol is required for Finnhub feeds")

        end_at = datetime.utcnow()
        start_at = end_at - timedelta(days=self.lookback_days)
        prices_by_date: Dict[datetime, Dict[str, float]] = defaultdict(dict)
        volumes_by_date: Dict[datetime, Dict[str, int]] = defaultdict(dict)

        for symbol in self.symbols:
            for bar in self._fetch_symbol_bars(symbol, start_at, end_at):
                prices_by_date[bar.date][bar.symbol] = bar.close
                volumes_by_date[bar.date][bar.symbol] = bar.volume

        if not prices_by_date:
            raise ValueError(
                "Finnhub returned no candle data. This usually means the symbol list is invalid, "
                "the account lacks candle entitlement, or the requested range has no data."
            )

        snapshots: List[MarketSnapshot] = []
        for snapshot_date in sorted(prices_by_date):
            snapshots.append(
                MarketSnapshot(
                    date=snapshot_date,
                    prices=dict(prices_by_date[snapshot_date]),
                    volumes=dict(volumes_by_date[snapshot_date]),
                )
            )
        return snapshots

    def _fetch_symbol_bars(
        self,
        symbol: str,
        start_at: datetime,
        end_at: datetime,
    ) -> List[Bar]:
        params = {
            "symbol": symbol,
            "resolution": self.resolution,
            "from": str(int(start_at.replace(tzinfo=timezone.utc).timestamp())),
            "to": str(int(end_at.replace(tzinfo=timezone.utc).timestamp())),
            "token": self.api_key,
        }
        url = "{}/stock/candle?{}".format(self.base_url, parse.urlencode(params))
        http_request = request.Request(
            url,
            headers={
                "User-Agent": "agent-eco/0.1",
                "X-Finnhub-Token": self.api_key,
            },
        )
        with request.urlopen(http_request, timeout=self.timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
        return self._parse_candle_payload(symbol, payload)

    def _parse_candle_payload(self, symbol: str, payload: dict) -> List[Bar]:
        status = payload.get("s")
        if status != "ok":
            return []

        closes = payload.get("c", [])
        timestamps = payload.get("t", [])
        volumes = payload.get("v", [])
        bars: List[Bar] = []

        for index, timestamp in enumerate(timestamps):
            close = closes[index] if index < len(closes) else None
            volume = volumes[index] if index < len(volumes) else 0
            if close is None:
                continue
            bars.append(
                Bar(
                    date=datetime.utcfromtimestamp(int(timestamp)),
                    symbol=symbol,
                    close=float(close),
                    volume=int(volume),
                )
            )
        bars.sort(key=lambda item: (item.date, item.symbol))
        return bars


class AlpacaHistoricalFeed:
    default_base_url = "https://data.alpaca.markets"

    def __init__(
        self,
        api_key: str,
        secret_key: str,
        symbols: Iterable[str],
        base_url: str = "",
        feed: str = "iex",
        timeframe: str = "1Day",
        lookback_days: int = 60,
        adjustment: str = "raw",
        limit: int = 1000,
        timeout: int = 20,
    ) -> None:
        self.api_key = api_key
        self.secret_key = secret_key
        self.symbols = tuple(symbols)
        self.base_url = normalize_http_base_url(base_url, self.default_base_url)
        self.feed = feed
        self.timeframe = timeframe
        self.lookback_days = lookback_days
        self.adjustment = adjustment
        self.limit = limit
        self.timeout = timeout

    def snapshots(self) -> List[MarketSnapshot]:
        if not self.api_key or not self.secret_key:
            raise ValueError(
                "Alpaca API key and secret key are required when market_data_mode=alpaca"
            )
        if not self.symbols:
            raise ValueError("At least one symbol is required for Alpaca market data")

        end_at = datetime.utcnow()
        start_at = end_at - timedelta(days=self.lookback_days)
        prices_by_date: Dict[datetime, Dict[str, float]] = defaultdict(dict)
        volumes_by_date: Dict[datetime, Dict[str, int]] = defaultdict(dict)

        for symbol in self.symbols:
            for bar in self._fetch_symbol_bars(symbol, start_at, end_at):
                prices_by_date[bar.date][bar.symbol] = bar.close
                volumes_by_date[bar.date][bar.symbol] = bar.volume

        if not prices_by_date:
            raise ValueError(
                "Alpaca returned no historical bars. Check the symbol list, data feed, "
                "or whether the requested timeframe is allowed for your subscription."
            )

        snapshots: List[MarketSnapshot] = []
        for snapshot_date in sorted(prices_by_date):
            snapshots.append(
                MarketSnapshot(
                    date=snapshot_date,
                    prices=dict(prices_by_date[snapshot_date]),
                    volumes=dict(volumes_by_date[snapshot_date]),
                )
            )
        return snapshots

    def _fetch_symbol_bars(
        self,
        symbol: str,
        start_at: datetime,
        end_at: datetime,
    ) -> List[Bar]:
        bars: List[Bar] = []
        next_page_token = None

        while True:
            params = {
                "timeframe": self.timeframe,
                "start": start_at.date().isoformat(),
                "end": end_at.date().isoformat(),
                "limit": str(self.limit),
                "adjustment": self.adjustment,
                "feed": self.feed,
            }
            if next_page_token:
                params["page_token"] = next_page_token

            url = "{}/v2/stocks/{}/bars?{}".format(
                self.base_url,
                parse.quote(symbol, safe=""),
                parse.urlencode(params),
            )
            http_request = request.Request(
                url,
                headers={
                    "User-Agent": "agent-eco/0.1",
                    "APCA-API-KEY-ID": self.api_key,
                    "APCA-API-SECRET-KEY": self.secret_key,
                    "accept": "application/json",
                },
            )

            try:
                with request.urlopen(http_request, timeout=self.timeout) as response:
                    payload = json.loads(response.read().decode("utf-8"))
            except error.HTTPError as exc:
                body = ""
                try:
                    body = exc.read().decode("utf-8")
                except Exception:
                    body = ""
                raise ValueError(
                    "Alpaca historical bars request failed for {}: HTTP {} {}".format(
                        symbol,
                        exc.code,
                        body[:240],
                    )
                ) from exc

            bars.extend(self._parse_bars_payload(symbol, payload))
            next_page_token = payload.get("next_page_token")
            if not next_page_token:
                break

        bars.sort(key=lambda item: (item.date, item.symbol))
        return bars

    def _parse_bars_payload(self, symbol: str, payload: dict) -> List[Bar]:
        raw_bars = payload.get("bars", [])
        bars: List[Bar] = []
        for item in raw_bars:
            timestamp = item.get("t")
            close = item.get("c")
            volume = item.get("v", 0)
            if timestamp is None or close is None:
                continue
            bars.append(
                Bar(
                    date=parse_timestamp(str(timestamp)),
                    symbol=symbol,
                    close=float(close),
                    volume=int(volume),
                )
            )
        return bars
