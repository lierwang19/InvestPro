# -*- coding: utf-8 -*-
"""Peak Net Invested Capital (历史最大净投入本金) as denominator for single-stock P&L ratio."""
import os
import tempfile
import unittest
from unittest.mock import patch

import pandas as pd

from web.backend import database as db_mod


class PeakCapitalPnlTests(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self._tmpdir.name, "user_data.db")
        self.ref_db_path = os.path.join(self._tmpdir.name, "reference_data.db")
        self._orig_db_path = db_mod.DB_PATH
        self._orig_user_db = db_mod.USER_DB_PATH
        self._orig_ref_db = db_mod.REFERENCE_DB_PATH
        db_mod.DB_PATH = self.db_path
        db_mod.USER_DB_PATH = self.db_path
        db_mod.REFERENCE_DB_PATH = self.ref_db_path
        db_mod.init_db()
        from web.backend.api import analysis
        analysis._HOLDINGS_RESPONSE_CACHE.clear()
        with db_mod.get_db() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO brokers (id, name, commission_rate, min_commission, stamp_tax_rate, transfer_fee_rate) "
                "VALUES (1, '测试券商', 0.0003, 5.0, 0.001, 0.00002)"
            )
            conn.commit()

    def tearDown(self):
        from web.backend.api import analysis
        analysis._HOLDINGS_RESPONSE_CACHE.clear()
        db_mod.DB_PATH = self._orig_db_path
        db_mod.USER_DB_PATH = self._orig_user_db
        db_mod.REFERENCE_DB_PATH = self._orig_ref_db
        self._tmpdir.cleanup()

    def _account(self, account_id):
        with db_mod.get_db() as conn:
            conn.execute(
                "INSERT INTO accounts (id, name, broker_id, cash_balance, created_at) "
                "VALUES (?, ?, 1, 100000.0, '2025-01-01 00:00:00')",
                (account_id, account_id),
            )
            conn.commit()

    def _insert_tx(self, account_id, ts_code, trans_type, amount, total_amt, date, fee=0.0, stamp_tax=0.0, inherited_cost=0.0, remarks=None):
        with db_mod.get_db() as conn:
            conn.execute(
                "INSERT INTO transactions (account_id, ts_code, name, trans_type, price, amount, total_amt, fee, stamp_tax, date, inherited_cost, remarks, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (account_id, ts_code, ts_code, trans_type, 0.0, amount, total_amt, fee, stamp_tax, date, inherited_cost, remarks, date),
            )
            conn.commit()

    def _set_holding(self, account_id, ts_code, quantity, cost_price, total_cost):
        with db_mod.get_db() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO holdings (account_id, ts_code, name, quantity, cost_price, total_cost, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, '2025-01-01', '2025-01-01')",
                (account_id, ts_code, ts_code, quantity, cost_price, total_cost),
            )
            conn.commit()

    def _analyze(self, account_id, prices):
        from web.backend.api.analysis import analyze_holdings
        fake_mkt = pd.DataFrame([
            {
                "ts_code": code, "name": code, "latest": price, "pb": 1.0, "pe_ttm": 8.0,
                "tdx_l1": "银行", "tdx_l2": "股份制银行", "anchor_industry": "银行",
                "price_source": "realtime",
            }
            for code, price in prices.items()
        ])
        with patch("web.backend.api.analysis._load_market_data_from_db", return_value=fake_mkt), \
             patch("web.backend.api.analysis._get_scoring_config", return_value={
                 "anchors_by_industry": {"pb": {"default": 1.0}, "pe_ttm": {"default": 8.0}},
                 "positives": {},
             }):
            return analyze_holdings(account_id=account_id)

    def _row(self, account_id, prices, ts_code="000001.SZ"):
        res = self._analyze(account_id, prices)
        return [r for r in res["holdings"] if r["ts_code"] == ts_code][0]

    def _metrics(self, account_id, codes):
        from web.backend.api.transactions import compute_account_holding_capital_metrics
        with db_mod.get_db() as conn:
            return compute_account_holding_capital_metrics(conn, account_id, codes)

    def test_buy_and_hold_peak_equals_cumulative_and_total_cost(self):
        acc = "peak_bh"
        self._account(acc)
        self._insert_tx(acc, "000001.SZ", "BUY", 1000, 10000.0, "2025-01-02", fee=5.0, stamp_tax=1.0)
        self._set_holding(acc, "000001.SZ", 1000, 10.006, 10006.0)

        m = self._metrics(acc, ["000001.SZ"])["000001.SZ"]
        self.assertAlmostEqual(m["peak_invested_cost"], 10006.0, places=2)
        self.assertAlmostEqual(m["cumulative_buy_cost"], 10006.0, places=2)

        row = self._row(acc, {"000001.SZ": 12.0})
        self.assertFalse(row["cost_recovered"])
        self.assertAlmostEqual(row["total_cost"], 10006.0, places=2)
        self.assertAlmostEqual(row["peak_invested_cost"], 10006.0, places=2)
        self.assertAlmostEqual(row["cumulative_buy_cost"], 10006.0, places=2)
        self.assertAlmostEqual(row["profit"], 1994.0, places=2)
        self.assertAlmostEqual(row["profit_pct"], round(1994.0 / 10006.0 * 100, 2), places=2)

    def test_partial_profitable_sell_recovered_uses_peak_denominator(self):
        acc = "peak_recovered"
        self._account(acc)
        self._insert_tx(acc, "000001.SZ", "BUY", 100, 1000.0, "2025-01-02")
        self._insert_tx(acc, "000001.SZ", "SELL", -50, 1500.0, "2025-01-10")
        self._set_holding(acc, "000001.SZ", 50, -10.0, -500.0)

        m = self._metrics(acc, ["000001.SZ"])["000001.SZ"]
        self.assertAlmostEqual(m["peak_invested_cost"], 1000.0, places=2)
        self.assertAlmostEqual(m["cumulative_buy_cost"], 1000.0, places=2)

        row = self._row(acc, {"000001.SZ": 20.0})
        self.assertTrue(row["cost_recovered"])
        self.assertAlmostEqual(row["total_cost"], -500.0, places=2)
        self.assertAlmostEqual(row["peak_invested_cost"], 1000.0, places=2)
        self.assertAlmostEqual(row["profit"], 1500.0, places=2)
        self.assertAlmostEqual(row["profit_pct"], 150.0, places=2)
        self.assertTrue(row["profit_pct"] > 0 and row["profit_pct"] < 1000)

    def test_repeated_t_trading_does_not_dilute_profit_pct(self):
        acc = "peak_ttrade"
        self._account(acc)
        self._insert_tx(acc, "000001.SZ", "BUY", 1000, 10000.0, "2025-01-02")
        self._insert_tx(acc, "000001.SZ", "SELL", -500, 5000.0, "2025-01-03")
        self._insert_tx(acc, "000001.SZ", "BUY", 500, 5000.0, "2025-01-04")
        self._insert_tx(acc, "000001.SZ", "SELL", -500, 5000.0, "2025-01-05")
        self._insert_tx(acc, "000001.SZ", "BUY", 500, 5000.0, "2025-01-06")
        self._set_holding(acc, "000001.SZ", 1000, 10.0, 10000.0)

        m = self._metrics(acc, ["000001.SZ"])["000001.SZ"]
        self.assertAlmostEqual(m["peak_invested_cost"], 10000.0, places=2)
        self.assertAlmostEqual(m["cumulative_buy_cost"], 20000.0, places=2)

        row = self._row(acc, {"000001.SZ": 11.0})
        self.assertAlmostEqual(row["peak_invested_cost"], 10000.0, places=2)
        self.assertAlmostEqual(row["cumulative_buy_cost"], 20000.0, places=2)
        self.assertAlmostEqual(row["profit"], 1000.0, places=2)
        # profit 1000 / peak 10000 = 10% (not diluted to 5% by 20000 cumulative buys)
        self.assertAlmostEqual(row["profit_pct"], 10.0, places=2)

    def test_full_close_out_resets_peak_for_new_cycle(self):
        acc = "peak_close"
        self._account(acc)
        self._insert_tx(acc, "000001.SZ", "BUY", 1000, 10000.0, "2025-01-02")
        self._insert_tx(acc, "000001.SZ", "SELL", -1000, 12000.0, "2025-01-10")
        self._insert_tx(acc, "000001.SZ", "BUY", 100, 500.0, "2025-02-01")
        self._set_holding(acc, "000001.SZ", 100, 5.0, 500.0)

        m = self._metrics(acc, ["000001.SZ"])["000001.SZ"]
        self.assertAlmostEqual(m["peak_invested_cost"], 500.0, places=2)
        self.assertAlmostEqual(m["cumulative_buy_cost"], 500.0, places=2)

        row = self._row(acc, {"000001.SZ": 6.0})
        self.assertAlmostEqual(row["peak_invested_cost"], 500.0, places=2)
        self.assertAlmostEqual(row["profit"], 100.0, places=2)
        self.assertAlmostEqual(row["profit_pct"], 20.0, places=2)

    def test_no_transactions_falls_back_to_total_cost(self):
        acc = "peak_excel"
        self._account(acc)
        self._set_holding(acc, "000001.SZ", 100, 50.0, 5000.0)

        m = self._metrics(acc, ["000001.SZ"])["000001.SZ"]
        self.assertAlmostEqual(m["peak_invested_cost"], 0.0, places=2)
        self.assertAlmostEqual(m["cumulative_buy_cost"], 0.0, places=2)

        row = self._row(acc, {"000001.SZ": 60.0})
        self.assertAlmostEqual(row["peak_invested_cost"], 5000.0, places=2)
        self.assertAlmostEqual(row["cumulative_buy_cost"], 5000.0, places=2)
        self.assertAlmostEqual(row["profit"], 1000.0, places=2)
        self.assertAlmostEqual(row["profit_pct"], 20.0, places=2)

    def test_partial_transfer_out_does_not_inflate_peak(self):
        acc = "peak_xfer"
        self._account(acc)
        self._insert_tx(acc, "000001.SZ", "BUY", 1000, 10000.0, "2025-01-02")
        self._insert_tx(acc, "000001.SZ", "TRANSFER_OUT", -500, 0.0, "2025-01-05")
        self._insert_tx(acc, "000001.SZ", "BUY", 500, 5000.0, "2025-01-06")
        self._set_holding(acc, "000001.SZ", 1000, 10.0, 10000.0)

        m = self._metrics(acc, ["000001.SZ"])["000001.SZ"]
        self.assertAlmostEqual(m["peak_invested_cost"], 10000.0, places=2)
        self.assertAlmostEqual(m["cumulative_buy_cost"], 10000.0, places=2)

    def test_dividend_and_tax_from_closed_cycle_or_flat_are_ignored(self):
        acc = "peak_div"
        self._account(acc)
        self._insert_tx(acc, "000001.SZ", "BUY", 100, 1000.0, "2025-01-02")
        self._insert_tx(acc, "000001.SZ", "SELL", -100, 1200.0, "2025-01-10")
        # While flat: must not touch the upcoming cycle
        self._insert_tx(acc, "000001.SZ", "DIVIDEND", 1, 500.0, "2025-01-12")
        self._insert_tx(acc, "000001.SZ", "DIVIDEND_TAX", 1, 300.0, "2025-01-13")
        self._insert_tx(acc, "000001.SZ", "BUY", 100, 1000.0, "2025-02-01")
        # Late tax attributable to the closed prior cycle after rebuy: must not inflate peak
        self._insert_tx(acc, "000001.SZ", "DIVIDEND_TAX", 1, 5000.0, "2025-02-02", remarks="[CYCLE:CLOSED]")
        self._set_holding(acc, "000001.SZ", 100, 10.0, 1000.0)

        m = self._metrics(acc, ["000001.SZ"])["000001.SZ"]
        self.assertAlmostEqual(m["peak_invested_cost"], 1000.0, places=2)
        self.assertAlmostEqual(m["cumulative_buy_cost"], 1000.0, places=2)

    def test_baseline_boundary_excludes_pre_baseline_transactions(self):
        acc = "peak_boundary"
        self._account(acc)
        with db_mod.get_db() as conn:
            conn.execute('''
                CREATE TABLE IF NOT EXISTS holding_ledger_baselines (
                    account_id TEXT NOT NULL,
                    ts_code TEXT NOT NULL,
                    baseline_quantity INTEGER NOT NULL,
                    baseline_total_cost REAL NOT NULL,
                    baseline_date TEXT,
                    PRIMARY KEY (account_id, ts_code)
                )
            ''')
            conn.execute(
                "INSERT INTO holding_ledger_baselines (account_id, ts_code, baseline_quantity, baseline_total_cost, baseline_date) "
                "VALUES (?, ?, 1000, 10000.0, '2025-01-31')",
                (acc, "000001.SZ"),
            )
            conn.commit()
        # Pre-baseline BUY must be skipped to avoid double-counting; post-baseline BUY counts.
        self._insert_tx(acc, "000001.SZ", "BUY", 1000, 10000.0, "2025-01-10")
        self._insert_tx(acc, "000001.SZ", "BUY", 100, 1000.0, "2025-02-10")
        self._set_holding(acc, "000001.SZ", 1100, 10.0, 11000.0)

        m = self._metrics(acc, ["000001.SZ"])["000001.SZ"]
        self.assertAlmostEqual(m["peak_invested_cost"], 11000.0, places=2)
        self.assertAlmostEqual(m["cumulative_buy_cost"], 11000.0, places=2)

    def test_stock_cost_baseline_snapshot_boundary(self):
        acc = "peak_snap"
        self._account(acc)
        with db_mod.get_db() as conn:
            conn.execute(
                "INSERT INTO stock_cost_baselines (account_id, ts_code, baseline_qty, baseline_cost, snapshot_as_of, updated_at) "
                "VALUES (?, ?, 1000, 10000.0, '2025-01-31', '2025-01-31')",
                (acc, "000001.SZ"),
            )
            conn.commit()
        self._insert_tx(acc, "000001.SZ", "BUY", 1000, 10000.0, "2025-01-10")
        self._insert_tx(acc, "000001.SZ", "BUY", 100, 1000.0, "2025-02-10")
        self._set_holding(acc, "000001.SZ", 1100, 10.0, 11000.0)

        m = self._metrics(acc, ["000001.SZ"])["000001.SZ"]
        self.assertAlmostEqual(m["peak_invested_cost"], 11000.0, places=2)
        self.assertAlmostEqual(m["cumulative_buy_cost"], 11000.0, places=2)

    def test_split_to_zero_resets_cycle(self):
        acc = "peak_split"
        self._account(acc)
        self._insert_tx(acc, "000001.SZ", "BUY", 1000, 10000.0, "2025-01-02")
        self._insert_tx(acc, "000001.SZ", "SPLIT", -1000, 0.0, "2025-01-05")
        self._insert_tx(acc, "000001.SZ", "BUY", 100, 500.0, "2025-01-06")
        self._set_holding(acc, "000001.SZ", 100, 5.0, 500.0)

        m = self._metrics(acc, ["000001.SZ"])["000001.SZ"]
        self.assertAlmostEqual(m["peak_invested_cost"], 500.0, places=2)
        self.assertAlmostEqual(m["cumulative_buy_cost"], 500.0, places=2)

    def test_price_unavailable_uses_peak_denominator_for_excel_holdings(self):
        import csv
        acc = "peak_noprice"
        self._account(acc)
        with db_mod.get_db() as conn:
            conn.execute(
                "INSERT INTO transactions (account_id, ts_code, name, trans_type, price, amount, total_amt, fee, stamp_tax, date, created_at) "
                "VALUES (?, '000001.SZ', '平安银行', 'BUY', 10.0, 100, 1000.0, 0.0, 0.0, '2025-01-02', '2025-01-02')",
                (acc,),
            )
            conn.commit()
        upload_dir = os.path.join(self._tmpdir.name, "uploads")
        acc_dir = os.path.join(upload_dir, "holdings", acc)
        os.makedirs(acc_dir, exist_ok=True)
        csv_path = os.path.join(acc_dir, "holdings_000001.csv")
        with open(csv_path, "w", newline="", encoding="utf-8-sig") as fh:
            writer = csv.writer(fh)
            writer.writerow(["证券代码", "证券名称", "证券数量", "成本价", "盈亏金额", "盈亏比例"])
            writer.writerow(["000001.SZ", "平安银行", "100", "10.0", "1000", "123.45"])
        fake_mkt = pd.DataFrame([{
            "ts_code": "000001.SZ", "name": "平安银行", "latest": 0.0, "pb": 1.0, "pe_ttm": 8.0,
            "tdx_l1": "银行", "tdx_l2": "股份制银行", "anchor_industry": "银行", "price_source": "legacy",
        }])
        from web.backend.api.analysis import analyze_holdings
        with patch("web.backend.api.analysis.UPLOAD_DIR", upload_dir), \
             patch("web.backend.api.analysis._load_market_data_from_db", return_value=fake_mkt), \
             patch("web.backend.api.analysis._get_scoring_config", return_value={
                 "anchors_by_industry": {"pb": {"default": 1.0}, "pe_ttm": {"default": 8.0}},
                 "positives": {},
             }):
            res = analyze_holdings(account_id=acc)
        row = [r for r in res["holdings"] if r["ts_code"] == "000001.SZ"][0]
        self.assertAlmostEqual(row["peak_invested_cost"], 1000.0, places=2)
        self.assertAlmostEqual(row["profit"], 1000.0, places=2)
        self.assertAlmostEqual(row["profit_pct"], 100.0, places=2)

    def test_missing_tables_returns_empty_dict(self):
        from web.backend.api.transactions import compute_account_holding_capital_metrics
        import sqlite3
        conn = sqlite3.connect(":memory:")
        try:
            self.assertEqual(compute_account_holding_capital_metrics(conn, "acc", ["000001.SZ"]), {})
            conn.execute("CREATE TABLE transactions (id INTEGER PRIMARY KEY, account_id TEXT, ts_code TEXT)")
            conn.commit()
            self.assertEqual(compute_account_holding_capital_metrics(conn, "acc", ["000001.SZ"]), {})
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
