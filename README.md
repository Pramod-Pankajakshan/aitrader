# AI Trader (SimpleBot)
This is a hobby project - it works fine with some profit as the models are trained for a "fearful market with no recovery in the last 12 months".
This made the models a low risk tool and make buy decisions only when there are lots of green signals. 
There is a high risk mode which is not great (no data yet for risk being a success in a fearful market), its not tested for a real bull run.

An automated crypto trading bot for Binance.US with an ML signal engine, a risk-first rules layer, a live web dashboard, and an LLM layer (LangGraph + Gemini + MCP) that adds retrieval-augmented analysis and tool-using buy evaluation.

Built and run in production on a Linux Mint box. Current version: **v5.5.0** (see [CHANGELOG.md](CHANGELOG.md)).

> **Repository note:** live trade data, logs, keys, trained-model backups and archives have been removed before publishing. Their paths are kept as empty placeholder files so the project layout stays visible. Real secrets are never committed; use the `*.example.json` templates.

> **Disclaimer:** educational / portfolio project. Not financial advice. Trading crypto carries risk of loss.

## What it does

- **Signal engine** (`signals.py`, `signals_external.py`): technical indicators plus external market signals (fear and greed, market pulse) produce a buy and hold score.
- **ML layer** (`bot_ml.py`, `model_*.py`, `train_*.py`, `trainer/`): per-token models and a 3-model voting ensemble gate entries and hold decisions. Training and backtesting scripts are in `trainer/`, `analyze/` and `scripts/`.
- **Rules and risk layer** (`simplebot.py`, [BUY_SELL_RULES.md](BUY_SELL_RULES.md)): DCA ladder, dynamic score floor, capital manager, rally detector, spike trailing.
- **Dashboard** (`bot_server.py`, `simplebot_dashboard.html`): Flask app with live positions, decisions, ML accuracy and a protected deploy/admin API.
- **Watcher** (`bot_watcher.py`): restarts the bot when it crashes or when a new version is deployed.
- **LLM layer** (`llm/`): a LangGraph orchestrator where Gemini evaluates coins in a ReAct tool loop, with:
  - a **read-only Binance MCP server** (`llm/mcp/`, FastMCP over SSE, Docker) exposing price, RSI, MACD, volume-spike and portfolio tools,
  - **RAG** over the bot's own history (`llm/rag/`, ChromaDB),
  - tuning helpers (threshold / metadata filters, prompt builder).
- **AWS reference backends** (`langgraph-aws-backend*/`): LangGraph + Bedrock + pgvector service skeletons.

## Architecture

```
            +---------------------+       +----------------------+
 Binance.US |  simplebot.py       | <---> |  signals / ML models |
  / Gemini  |  (rules + risk)     |       +----------------------+
            +----------+----------+
                       |  state / journals
            +----------v----------+       +----------------------+
            |  bot_server.py      | <---- |  bot_watcher.py      |
            |  dashboard + API    |       |  auto-restart        |
            +----------+----------+       +----------------------+
                       |
            +----------v----------------------------------------+
            |  llm/orchestrator (LangGraph, Gemini)             |
            |   evaluate_coin <-> tools (Binance MCP, fetch MCP)|
            |   RAG over trade history (ChromaDB)               |
            +---------------------------------------------------+
```

## Safety rules baked into the design

- Never sell at a loss, except a crash stop-loss that has a daily profit buffer.
- Never sell below the fee break-even (0.2% minimum).
- API keys are never hardcoded: they live in an encrypted keystore unlocked with a password at start-up.
- The LLM path is **read-only**: the MCP server cannot place orders and its API key has no withdrawal permission.
- Every change follows [PROCEDURE.md](PROCEDURE.md): discuss, add tests, run the full suite, update the changelog, version, deploy.

## Repository layout

| Path | Purpose |
|---|---|
| `simplebot.py`, `bot_server.py`, `bot_watcher.py` | bot, dashboard/API, supervisor |
| `signals*.py`, `bot_ml.py`, `model_*.py`, `ml_data.py` | signals and ML |
| `exchanges/`, `exchange_*.py` | exchange adapters (Binance.US, Gemini, Kraken) |
| `llm/` | LangGraph orchestrator, MCP server, RAG, tuning |
| `tests/` | pytest suite (`python3 tests/run_tests.py`) |
| `trainer/`, `analyze/`, `scripts/` | training, backtests, analysis tools |
| `docs/`, `llm_design/` | design notes and diagrams |

## Running it (sketch)

```bash
pip install -r llm/mcp/requirements.txt        # plus the bot's own deps (see start_bot.sh)
cp config.example.json config.json             # set strong random secrets
cp rag/rag_config.example.json rag/rag_config.json   # add your Gemini key (or use an env var)
./start_bot.sh                                 # Binance.US (add G for Gemini); first run prompts for
                                               # your exchange API key and stores it in an encrypted keystore
./start_dashboard.sh                           # dashboard on :8080
python3 tests/run_tests.py                     # run the test suite
```

Some scripts still contain my own machine paths and LAN hostnames from deployment; adjust them for your environment.

## Tech

Python, Flask, scikit-learn / XGBoost, LangGraph, Google Gemini, Model Context Protocol (FastMCP), ChromaDB, Docker, pytest, Linux (systemd/cron), AWS Bedrock reference code.

## License

MIT, see [LICENSE](LICENSE).
>>>>>>> 6240d72 (Initial public release: AI Trader (SimpleBot v5.5.0))
