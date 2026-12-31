# -*- coding: utf-8 -*-
"""Comprehensive unit & regression tests for share-based Account NAV & Underlying Net Assets (BV)."""
import json
import sqlite3
from unittest.mock import MagicMock, patch

import pytest

from scripts.etl.sync_benchmark_daily import fetch_csindex_chunk, sync_benchmark
from scripts.etl.sync_hk_daily_prices import _candidate_hk_symbols, _hk_counter_currency
from web.backend.api.assets import _nav_bv_cache_key
from web.backend.services.portfolio_nav_bv import build_account_base_series, rebase_nav_bv_series


def _build_fixture_dbs():
    uconn = sqlite3.connect(":memory:")
    uconn.row_factory = sqlite3.Row
    uconn.executescript(
        """
        CREATE TABLE accounts (id TEXT PRIMARY KEY, name TEXT, cash_balance REAL, reserve_cash REAL, display_order INTEGER);
        CREATE TABLE holdings (
            id INTEGER PRIMARY KEY AUTOINCREMENT, account_id TEXT, ts_code TEXT, name TEXT,
            quantity INTEGER, cost_price REAL, total_cost REAL, snapshot_as_of TEXT
        );
        CREATE TABLE stock_cost_baselines (
            account_id TEXT, ts_code TEXT, baseline_qty INTEGER, baseline_cost REAL, snapshot_as_of TEXT,
            PRIMARY KEY (account_id, ts_code)
        );
        CREATE TABLE transactions (
            id INTEGER PRIMARY KEY, account_id TEXT, ts_code TEXT, name TEXT,
            trans_type TEXT, price REAL, amount INTEGER, total_amt REAL,
            fee REAL, stamp_tax REAL, date TEXT, is_unbooked INTEGER DEFAULT 0,
            source_seq INTEGER, merge_peer_id INTEGER, pair_tag TEXT, inherited_cost REAL DEFAULT 0.0
        );
        CREATE TABLE capital_flows (
            id INTEGER PRIMARY KEY, account_id TEXT, flow_type TEXT, amount REAL, date TEXT, remarks TEXT
        );
        CREATE TABLE repo_trades (
            id INTEGER PRIMARY KEY, account_id TEXT, status TEXT, return_date TEXT, net_profit REAL
        );
        -- End state after Day 5: cash = -1.0 (Wait: let's keep cash >= 0: deposit 1101 on 01-05 -> end cash = 0.0, holdings = 100)
        INSERT INTO accounts VALUES ('ACC1', '测试账户', 0.0, 0.0, 1);
        INSERT INTO holdings (account_id, ts_code, name, quantity, cost_price, total_cost)
        VALUES ('ACC1', '000001.SZ', '平安银行', 100, 11.0, 1100.0);
        -- Orphan test account should be ignored in 'all' mode
        INSERT INTO transactions (id, account_id, ts_code, name, trans_type, price, amount, total_amt, fee, stamp_tax, date)
        VALUES (99, 'TEST_ARCHIVE_A', '000001.SZ', '平安银行', 'BUY', 10, 100, 1000, 0, 0, '2024-01-02');
        """
    )

    mconn = sqlite3.connect(":memory:")
    mconn.row_factory = sqlite3.Row
    mconn.executescript(
        """
        CREATE TABLE market_raw_daily (ts_code TEXT, trade_date TEXT, close REAL);
        CREATE TABLE daily_price (ts_code TEXT, trade_date TEXT, close REAL);
        CREATE TABLE tdx_financial_history (
            ts_code TEXT, period_end TEXT, announce_date TEXT,
            bvps REAL, parent_equity REAL, parent_profit REAL, report_shares REAL,
            goodwill REAL, parent_profit_ttm REAL, announce_date_verified INTEGER DEFAULT 1
        );
        CREATE TABLE records (source TEXT, source_key TEXT, record_key TEXT, ts_code TEXT, effective_date TEXT, payload TEXT);
        CREATE TABLE csindex_history_monthly (year_month TEXT, trade_date TEXT, total_mv_high REAL, total_mv_low REAL, pb_close REAL, net_assets REAL);
        CREATE TABLE csindex_official_pb (trade_date TEXT, industry_name TEXT, pb REAL);
        """
    )

    days = ["2024-01-02", "2024-01-03", "2024-01-04", "2024-01-05", "2024-01-08"]
    closes = [10.0, 11.0, 11.0, 11.0, 12.1]
    for d, c in zip(days, closes):
        mconn.execute("INSERT INTO market_raw_daily VALUES ('000001.SZ', ?, ?)", (d, c))

    mconn.execute(
        "INSERT INTO tdx_financial_history VALUES ('000001.SZ', '2023-09-30', '2023-10-28', 20.0, 2000.0, 150.0, 100.0, 200.0, 200.0, 1)"
    )
    mconn.execute(
        "INSERT INTO records VALUES ('gbbq', 'current', '1', '000001.SZ', '2020-01-01', ?)",
        (json.dumps({"category": 5, "event_date": "2020-01-01", "value4": 0.01}),),
    )
    mconn.execute("INSERT INTO csindex_history_monthly VALUES ('2023-12', '2023-12-29', 75.0, 70.0, 1.50, 50.0)")

    uconn.executemany(
        "INSERT INTO capital_flows (account_id, flow_type, amount, date, remarks) VALUES (?, ?, ?, ?, ?)",
        [
            ("ACC1", "DEPOSIT", 1000.0, "2024-01-02", "转入"),
            ("ACC1", "WITHDRAW", 1100.0, "2024-01-03", "全额转出"),
            ("ACC1", "DEPOSIT", 1101.0, "2024-01-05", "再次转入"),
            ("ACC1", "FEE", 1.0, "2024-01-08", "港股通组合费"),
        ],
    )
    uconn.executemany(
        """INSERT INTO transactions (account_id, ts_code, name, trans_type, price, amount, total_amt, fee, stamp_tax, date)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        [
            ("ACC1", "000001.SZ", "平安银行", "BUY", 10.0, 100, 1000.0, 0.0, 0.0, "2024-01-02"),
            ("ACC1", "000001.SZ", "平安银行", "SELL", 11.0, 100, 1100.0, 0.0, 0.0, "2024-01-03"),
            ("ACC1", "000001.SZ", "平安银行", "BUY", 11.0, 100, 1100.0, 0.0, 0.0, "2024-01-05"),
        ],
    )

    rconn = sqlite3.connect(":memory:")
    rconn.row_factory = sqlite3.Row
    rconn.executescript(
        """
        CREATE TABLE benchmark_daily (code TEXT, trade_date TEXT, close REAL, source TEXT, updated_at TEXT);
        CREATE TABLE fx_rates (trade_date TEXT, pair TEXT, mid_rate REAL);
        CREATE TABLE hk_raw_daily (ts_code TEXT, trade_date TEXT, close REAL, currency TEXT, source TEXT, updated_at TEXT);
        """
    )
    for d, v in zip(days, [100.0, 102.0, 103.0, 104.0, 105.0]):
        rconn.execute("INSERT INTO benchmark_daily VALUES ('H00300', ?, ?, 'csindex', '')", (d, v))

    return uconn, mconn, rconn


def test_empty_hiatus_fee_and_dynamic_baseline():
    uconn, mconn, rconn = _build_fixture_dbs()
    base = build_account_base_series(uconn, mconn, rconn, "ACC1")
    assert base["first_valid_date"] == "2024-01-02"

    res = rebase_nav_bv_series(base, mconn, rconn, baseline="2024-01-02")
    assert res["baseline_adjusted"] is False
    series = {r["date"]: r for r in res["series"]}
    assert series["2024-01-02"]["nav"] == 1.0
    assert series["2024-01-02"]["bv"] == 2.0
    assert series["2024-01-02"]["tbv"] == 1.8
    assert series["2024-01-04"]["is_empty"] is True
    assert series["2024-01-04"]["nav"] == 1.1

    # Baseline inside empty hiatus auto-advances to 2024-01-05
    res_hiatus = rebase_nav_bv_series(base, mconn, rconn, baseline="2024-01-04")
    assert res_hiatus["baseline_adjusted"] is True
    assert res_hiatus["baseline_effective"] == "2024-01-05"
    last = res_hiatus["series"][-1]
    assert abs((last["nav"] / last["bv"]) - last["pb_all"]) < 1e-3

    # 'all' mode ignores orphan TEST_ARCHIVE_A
    base_all = build_account_base_series(uconn, mconn, rconn, "all")
    assert base_all["daily"][-1]["total_assets"] == base["daily"][-1]["total_assets"]


def test_pure_cash_deposit_does_not_dilute_bv_compounding_or_attribution():
    uconn, mconn, rconn = _build_fixture_dbs()
    uconn.execute("DELETE FROM transactions WHERE date > '2024-01-02'")
    uconn.execute("DELETE FROM capital_flows WHERE date > '2024-01-02'")
    # Day 2 (01-03): pure +1000 cash deposit, no stock trade
    uconn.execute("INSERT INTO capital_flows VALUES (10, 'ACC1', 'DEPOSIT', 1000.0, '2024-01-03', '纯入金')")
    # Day 3 (01-04): deploy that 1000 cash into the same 0.5 PB stock (must NOT pump bv_norm!)
    uconn.execute(
        """INSERT INTO transactions (id, account_id, ts_code, name, trans_type, price, amount, total_amt, fee, stamp_tax, date)
           VALUES (11, 'ACC1', '000001.SZ', '平安银行', 'BUY', 10.0, 100, 1000.0, 0.0, 0.0, '2024-01-04')"""
    )
    uconn.execute("UPDATE accounts SET cash_balance = 0.0 WHERE id = 'ACC1'")
    uconn.execute("UPDATE holdings SET quantity = 200, total_cost = 2000.0 WHERE account_id = 'ACC1'")
    mconn.execute("UPDATE market_raw_daily SET close = 10.0 WHERE trade_date IN ('2024-01-03', '2024-01-04')")
    # Double total shares & parent equity proportionally or assume 1000 total shares (BVPS=20 -> PB=0.5)
    mconn.execute("UPDATE tdx_financial_history SET parent_equity = 20000.0, report_shares = 1000.0")
    mconn.execute(
        "UPDATE records SET payload = ? WHERE source = 'gbbq'",
        (json.dumps({"category": 5, "event_date": "2020-01-01", "value4": 0.1}),),
    )

    base = build_account_base_series(uconn, mconn, rconn, "ACC1")
    res_d2 = rebase_nav_bv_series(base, mconn, rconn, baseline="2024-01-02", end_date="2024-01-03")
    d1, d2 = res_d2["series"][0], res_d2["series"][1]

    # Raw BV/share shifts from 2.0 -> 1.5 on pure cash deposit so NAV / BV == all-in PB (2000 / 3000 = 0.6667)
    assert d1["nav"] == 1.0 and d1["bv"] == 2.0
    assert d2["nav"] == 1.0 and d2["bv"] == 1.5
    assert abs((d2["nav"] / d2["bv"]) - d2["pb_all"]) < 1e-4

    # Cash-flow-neutral BV compounding index has ZERO fake -25% drop on Day 2!
    assert d2["bv_norm"] == 1.0
    assert res_d2["summary"]["bv_ret_pct"] == 0.0
    assert res_d2["summary"]["bv_per_share_ret_pct"] == -25.0

    # And on Day 3 when cash is deployed into 0.5 PB stock, raw BV returns to 2.0 and bv_norm stays 1.0 (zero pump)!
    res_d3 = rebase_nav_bv_series(base, mconn, rconn, baseline="2024-01-02", end_date="2024-01-04")
    d3 = res_d3["series"][2]
    assert d3["bv"] == 2.0
    assert d3["bv_norm"] == 1.0
    assert res_d3["summary"]["bv_ret_pct"] == 0.0


def test_point_in_time_market_and_percentiles_no_lookahead():
    uconn, mconn, rconn = _build_fixture_dbs()
    # Add month-end January PB=9.0 (2024-01-31)
    mconn.execute("INSERT INTO csindex_official_pb VALUES ('2024-01-31', '沪深市场', 9.0)")
    mconn.execute("INSERT INTO csindex_history_monthly VALUES ('2024-01', '2024-01-31', 90.0, 80.0, 9.0, 50.0)")

    base = build_account_base_series(uconn, mconn, rconn, "ACC1")
    res = rebase_nav_bv_series(base, mconn, rconn, baseline="2024-01-02", end_date="2024-01-03")

    # On 2024-01-02..01-03, 2024-01-31 is in the future; must read 2023-12-29 PB=1.50, never 9.0!
    assert res["series"][0]["a_pb"] == 1.5
    assert res["market"]["pb_percentiles"]["p80"] == 1.5
    assert res["market"]["pb_percentiles"]["end_month"] == "2023-12"


def test_future_financial_revision_does_not_displace_historical_report():
    uconn, mconn, rconn = _build_fixture_dbs()
    # Same period_end (2023-09-30) gets a restated/revised filing announced later on 2024-02-01 (parent_equity=1000)
    mconn.execute(
        """INSERT INTO records VALUES ('financial', '20230930', '000001.SZ', '000001.SZ', '2024-02-01', ?)""",
        (
            json.dumps(
                {
                    "ts_code": "000001.SZ",
                    "period_end": "2023-09-30",
                    "announce_date": "2024-02-01",
                    "parent_equity": 1000.0,
                    "goodwill": 100.0,
                    "parent_profit_ttm": 100.0,
                    "report_shares": 100.0,
                }
            ),
        ),
    )

    base = build_account_base_series(uconn, mconn, rconn, "ACC1")
    res = rebase_nav_bv_series(base, mconn, rconn, baseline="2024-01-02", end_date="2024-01-03")
    # On 2024-01-02, the 2023-10-28 version (parent_equity=2000 -> BV=2.0) MUST remain active!
    assert res["series"][0]["bv"] == 2.0


def test_snapshot_seeded_account_with_only_subsequent_sell():
    uconn, mconn, rconn = _build_fixture_dbs()
    # Create ACC_SNAP that had 100 shares via snapshot (no BUY/DEPOSIT recorded) and sold 100 shares on 2024-01-03 @ 11
    uconn.execute("INSERT INTO accounts VALUES ('ACC_SNAP', '快照底仓户', 1100.0, 0.0, 2)")
    uconn.execute(
        """INSERT INTO transactions (id, account_id, ts_code, name, trans_type, price, amount, total_amt, fee, stamp_tax, date)
           VALUES (201, 'ACC_SNAP', '000001.SZ', '平安银行', 'SELL', 11.0, 100, 1100.0, 0.0, 0.0, '2024-01-03')"""
    )

    base = build_account_base_series(uconn, mconn, rconn, "ACC_SNAP")
    res = rebase_nav_bv_series(base, mconn, rconn)
    by_day = {r["date"]: r for r in res["series"]}
    # Day 1 (2024-01-02): holds 100 baseline shares @ 10 = 1000, BV = 2000 -> NAV=1.0
    assert by_day["2024-01-02"]["total_assets"] == 1000.0
    assert by_day["2024-01-02"]["total_bv"] == 2000.0
    # Day 2 (2024-01-03): sold @ 11 -> cash = 1100, NAV = 1.1 (+10% true gain, not phantom cash!)
    assert by_day["2024-01-03"]["total_assets"] == 1100.0
    assert by_day["2024-01-03"]["nav"] == 1.1
    assert res["summary"]["data_quality"]["has_snapshot_baseline"] is True


def test_end_date_roe_no_future_leak_strict_denominator_and_deepcopy():
    uconn, mconn, rconn = _build_fixture_dbs()
    # Add a second stock 600000.SH with missing TTM profit bought on 2024-01-02
    for d in ["2024-01-02", "2024-01-03", "2024-01-04", "2024-01-05", "2024-01-08"]:
        mconn.execute("INSERT INTO market_raw_daily VALUES ('600000.SH', ?, 10.0)", (d,))
    mconn.execute(
        "INSERT INTO tdx_financial_history VALUES ('600000.SH', '2023-09-30', '2023-10-28', 10.0, 5000.0, 0.0, 100.0, 0.0, NULL, 1)"
    )
    uconn.execute("INSERT INTO capital_flows VALUES (20, 'ACC1', 'DEPOSIT', 1000.0, '2024-01-02', '')")
    uconn.execute(
        """INSERT INTO transactions (id, account_id, ts_code, name, trans_type, price, amount, total_amt, fee, stamp_tax, date)
           VALUES (20, 'ACC1', '600000.SH', '浦发银行', 'BUY', 10.0, 100, 1000.0, 0.0, 0.0, '2024-01-02')"""
    )
    uconn.execute(
        "INSERT INTO holdings (account_id, ts_code, name, quantity, cost_price, total_cost) VALUES ('ACC1', '600000.SH', '浦发银行', 100, 10.0, 1000.0)"
    )

    base = build_account_base_series(uconn, mconn, rconn, "ACC1")
    r1 = rebase_nav_bv_series(base, mconn, rconn, baseline="2024-01-02", end_date="2024-01-02")
    r2 = rebase_nav_bv_series(base, mconn, rconn, baseline="2024-01-02", end_date="2024-01-02")

    # 600000.SH has NULL parent_profit_ttm -> excluded from ROE denominator; 000001.SZ has TTM=200 / EQ=2000 = 10.0%
    assert r1["summary"]["roe"]["equity_weighted"] == 10.0
    assert r1["summary"]["roe"]["ex_top3_loss"] == 10.0  # profitable stock is NOT excluded!
    assert r1["summary"]["roe"]["top3_drags"] == []
    assert r1["summary"]["roe"] is not r2["summary"]["roe"]


def test_invalid_date_order_and_hk_currency_handling(tmp_path):
    uconn, mconn, rconn = _build_fixture_dbs()
    base = build_account_base_series(uconn, mconn, rconn, "ACC1")

    with pytest.raises(ValueError, match="不能晚于截止日"):
        rebase_nav_bv_series(base, mconn, rconn, baseline="2024-02-01", end_date="2024-01-03")

    with pytest.raises(ValueError, match="日期格式无效"):
        rebase_nav_bv_series(base, mconn, rconn, baseline="2024/01/02")

    # HK counter checks: no cross-counter fallback
    assert _candidate_hk_symbols("81810.HK") == ["81810"]
    assert _hk_counter_currency("81810.HK") == "CNY"
    assert _hk_counter_currency("01810.HK") == "HKD"

    # Cache key changes when account name changes
    k1 = _nav_bv_cache_key(uconn, "ACC1")
    uconn.execute("UPDATE accounts SET name = '改名后账户' WHERE id = 'ACC1'")
    k2 = _nav_bv_cache_key(uconn, "ACC1")
    assert k1 != k2

    # Benchmark sync rejects empty bootstrap response AND preserves os.environ proxies
    import os
    db_file = str(tmp_path / "ref.db")
    mock_resp = MagicMock()
    mock_resp.raise_for_status.return_value = None
    mock_resp.json.return_value = {"code": "200", "data": []}
    old_proxy = os.environ.get("HTTP_PROXY")
    os.environ["HTTP_PROXY"] = "http://127.0.0.1:9999"
    try:
        with patch("scripts.etl.sync_benchmark_daily.requests.Session.get", return_value=mock_resp):
            with pytest.raises(RuntimeError, match="未获取到任何有效日线数据"):
                sync_benchmark(code="H00300", db_path=db_file, full=True)
        assert os.environ.get("HTTP_PROXY") == "http://127.0.0.1:9999"
    finally:
        if old_proxy is None:
            os.environ.pop("HTTP_PROXY", None)
        else:
            os.environ["HTTP_PROXY"] = old_proxy

    # Benchmark chunk rejects error code
    mock_err = MagicMock()
    mock_err.raise_for_status.return_value = None
    mock_err.json.return_value = {"code": "500", "msg": "server error"}
    with patch("scripts.etl.sync_benchmark_daily.requests.Session.get", return_value=mock_err):
        with pytest.raises(RuntimeError, match="Failed to fetch"):
            fetch_csindex_chunk("H00300", "20240101", "20240131", retries=1)


def test_round2_regressions_percentiles_fee_attribution_snapshot_anchor_merger_and_retry():
    from fastapi import HTTPException
    from web.backend.api import assets as assets_api
    from web.backend.services.portfolio_nav_bv import _compute_pb_percentiles_as_of, _load_market_point_in_time

    uconn, mconn, rconn = _build_fixture_dbs()

    # 1) Future intra-month market_aggregate_run record (02-20) must NEVER drop earlier visible intra-month sample (02-05) when cutoff=02-10
    mconn.execute("CREATE TABLE market_aggregate_current (trade_date TEXT PRIMARY KEY, run_id INTEGER)")
    mconn.execute("CREATE TABLE market_aggregate_run (id INTEGER PRIMARY KEY, trade_date TEXT, payload TEXT)")
    payload_str = json.dumps({"csindex": {"pb": 2.0, "all_market": {"market_value": 2e13, "parent_equity": 1e13}}})
    mconn.execute("INSERT INTO market_aggregate_run VALUES (1, '2024-02-05', ?)", (payload_str,))
    mconn.execute("INSERT INTO market_aggregate_current VALUES ('2024-02-05', 1)")
    n_before = _compute_pb_percentiles_as_of(
        _load_market_point_in_time(mconn, cutoff_date="2024-02-10")["monthly_samples"], "2024-02-10"
    )["sample_months"]

    mconn.execute("INSERT INTO market_aggregate_run VALUES (2, '2024-02-20', ?)", (payload_str,))
    mconn.execute("INSERT INTO market_aggregate_current VALUES ('2024-02-20', 2)")
    n_after = _compute_pb_percentiles_as_of(
        _load_market_point_in_time(mconn, cutoff_date="2024-02-10")["monthly_samples"], "2024-02-10"
    )["sample_months"]
    assert n_before == 2 and n_after == 2

    # 2) Fee-only day with flat stock price & flat financials attributes 0% to PB valuation and 100% to cash/fee
    uconn.execute("DELETE FROM transactions WHERE date > '2024-01-02'")
    uconn.execute("DELETE FROM capital_flows WHERE date > '2024-01-02'")
    uconn.execute("UPDATE capital_flows SET amount = 1100.0 WHERE id = 1")  # 1000 stock + 100 cash
    uconn.execute("INSERT INTO capital_flows VALUES (30, 'ACC1', 'FEE', 10.0, '2024-01-03', '组合费')")
    uconn.execute("UPDATE accounts SET cash_balance = 90.0 WHERE id = 'ACC1'")
    mconn.execute("UPDATE market_raw_daily SET close = 10.0 WHERE trade_date = '2024-01-03'")
    base_fee = build_account_base_series(uconn, mconn, rconn, "ACC1")
    res_fee = rebase_nav_bv_series(base_fee, mconn, rconn, baseline="2024-01-02", end_date="2024-01-03")
    attr = res_fee["summary"]["attribution"]
    assert attr["bv_growth_pct"] == 0.0
    assert attr["pb_change_pct"] == 0.0
    assert attr["pb_share_pct"] == 0.0
    assert attr["cash_fee_share_pct"] == 100.0

    # 3) Explicit stock_cost_baselines anchor ignores pre-anchor stray trades and flags terminal mismatch without backfilling
    uconn.execute("INSERT INTO accounts VALUES ('ACC_ANCHOR', '锚定户', 0.0, 0.0, 3)")
    uconn.execute(
        "INSERT INTO stock_cost_baselines VALUES ('ACC_ANCHOR', '000001.SZ', 100, 1000.0, '2024-01-03')"
    )
    # Pre-anchor trade on 2024-01-02 should be ignored because it's <= snapshot_as_of 2024-01-03
    uconn.execute(
        """INSERT INTO transactions (id, account_id, ts_code, name, trans_type, price, amount, total_amt, fee, stamp_tax, date)
           VALUES (301, 'ACC_ANCHOR', '000001.SZ', '平安银行', 'BUY', 10.0, 50, 500.0, 0.0, 0.0, '2024-01-02')"""
    )
    # Deliberate mismatch in holdings (150 vs anchored 100) must NOT alter anchored 100 shares on 2024-01-03, and must surface mismatch
    uconn.execute(
        "INSERT INTO holdings (account_id, ts_code, name, quantity, cost_price, total_cost, snapshot_as_of) VALUES ('ACC_ANCHOR', '000001.SZ', '平安银行', 150, 10.0, 1500.0, '2024-01-03')"
    )
    base_anc = build_account_base_series(uconn, mconn, rconn, "ACC_ANCHOR")
    res_anc = rebase_nav_bv_series(base_anc, mconn, rconn)
    assert res_anc["first_valid_date"] == "2024-01-03"
    assert res_anc["series"][0]["total_assets"] == 1000.0  # 100 anchored shares * 10.0, NOT backfilled 150!
    assert len(res_anc["summary"]["data_quality"]["terminal_mismatches"]) == 1

    # 4) Generic MERGE_IN + merge_peer_id 1-to-1 matching (second unlinked 0-amt BUY is NOT shifted)
    from web.backend.services.portfolio_nav_bv import _align_merger_allotments

    tx_merge = [
        {"id": 1, "account_id": "A", "ts_code": "999001.SH", "trans_type": "MERGE_OUT", "amount": 100, "total_amt": 0.0, "date": "2024-01-02", "merge_peer_id": 2},
        {"id": 2, "account_id": "A", "ts_code": "999002.SH", "trans_type": "MERGE_IN", "amount": 80, "total_amt": 0.0, "date": "2024-01-08", "merge_peer_id": 1},
        {"id": 3, "account_id": "A", "ts_code": "999002.SH", "trans_type": "BUY", "amount": 50, "total_amt": 0.0, "date": "2024-01-08", "merge_peer_id": None},
    ]
    aligned = {r["id"]: r for r in _align_merger_allotments(tx_merge)}
    assert aligned[2]["date"] == "2024-01-02"  # paired MERGE_IN shifted to MERGE_OUT date
    assert aligned[3]["date"] == "2024-01-08"  # unpaired 0-amt BUY untouched!

    # 5) Concurrent signature mismatch in get_nav_bv_series retries and refuses to return torn snapshot
    from contextlib import contextmanager

    @contextmanager
    def _cm(c):
        yield c

    keys = iter(["k1", "k2", "k3", "k4", "k5", "k6"])
    with (
        patch("web.backend.database.get_db_readonly", side_effect=lambda: _cm(uconn)),
        patch.object(assets_api, "get_market_db", side_effect=lambda: _cm(mconn)),
        patch("web.backend.database.get_reference_db_readonly", side_effect=lambda: _cm(rconn)),
        patch.object(assets_api, "_nav_bv_cache_key", side_effect=lambda *a, **kw: next(keys)),
    ):
        with pytest.raises(HTTPException) as exc_info:
            assets_api.get_nav_bv_series(account_id="ACC1", baseline="2024-01-02", end_date="2024-01-03")
        assert exc_info.value.status_code == 503


def test_round3_regressions_trade_friction_unanchored_snapshot_and_twopass_merger():
    from web.backend.services.portfolio_nav_bv import _align_merger_allotments

    uconn, mconn, rconn = _build_fixture_dbs()
    # Set total shares = 1000, parent_equity = 20000 -> BVPS = 20.0, flat price = 10.0 across 01-02..01-04
    mconn.execute("UPDATE market_raw_daily SET close = 10.0 WHERE trade_date IN ('2024-01-02', '2024-01-03', '2024-01-04')")
    mconn.execute("UPDATE tdx_financial_history SET parent_equity = 20000.0, report_shares = 1000.0")
    mconn.execute(
        "UPDATE records SET payload = ? WHERE source = 'gbbq'",
        (json.dumps({"category": 5, "event_date": "2020-01-01", "value4": 0.1}),),
    )

    # 1) Buy commission (fee=1.0 on 01-03) and Sell stamp_tax (stamp_tax=1.0 on 01-04) must NOT produce negative BV compounding!
    uconn.execute("DELETE FROM transactions WHERE account_id = 'ACC1'")
    uconn.execute("DELETE FROM capital_flows WHERE account_id = 'ACC1'")
    uconn.execute("INSERT INTO capital_flows VALUES (1, 'ACC1', 'DEPOSIT', 1100.0, '2024-01-02', '初始')")
    uconn.executemany(
        """INSERT INTO transactions (id, account_id, ts_code, name, trans_type, price, amount, total_amt, fee, stamp_tax, date)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        [
            (1, "ACC1", "000001.SZ", "平安银行", "BUY", 10.0, 100, 1000.0, 0.0, 0.0, "2024-01-02"),
            (2, "ACC1", "000001.SZ", "平安银行", "BUY", 10.0, 1, 10.0, 1.0, 0.0, "2024-01-03"),
            (3, "ACC1", "000001.SZ", "平安银行", "SELL", 10.0, 1, 10.0, 0.0, 1.0, "2024-01-04"),
        ],
    )
    # Final state on 01-04: 100 shares, cash = 1100 - 1000 - 11 + 9 = 98.0
    uconn.execute("UPDATE accounts SET cash_balance = 98.0 WHERE id = 'ACC1'")
    uconn.execute("UPDATE holdings SET quantity = 100, total_cost = 1000.0 WHERE account_id = 'ACC1'")

    base = build_account_base_series(uconn, mconn, rconn, "ACC1")
    res_buy_fee = rebase_nav_bv_series(base, mconn, rconn, baseline="2024-01-02", end_date="2024-01-03")
    assert res_buy_fee["series"][1]["bv_norm"] == 1.0
    assert res_buy_fee["summary"]["bv_ret_pct"] == 0.0
    assert res_buy_fee["summary"]["attribution"]["pb_change_pct"] == 0.0
    assert res_buy_fee["summary"]["attribution"]["cash_fee_share_pct"] == 100.0

    res_sell_tax = rebase_nav_bv_series(base, mconn, rconn, baseline="2024-01-02", end_date="2024-01-04")
    assert res_sell_tax["series"][2]["bv_norm"] == 1.0
    assert res_sell_tax["summary"]["bv_ret_pct"] == 0.0
    assert res_sell_tax["summary"]["attribution"]["pb_change_pct"] == 0.0
    assert res_sell_tax["summary"]["attribution"]["cash_fee_share_pct"] == 100.0

    # 2) holdings.snapshot_as_of WITHOUT stock_cost_baselines + post-snapshot sell explicitly flags unverifiable warning
    uconn.execute("INSERT INTO accounts VALUES ('ACC_UNANC', '无锚快照户', 200.0, 0.0, 4)")
    uconn.execute(
        "INSERT INTO holdings (account_id, ts_code, name, quantity, cost_price, total_cost, snapshot_as_of) VALUES ('ACC_UNANC', '000001.SZ', '平安银行', 90, 10.0, 900.0, '2024-01-02')"
    )
    uconn.execute(
        """INSERT INTO transactions (id, account_id, ts_code, name, trans_type, price, amount, total_amt, fee, stamp_tax, date)
           VALUES (401, 'ACC_UNANC', '000001.SZ', '平安银行', 'SELL', 10.0, 20, 200.0, 0.0, 0.0, '2024-01-03')"""
    )
    base_unanc = build_account_base_series(uconn, mconn, rconn, "ACC_UNANC")
    res_unanc = rebase_nav_bv_series(base_unanc, mconn, rconn)
    mismatches = res_unanc["summary"]["data_quality"]["terminal_mismatches"]
    assert any("缺少 stock_cost_baselines 初始数量锚" in m for m in mismatches)

    # 3) Two-pass merger alignment:
    # - Earlier tag candidate (id=11) must NOT steal MERGE_OUT (id=10) that has explicit merge_peer_id=12!
    # - Expired tag MERGE_OUT (id=20 on 2023-01-01) must NOT block valid later tag MERGE_OUT (id=21 on 2024-01-02)!
    tx_rows = [
        {"id": 10, "account_id": "A", "ts_code": "600001.SH", "trans_type": "MERGE_OUT", "amount": 100, "total_amt": 0.0, "date": "2024-01-02", "pair_tag": "tag-x", "merge_peer_id": 12},
        {"id": 11, "account_id": "A", "ts_code": "600002.SH", "trans_type": "BUY", "amount": 50, "total_amt": 0.0, "date": "2024-01-05", "pair_tag": "tag-x", "merge_peer_id": None},
        {"id": 12, "account_id": "A", "ts_code": "600002.SH", "trans_type": "MERGE_IN", "amount": 80, "total_amt": 0.0, "date": "2024-01-08", "pair_tag": None, "merge_peer_id": 10},
        {"id": 20, "account_id": "A", "ts_code": "600003.SH", "trans_type": "MERGE_OUT", "amount": 100, "total_amt": 0.0, "date": "2023-01-01", "pair_tag": "tag-y", "merge_peer_id": None},
        {"id": 21, "account_id": "A", "ts_code": "600003.SH", "trans_type": "MERGE_OUT", "amount": 100, "total_amt": 0.0, "date": "2024-01-03", "pair_tag": "tag-y", "merge_peer_id": None},
        {"id": 22, "account_id": "A", "ts_code": "600004.SH", "trans_type": "MERGE_IN", "amount": 90, "total_amt": 0.0, "date": "2024-01-10", "pair_tag": "tag-y", "merge_peer_id": None},
    ]
    aligned_map = {r["id"]: r for r in _align_merger_allotments(tx_rows)}
    assert aligned_map[12]["date"] == "2024-01-02"  # Explicit peer won!
    assert aligned_map[11]["date"] == "2024-01-05"  # Earlier tag row did NOT steal id=10!
    assert aligned_map[22]["date"] == "2024-01-03"  # Expired id=20 skipped, valid id=21 matched!

    # 4) End-to-end cross-snapshot merger: MERGE_OUT on 01-02, target snapshot=0 shares on 01-03, MERGE_IN 100 shares on 01-04
    for d, p in [("2024-01-02", 10.0), ("2024-01-03", 10.0), ("2024-01-04", 12.0), ("2024-01-05", 12.0)]:
        mconn.execute("INSERT INTO market_raw_daily VALUES ('600010.SH', ?, ?)", (d, p))
        mconn.execute("INSERT INTO market_raw_daily VALUES ('600020.SH', ?, ?)", (d, p))
    mconn.execute(
        "INSERT INTO tdx_financial_history VALUES ('600020.SH', '2023-09-30', '2023-10-28', 20.0, 20000.0, 100.0, 1000.0, 0.0, 1000.0, 1)"
    )
    uconn.execute("INSERT INTO accounts VALUES ('ACC_XSNAP', '跨快照合并户', 0.0, 0.0, 5)")
    # Snapshot on 2024-01-03 has 0 shares of both old (merged out 01-02) and new (arrives 01-04)
    uconn.execute("INSERT INTO stock_cost_baselines VALUES ('ACC_XSNAP', '600010.SH', 0, 0.0, '2024-01-03')")
    uconn.execute("INSERT INTO stock_cost_baselines VALUES ('ACC_XSNAP', '600020.SH', 0, 0.0, '2024-01-03')")
    uconn.execute(
        "INSERT INTO holdings (account_id, ts_code, name, quantity, cost_price, total_cost, snapshot_as_of) VALUES ('ACC_XSNAP', '600020.SH', '合并新股', 100, 10.0, 1000.0, '2024-01-03')"
    )
    uconn.executemany(
        """INSERT INTO transactions (id, account_id, ts_code, name, trans_type, price, amount, total_amt, fee, stamp_tax, date, merge_peer_id)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0.0, 0.0, ?, ?)""",
        [
            (501, "ACC_XSNAP", "600010.SH", "被合并股", "MERGE_OUT", 0.0, 100, 0.0, "2024-01-02", 502),
            (502, "ACC_XSNAP", "600020.SH", "合并新股", "MERGE_IN", 0.0, 100, 0.0, "2024-01-04", 501),
        ],
    )
    base_xs = build_account_base_series(uconn, mconn, rconn, "ACC_XSNAP")
    res_xs = rebase_nav_bv_series(base_xs, mconn, rconn)
    xs_by_day = {r["date"]: r for r in res_xs["series"]}
    # 100 new shares are NOT dropped by the 01-03 snapshot: valued at 100*10=1000 on 01-03 and 100*12=1200 on 01-04!
    assert xs_by_day["2024-01-03"]["total_assets"] == 1000.0
    assert xs_by_day["2024-01-04"]["total_assets"] == 1200.0
    assert xs_by_day["2024-01-04"]["nav"] == 1.2
    assert res_xs["summary"]["data_quality"]["terminal_mismatches"] == []


def test_dashu_three_layer_attribution_exact_closure():
    """Verify Dashu 3-layer attribution:
    - Layer 1 (organic_bv_pct): pure enterprise BV growth (+10%) is NOT polluted by high-PB-to-low-PB swaps
    - Layer 3 (rebalance_bv_pct / portfolio_ops_pct): captures high-PB (2.0) -> low-PB (0.5) swap BV accretion
    - Exact multiplicative closure: (1 + L1) * (1 + L2) * (1 + L3) == NAV_T / NAV_0
    """
    uconn, mconn, rconn = _build_fixture_dbs()
    for d in ["2024-01-02", "2024-01-03", "2024-01-04"]:
        mconn.execute("INSERT INTO market_raw_daily VALUES ('000001.SZ', ?, 10.0)", (d,))
        # High-PB stock A: price=20, BVPS=10 (PB=2.0)
        mconn.execute("INSERT INTO market_raw_daily VALUES ('600100.SH', ?, 20.0)", (d,))
        # Low-PB stock B: price=10, BVPS=20 (PB=0.5), then on 01-04 BVPS grows +10% to 22 & price rises to 11
        p_b = 11.0 if d == "2024-01-04" else 10.0
        mconn.execute("INSERT INTO market_raw_daily VALUES ('600200.SH', ?, ?)", (d, p_b))

    # Financial reports (1000 shares total)
    mconn.execute(
        "INSERT INTO tdx_financial_history VALUES ('600100.SH', '2023-09-30', '2023-10-28', 10.0, 10000.0, 100.0, 1000.0, 0.0, 1000.0, 1)"
    )
    mconn.execute(
        "INSERT INTO tdx_financial_history VALUES ('600200.SH', '2023-09-30', '2023-10-28', 20.0, 20000.0, 100.0, 1000.0, 0.0, 1000.0, 1)"
    )
    # Organic +10% BV growth announced on 2024-01-04 for 600200.SH
    mconn.execute(
        "INSERT INTO tdx_financial_history VALUES ('600200.SH', '2023-12-31', '2024-01-04', 22.0, 22000.0, 100.0, 1000.0, 0.0, 1100.0, 1)"
    )

    uconn.execute("INSERT INTO accounts VALUES ('ACC_L3', '三层验证户', 0.0, 0.0, 6)")
    uconn.execute("INSERT INTO capital_flows VALUES (901, 'ACC_L3', 'DEPOSIT', 2000.0, '2024-01-02', '')")
    uconn.executemany(
        """INSERT INTO transactions (id, account_id, ts_code, name, trans_type, price, amount, total_amt, fee, stamp_tax, date)
           VALUES (?, 'ACC_L3', ?, ?, ?, ?, ?, ?, 0.0, 0.0, ?)""",
        [
            # 01-02: buy 50 shares of 600100.SH (MV=1000, BV=500) + 100 shares of 600200.SH (MV=1000, BV=2000) -> Total BV=2500
            (901, "600100.SH", "高PB股", "BUY", 20.0, 50, 1000.0, "2024-01-02"),
            (902, "600200.SH", "低PB股", "BUY", 10.0, 100, 1000.0, "2024-01-02"),
            # 01-03: sell 25 shares of 600100.SH (500 RMB, BV=-250) and buy 50 shares of 600200.SH (500 RMB, BV=+1000)
            # -> Total BV jumps from 2500 to 3250 (+30% purely from high-to-low PB swap!)
            (903, "600100.SH", "高PB股", "SELL", 20.0, 25, 500.0, "2024-01-03"),
            (904, "600200.SH", "低PB股", "BUY", 10.0, 50, 500.0, "2024-01-03"),
        ],
    )
    uconn.executemany(
        "INSERT INTO holdings (account_id, ts_code, name, quantity, cost_price, total_cost) VALUES ('ACC_L3', ?, ?, ?, ?, ?)",
        [
            ("600100.SH", "高PB股", 25, 20.0, 500.0),
            ("600200.SH", "低PB股", 150, 10.0, 1500.0),
        ],
    )

    base = build_account_base_series(uconn, mconn, rconn, "ACC_L3")
    # 1) On swap-only window 01-02..01-03 (flat prices, flat reports, PB 2.0 -> PB 0.5 swap):
    #    - Valuation layer MUST be exactly 1.0 (0% change, zero swap composition pollution!)
    #    - Active swap BV accretion MUST be +30% (2500 -> 3250)
    res_swap = rebase_nav_bv_series(base, mconn, rconn, baseline="2024-01-02", end_date="2024-01-03")
    a_swap = res_swap["summary"]["attribution"]
    assert abs(a_swap["rebalance_bv_pct"] - 30.0) < 1e-6
    assert abs(a_swap["organic_bv_factor"] - 1.0) < 1e-12
    assert abs(a_swap["pb_change_factor"] - 1.0) < 1e-12
    assert abs(a_swap["portfolio_ops_factor"] - 1.0) < 1e-12

    # 2) Full window 01-02..01-04 (includes +10% organic BV & price growth on 600200.SH):
    #    Verify exact unrounded multiplicative closure for both 3 layers AND Layer 3 sub-components (< 1e-12)
    res = rebase_nav_bv_series(base, mconn, rconn, baseline="2024-01-02", end_date="2024-01-04")
    s = res["summary"]
    a = s["attribution"]
    assert abs(a["rebalance_bv_pct"] - 30.0) < 1e-6
    assert abs(a["organic_bv_pct"] - 9.23) < 0.02
    assert a["incomplete"] is False
    exact_closure = a["organic_bv_factor"] * a["pb_change_factor"] * a["portfolio_ops_factor"]
    assert abs(exact_closure - a["nav_factor"]) < 1e-12
    assert abs(a["exec_factor"] * a["cash_fee_factor"] - a["portfolio_ops_factor"]) < 1e-12

    # 3) Relative baseline preset resolves strictly against target account's own latest_date
    res_rel = rebase_nav_bv_series(base, mconn, rconn, baseline="relative:ytd")
    assert res_rel["baseline_effective"] == "2024-01-02"

    # 4) Same-day dividend + trade at different execution prices MUST NOT alter Layer 1 or Layer 2!
    def _run_same_day_div_and_trade(exec_price_sell: float):
        uc, mc, rc = _build_fixture_dbs()
        for d, p in [("2024-01-02", 10.0), ("2024-01-03", 9.0)]:
            mc.execute("INSERT INTO market_raw_daily VALUES ('000001.SZ', ?, 10.0)", (d,))
            mc.execute("INSERT INTO market_raw_daily VALUES ('600300.SH', ?, ?)", (d, p))
        mc.execute(
            "INSERT INTO tdx_financial_history VALUES ('600300.SH', '2023-09-30', '2023-10-28', 20.0, 20000.0, 100.0, 1000.0, 0.0, 1000.0, 1)"
        )
        uc.execute("INSERT INTO accounts VALUES ('ACC_DIVT', '分红换手户', ?, 0.0, 7)", (100.0 + 50 * exec_price_sell,))
        uc.execute("INSERT INTO capital_flows VALUES (951, 'ACC_DIVT', 'DEPOSIT', 1000.0, '2024-01-02', '')")
        uc.executemany(
            """INSERT INTO transactions (id, account_id, ts_code, name, trans_type, price, amount, total_amt, fee, stamp_tax, date)
               VALUES (?, 'ACC_DIVT', '600300.SH', '分红股', ?, ?, ?, ?, 0.0, 0.0, ?)""",
            [
                (951, "BUY", 10.0, 100, 1000.0, "2024-01-02"),
                (952, "DIVIDEND", 0.0, 0, 100.0, "2024-01-03"),
                (953, "SELL", exec_price_sell, 50, 50 * exec_price_sell, "2024-01-03"),
            ],
        )
        uc.execute(
            "INSERT INTO holdings (account_id, ts_code, name, quantity, cost_price, total_cost) VALUES ('ACC_DIVT', '600300.SH', '分红股', 50, 10.0, 500.0)"
        )
        b_div = build_account_base_series(uc, mc, rc, "ACC_DIVT")
        return rebase_nav_bv_series(b_div, mc, rc, baseline="2024-01-02", end_date="2024-01-03")["summary"]["attribution"]

    a_exec_close = _run_same_day_div_and_trade(9.0)
    a_exec_high = _run_same_day_div_and_trade(10.5)
    assert abs(a_exec_close["organic_bv_factor"] - a_exec_high["organic_bv_factor"]) < 1e-12
    assert abs(a_exec_close["pb_change_factor"] - a_exec_high["pb_change_factor"]) < 1e-12
    assert a_exec_high["exec_factor"] > a_exec_close["exec_factor"]
    assert abs(a_exec_high["exec_factor"] * a_exec_high["cash_fee_factor"] - a_exec_high["portfolio_ops_factor"]) < 1e-12

    # 5) Full liquidation day must flag attribution.incomplete == True
    uc_liq, mc_liq, rc_liq = _build_fixture_dbs()
    for d in ["2024-01-02", "2024-01-03"]:
        mc_liq.execute("INSERT INTO market_raw_daily VALUES ('000001.SZ', ?, 10.0)", (d,))
        mc_liq.execute("INSERT INTO market_raw_daily VALUES ('600301.SH', ?, 10.0)", (d,))
    mc_liq.execute(
        "INSERT INTO tdx_financial_history VALUES ('600301.SH', '2023-09-30', '2023-10-28', 20.0, 20000.0, 100.0, 1000.0, 0.0, 1000.0, 1)"
    )
    uc_liq.execute("INSERT INTO accounts VALUES ('ACC_LIQ', '清仓户', 1000.0, 0.0, 8)")
    uc_liq.execute("INSERT INTO capital_flows VALUES (961, 'ACC_LIQ', 'DEPOSIT', 1000.0, '2024-01-02', '')")
    uc_liq.executemany(
        """INSERT INTO transactions (id, account_id, ts_code, name, trans_type, price, amount, total_amt, fee, stamp_tax, date)
           VALUES (?, 'ACC_LIQ', '600301.SH', '清仓股', ?, 10.0, 100, 1000.0, 0.0, 0.0, ?)""",
        [(961, "BUY", "2024-01-02"), (962, "SELL", "2024-01-03")],
    )
    b_liq = build_account_base_series(uc_liq, mc_liq, rc_liq, "ACC_LIQ")
    a_liq = rebase_nav_bv_series(b_liq, mc_liq, rc_liq, baseline="2024-01-02", end_date="2024-01-03")["summary"]["attribution"]
    assert a_liq["incomplete"] is True
    assert a_liq["exec_factor"] is None
    assert a_liq["cash_fee_factor"] is None

    # 6) Cash-only start followed by discounted entry buy:
    #    Must NOT misattribute entry execution gain (+10%) to cash_fee_pct; sub-components stay None while 3-layer closure holds
    uc_ent, mc_ent, rc_ent = _build_fixture_dbs()
    for d in ["2024-01-02", "2024-01-03"]:
        mc_ent.execute("INSERT INTO market_raw_daily VALUES ('000001.SZ', ?, 10.0)", (d,))
        mc_ent.execute("INSERT INTO market_raw_daily VALUES ('600302.SH', ?, 11.0)", (d,))
    mc_ent.execute(
        "INSERT INTO tdx_financial_history VALUES ('600302.SH', '2023-09-30', '2023-10-28', 20.0, 20000.0, 100.0, 1000.0, 0.0, 1000.0, 1)"
    )
    uc_ent.execute("INSERT INTO accounts VALUES ('ACC_ENT', '现金建仓户', 0.0, 0.0, 9)")
    uc_ent.execute("INSERT INTO capital_flows VALUES (971, 'ACC_ENT', 'DEPOSIT', 1000.0, '2024-01-02', '')")
    # 01-02: cash-only 1000; 01-03: buy 100 shares at 10.0 while close is 11.0 (+10% entry execution gain)
    uc_ent.execute(
        "INSERT INTO transactions (id, account_id, ts_code, name, trans_type, price, amount, total_amt, fee, stamp_tax, date) VALUES (971, 'ACC_ENT', '600302.SH', '折价建仓股', 'BUY', 10.0, 100, 1000.0, 0.0, 0.0, '2024-01-03')"
    )
    uc_ent.execute(
        "INSERT INTO holdings (account_id, ts_code, name, quantity, cost_price, total_cost) VALUES ('ACC_ENT', '600302.SH', '折价建仓股', 100, 10.0, 1000.0)"
    )
    b_ent = build_account_base_series(uc_ent, mc_ent, rc_ent, "ACC_ENT")
    a_ent = rebase_nav_bv_series(b_ent, mc_ent, rc_ent, baseline="2024-01-02", end_date="2024-01-03")["summary"]["attribution"]
    assert a_ent["incomplete"] is True
    assert a_ent["exec_factor"] is None
    assert a_ent["exec_pct"] is None
    assert a_ent["cash_fee_factor"] is None
    assert a_ent["cash_fee_pct"] is None
    assert abs(a_ent["portfolio_ops_pct"] - 10.0) < 1e-6
    assert abs(a_ent["organic_bv_factor"] * a_ent["pb_change_factor"] * a_ent["portfolio_ops_factor"] - a_ent["nav_factor"]) < 1e-12


def test_real_wal_symlink_fingerprint_and_slow_path_fp_mismatch(tmp_path):
    """Verify real disk SQLite WAL writes through a symlink invalidate _nav_bv_fs_fingerprint,
    and slow-path refuses to return 200 or rebind stale base when fp drifts during compute.
    """
    import os
    from contextlib import contextmanager
    from fastapi import HTTPException
    import web.backend.api.assets as assets_api

    real_db = tmp_path / "real_user.db"
    link_db = tmp_path / "link_user.db"
    os.symlink(real_db, link_db)

    wconn = sqlite3.connect(str(link_db))
    wconn.execute("PRAGMA journal_mode=WAL")
    wconn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, val TEXT)")
    wconn.execute("INSERT INTO t VALUES (1, 'v1')")
    wconn.commit()

    # Keep writer open (no checkpoint) and open a reader; fingerprint must stay stable across reads
    rconn_disk = sqlite3.connect(f"file:{link_db}?mode=ro", uri=True)
    with (
        patch.object(assets_api, "USER_DB_PATH", str(link_db)),
        patch.object(assets_api, "MARKET_DB_PATH", str(tmp_path / "missing_mkt.db")),
        patch("web.backend.config.REFERENCE_DB_PATH", str(tmp_path / "missing_ref.db")),
    ):
        fp1 = assets_api._nav_bv_fs_fingerprint()
        assert fp1 is not None
        # Pure read must NOT change fingerprint
        assert rconn_disk.execute("SELECT val FROM t WHERE id=1").fetchone()[0] == "v1"
        fp1_after_read = assets_api._nav_bv_fs_fingerprint()
        assert fp1_after_read == fp1

        # WAL commit without checkpoint MUST change fingerprint even through symlink!
        wconn.execute("UPDATE t SET val = 'v2' WHERE id = 1")
        wconn.commit()
        fp2 = assets_api._nav_bv_fs_fingerprint()
        assert fp2 is not None
        assert fp2 != fp1

    rconn_disk.close()
    wconn.close()

    # Slow-path version drift: pre_key == post_key but loop_fp != post_fp -> retries & returns 503
    uconn, mconn, rconn = _build_fixture_dbs()

    @contextmanager
    def _cm(c):
        yield c

    assets_api._NAV_BV_BASE_CACHE.clear()
    assets_api._NAV_BV_RESP_CACHE.clear()
    fps = iter([("fp1",), ("fp2",), ("fp3",), ("fp4",), ("fp5",), ("fp6",), ("fp7",), ("fp8",)])
    with (
        patch("web.backend.database.get_db_readonly", side_effect=lambda: _cm(uconn)),
        patch.object(assets_api, "get_market_db", side_effect=lambda: _cm(mconn)),
        patch("web.backend.database.get_reference_db_readonly", side_effect=lambda: _cm(rconn)),
        patch.object(assets_api, "_nav_bv_fs_fingerprint", side_effect=lambda: next(fps)),
        patch.object(assets_api, "_nav_bv_cache_key", return_value="same_key"),
    ):
        with pytest.raises(HTTPException) as exc_info:
            assets_api.get_nav_bv_series(account_id="ACC1", baseline="2024-01-02", end_date="2024-01-03")
        assert exc_info.value.status_code == 503
        assert "ACC1" not in assets_api._NAV_BV_BASE_CACHE

    # Both loop_fp and post_fp unavailable (None) -> must NOT treat as stable; returns 503
    with (
        patch("web.backend.database.get_db_readonly", side_effect=lambda: _cm(uconn)),
        patch.object(assets_api, "get_market_db", side_effect=lambda: _cm(mconn)),
        patch("web.backend.database.get_reference_db_readonly", side_effect=lambda: _cm(rconn)),
        patch.object(assets_api, "_nav_bv_fs_fingerprint", return_value=None),
        patch.object(assets_api, "_nav_bv_cache_key", return_value="same_key"),
    ):
        with pytest.raises(HTTPException) as exc_info2:
            assets_api.get_nav_bv_series(account_id="ACC1", baseline="2024-01-02", end_date="2024-01-03")
        assert exc_info2.value.status_code == 503


def test_nav_bv_l1_l2_cache_hit_and_invalidation():
    """Verify L1 pre-serialized response cache, L2 rebase cache, and instant invalidation on DB fingerprint change."""
    from contextlib import contextmanager
    import web.backend.api.assets as assets_api

    uconn, mconn, rconn = _build_fixture_dbs()

    @contextmanager
    def _cm(c):
        yield c

    fp_box = [("fp_v1",)]
    build_calls = [0]
    orig_build = build_account_base_series

    def _counting_build(*args, **kwargs):
        build_calls[0] += 1
        return orig_build(*args, **kwargs)

    assets_api._NAV_BV_BASE_CACHE.clear()
    assets_api._NAV_BV_RESP_CACHE.clear()

    with (
        patch("web.backend.database.get_db_readonly", side_effect=lambda: _cm(uconn)),
        patch.object(assets_api, "get_market_db", side_effect=lambda: _cm(mconn)),
        patch("web.backend.database.get_reference_db_readonly", side_effect=lambda: _cm(rconn)),
        patch.object(assets_api, "_nav_bv_fs_fingerprint", side_effect=lambda: fp_box[0]),
        patch("web.backend.services.portfolio_nav_bv.build_account_base_series", side_effect=_counting_build),
    ):
        # 1) Cold request -> MISS, builds base once
        r1 = assets_api.get_nav_bv_series(account_id="ACC1", baseline="2024-01-02", end_date="2024-01-03")
        assert r1.headers["X-NavBv-Cache"] == "MISS"
        assert build_calls[0] == 1
        p1 = json.loads(r1.body.decode("utf-8"))
        assert p1["status"] == "success"

        # 2) Same params & same DB fingerprint -> L1 pre-serialized HIT (0 rebuilds)
        r2 = assets_api.get_nav_bv_series(account_id="ACC1", baseline="2024-01-02", end_date="2024-01-03")
        assert r2.headers["X-NavBv-Cache"] == "HIT"
        assert r2.body == r1.body
        assert build_calls[0] == 1

        # 3) Different range & same DB fingerprint -> L2 REBASE-HIT (0 base rebuilds)
        r3 = assets_api.get_nav_bv_series(account_id="ACC1", baseline="2024-01-02", end_date="2024-01-04")
        assert r3.headers["X-NavBv-Cache"] == "REBASE-HIT"
        assert build_calls[0] == 1

        # 4) DB fingerprint changes (simulating any write commit) -> invalidates L1 & L2, rebuilds fresh
        uconn.execute("UPDATE accounts SET name = '修改后账户' WHERE id = 'ACC1'")
        fp_box[0] = ("fp_v2",)
        r4 = assets_api.get_nav_bv_series(account_id="ACC1", baseline="2024-01-02", end_date="2024-01-03")
        assert r4.headers["X-NavBv-Cache"] == "MISS"
        assert build_calls[0] == 2
        p4 = json.loads(r4.body.decode("utf-8"))
        assert p4["account_name"] == "修改后账户"
