from __future__ import annotations

import json
from dataclasses import asdict
from typing import Dict, Optional

from .models import BacktestResult, PortfolioState


def build_result(
    portfolio: PortfolioState,
    initial_cash: float,
    strategy_summary: str = "",
    source_stats: Optional[Dict[str, Dict[str, int]]] = None,
) -> BacktestResult:
    final_nav = portfolio.nav()
    total_return = (final_nav / initial_cash) - 1.0 if initial_cash else 0.0
    max_drawdown = _max_drawdown(portfolio)
    return BacktestResult(
        final_nav=final_nav,
        total_return=total_return,
        max_drawdown=max_drawdown,
        strategy_summary=strategy_summary,
        source_stats=source_stats or {},
        execution_reports=list(portfolio.execution_reports),
        fills=list(portfolio.fills),
        daily_snapshots=list(portfolio.daily_snapshots),
        decisions=list(portfolio.decisions),
    )


def format_text_report(result: BacktestResult) -> str:
    last_snapshot = result.daily_snapshots[-1] if result.daily_snapshots else None
    lines = [
        "Agent-eco backtest report",
        "final_nav: {:.2f}".format(result.final_nav),
        "total_return: {:.2%}".format(result.total_return),
        "max_drawdown: {:.2%}".format(result.max_drawdown),
        "execution_reports: {}".format(len(result.execution_reports)),
        "fills: {}".format(len(result.fills)),
    ]

    if result.strategy_summary:
        lines.append("strategy: {}".format(result.strategy_summary))

    if last_snapshot is not None:
        lines.append("cash: {:.2f}".format(last_snapshot.cash))
        if last_snapshot.positions:
            rendered_positions = ", ".join(
                "{}={}".format(symbol, quantity)
                for symbol, quantity in sorted(last_snapshot.positions.items())
            )
        else:
            rendered_positions = "none"
        lines.append("positions: {}".format(rendered_positions))

    if result.source_stats:
        news_stats = result.source_stats.get("news")
        if news_stats:
            lines.append(
                "news_cache: queries={queries}, range_cache_hits={range_cache_hits}, "
                "disk_cache_hits={disk_cache_hits}, network_requests={network_requests}".format(
                    queries=news_stats.get("queries", 0),
                    range_cache_hits=news_stats.get("range_cache_hits", 0),
                    disk_cache_hits=news_stats.get("disk_cache_hits", 0),
                    network_requests=news_stats.get("network_requests", 0),
                )
            )

    if result.decisions:
        lines.append("recent_decisions:")
        for decision in result.decisions[-5:]:
            lines.append("  - {}".format(decision))

    return "\n".join(lines)


def result_to_json(result: BacktestResult) -> str:
    return json.dumps(asdict(result), default=str, indent=2)


def _max_drawdown(portfolio: PortfolioState) -> float:
    peak = None
    max_drawdown = 0.0

    for snapshot in portfolio.daily_snapshots:
        if peak is None or snapshot.nav > peak:
            peak = snapshot.nav
        if not peak:
            continue
        drawdown = (snapshot.nav / peak) - 1.0
        max_drawdown = min(max_drawdown, drawdown)

    return max_drawdown
