[简体中文](README.md) | English

# InvestPro (MyInvestmentSystem)

**A local-first, open-source personal investment analysis, valuation screening, and portfolio ledger system** for individual investors in A-shares and Hong Kong stocks. It brings portfolio analytics, valuation stock screening, K-line review, broker statement import, and a local market data center together in one application.

Latest version: **v1.0.6** (see [Release Notes](docs/RELEASE_NOTES.md)) · [CNB Releases (China Mirror)](https://cnb.cool/ds_investpro/myinvestmentsystem/-/releases) · [GitHub Releases](https://github.com/lierwang19/MyInvestmentSystem/releases) · [Issues](https://github.com/lierwang19/MyInvestmentSystem/issues)

---

## Table of Contents

- [Overview](#overview)
- [Privacy & Local-First Design](#privacy--local-first-design)
- [Core Features](#core-features)
- [Quick Start](#quick-start)
- [First-Time Data Initialization](#first-time-data-initialization)
- [Optional Configuration](#optional-configuration)
- [Tech Stack](#tech-stack)
- [Project Structure](#project-structure)
- [Disclaimer](#disclaimer)
- [License & Links](#license--links)

---

## Overview

InvestPro (repository name `MyInvestmentSystem`) is a personal investment research and bookkeeping tool that can run entirely on your own machine:

- **Easy for personal use**: native desktop installers for Windows and macOS, one-command Docker Compose deployment, or local source development.
- **Own your data**: accounts, holdings, transactions, and market data live in local SQLite databases, with no cloud account system.
- **End-to-end research workflow**: from local market and financial data to valuation screening, watchlist tracking, portfolio analysis, K-line review, ledger import, T-trading statistics, and strategy backtesting.

---

## Privacy & Local-First Design

- **Local SQLite storage**: core data is stored under the data directory in `data/user_data.db` (accounts, ledger, holdings, transactions, watchlist, settings, etc.) and `data/market.db` (local market quotes, financials, and valuation data). `data/reference_data.db` holds rebuildable shared reference data and caches. In Docker deployments, `./data` is mounted as a directory so SQLite WAL/SHM files always stay on the same volume as the main database.
- **Loopback-only by default**: desktop builds and `.env.example` bind to `127.0.0.1` and enable single-user passwordless mode. `ADMIN_TOKEN` only protects write/mutation API requests (`POST` / `PUT` / `PATCH` / `DELETE`) and does not restrict read-only `GET` endpoints, which may expose portfolio and account data; do not expose the service directly to the public internet. For remote access, use full reverse-proxy authentication with HTTPS or a private VPN.
- **Online AI is optional (used only when configured)**: AI analysis does not call an external service unless a model endpoint is configured. Once you configure a local or cloud model via Settings or environment variables (such as `SGLANG_BASE_URL` / `SGLANG_MODEL`, `LLM_BASE_URL` / `LLM_MODEL`, or `LLM_API_KEY` / `DEEPSEEK_API_KEY`), triggering AI analysis first uses a reachable local model endpoint, and otherwise sends the necessary analysis inputs to your configured provider (DeepSeek or any OpenAI-compatible endpoint). If you do not want analysis inputs sent to a third party, do not configure online model credentials and only point local endpoints to trusted services.
- **Network access is on demand**: initializing or syncing market data accesses public data sources (such as Tushare) as configured, or reads a local TDX installation directory on your machine.

---

## Core Features

### 1. Multi-Account Portfolio & Holdings Analysis

- Manage A-share and Hong Kong stock accounts and brokers in one place, including HKD FX conversion.
- Live quotes drive market value, P&L, position size, and industry weight calculations.
- Track PB / PE / ROE, distance from 1-year / 3-year / all-time lows, win-rate, and target position sizing references.
- The holdings P&L column cycles through four sort modes: P&L ratio descending → P&L ratio ascending → P&L amount descending → P&L amount ascending.
- Includes account overview, portfolio overview, closed-position archive, and dividend review views.

### 2. Valuation Screening & Watchlist Tracking

- **Three-factor valuation scoring**: industry-anchored PB (weight 0.4), industry-anchored PE_TTM (weight 0.4), and distance from the 1-year low (weight 0.2), configured in `config/scoring.yaml` together with industry anchors.
- **Risk screening**: ST stocks (ST / delisting in the name or flagged as ST) are always hard-excluded. Financial risk flags—debt ratio, goodwill/intangibles, controlling-shareholder pledge ratio—and non-ST major events are retained as risk tags, enabling the valuation screen's quick filters (all risks / low risk / hide high risk / high risk).
- **Earnings quality warnings**: the valuation pool includes a "deducted non-recurring P/E (TTM)" column that highlights stocks with non-recurring-adjusted TTM earnings ≤ 0 or an unusually low adjusted-to-reported ratio.
- **RPS relative strength screener**: screen stocks by relative price strength ranges and conditions.
- **Watchlist & strategy backtesting**: watchlist tracking, strategy configuration, trading signals, and a backtest center.

### 3. Interactive K-Line Workspace

- Linked K-line, volume, RPS, and PB charts.
- Automatically marks historical buy (`B`) and sell (`S`) operations for the current account on the stock workspace chart: same-day same-side trades are deduplicated and aggregated; intraday T trades are separated vertically (`B` anchored below the low, `S` anchored above the high, using pixel offsets without stretching the Y axis).
- Hovering over a date shows the actual executed price and share count in the tooltip, clearly distinguished from forward-adjusted K-line prices.
- Markers refresh automatically after switching stocks/accounts or adding, editing, or deleting trades.

### 4. Broker Statement Import & T-Trading Analytics

- **Single-file and batch broker statement import**: entries are automatically sorted chronologically by the actual trade dates inside each file; completely duplicate files in the same batch are skipped, and files with overlapping date ranges are rejected.
- Capital flow management: deposits, withdrawals, fees, and transfer records with idempotent imports.
- Dividend and archived closed-position review.
- Reverse repo (treasury reverse repurchase) maturity matching and IPO debit matching.
- T-trading import and intraday T-trading profit statistics.
- Optional screenshot import powered by local OCR: parses stock trade/statement screenshots as well as Tonghuashun App reverse repo (`逆回购记录`) screenshots, with preview and duplicate checking before import.

### 5. Local Market & Financial Data Center

- Builds the local `market.db` from official TDX post-close daily bars and financial reports, covering quotes, financial indicators, valuation, and industry classification.
- Automated verification and synchronization of share capital changes (`gbbq`) and corporate actions, including forward-adjustment checks.
- Background data sync and maintenance tasks (`worker` service in Docker Compose).
- Optionally point to a local TDX installation directory to sync `incon.dat` / `tdxhy.cfg` industry classification; guidance for macOS / Linux sync is also included.

### 6. AI Diagnostics & Briefings (Optional)

- Enter an API key (and optionally the base URL and model name) under **System Settings → Data & Operations → Advanced Configuration → AI LLM Configuration** to enable AI diagnostics for portfolios/watchlists/screening, per-stock AI risk analysis, and AI briefings.
- When not configured or disabled, all core analysis and ledger features remain available offline.

---

## Quick Start

### Option 1: Desktop Installers (Recommended for Personal Use)

Download the installer for your platform from [GitHub Releases](https://github.com/lierwang19/MyInvestmentSystem/releases) or [CNB Releases (China Mirror)](https://cnb.cool/ds_investpro/myinvestmentsystem/-/releases) (current latest version: **v1.0.6**, see [docs/RELEASE_NOTES.md](docs/RELEASE_NOTES.md)):

| Platform | Installer | Notes |
| --- | --- | --- |
| Windows (x64) | `InvestPro-Setup-Windows-x64.exe` | Double-click to install; launches `http://127.0.0.1:8080/` automatically. Upgrades preserve your `data/`, `config/`, and `logs/` |
| macOS (Apple Silicon, macOS 13.0+) | `InvestPro-macOS-arm64.dmg` | Drag to Applications and launch |

> The current installers are not code-signed (Windows) or notarized (Apple). On first launch, if the system warns about an unidentified developer (Windows SmartScreen / macOS Gatekeeper), choose "Run anyway" or allow it in the right-click menu / System Settings → Privacy & Security.
>
> Desktop builds require no Docker, Python, or Git. Data is stored under `data/` in the user data directory (use the tray icon → "Open Data Directory" to locate it).

### Option 2: Docker Compose

**Windows PowerShell one-click script** (checks/installs Git and Docker Desktop, then starts the app):

```powershell
irm https://raw.githubusercontent.com/lierwang19/MyInvestmentSystem/main/scripts/install_windows.ps1 | iex
```

**macOS / Linux / existing Docker setup**:

```bash
git clone --recursive https://github.com/lierwang19/MyInvestmentSystem.git
cd MyInvestmentSystem
cp .env.example .env
# Edit .env as needed (at minimum, set the Tushare token for market data sync)
docker compose up -d --build
```

Then open `http://127.0.0.1:8080/` in your browser.

`docker-compose.yml` defines three services:

| Service | Role | Default host port |
| --- | --- | --- |
| `frontend` | Vue 3 static site (Nginx reverse-proxying `/api`) | `${BIND_HOST:-127.0.0.1}:8080` |
| `backend` | FastAPI backend API and scheduled jobs | `${BIND_HOST:-127.0.0.1}:8001` (port 8000 in container) |
| `worker` | Background data-center sync/maintenance tasks | none |

> **Security note**: `.env.example` defaults to `BIND_HOST=127.0.0.1`, `SINGLE_USER_MODE=1`, and `ALLOW_UNAUTHENTICATED_PRIVILEGED_OPS=true`, which is intended for single-user local use only. To allow LAN access, you must set `BIND_HOST`, set `SINGLE_USER_MODE=0` and `ALLOW_UNAUTHENTICATED_PRIVILEGED_OPS=false`, and configure a strong random `ADMIN_TOKEN`. Note that `ADMIN_TOKEN` only protects write/mutation API requests (`POST` / `PUT` / `PATCH` / `DELETE`) and does not protect read-only `GET` endpoints, which may expose portfolio/account data; do not expose the service directly to the public internet—use reverse-proxy authentication with HTTPS or a private VPN for remote access.

### Option 3: Local Development

**Requirements**: Python 3.11, Node.js 24, Git, and an initialized `pytdx3` submodule.

1. Clone the repository with submodules:

```bash
git clone --recursive https://github.com/lierwang19/MyInvestmentSystem.git
cd MyInvestmentSystem
```

2. Start the backend (FastAPI + Uvicorn on `127.0.0.1:8001`, matching the Vite dev proxy):

```bash
python3.11 -m venv .venv
source .venv/bin/activate          # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r web/backend/requirements.txt
pip install ./pytdx3
uvicorn web.backend.main:app --reload --host 127.0.0.1 --port 8001
```

3. Start the frontend (Vite dev server at `http://localhost:5173`, proxying `/api` to `http://localhost:8001`):

```bash
(cd web/frontend && npm ci && npm run dev)
```

4. Common checks and tests (run all commands from the repository root):

```bash
# Frontend typecheck and production build
(cd web/frontend && npm run build)

# Frontend unit tests
(cd web/frontend && npm test)

# Backend test environment (requires uv and Python 3.11)
bash scripts/tools/setup_backend_tests.sh
.test-env/venv/bin/python -m pytest

# Repository invariants (backend invariant/readonly tests + submodule check + frontend typecheck)
bash scripts/tools/check_invariants.sh
```

---

## First-Time Data Initialization

On first run, the account ledger database `data/user_data.db` is created automatically. Initialize the market database `data/market.db` using one of two methods:

1. **If you already have a `market.db` (fastest)**: copy it to `data/market.db` under the data directory (in desktop builds, use the tray icon → "Open Data Directory"), then restart or wait about 10 seconds for automatic detection. If it is already up to date, no sync runs; otherwise it is incrementally backfilled.
2. **Initialize from scratch**: open the web UI and go to **Data Center → Market & Financials**, then click **Initialize local market database from scratch**. The system fetches and initializes local market and financial data online (typically 10–30 minutes for the first run; subsequent daily incremental updates usually take only tens of seconds).

---

## Optional Configuration

- **AI LLM (optional)**: go to **System Settings → Data & Operations → Advanced Configuration → AI LLM Configuration** and enter the API key, base URL, and model name for DeepSeek or any OpenAI-compatible endpoint; you can also configure these via environment variables (such as `LLM_API_KEY` / `DEEPSEEK_API_KEY`, `LLM_BASE_URL`, `LLM_MODEL`, or local endpoint `SGLANG_BASE_URL` / `SGLANG_MODEL`). When configured, triggering AI analysis sends the necessary analysis inputs to the corresponding model endpoint.
- **TDX directory sync (optional)**: go to **Data Center → Industry Classification → Set TDX Directory** and choose your local TDX installation directory with the native folder picker to automatically read `incon.dat` and `tdxhy.cfg`. In Docker deployments, you can also mount it read-only via `TDX_CLIENT_DIR` in `.env`.
- **Main environment variables** (see `.env.example`):

| Variable | Description |
| --- | --- |
| `TUSHARE_TOKEN` / `ts_token` | Tushare token used for market data sync |
| `BIND_HOST` | Host bind address for published ports; default `127.0.0.1` |
| `SINGLE_USER_MODE` | Single-user passwordless mode toggle; default `1` |
| `ADMIN_TOKEN` | Admin token; must be a strong random value when exposing the app externally |
| `ALLOW_UNAUTHENTICATED_PRIVILEGED_OPS` | Whether to allow unauthenticated privileged operations; enabled only in local mode by default |
| `TZ` | Timezone; default `Asia/Shanghai` |
| `TDX_CLIENT_DIR` | Optional: local TDX directory, mounted read-only to `/tdx_client` in Docker |
| `SGLANG_BASE_URL` / `SGLANG_MODEL` | Optional: OpenAI-compatible model endpoint and model name (also configurable in the web UI) |

---

## Tech Stack

- **Backend**: Python 3.11, FastAPI, Uvicorn, SQLite (WAL mode), pandas, NumPy, APScheduler, Tushare, AkShare.
- **Frontend**: Vue 3 + TypeScript, Vite, Element Plus, ECharts (vue-echarts), Pinia, Vue Router, vue-i18n; tests with Vitest.
- **Data & strategy**: official TDX daily bars / financial reports / share capital changes (`gbbq`) parsing and verification, valuation scoring pipeline (`config/scoring.yaml`), strategy engine and backtesting.
- **Desktop**: PyInstaller + pystray launcher, Inno Setup (Windows installer), macOS `.dmg` packaging.
- **Release pipeline**: GitHub Actions builds Windows and macOS installers on `v*` tags, including headless startup smoke tests (`.github/workflows/release-desktop.yml`).

---

## Project Structure

```text
MyInvestmentSystem/
├── web/
│   ├── backend/          # FastAPI backend: API routes, services, scheduler, DB migrations, security
│   └── frontend/         # Vue 3 + Vite single-page application
├── desktop/              # PyInstaller desktop launcher, installer scripts, seed data
├── scripts/
│   ├── etl/              # Market, financial, industry, and TDX data sync/ETL (incl. tdx_sync/)
│   ├── scoring/          # Valuation scoring and candidate pool building
│   ├── strategy/         # Strategy engine and backtesting
│   ├── tools/            # Ops, verification, smoke-test, and test-env helper scripts
│   └── tests/            # Backend and ETL test suites
├── config/               # Scoring/strategy configs, industry anchors, TDX metadata
├── docs/                 # Release notes and project documentation
├── operations/           # Data-center background worker and operational scripts
├── tests/                # Domain and end-to-end tests
├── pytdx3/               # Vendored TDX market-data client submodule
├── stock_industry_base.csv
├── stock_list_a.csv
├── docker-compose.yml
├── .env.example
└── README.md / README.en.md
```

---

## Disclaimer

This project is an open-source personal tool. All market data, financial indicators, scoring models, backtest results, and AI outputs are for personal bookkeeping and public-market data research only and do not constitute investment advice. Investing involves risk; make decisions carefully.

---

## License & Links

- Repository: <https://github.com/lierwang19/MyInvestmentSystem>
- Release notes: [docs/RELEASE_NOTES.md](docs/RELEASE_NOTES.md)
- Download installers: [GitHub Releases](https://github.com/lierwang19/MyInvestmentSystem/releases)
- Issue tracker: [GitHub Issues](https://github.com/lierwang19/MyInvestmentSystem/issues)
- Submodule `pytdx3`: <https://github.com/lierwang19/pytdx3>

This repository currently does not include a standalone `LICENSE` file; third-party dependencies and the `pytdx3` submodule follow their respective licenses. For commercial use or redistribution, please contact the maintainer to confirm authorization.
