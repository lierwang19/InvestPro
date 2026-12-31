# -*- coding: utf-8 -*-
from contextlib import asynccontextmanager
from typing import Optional
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware
import sys
import os
import time
import logging

# ── Logging Configuration ──
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S"
)
logger = logging.getLogger("invest")

# Add project root and scripts dirs to path so we can import scripts if needed
_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.append(_root)
sys.path.append(os.path.join(_root, "scripts", "etl"))
sys.path.append(os.path.join(_root, "scripts", "scoring"))
sys.path.append(os.path.join(_root, "scripts", "strategy"))
sys.path.append(os.path.join(_root, "scripts", "tools"))

from web.backend.api import upload, portfolio, analysis, system, brokers, accounts_db, transactions, transactions_archive, market, market_kline, settings, assets, quotes, stock_pool, risk, import_flow, strategy, backtest, t_trading, screenshot_import, hk_stocks, watchlist, ipo, ai_analysis, ai_briefing, rps_screener, industry_valuation
from web.backend.config import PROJECT_ROOT
from web.backend.database import init_db
from web.backend.migrate import add_stamp_tax_column, migrate_brokers_transfer_fee, migrate_accounts_reserve_cash, migrate_stock_industry_columns, migrate_strategy_columns, migrate_holdings_buy_pb, migrate_t_trading_table, migrate_t_trading_trade_side, migrate_hk_stocks_table, migrate_watchlist_table, migrate_ipo_calendar_table, migrate_archived_holdings_unique, migrate_stock_pool_score_columns, migrate_compute_cache_tables, migrate_strategy_tools_columns, migrate_transactions_fee_source, migrate_screenshot_keywords_capital_flows, migrate_capital_flow_idempotency, migrate_repo_trades_table, migrate_ipo_debits_table, migrate_fund_sub_links_table, migrate_capital_flows_hk_portfolio_fee
from web.backend.security import ADMIN_TOKEN_HEADER, is_protected_write_request, validate_admin_token
from web.backend.version import get_app_version, is_desktop_mode

# Initialize database on startup (creates tables if not exist)
init_db()

# Run migrations to add any missing columns
add_stamp_tax_column()
migrate_brokers_transfer_fee()  # add transfer_fee_rate column to brokers (idempotent)
migrate_accounts_reserve_cash()  # add reserve_cash column to accounts (idempotent)
migrate_stock_industry_columns()
migrate_strategy_columns()
migrate_holdings_buy_pb()  # add buy_pb column to holdings (idempotent)
migrate_t_trading_table()  # ensure t_trading_items table + removed_at column exist (idempotent)
migrate_t_trading_trade_side()  # add trade_side column + rebuild UNIQUE constraint (idempotent)
migrate_hk_stocks_table()  # ensure hk_stocks table exists (idempotent)
migrate_watchlist_table()  # ensure watchlist_stocks table exists (idempotent)
migrate_ipo_calendar_table()  # ensure ipo_calendar table exists (idempotent)
migrate_archived_holdings_unique()  # add UNIQUE(account_id, ts_code) to archived_holdings (idempotent)
migrate_stock_pool_score_columns()  # add pb_score/pe_score/dist_score columns to stock_pool (idempotent)
migrate_compute_cache_tables()  # ensure persistent compute cache tables exist (idempotent)
migrate_strategy_tools_columns()  # add strategy run meta / decision status / backtest snapshot columns (idempotent)
migrate_transactions_fee_source()  # add fee_source / est_fee / est_stamp_tax columns to transactions (idempotent)
migrate_screenshot_keywords_capital_flows()  # split DEPOSIT/WITHDRAW from IGNORE in screenshot_keywords (idempotent)
migrate_capital_flow_idempotency()  # ensure capital_flow_idempotency table exists (idempotent)
migrate_repo_trades_table()  # ensure repo_trades table exists (idempotent)
migrate_ipo_debits_table()   # ensure ipo_debits table exists (idempotent)
migrate_fund_sub_links_table()  # ensure fund_sub_links table exists (idempotent)
migrate_capital_flows_hk_portfolio_fee()  # move historical 港股通组合费 from WITHDRAW to FEE (idempotent)

@asynccontextmanager
async def lifespan(app: FastAPI):
    """Modern lifecycle: startup and shutdown logic"""
    import threading
    from web.backend.scheduler import start_scheduler
    from web.backend.api.quotes import start_poller, stop_poller

    logger.info("🚀 Starting MyInvestmentSystem backend...")
    scheduler = start_scheduler()
    start_poller()

    def _warmup_fast_caches():
        try:
            from web.backend.services import production_market
            n = production_market.warmup_reference_prices(priority_only=True)
            logger.info("🔥 Warmed up priority holdings reference_prices cache: %d stocks", n)
        except Exception as e:
            logger.warning("Warmup priority reference_prices skipped: %s", e)
        try:
            from web.backend.api.market import get_monthly_history
            get_monthly_history(years=0)
            logger.info("🔥 Warmed up market/monthly cache")
        except Exception as e:
            logger.warning("Warmup market/monthly skipped: %s", e)
        try:
            from web.backend.api.accounts_db import list_accounts_db
            list_accounts_db()
            logger.info("🔥 Warmed up accounts-db cache")
        except Exception as e:
            logger.warning("Warmup accounts-db skipped: %s", e)
        try:
            from web.backend.database import get_db_readonly
            from web.backend.api.analysis import _analyze_holdings_impl
            from web.backend.api.assets import get_reconstructed_history
            with get_db_readonly() as conn:
                rows = (
                    conn.execute("SELECT id FROM accounts ORDER BY created_at ASC").fetchall()
                    if conn is not None
                    else []
                )
            for idx, r in enumerate(rows):
                aid = r[0]
                try:
                    _analyze_holdings_impl(aid, read_only=False)
                except Exception as exc:
                    logger.warning("Warmup holdings skipped for %s: %s", aid, exc)
                if idx < 2:
                    try:
                        get_reconstructed_history(account_id=aid, days=365)
                        logger.info("🔥 Warmed up reconstructed-history cache for %s", aid)
                    except Exception as exc:
                        logger.warning("Warmup reconstructed-history skipped for %s: %s", aid, exc)
            logger.info("🔥 Warmed up holdings cache for %d accounts", len(rows))
        except Exception as e:
            logger.warning("Warmup account caches skipped: %s", e)
        try:
            from web.backend.api.stock_pool import load_stock_pool
            load_stock_pool(read_only=False)
            logger.info("🔥 Warmed up stock-pool cache")
        except Exception as e:
            logger.warning("Warmup stock-pool skipped: %s", e)
        try:
            from web.backend.api.watchlist import get_watchlist
            get_watchlist()
            logger.info("🔥 Warmed up watchlist cache")
        except Exception as e:
            logger.warning("Warmup watchlist skipped: %s", e)
        try:
            from web.backend.api.rps_screener import get_rps_screener
            get_rps_screener(strategy="daily_watch_v3", threshold=90.0)
            logger.info("🔥 Warmed up rps-screener cache")
        except Exception as e:
            logger.warning("Warmup rps-screener skipped: %s", e)
        try:
            from web.backend.services import production_market
            n = production_market.warmup_reference_prices(priority_only=False)
            logger.info("🔥 Warmed up full reference_prices cache: %d stocks", n)
        except Exception as e:
            logger.warning("Warmup full reference_prices skipped: %s", e)
        try:
            from web.backend.api.assets import warmup_nav_bv_caches
            t0 = time.perf_counter()
            n_acc = warmup_nav_bv_caches()
            logger.info("🔥 Warmed up nav-bv-series cache for %d accounts in %.2fs", n_acc, time.perf_counter() - t0)
        except Exception as e:
            logger.warning("Warmup nav-bv-series skipped: %s", e)

    def _warmup_industry_valuation_cache():
        try:
            from web.backend.services.industry_valuation import (
                get_industry_valuation_summary,
                rebuild_industry_valuation,
            )
            iv_summary = get_industry_valuation_summary(level="l2", window_years=5)
            if iv_summary.get("asof_stale") or not iv_summary.get("items"):
                iv_res = rebuild_industry_valuation(incremental=True)
                logger.info(
                    "🔥 Auto-refreshed stale industry valuation cache (asof=%s, %.2fs)",
                    iv_res.get("asof_date"),
                    iv_res.get("elapsed_sec", 0.0),
                )
                get_industry_valuation_summary(level="l2", window_years=5)
            else:
                logger.info("🔥 Warmed up industry-valuation summary cache (asof=%s)", iv_summary.get("asof_date"))
        except Exception as e:
            logger.warning("Warmup industry-valuation skipped: %s", e)

    threading.Thread(target=_warmup_fast_caches, name="cache-warmup-fast", daemon=True).start()
    threading.Thread(target=_warmup_industry_valuation_cache, name="cache-warmup-iv", daemon=True).start()
    logger.info("✅ All services started")
    yield
    logger.info("🛑 Shutting down services...")
    stop_poller()
    try:
        from web.backend.drip_sync import shutdown_drip
        shutdown_drip()
    except Exception:
        pass
    try:
        is_desktop = os.environ.get("MIS_DESKTOP_MODE", "").strip().lower() in ("1", "true", "yes", "on")
        scheduler.shutdown(wait=not is_desktop)
    except Exception as exc:
        logger.warning("Scheduler shutdown encountered an error: %s", exc)
    logger.info("✅ Clean shutdown complete")

app = FastAPI(
    title="MyInvestmentSystem API",
    description="Backend for Quantitative Investment System",
    version=get_app_version(),
    lifespan=lifespan
)

# ── Global Exception Handlers ──
from fastapi.exceptions import RequestValidationError
from web.backend.response import (
    APIError,
    api_error_handler,
    http_exception_handler,
    request_validation_exception_handler,
    unhandled_exception_handler,
)
app.add_exception_handler(APIError, api_error_handler)
app.add_exception_handler(RequestValidationError, request_validation_exception_handler)
app.add_exception_handler(HTTPException, http_exception_handler)
app.add_exception_handler(Exception, unhandled_exception_handler)

# ── Request Logging Middleware ──
class RequestLoggingMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        start = time.time()
        response = await call_next(request)
        duration_ms = (time.time() - start) * 1000

        # Skip noisy polling endpoints
        path = request.url.path
        if path in ("/api/quotes/realtime", "/api/quotes/status"):
            return response

        logger.info(
            f"{request.method} {path} → {response.status_code} ({duration_ms:.0f}ms)"
        )
        return response

app.add_middleware(RequestLoggingMiddleware)


class AdminWriteAuthMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        if is_protected_write_request(request.method, request.url.path):
            try:
                validate_admin_token(request.headers.get(ADMIN_TOKEN_HEADER))
            except HTTPException as exc:
                return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})
        return await call_next(request)


class _SSESafeGZipMiddleware:
    """Apply GZip compression to desktop static bundles and JSON responses while bypassing /api/ai/ SSE streams."""

    def __init__(self, app, minimum_size: int = 1024):
        from starlette.middleware.gzip import GZipMiddleware
        self._app = app
        self._gzip = GZipMiddleware(app, minimum_size=minimum_size)

    async def __call__(self, scope, receive, send):
        if scope.get("type") == "http":
            path = scope.get("path", "")
            if path.startswith("/api/ai/"):
                await self._app(scope, receive, send)
                return
        await self._gzip(scope, receive, send)


app.add_middleware(_SSESafeGZipMiddleware, minimum_size=1024)
app.add_middleware(AdminWriteAuthMiddleware)

# CORS (configurable via env var CORS_ORIGINS, default loopback only)
cors_origins = [
    origin.strip()
    for origin in os.environ.get(
        "CORS_ORIGINS",
        "http://localhost:8080,http://127.0.0.1:8080,http://localhost:8001,http://127.0.0.1:8001",
    ).split(",")
    if origin.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Include Routers
app.include_router(upload.router, prefix="/api", tags=["Files"])
app.include_router(portfolio.router, prefix="/api", tags=["Portfolio"])
app.include_router(analysis.router, prefix="/api", tags=["Analysis"])
app.include_router(system.router, prefix="/api", tags=["System"])
app.include_router(brokers.router, prefix="/api", tags=["Brokers"])
app.include_router(accounts_db.router, prefix="/api", tags=["AccountsDB"])
app.include_router(transactions.router, prefix="/api", tags=["Transactions"])
app.include_router(transactions_archive.router, prefix="/api", tags=["Archive"])
app.include_router(market.router, prefix="/api", tags=["Market"])
app.include_router(market_kline.router, prefix="/api", tags=["Kline"])
app.include_router(settings.router, prefix="/api", tags=["Settings"])
app.include_router(assets.router, prefix="/api", tags=["Assets"])
app.include_router(quotes.router, prefix="/api", tags=["Quotes"])
app.include_router(stock_pool.router, prefix="/api", tags=["StockPool"])
app.include_router(risk.router, prefix="/api", tags=["Risk"])
app.include_router(import_flow.router, prefix="/api", tags=["Import"])
app.include_router(strategy.router, prefix="/api", tags=["Strategy"])
app.include_router(backtest.router, prefix="/api", tags=["Backtest"])
app.include_router(t_trading.router, prefix="/api", tags=["TTrading"])
app.include_router(screenshot_import.router, prefix="/api", tags=["ScreenshotImport"])
app.include_router(hk_stocks.router, prefix="/api", tags=["HKStocks"])
app.include_router(watchlist.router, prefix="/api", tags=["Watchlist"])
app.include_router(ipo.router, prefix="/api", tags=["IPO"])
app.include_router(ai_analysis.router, prefix="/api", tags=["AI"])
app.include_router(ai_briefing.router, prefix="/api", tags=["AIBriefing"])
app.include_router(rps_screener.router, prefix="/api", tags=["RpsScreener"])
app.include_router(industry_valuation.router, prefix="/api", tags=["IndustryValuation"])

@app.get("/health")
def health_check():
    return {
        "system": "MyInvestmentSystem",
        "status": "running",
        "backend": "FastAPI",
        "version": get_app_version(),
        "desktop_mode": is_desktop_mode(),
    }


def _resolve_frontend_dist() -> Optional[str]:
    if os.environ.get("SERVE_FRONTEND_DIST", "").strip().lower() not in ("1", "true", "yes", "on"):
        return None
    candidates = [
        os.environ.get("MIS_FRONTEND_DIST", "").strip(),
        os.path.join(PROJECT_ROOT, "web", "frontend", "dist"),
        os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "frontend", "dist"),
    ]
    for cand in candidates:
        if cand and os.path.isfile(os.path.join(cand, "index.html")):
            return os.path.abspath(cand)
    return None


_FRONTEND_DIST = _resolve_frontend_dist()
if _FRONTEND_DIST:
    import mimetypes
    from fastapi import HTTPException
    from fastapi.responses import FileResponse
    from fastapi.staticfiles import StaticFiles

    # Guard against broken OS MIME registries (notably Windows mapping .js/.mjs to text/plain).
    for _ext, _mime in (
        (".js", "application/javascript"),
        (".mjs", "application/javascript"),
        (".css", "text/css"),
        (".svg", "image/svg+xml"),
        (".wasm", "application/wasm"),
    ):
        mimetypes.add_type(_mime, _ext)

    class _ImmutableStaticFiles(StaticFiles):
        async def get_response(self, path: str, scope):
            response = await super().get_response(path, scope)
            if response.status_code == 200:
                response.headers.setdefault("Cache-Control", "public, max-age=31536000, immutable")
            return response

    _assets_dir = os.path.join(_FRONTEND_DIST, "assets")
    if os.path.isdir(_assets_dir):
        app.mount("/assets", _ImmutableStaticFiles(directory=_assets_dir), name="frontend-assets")

    _NO_CACHE_HEADERS = {
        "Cache-Control": "no-cache",
    }

    @app.get("/")
    def read_root():
        return FileResponse(os.path.join(_FRONTEND_DIST, "index.html"), headers=_NO_CACHE_HEADERS)

    @app.get("/{full_path:path}")
    def serve_spa(full_path: str):
        if full_path.startswith("api/") or full_path == "api":
            raise HTTPException(status_code=404, detail="Not Found")
        dist_root = os.path.abspath(_FRONTEND_DIST)
        candidate = os.path.abspath(os.path.join(dist_root, full_path))
        if candidate.startswith(dist_root + os.sep) and os.path.isfile(candidate):
            if os.path.basename(candidate) == "index.html":
                return FileResponse(candidate, headers=_NO_CACHE_HEADERS)
            return FileResponse(candidate)
        return FileResponse(os.path.join(dist_root, "index.html"), headers=_NO_CACHE_HEADERS)
else:
    @app.get("/")
    def read_root():
        return {
            "system": "MyInvestmentSystem",
            "status": "running",
            "backend": "FastAPI"
        }
