# Agent-eco

一个面向投资研究、证券交易模拟与风险控制的多 Agent 项目骨架。

这个仓库默认定位为:

- 研究与回测模拟系统
- 多 Agent 协作架构
- 默认使用纸面券商，可扩展到 REST Broker Gateway
- 不输出投资建议

当前推荐的真实接入组合:

- `Alpaca`: 历史行情与 paper trading
- `Finnhub`: 新闻数据
- `Anthropic`: 自然语言策略解释与新闻决策

## 架构

项目内置 6 个核心 Agent:

- `ResearchAgent`: 基于价格序列生成候选信号
- `NewsResearchAgent`: 读取新闻并用启发式或 Anthropic 模型做情绪研判
- `ComplianceAgent`: 过滤禁投标的与基础合规约束
- `RiskAgent`: 根据波动与仓位上限生成目标权重
- `PortfolioAgent`: 将目标权重转成调仓订单
- `ExecutionAgent`: 通过 Broker Adapter 与订单状态机执行撮合

系统通过事件总线驱动，核心事件流如下:

1. `market.snapshot`
2. `research.technical_signals`
3. `news.analysis`
4. `research.signals`
5. `compliance.signals`
6. `risk.targets`
7. `portfolio.orders`
8. `broker.reports`
9. `execution.fills`

## 快速开始

直接运行内置示例:

```bash
python3 -m agent_eco
```

启动最小 Web UI:

```bash
python3 -m agent_eco.web
```

或安装脚本入口后:

```bash
agent-eco-web
```

默认会监听 `http://127.0.0.1:8787/`。页面默认走本地样例 CSV，直接点一次“运行仿真”就能验证整条链路。

指定样例数据:

```bash
python3 -m agent_eco --data data/sample_prices.csv
```

屏蔽某个证券:

```bash
python3 -m agent_eco --blocked-symbol ALPHA
```

输出 JSON:

```bash
python3 -m agent_eco --json
```

使用新闻 Agent 但不连 Anthropic:

```bash
python3 -m agent_eco --news-data data/sample_news.csv --llm-mode heuristic
```

使用 Anthropic 做新闻分析:

```bash
export ANTHROPIC_API_KEY=...
python3 -m agent_eco --llm-mode anthropic --anthropic-model claude-sonnet-4-20250514
```

使用自然语言策略描述驱动买卖决策:

```bash
python3 -m agent_eco \
  --market-data-mode alpaca \
  --news-data-mode finnhub \
  --strategy-mode anthropic \
  --strategy-description "只做保守型长仓，只有在趋势向上且新闻偏正面时买入，出现明显负面新闻就卖出，最多持有3只股票。" \
  --symbols AAPL MSFT NVDA
```

如果策略说明比较长，建议放到文件里:

```bash
python3 -m agent_eco \
  --market-data-mode alpaca \
  --news-data-mode finnhub \
  --strategy-mode anthropic \
  --strategy-file strategy.md \
  --symbols AAPL MSFT NVDA
```

使用 Alpha Vantage 作为行情源:

```bash
export ALPHAVANTAGE_API_KEY=...
python3 -m agent_eco \
  --market-data-mode alphavantage \
  --symbols IBM MSFT NVDA \
  --alphavantage-function TIME_SERIES_DAILY
```

使用 Alpaca 行情 + Finnhub 新闻:

```bash
export ALPACA_API_KEY=...
export ALPACA_SECRET_KEY=...
export FINNHUB_API_KEY=...
export NEWS_CACHE_DIR=.cache/finnhub_news
python3 -m agent_eco \
  --market-data-mode alpaca \
  --news-data-mode finnhub \
  --symbols AAPL MSFT NVDA
```

使用 Alpaca paper trading:

```bash
export ALPACA_API_KEY=...
export ALPACA_SECRET_KEY=...
python3 -m agent_eco \
  --market-data-mode alpaca \
  --news-data-mode finnhub \
  --broker-mode alpaca \
  --symbols AAPL MSFT NVDA
```

使用 REST Broker Gateway:

```bash
export BROKER_BASE_URL=http://localhost:8080
python3 -m agent_eco \
  --broker-mode rest \
  --market-data-mode alphavantage \
  --symbols IBM MSFT NVDA
```

运行测试:

```bash
python3 -m unittest discover -s tests
```

本地环境变量:

```bash
cp .env.example .env
```

然后把你本地新生成的密钥填进 `.env`，不要提交 `.env`。

`Finnhub` 新闻默认会写入带 TTL 的磁盘缓存，缓存目录默认是 `.cache/finnhub_news`，默认 TTL 是 `21600` 秒。

## Web UI

最小 Web UI 不引入 Flask 或 Streamlit，直接基于 Python 标准库的 `ThreadingHTTPServer`，所以开箱即可用。

当前页面支持:

- 配置 `market/news/broker/llm/strategy` 模式
- 输入自然语言策略描述
- 运行本地样例回测或切到真实 API 数据源
- 查看 NAV 曲线、文本报告、最近决策、最近成交、原始 JSON

注意:

- API 密钥仍从 `.env` 读取，页面不会显示实际密钥
- 如果把 `broker_mode` 切到 `alpaca`，页面会直接调用对应 broker adapter
- 默认推荐先用 `csv + csv + paper` 跑通，再切到 `alpaca + finnhub + anthropic`

## 目录

```text
agent_eco/
  agents/
  cli.py
  config.py
  data.py
  models.py
  reporting.py
  runtime.py
data/
tests/
```

## 设计说明

- 样例数据是合成数据，仅用于演示策略链路
- 执行层采用 T+1 bar 模拟，避免同一根 bar 既看见价格又按同一价格成交的明显前视偏差
- 新闻 Agent 默认走启发式分析；配置 `ANTHROPIC_API_KEY` 后可切到 Anthropic Messages API
- `StrategyAgent` 可以读取你的自然语言策略描述，并用 `disabled / heuristic / anthropic` 三种模式把它转成买卖决策
- Broker 默认走 `PaperBrokerAdapter`，也支持接一个自定义 REST 网关
- `AlpacaBrokerAdapter` 通过 `POST /v2/orders` 下单，并按 `client_order_id` 轮询订单状态
- `AlpacaHistoricalFeed` 使用 `https://data.alpaca.markets/v2/stocks/{symbol}/bars`
- `FinnhubNewsFeed` 使用 `company-news`，`FinnhubCandleFeed` 使用 `stock/candle`
- `FinnhubNewsFeed` 现在同时使用内存增量缓存和带 TTL 的磁盘缓存，跨多次启动也能复用最近拉取过的新闻
- `Finnhub` 官方文档把 `stock/candle` 标为 `Premium Access Required`。如果你只有免费 key，新闻链路通常可用，但历史 candle 回测可能不可用
- `Alpaca` 历史行情默认建议用 `feed=iex`，这样更适合免费账户；如果切到 `sip`，最近 15 分钟数据可能需要更高订阅
- 当前示例策略是简化版动量/趋势筛选，重点在多 Agent 协作与工程骨架，不在策略 alpha
- 若要走向实盘，建议补齐:
  - WebSocket/流式行情与时区处理
  - 真正的券商下单适配器
  - 审批流与风控白名单
  - 订单状态机与重试
  - 审计日志与告警
  - 回测/仿真/实盘环境隔离

## 外部接口

- Alpha Vantage 行情接口文档: https://www.alphavantage.co/documentation/
- Alpaca Trading API: https://docs.alpaca.markets/us/v1.4.2/docs/trading-api
- Alpaca Orders API: https://docs.alpaca.markets/us/docs/working-with-orders
- Alpaca Historical Bars API: https://docs.alpaca.markets/us/reference/stockbars
- Alpaca Market Data FAQ: https://docs.alpaca.markets/us/docs/market-data-faq
- Finnhub API Library: https://finnhub.io/docs/api/library
- Finnhub Company News: https://finnhub.io/docs/api/company-news
- Finnhub Stock Candles: https://finnhub.io/docs/api/stock-candles
- Anthropic Messages API 文档: https://docs.anthropic.com/en/api/messages
