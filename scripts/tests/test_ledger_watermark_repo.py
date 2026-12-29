# -*- coding: utf-8 -*-
"""
Unit tests for reverse repo fields on account statement watermark endpoints:
- GET /api/accounts-db/ledger-watermarks
- GET /api/accounts-db/{account_id}/ledger-watermark
"""

from __future__ import annotations

import sqlite3

from fastapi import FastAPI
from fastapi.testclient import TestClient

from web.backend import database
from web.backend.api import accounts_db


def _make_client() -> TestClient:
    app = FastAPI()
    app.include_router(accounts_db.router, prefix="/api")
    return TestClient(app)


def test_ledger_watermarks_all_accounts_repo_aggregation():
    conn = sqlite3.connect(database.DB_PATH)
    conn.executescript(
        """
        INSERT INTO accounts (id, name, cash_balance, created_at) VALUES
            ('acc_mix', '混合账户', 10000, '2026-01-01 00:00:00'),
            ('acc_fallback', '回退日期账户', 20000, '2026-01-01 00:00:00'),
            ('acc_blank_date', '空白日期账户', 30000, '2026-01-01 00:00:00'),
            ('acc_empty', '空账户', 40000, '2026-01-01 00:00:00');

        INSERT INTO repo_trades
            (account_id, ts_code, name, trade_no, quantity, principal, rate, buy_date, return_date, net_profit, status)
        VALUES
            ('acc_mix', '131810.SZ', '深市1天期', 'T1', 100, 10000.0, 1.5, '2026-11-20', '2026-11-21', 0.41, 'CLOSED'),
            ('acc_mix', '131810.SZ', '深市1天期', 'T2', 200, 20000.0, 1.6, '2026-11-28', '2026-11-29', 0.0, 'OPEN'),
            ('acc_mix', '204001.SH', 'GC001', 'T3', 300, 30000.0, 1.7, '2026-11-29', '2026-11-30', 0.0, 'OPEN'),
            ('acc_mix', '131810.SZ', '深市1天期', 'T4', 500, 50000.0, 1.8, ' 2026-12-01 ', '2026-12-02', 2.45, 'CLOSED'),
            ('acc_fallback', '131810.SZ', '深市1天期', 'T5', 100, 10000.0, 1.4, '', ' 2026-12-05 ', 1.20, 'PENDING_BUY'),
            ('acc_blank_date', '131810.SZ', '深市1天期', 'T6', 100, 10000.0, 1.3, '   ', NULL, 0.0, 'OPEN');
        """
    )
    conn.commit()
    conn.close()

    client = _make_client()
    resp = client.get("/api/accounts-db/ledger-watermarks")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "success"
    by_id = {row["account_id"]: row for row in body["data"]}

    assert by_id["acc_mix"]["latest_repo_date"] == "2026-12-01"
    assert by_id["acc_mix"]["repo_open_count"] == 2
    assert isinstance(by_id["acc_mix"]["repo_open_count"], int)

    assert by_id["acc_fallback"]["latest_repo_date"] == "2026-12-05"
    assert by_id["acc_fallback"]["repo_open_count"] == 0

    assert by_id["acc_blank_date"]["latest_repo_date"] is None
    assert by_id["acc_blank_date"]["repo_open_count"] == 1

    assert by_id["acc_empty"]["latest_repo_date"] is None
    assert by_id["acc_empty"]["repo_open_count"] == 0


def test_account_ledger_watermark_latest_repo_and_open_count():
    conn = sqlite3.connect(database.DB_PATH)
    conn.executescript(
        """
        INSERT INTO accounts (id, name, cash_balance, created_at) VALUES
            ('acc_closed', '已结清账户', 100000, '2026-01-01 00:00:00'),
            ('acc_open', '在途账户', 100000, '2026-01-01 00:00:00'),
            ('acc_fallback', '回退账户', 100000, '2026-01-01 00:00:00'),
            ('acc_empty', '空账户', 100000, '2026-01-01 00:00:00');

        INSERT INTO transactions
            (account_id, ts_code, name, trans_type, price, amount, total_amt, fee, stamp_tax, date, remarks, created_at)
        VALUES
            ('acc_closed', '600000.SH', '浦发银行', 'BUY', 10.0, 1000, 10005.0, 5.0, 0.0, '2026-11-25', '', '2026-11-25 10:00:00');

        INSERT INTO capital_flows
            (account_id, flow_type, amount, date, remarks, created_at)
        VALUES
            ('acc_closed', 'DEPOSIT', 50000.0, '2026-11-24', '银证转入', '2026-11-24 09:00:00');

        -- Same date tie-break by id DESC: row with higher id (T3) must win
        INSERT INTO repo_trades
            (account_id, ts_code, name, trade_no, quantity, principal, rate, buy_date, return_date, net_profit, status)
        VALUES
            ('acc_closed', '131810.SZ', '深市1天期', 'T1', 100, 10000.0, 1.4, '2026-11-20', '2026-11-21', 0.35, 'CLOSED'),
            ('acc_closed', '131810.SZ', '深市1天期', 'T2', 200, 20000.0, 1.5, '2026-12-01', '2026-12-02', 1.10, 'CLOSED'),
            ('acc_closed', '204001.SH', 'GC001', 'T3', 500, 50000.0, 1.85, ' 2026-12-01 ', ' 2026-12-02 ', 3.45, 'CLOSED'),
            ('acc_closed', '131810.SZ', '深市1天期', 'T4', 100, 10000.0, 1.2, '2026-11-29', '2026-11-30', 0.0, 'OPEN'),

            ('acc_open', '131810.SZ', '深市1天期', 'O1', 100, 10000.0, 1.5, '2026-11-28', '2026-11-29', 0.42, 'CLOSED'),
            ('acc_open', '131810.SZ', '深市1天期', 'O2', 300, 30000.0, 1.65, '2026-12-02', '2026-12-03', 0.0, 'OPEN'),
            ('acc_open', '204001.SH', 'GC001', 'O3', 200, 20000.0, 1.75, '2026-12-03', '2026-12-04', 0.0, 'OPEN'),

            ('acc_fallback', '131810.SZ', '深市1天期', 'F1', 100, 10000.0, 1.6, '  ', ' 2026-12-06 ', 0.88, 'PENDING_BUY');
        """
    )
    t3_id = conn.execute("SELECT id FROM repo_trades WHERE trade_no = 'T3'").fetchone()[0]
    o3_id = conn.execute("SELECT id FROM repo_trades WHERE trade_no = 'O3'").fetchone()[0]
    f1_id = conn.execute("SELECT id FROM repo_trades WHERE trade_no = 'F1'").fetchone()[0]
    conn.commit()
    conn.close()

    client = _make_client()

    # 1. CLOSED latest repo + tie-break + open count + recent_entries excludes repo
    r_closed = client.get("/api/accounts-db/acc_closed/ledger-watermark")
    assert r_closed.status_code == 200
    d_closed = r_closed.json()
    assert d_closed["status"] == "success"
    assert d_closed["repo_open_count"] == 1
    assert d_closed["latest_repo"] == {
        "id": t3_id,
        "date": "2026-12-01",
        "buy_date": "2026-12-01",
        "return_date": "2026-12-02",
        "ts_code": "204001.SH",
        "name": "GC001",
        "principal": 50000.0,
        "rate": 1.85,
        "net_profit": 3.45,
        "status": "CLOSED",
    }
    entry_kinds = {e["entry_kind"] for e in d_closed["recent_entries"]}
    assert entry_kinds == {"transaction", "capital_flow"}
    assert len(d_closed["recent_entries"]) == 2

    # 2. OPEN latest repo
    r_open = client.get("/api/accounts-db/acc_open/ledger-watermark")
    assert r_open.status_code == 200
    d_open = r_open.json()
    assert d_open["repo_open_count"] == 2
    assert d_open["latest_repo"] == {
        "id": o3_id,
        "date": "2026-12-03",
        "buy_date": "2026-12-03",
        "return_date": "2026-12-04",
        "ts_code": "204001.SH",
        "name": "GC001",
        "principal": 20000.0,
        "rate": 1.75,
        "net_profit": 0.0,
        "status": "OPEN",
    }

    # 3. Fallback from blank buy_date to trimmed return_date
    r_fb = client.get("/api/accounts-db/acc_fallback/ledger-watermark")
    assert r_fb.status_code == 200
    d_fb = r_fb.json()
    assert d_fb["repo_open_count"] == 0
    assert d_fb["latest_repo"] == {
        "id": f1_id,
        "date": "2026-12-06",
        "buy_date": None,
        "return_date": "2026-12-06",
        "ts_code": "131810.SZ",
        "name": "深市1天期",
        "principal": 10000.0,
        "rate": 1.6,
        "net_profit": 0.88,
        "status": "PENDING_BUY",
    }

    # 4. Empty account
    r_empty = client.get("/api/accounts-db/acc_empty/ledger-watermark")
    assert r_empty.status_code == 200
    d_empty = r_empty.json()
    assert d_empty["latest_repo"] is None
    assert d_empty["repo_open_count"] == 0

    # 5. Non-existent account
    r_404 = client.get("/api/accounts-db/no_such_acc/ledger-watermark")
    assert r_404.status_code == 404


def test_ledger_watermarks_guard_missing_repo_trades_table():
    conn = sqlite3.connect(database.DB_PATH)
    conn.execute(
        "INSERT INTO accounts (id, name, cash_balance, created_at) VALUES ('acc1', '测试账户', 1000, '2026-01-01 00:00:00')"
    )
    conn.execute("DROP TABLE IF EXISTS repo_trades")
    conn.commit()
    conn.close()

    client = _make_client()

    r_all = client.get("/api/accounts-db/ledger-watermarks")
    assert r_all.status_code == 200
    data = r_all.json()["data"]
    assert len(data) == 1
    assert data[0]["account_id"] == "acc1"
    assert data[0]["latest_repo_date"] is None
    assert data[0]["repo_open_count"] == 0

    r_one = client.get("/api/accounts-db/acc1/ledger-watermark")
    assert r_one.status_code == 200
    body = r_one.json()
    assert body["latest_repo"] is None
    assert body["repo_open_count"] == 0
