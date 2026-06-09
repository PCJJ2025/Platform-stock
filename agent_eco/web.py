from __future__ import annotations

import argparse
import html
import os
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, Mapping, Optional
from urllib.parse import parse_qs, urlparse

from .cli import build_config_from_values, build_parser, load_env_file, normalize_model_mode
from .reporting import format_text_report, result_to_json
from .runtime import build_demo_runtime

DEFAULT_STRATEGY_DESCRIPTION = (
    "保守型策略，最多持有2只股票，只在正面新闻下买入，出现负面新闻就卖出。"
)


def build_web_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run the Agent-eco minimal web UI."
    )
    parser.add_argument("--host", default="127.0.0.1", help="Bind host.")
    parser.add_argument("--port", default=8787, type=int, help="Bind port.")
    return parser


def default_form_values() -> Dict[str, str]:
    defaults = vars(build_parser().parse_args([]))
    strategy_description = defaults.get("strategy_description", "") or DEFAULT_STRATEGY_DESCRIPTION
    strategy_mode = normalize_model_mode(defaults.get("strategy_mode", "disabled"), "disabled")
    llm_mode = normalize_model_mode(defaults.get("llm_mode", "heuristic"), "heuristic")
    if strategy_mode == "disabled":
        strategy_mode = "heuristic"

    return {
        "data": str(defaults.get("data", "data/sample_prices.csv")),
        "market_data_mode": str(defaults.get("market_data_mode", "csv")),
        "symbols": " ".join(defaults.get("symbols", [])),
        "cash": str(defaults.get("cash", 100000.0)),
        "blocked_symbol": ", ".join(defaults.get("blocked_symbol", [])),
        "news_data": str(defaults.get("news_data", "data/sample_news.csv")),
        "news_data_mode": str(defaults.get("news_data_mode", "csv")),
        "news_lookback_days": str(defaults.get("news_lookback_days", 3)),
        "news_sentiment_weight": str(defaults.get("news_sentiment_weight", 0.35)),
        "news_cache_dir": str(defaults.get("news_cache_dir", ".cache/finnhub_news")),
        "news_cache_ttl_seconds": str(defaults.get("news_cache_ttl_seconds", 21600)),
        "strategy_mode": strategy_mode,
        "strategy_description": str(strategy_description),
        "strategy_file": str(defaults.get("strategy_file", "")),
        "llm_mode": llm_mode,
        "anthropic_model": str(defaults.get("anthropic_model", "claude-sonnet-4-20250514")),
        "market_hint": "csv / alphavantage / finnhub / alpaca",
        "alpaca_live": "1" if defaults.get("alpaca_live") else "0",
        "alpaca_data_feed": str(defaults.get("alpaca_data_feed", "iex")),
        "alpaca_data_timeframe": str(defaults.get("alpaca_data_timeframe", "1Day")),
        "alpaca_data_lookback_days": str(defaults.get("alpaca_data_lookback_days", 60)),
        "finnhub_resolution": str(defaults.get("finnhub_resolution", "D")),
        "finnhub_lookback_days": str(defaults.get("finnhub_lookback_days", 60)),
        "broker_mode": str(defaults.get("broker_mode", "paper")),
    }


def merge_form_values(raw_form: Mapping[str, Any]) -> Dict[str, str]:
    values = default_form_values()
    for key, value in raw_form.items():
        if isinstance(value, list):
            values[key] = value[-1] if value else ""
        else:
            values[key] = str(value)
    return values


def run_backtest_from_form(form_values: Mapping[str, Any]):
    config = build_config_from_values(form_values)
    runtime = build_demo_runtime(data_path=config.price_data_path, config=config)
    return config, runtime.run()


def credential_status() -> Dict[str, bool]:
    return {
        "Alpaca": bool(os.getenv("ALPACA_API_KEY")) and bool(os.getenv("ALPACA_SECRET_KEY")),
        "Finnhub": bool(os.getenv("FINNHUB_API_KEY")),
        "Anthropic": bool(os.getenv("ANTHROPIC_API_KEY")),
    }


def render_page(
    form_values: Mapping[str, Any],
    *,
    result=None,
    error: str = "",
) -> str:
    values = merge_form_values(form_values)
    status_cards = []
    for provider, loaded in credential_status().items():
        status_cards.append(
            (
                '<span class="pill {tone}">{provider}: {label}</span>'.format(
                    tone="pill-live" if loaded else "pill-muted",
                    provider=html.escape(provider),
                    label="loaded" if loaded else "missing",
                )
            )
        )

    html_parts = [
        "<!doctype html>",
        '<html lang="zh-CN">',
        "<head>",
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        "<title>Agent-eco Web UI</title>",
        "<style>",
        _base_css(),
        "</style>",
        "</head>",
        "<body>",
        '<main class="shell">',
        '<section class="hero">',
        '<div class="hero-copy">',
        "<p class=\"eyebrow\">Agent-eco</p>",
        "<h1>多 Agent 交易实验台</h1>",
        "<p class=\"lede\">",
        "直接在浏览器里配置数据源、策略描述和执行模式，页面只是外壳，后端仍走同一套 runtime。",
        "</p>",
        '<div class="status-row">{}</div>'.format("".join(status_cards)),
        "</div>",
        '<div class="hero-note">',
        "<strong>说明</strong>",
        "<p>密钥仍然从 <code>.env</code> 读取，页面不会显示你的实际凭证。</p>",
        "</div>",
        "</section>",
        '<section class="grid">',
        '<section class="panel form-panel">',
        "<h2>运行参数</h2>",
        '<form method="post" action="/run">',
        _render_inputs(values),
        '<div class="action-row">',
        '<button class="primary-button" type="submit">运行仿真</button>',
        '<a class="ghost-link" href="/">重置</a>',
        "</div>",
        "</form>",
        "</section>",
        '<section class="panel result-panel">',
    ]

    if error:
        html_parts.extend(
            [
                '<div class="alert">',
                "<h2>运行失败</h2>",
                "<pre>{}</pre>".format(html.escape(error)),
                "</div>",
            ]
        )
    elif result is None:
        html_parts.extend(
            [
                "<h2>结果面板</h2>",
                '<p class="empty-state">',
                "页面已经就绪。保留默认样例配置时，直接点一次“运行仿真”就能验证全链路。",
                "</p>",
                '<div class="tip-stack">',
                '<div class="tip-card"><strong>样例模式</strong><p>默认走本地 CSV，不依赖外部 API。</p></div>',
                '<div class="tip-card"><strong>真实模式</strong><p>切到 Alpaca/Finnhub/Anthropic 前，先把对应 key 放进 <code>.env</code>。</p></div>',
                '<div class="tip-card"><strong>安全边界</strong><p>如果把券商切到 <code>alpaca</code>，页面会直接触发 paper/live broker。</p></div>',
                "</div>",
            ]
        )
    else:
        html_parts.extend(_render_result(values, result))

    html_parts.extend(["</section>", "</section>", "</main>", "</body>", "</html>"])
    return "".join(html_parts)


def _render_inputs(values: Mapping[str, Any]) -> str:
    return "".join(
        [
            '<div class="input-grid">',
            _field(
                "Symbols",
                "symbols",
                values,
                placeholder="AAPL MSFT NVDA",
                hint="CSV 模式可留空；实时行情模式建议显式填写。",
            ),
            _field("Cash", "cash", values, input_type="number", step="1000"),
            _select(
                "Market Data",
                "market_data_mode",
                values,
                [("csv", "CSV"), ("alphavantage", "Alpha Vantage"), ("finnhub", "Finnhub"), ("alpaca", "Alpaca")],
            ),
            _select(
                "News Data",
                "news_data_mode",
                values,
                [("csv", "CSV"), ("finnhub", "Finnhub"), ("none", "None")],
            ),
            _select(
                "Broker",
                "broker_mode",
                values,
                [("paper", "Paper"), ("alpaca", "Alpaca"), ("rest", "REST")],
            ),
            _select(
                "LLM News",
                "llm_mode",
                values,
                [("heuristic", "Heuristic"), ("anthropic", "Anthropic"), ("openai", "OpenAI Legacy")],
            ),
            _select(
                "Strategy Mode",
                "strategy_mode",
                values,
                [("disabled", "Disabled"), ("heuristic", "Heuristic"), ("anthropic", "Anthropic"), ("openai", "OpenAI Legacy")],
            ),
            _select(
                "Alpaca Env",
                "alpaca_live",
                values,
                [("0", "Paper"), ("1", "Live")],
            ),
            "</div>",
            _field(
                "Price CSV",
                "data",
                values,
                hint="默认使用 data/sample_prices.csv。",
            ),
            _field(
                "News CSV",
                "news_data",
                values,
                hint="默认使用 data/sample_news.csv。",
            ),
            _textarea(
                "Strategy Description",
                "strategy_description",
                values,
                hint="自然语言策略说明，支持中文。",
            ),
            '<details class="advanced">',
            "<summary>高级参数</summary>",
            '<div class="input-grid advanced-grid">',
            _field("Blocked Symbols", "blocked_symbol", values, placeholder="TSLA, GME"),
            _field("News Lookback Days", "news_lookback_days", values, input_type="number", step="1"),
            _field(
                "News Sentiment Weight",
                "news_sentiment_weight",
                values,
                input_type="number",
                step="0.05",
            ),
            _field("News Cache Dir", "news_cache_dir", values),
            _field(
                "News Cache TTL Seconds",
                "news_cache_ttl_seconds",
                values,
                input_type="number",
                step="60",
            ),
            _field("Anthropic Model", "anthropic_model", values),
            _field("Strategy File", "strategy_file", values, placeholder="strategy.md"),
            _field("Finnhub Resolution", "finnhub_resolution", values),
            _field(
                "Finnhub Lookback Days",
                "finnhub_lookback_days",
                values,
                input_type="number",
                step="1",
            ),
            _field("Alpaca Data Feed", "alpaca_data_feed", values),
            _field("Alpaca Timeframe", "alpaca_data_timeframe", values),
            _field(
                "Alpaca Lookback Days",
                "alpaca_data_lookback_days",
                values,
                input_type="number",
                step="1",
            ),
            "</div>",
            "</details>",
        ]
    )


def _render_result(values: Mapping[str, Any], result) -> list[str]:
    last_snapshot = result.daily_snapshots[-1] if result.daily_snapshots else None
    positions = "none"
    if last_snapshot is not None and last_snapshot.positions:
        positions = ", ".join(
            "{}={}".format(symbol, quantity)
            for symbol, quantity in sorted(last_snapshot.positions.items())
        )
    cards = [
        ("Final NAV", "{:.2f}".format(result.final_nav)),
        ("Total Return", "{:.2%}".format(result.total_return)),
        ("Max Drawdown", "{:.2%}".format(result.max_drawdown)),
        ("Fills", str(len(result.fills))),
    ]
    rendered_cards = "".join(
        '<div class="metric-card"><span>{}</span><strong>{}</strong></div>'.format(
            html.escape(label),
            html.escape(value),
        )
        for label, value in cards
    )
    return [
        "<h2>结果面板</h2>",
        '<div class="metrics">{}</div>'.format(rendered_cards),
        '<div class="chart-card">',
        '<div class="chart-header"><strong>NAV 曲线</strong><span>{}</span></div>'.format(
            html.escape(str(values.get("market_data_mode", "csv")))
        ),
        _render_nav_sparkline(result),
        "</div>",
        '<div class="result-grid">',
        '<div class="result-card"><h3>仓位</h3><p>{}</p></div>'.format(html.escape(positions)),
        '<div class="result-card"><h3>策略</h3><p>{}</p></div>'.format(
            html.escape(result.strategy_summary or "disabled")
        ),
        '<div class="result-card"><h3>执行报告</h3><p>{}</p></div>'.format(
            html.escape(str(len(result.execution_reports)))
        ),
        '<div class="result-card"><h3>新闻缓存</h3><p>{}</p></div>'.format(
            html.escape(_render_news_cache_summary(result))
        ),
        "</div>",
        '<div class="stack-card"><h3>文本报告</h3><pre>{}</pre></div>'.format(
            html.escape(format_text_report(result))
        ),
        '<div class="stack-card"><h3>最近决策</h3>{}</div>'.format(
            _render_list(result.decisions[-8:], empty_label="本次没有生成决策。")
        ),
        '<div class="stack-card"><h3>最近成交</h3>{}</div>'.format(
            _render_fills(result.fills[-8:])
        ),
        '<details class="advanced json-panel"><summary>查看 JSON</summary><pre>{}</pre></details>'.format(
            html.escape(result_to_json(result))
        ),
    ]


def _render_news_cache_summary(result) -> str:
    news_stats = result.source_stats.get("news", {})
    if not news_stats:
        return "none"
    return "queries={queries}, hits={hits}, disk={disk}, net={net}".format(
        queries=news_stats.get("queries", 0),
        hits=news_stats.get("range_cache_hits", 0),
        disk=news_stats.get("disk_cache_hits", 0),
        net=news_stats.get("network_requests", 0),
    )


def _render_list(items, *, empty_label: str) -> str:
    if not items:
        return '<p class="empty-inline">{}</p>'.format(html.escape(empty_label))
    rendered = "".join(
        "<li>{}</li>".format(html.escape(str(item)))
        for item in items
    )
    return '<ul class="result-list">{}</ul>'.format(rendered)


def _render_fills(fills) -> str:
    if not fills:
        return '<p class="empty-inline">本次没有成交。</p>'
    rows = []
    for fill in fills:
        rows.append(
            "<tr><td>{}</td><td>{}</td><td>{}</td><td>{:.2f}</td><td>{}</td></tr>".format(
                html.escape(fill.symbol),
                fill.quantity,
                html.escape(fill.filled_at.isoformat()),
                fill.fill_price,
                "{:.2f}".format(fill.traded_notional),
            )
        )
    return "".join(
        [
            '<table class="fills-table">',
            "<thead><tr><th>Symbol</th><th>Qty</th><th>Time</th><th>Price</th><th>Notional</th></tr></thead>",
            "<tbody>{}</tbody>".format("".join(rows)),
            "</table>",
        ]
    )


def _render_nav_sparkline(result) -> str:
    snapshots = result.daily_snapshots
    if len(snapshots) < 2:
        return '<p class="empty-inline">样本点不足，暂时不画曲线。</p>'

    navs = [snapshot.nav for snapshot in snapshots]
    width = 760
    height = 240
    padding = 18
    min_nav = min(navs)
    max_nav = max(navs)
    span = max_nav - min_nav
    if span == 0:
        span = 1.0

    points = []
    for index, nav in enumerate(navs):
        x = padding + (index / max(len(navs) - 1, 1)) * (width - padding * 2)
        y = height - padding - ((nav - min_nav) / span) * (height - padding * 2)
        points.append("{:.2f},{:.2f}".format(x, y))

    polygon_points = " ".join(
        [points[0], *points, "{:.2f},{:.2f}".format(width - padding, height - padding), "{:.2f},{:.2f}".format(padding, height - padding)]
    )
    last_value = "{:.2f}".format(navs[-1])
    return (
        '<svg viewBox="0 0 {width} {height}" class="chart-svg" role="img" aria-label="NAV curve">'
        '<defs><linearGradient id="navFill" x1="0" y1="0" x2="0" y2="1">'
        '<stop offset="0%" stop-color="#ff7a00" stop-opacity="0.35"></stop>'
        '<stop offset="100%" stop-color="#ff7a00" stop-opacity="0.02"></stop>'
        "</linearGradient></defs>"
        '<rect x="0" y="0" width="{width}" height="{height}" rx="18" class="chart-backdrop"></rect>'
        '<polygon points="{polygon}" fill="url(#navFill)"></polygon>'
        '<polyline points="{line}" fill="none" stroke="#ff7a00" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"></polyline>'
        '<circle cx="{last_x}" cy="{last_y}" r="6" fill="#fff4d8" stroke="#ff7a00" stroke-width="3"></circle>'
        '<text x="{text_x}" y="{text_y}" class="chart-label">{label}</text>'
        "</svg>"
    ).format(
        width=width,
        height=height,
        polygon=polygon_points,
        line=" ".join(points),
        last_x=points[-1].split(",")[0],
        last_y=points[-1].split(",")[1],
        text_x=width - 140,
        text_y=34,
        label=html.escape(last_value),
    )


def _field(
    label: str,
    name: str,
    values: Mapping[str, Any],
    *,
    input_type: str = "text",
    step: str = "",
    placeholder: str = "",
    hint: str = "",
) -> str:
    step_attr = ' step="{}"'.format(html.escape(step)) if step else ""
    placeholder_attr = ' placeholder="{}"'.format(html.escape(placeholder)) if placeholder else ""
    hint_html = '<p class="field-hint">{}</p>'.format(html.escape(hint)) if hint else ""
    return (
        '<label class="field"><span>{label}</span>'
        '<input type="{input_type}" name="{name}" value="{value}"{step}{placeholder}></label>{hint}'
    ).format(
        label=html.escape(label),
        input_type=html.escape(input_type),
        name=html.escape(name),
        value=html.escape(str(values.get(name, ""))),
        step=step_attr,
        placeholder=placeholder_attr,
        hint=hint_html,
    )


def _textarea(label: str, name: str, values: Mapping[str, Any], *, hint: str = "") -> str:
    hint_html = '<p class="field-hint">{}</p>'.format(html.escape(hint)) if hint else ""
    return (
        '<label class="field textarea-field"><span>{label}</span>'
        '<textarea name="{name}" rows="6">{value}</textarea></label>{hint}'
    ).format(
        label=html.escape(label),
        name=html.escape(name),
        value=html.escape(str(values.get(name, ""))),
        hint=hint_html,
    )


def _select(label: str, name: str, values: Mapping[str, Any], options) -> str:
    current = str(values.get(name, ""))
    rendered_options = []
    for value, option_label in options:
        selected = " selected" if current == value else ""
        rendered_options.append(
            '<option value="{value}"{selected}>{label}</option>'.format(
                value=html.escape(value),
                selected=selected,
                label=html.escape(option_label),
            )
        )
    return (
        '<label class="field"><span>{label}</span><select name="{name}">{options}</select></label>'
    ).format(
        label=html.escape(label),
        name=html.escape(name),
        options="".join(rendered_options),
    )


def _base_css() -> str:
    return """
:root {
  --bg: #f4eee1;
  --ink: #1c1a16;
  --muted: #5f5648;
  --panel: rgba(255, 250, 240, 0.9);
  --panel-strong: #fff8ec;
  --line: rgba(28, 26, 22, 0.12);
  --accent: #ff7a00;
  --accent-soft: #ffd38b;
  --success: #265d3b;
  --danger: #8f3312;
  --shadow: 0 24px 60px rgba(70, 43, 5, 0.14);
}
* { box-sizing: border-box; }
body {
  margin: 0;
  font-family: ui-serif, Georgia, Cambria, "Times New Roman", serif;
  color: var(--ink);
  background:
    radial-gradient(circle at top left, rgba(255, 207, 125, 0.55), transparent 36%),
    radial-gradient(circle at top right, rgba(174, 221, 193, 0.42), transparent 28%),
    linear-gradient(180deg, #f7f2e8 0%, #efe5d3 100%);
}
code, pre, input, select, textarea, button {
  font-family: "SFMono-Regular", Consolas, "Liberation Mono", Menlo, monospace;
}
.shell {
  width: min(1220px, calc(100% - 32px));
  margin: 28px auto 40px;
}
.hero {
  display: grid;
  grid-template-columns: 2fr 1fr;
  gap: 20px;
  align-items: stretch;
  margin-bottom: 20px;
}
.hero-copy, .hero-note, .panel {
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: 24px;
  box-shadow: var(--shadow);
  backdrop-filter: blur(10px);
}
.hero-copy {
  padding: 28px 30px;
  animation: rise 320ms ease-out;
}
.hero-note {
  padding: 24px;
  background: linear-gradient(160deg, #fff8ee, #f6ead4);
}
.eyebrow {
  margin: 0 0 10px;
  text-transform: uppercase;
  letter-spacing: 0.12em;
  font-size: 12px;
  color: var(--muted);
}
h1 {
  margin: 0;
  font-size: clamp(32px, 4vw, 56px);
  line-height: 0.96;
}
.lede {
  margin: 16px 0 0;
  font-size: 18px;
  color: var(--muted);
  max-width: 42rem;
}
.status-row {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  margin-top: 20px;
}
.pill {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 8px 12px;
  border-radius: 999px;
  font-size: 13px;
  border: 1px solid var(--line);
}
.pill-live {
  background: rgba(38, 93, 59, 0.12);
  color: var(--success);
}
.pill-muted {
  background: rgba(28, 26, 22, 0.05);
  color: var(--muted);
}
.grid {
  display: grid;
  grid-template-columns: minmax(340px, 440px) minmax(0, 1fr);
  gap: 20px;
}
.panel {
  padding: 24px;
}
.panel h2 {
  margin: 0 0 18px;
  font-size: 28px;
}
.input-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 14px;
}
.field {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin-bottom: 14px;
  font-size: 14px;
}
.field span {
  color: var(--muted);
}
input, select, textarea {
  width: 100%;
  border: 1px solid rgba(28, 26, 22, 0.15);
  background: rgba(255, 255, 255, 0.8);
  border-radius: 16px;
  padding: 12px 14px;
  font-size: 14px;
  color: var(--ink);
}
textarea {
  resize: vertical;
  min-height: 140px;
}
input:focus, select:focus, textarea:focus {
  outline: 2px solid rgba(255, 122, 0, 0.2);
  border-color: rgba(255, 122, 0, 0.55);
}
.field-hint {
  margin: -8px 0 12px;
  color: var(--muted);
  font-size: 12px;
}
.advanced {
  margin-top: 16px;
  border-top: 1px solid var(--line);
  padding-top: 16px;
}
.advanced summary {
  cursor: pointer;
  font-weight: 700;
}
.advanced-grid {
  margin-top: 16px;
}
.action-row {
  display: flex;
  align-items: center;
  gap: 14px;
  margin-top: 20px;
}
.primary-button, .ghost-link {
  border-radius: 999px;
  padding: 13px 18px;
  text-decoration: none;
  font-size: 14px;
}
.primary-button {
  border: none;
  cursor: pointer;
  color: #fff9ef;
  background: linear-gradient(135deg, #ff7a00, #f05a28);
  box-shadow: 0 14px 28px rgba(240, 90, 40, 0.26);
}
.ghost-link {
  color: var(--muted);
  border: 1px solid var(--line);
}
.empty-state {
  color: var(--muted);
  font-size: 16px;
}
.tip-stack {
  display: grid;
  gap: 14px;
}
.tip-card, .result-card, .stack-card, .chart-card, .metric-card, .alert {
  border: 1px solid var(--line);
  border-radius: 20px;
  background: var(--panel-strong);
}
.tip-card, .result-card, .stack-card, .chart-card, .alert {
  padding: 18px;
}
.tip-card p, .result-card p {
  margin: 8px 0 0;
  color: var(--muted);
}
.metrics {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
}
.metric-card {
  padding: 16px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.metric-card span {
  color: var(--muted);
  font-size: 13px;
}
.metric-card strong {
  font-size: 22px;
}
.chart-card {
  margin-top: 16px;
}
.chart-header {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 12px;
}
.chart-header span {
  color: var(--muted);
}
.chart-svg {
  width: 100%;
  display: block;
}
.chart-backdrop {
  fill: rgba(255, 255, 255, 0.45);
  stroke: rgba(28, 26, 22, 0.06);
}
.chart-label {
  fill: #925200;
  font-size: 18px;
  font-weight: 700;
}
.result-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
  margin-top: 16px;
}
.stack-card {
  margin-top: 16px;
}
.stack-card h3, .result-card h3 {
  margin: 0;
}
pre {
  white-space: pre-wrap;
  word-break: break-word;
  background: rgba(28, 26, 22, 0.04);
  border-radius: 16px;
  padding: 14px;
  max-height: 360px;
  overflow: auto;
}
.result-list {
  margin: 12px 0 0;
  padding-left: 20px;
}
.result-list li {
  margin-bottom: 10px;
}
.empty-inline {
  color: var(--muted);
}
.fills-table {
  width: 100%;
  border-collapse: collapse;
  margin-top: 12px;
  font-size: 13px;
}
.fills-table th,
.fills-table td {
  text-align: left;
  padding: 10px 8px;
  border-bottom: 1px solid var(--line);
}
.json-panel {
  margin-top: 16px;
}
.alert {
  background: rgba(143, 51, 18, 0.08);
  border-color: rgba(143, 51, 18, 0.2);
}
@keyframes rise {
  from { transform: translateY(8px); opacity: 0; }
  to { transform: translateY(0); opacity: 1; }
}
@media (max-width: 980px) {
  .hero, .grid {
    grid-template-columns: 1fr;
  }
  .metrics, .result-grid, .input-grid {
    grid-template-columns: 1fr;
  }
}
"""


class AgentEcoWebHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path in {"/", "/index.html"}:
            self._send_html(render_page(default_form_values()))
            return
        if path == "/healthz":
            self._send_text("ok")
            return
        self.send_error(HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        if path != "/run":
            self.send_error(HTTPStatus.NOT_FOUND)
            return

        form_values = merge_form_values(self._read_form())
        try:
            _config, result = run_backtest_from_form(form_values)
        except Exception as exc:
            self._send_html(render_page(form_values, error=str(exc)), status=HTTPStatus.BAD_REQUEST)
            return
        self._send_html(render_page(form_values, result=result))

    def log_message(self, format: str, *args) -> None:
        return None

    def _read_form(self) -> Dict[str, str]:
        content_length = int(self.headers.get("Content-Length", "0") or "0")
        payload = self.rfile.read(content_length).decode("utf-8")
        parsed = parse_qs(payload, keep_blank_values=True)
        return {key: values[-1] if values else "" for key, values in parsed.items()}

    def _send_html(self, payload: str, *, status: HTTPStatus = HTTPStatus.OK) -> None:
        encoded = payload.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def _send_text(self, payload: str, *, status: HTTPStatus = HTTPStatus.OK) -> None:
        encoded = payload.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)


def main(argv: Optional[list[str]] = None) -> int:
    load_env_file()
    args = build_web_parser().parse_args(argv)
    server = ThreadingHTTPServer((args.host, args.port), AgentEcoWebHandler)
    print("Agent-eco Web UI listening on http://{}:{}/".format(args.host, args.port))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
