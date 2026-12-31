# -*- coding: utf-8 -*-
"""
同步中证全收益基准指数（默认 H00300 沪深300全收益）至 reference_data.db -> benchmark_daily。

用法：
    python scripts/etl/sync_benchmark_daily.py              # 增量同步（默认回看 14 天）
    python scripts/etl/sync_benchmark_daily.py --full       # 全量回补（2005-01-01 至今）
    python scripts/etl/sync_benchmark_daily.py --code H00300 --start 20180101
"""
from __future__ import annotations

import argparse
import math
import os
import re
import sqlite3
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

import requests

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

try:
    from web.backend.config import REFERENCE_DB_PATH
except ImportError:
    REFERENCE_DB_PATH = str(PROJECT_ROOT / "data" / "reference_data.db")

CSINDEX_PERF_URL = "https://www.csindex.com.cn/csindex-home/perf/index-perf"
SH_TZ = timezone(timedelta(hours=8))


def _sh_now_str() -> str:
    return datetime.now(SH_TZ).strftime("%Y-%m-%d %H:%M:%S")


def _parse_ymd(ymd: str, field_name: str) -> date:
    s = str(ymd or "").replace("-", "").strip()
    if not re.fullmatch(r"\d{8}", s):
        raise ValueError(f"非法日期格式 {field_name}={ymd!r}，要求 YYYYMMDD")
    return date.fromisoformat(f"{s[:4]}-{s[4:6]}-{s[6:8]}")


def ensure_benchmark_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS benchmark_daily (
            code         TEXT NOT NULL,
            trade_date   TEXT NOT NULL,
            close        REAL NOT NULL,
            source       TEXT DEFAULT 'csindex',
            updated_at   TEXT,
            PRIMARY KEY (code, trade_date)
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_benchmark_code_date ON benchmark_daily (code, trade_date)"
    )
    conn.commit()


def fetch_csindex_chunk(
    code: str,
    start_ymd: str,
    end_ymd: str,
    retries: int = 3,
    session: Optional[requests.Session] = None,
) -> list[tuple[str, float]]:
    last_err: Optional[Exception] = None
    http = session
    if http is None:
        http = requests.Session()
        http.trust_env = False
    for attempt in range(retries):
        try:
            resp = http.get(
                CSINDEX_PERF_URL,
                params={"indexCode": code, "startDate": start_ymd, "endDate": end_ymd},
                timeout=20,
                headers={"User-Agent": "Mozilla/5.0 (compatible; InvestPro/1.0)"},
            )
            resp.raise_for_status()
            payload = resp.json()
            if not isinstance(payload, dict):
                raise RuntimeError(f"中证接口返回非对象 JSON: {type(payload).__name__}")
            api_code = payload.get("code")
            if api_code is not None and str(api_code) not in ("200", "0"):
                raise RuntimeError(f"中证接口返回错误 code={api_code!r} msg={payload.get('msg')!r}")
            data_list = payload.get("data")
            if data_list is not None and not isinstance(data_list, list):
                raise RuntimeError("中证接口返回 data 字段不是列表")
            rows = []
            for item in data_list or []:
                td = str(item.get("tradeDate") or "").replace("-", "").strip()
                cl = item.get("close")
                if len(td) == 8 and td.isdigit() and cl is not None:
                    val = float(cl)
                    if math.isfinite(val) and val > 0:
                        iso = f"{td[:4]}-{td[4:6]}-{td[6:8]}"
                        rows.append((iso, val))
            return rows
        except Exception as exc:
            last_err = exc
            time.sleep(0.8 * (attempt + 1))
    raise RuntimeError(f"Failed to fetch {code} ({start_ymd}..{end_ymd}): {last_err}")


def sync_benchmark(
    code: str = "H00300",
    db_path: str = REFERENCE_DB_PATH,
    full: bool = False,
    start_ymd: Optional[str] = None,
    end_ymd: Optional[str] = None,
) -> dict:
    # Use an isolated Session with trust_env=False instead of mutating process-wide os.environ
    http = requests.Session()
    http.trust_env = False

    today = datetime.now(SH_TZ).date()
    end_dt = _parse_ymd(end_ymd, "end") if end_ymd else today

    conn = sqlite3.connect(db_path, timeout=20.0)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=15000")
    try:
        ensure_benchmark_table(conn)
        existing_cnt = conn.execute(
            "SELECT COUNT(*) FROM benchmark_daily WHERE code = ?", (code,)
        ).fetchone()[0]

        if start_ymd:
            start_dt = _parse_ymd(start_ymd, "start")
            if start_dt > end_dt:
                raise ValueError(f"起始日 {start_dt} 不能晚于截止日 {end_dt}")
        elif full:
            start_dt = date(2005, 1, 1)
        else:
            row = conn.execute(
                "SELECT MAX(trade_date) FROM benchmark_daily WHERE code = ?", (code,)
            ).fetchone()
            if row and row[0]:
                start_dt = date.fromisoformat(str(row[0])) - timedelta(days=14)
            else:
                start_dt = date(2005, 1, 1)
            if start_dt > end_dt:
                start_dt = end_dt - timedelta(days=14)

        # Fetch in 3-year chunks to keep API responses fast and reliable
        all_rows: dict[str, float] = {}
        cur = start_dt
        while cur <= end_dt:
            nxt = min(date(cur.year + 2, 12, 31), end_dt)
            chunk = fetch_csindex_chunk(code, cur.strftime("%Y%m%d"), nxt.strftime("%Y%m%d"), session=http)
            for iso, val in chunk:
                all_rows[iso] = val
            cur = nxt + timedelta(days=1)

        # Never silently report success when a full/bootstrap sync or multi-week window returns 0 rows
        span_days = (end_dt - start_dt).days
        if not all_rows and (full or existing_cnt == 0 or span_days >= 14):
            raise RuntimeError(
                f"基准指数 {code} 在区间 {start_dt}..{end_dt} 未获取到任何有效日线数据，拒绝标记同步成功"
            )

        now_str = _sh_now_str()
        if all_rows:
            conn.executemany(
                """
                INSERT OR REPLACE INTO benchmark_daily (code, trade_date, close, source, updated_at)
                VALUES (?, ?, ?, 'csindex', ?)
                """,
                [(code, d, v, now_str) for d, v in sorted(all_rows.items())],
            )
            conn.commit()

        summary = conn.execute(
            "SELECT COUNT(*), MIN(trade_date), MAX(trade_date) FROM benchmark_daily WHERE code = ?",
            (code,),
        ).fetchone()
        return {
            "status": "success",
            "code": code,
            "upserted": len(all_rows),
            "total_rows": summary[0],
            "min_date": summary[1],
            "max_date": summary[2],
        }
    finally:
        conn.close()


def main():
    parser = argparse.ArgumentParser(description="Sync CSI Total Return benchmark to reference_data.db")
    parser.add_argument("--code", default="H00300", help="CSI index code (default: H00300)")
    parser.add_argument("--full", action="store_true", help="Full backfill from 2005-01-01")
    parser.add_argument("--start", default=None, help="Start date YYYYMMDD")
    parser.add_argument("--end", default=None, help="End date YYYYMMDD")
    args = parser.parse_args()
    res = sync_benchmark(code=args.code, full=args.full, start_ymd=args.start, end_ymd=args.end)
    print(res, flush=True)


if __name__ == "__main__":
    main()
