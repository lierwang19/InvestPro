# -*- coding: utf-8 -*-
"""Tests for industry valuation aggregation and percentile calculation."""
import unittest
import pandas as pd

from web.backend.services import industry_valuation as iv


class TestIndustryValuation(unittest.TestCase):
    def test_compute_window_stats_percentiles(self):
        # 1..100 均匀序列，当前值 20 -> P20 ≈ 20.8, P50 = 50.5, P80 ≈ 80.2, pct = 20%
        s = pd.Series(list(range(1, 100)) + [20], dtype=float)
        cur, p0, p10, p20, p50, p80, pct = iv._compute_window_stats(s)
        self.assertEqual(cur, 20.0)
        self.assertEqual(p0, 1.0)
        self.assertLess(p0, p10)
        self.assertLess(p10, p20)
        self.assertAlmostEqual(p50, 50.0, delta=1.0)
        self.assertLess(p20, p50)
        self.assertLess(p50, p80)
        self.assertGreaterEqual(pct, 19.0)
        self.assertLessEqual(pct, 22.0)

    def test_aggregate_chunk_ignores_non_positive_values(self):
        df = pd.DataFrame(
            [
                {"ts_code": "000001.SZ", "trade_date": "2026-11-24", "pb": 0.5, "pe_ttm": 5.0},
                {"ts_code": "000002.SZ", "trade_date": "2026-11-24", "pb": 0.7, "pe_ttm": -3.0},
                {"ts_code": "000003.SZ", "trade_date": "2026-11-24", "pb": -1.0, "pe_ttm": 9.0},
            ]
        )
        ind = pd.DataFrame(
            [
                {"ts_code": "000001.SZ", "l1": "银行", "l2": "全国性银行"},
                {"ts_code": "000002.SZ", "l1": "银行", "l2": "全国性银行"},
                {"ts_code": "000003.SZ", "l1": "银行", "l2": "全国性银行"},
            ]
        )
        parts = iv._aggregate_chunk(df, ind, {"全国性银行": "银行"})
        self.assertEqual(len(parts), 2)
        l2 = [p for p in parts if p["level"].iloc[0] == "l2"][0]
        # PB 有效值 [0.5, 0.7] -> median=0.6, count=2
        self.assertAlmostEqual(float(l2["pb_median"].iloc[0]), 0.6, places=4)
        self.assertEqual(int(l2["pb_count"].iloc[0]), 2)
        # PE 有效值 [5.0, 9.0] -> median=7.0, count=2
        self.assertAlmostEqual(float(l2["pe_median"].iloc[0]), 7.0, places=4)
        self.assertEqual(int(l2["pe_count"].iloc[0]), 2)

    def test_build_tdx_financial_panel_ttm_and_statutory_date(self):
        fin_df = pd.DataFrame(
            [
                {"ts_code": "600036.SH", "period_end": "2010-03-31", "announce_date": None, "bvps": 5.0, "parent_profit": 100.0, "report_shares": 100.0},
                {"ts_code": "600036.SH", "period_end": "2010-12-31", "announce_date": "2011-03-30", "bvps": 6.0, "parent_profit": 400.0, "report_shares": 100.0},
                {"ts_code": "600036.SH", "period_end": "2011-03-31", "announce_date": None, "bvps": 6.5, "parent_profit": 150.0, "report_shares": 100.0},
            ]
        )
        panel = iv._build_tdx_financial_panel(fin_df)
        row_q1 = panel[panel["eff_dt"] == pd.Timestamp("2011-04-30")].iloc[0]
        # TTM = 150 + 400 - 100 = 450; eps_ttm = 450 / 100 = 4.5
        self.assertAlmostEqual(float(row_q1["bvps"]), 6.5, places=4)
        self.assertAlmostEqual(float(row_q1["eps_ttm"]), 4.5, places=4)

    def test_ttm_blocks_lookahead_when_q1_precedes_annual_report(self):
        # 一季报 2011-04-20 披露，上年年报 2011-04-28 才披露 -> 2011-04-20 时不能提前用年报算 TTM
        fin_df = pd.DataFrame(
            [
                {"ts_code": "600000.SH", "period_end": "2010-03-31", "announce_date": "2010-04-25", "bvps": 5.0, "parent_profit": 100.0, "report_shares": 100.0},
                {"ts_code": "600000.SH", "period_end": "2010-12-31", "announce_date": "2011-04-28", "bvps": 6.0, "parent_profit": 400.0, "report_shares": 100.0},
                {"ts_code": "600000.SH", "period_end": "2011-03-31", "announce_date": "2011-04-20", "bvps": 6.2, "parent_profit": 120.0, "report_shares": 100.0},
            ]
        )
        panel = iv._build_tdx_financial_panel(fin_df)
        row_q1 = panel[panel["eff_dt"] == pd.Timestamp("2011-04-20")].iloc[0]
        self.assertTrue(pd.isna(row_q1["eps_ttm"]))
        # 2011-04-28 年报后披露时：不得倒退回 2010 年报 BVPS(6.0)，应保持一季报 BVPS(6.2) 并解锁一季报 TTM(420/100=4.2)
        row_ar_late = panel[panel["eff_dt"] == pd.Timestamp("2011-04-28")].iloc[0]
        self.assertAlmostEqual(float(row_ar_late["bvps"]), 6.2, places=4)
        self.assertAlmostEqual(float(row_ar_late["eps_ttm"]), 4.2, places=4)

    def test_invalid_new_financial_row_terminates_stale_positive_values(self):
        # 2010 年报正净资产正盈利，2011 一季报转为负净资产且亏损 -> 必须保留 NaN 行以终止旧正值
        fin_df = pd.DataFrame(
            [
                {"ts_code": "600001.SH", "period_end": "2010-12-31", "announce_date": "2011-03-20", "bvps": 5.0, "parent_profit": 200.0, "report_shares": 100.0},
                {"ts_code": "600001.SH", "period_end": "2011-03-31", "announce_date": "2011-04-20", "bvps": -1.0, "parent_profit": -50.0, "report_shares": 100.0},
            ]
        )
        panel = iv._build_tdx_financial_panel(fin_df)
        self.assertEqual(len(panel), 2)
        last = panel.iloc[-1]
        self.assertTrue(pd.isna(last["bvps"]))
        self.assertTrue(pd.isna(last["eps_ttm"]))

    def test_window_stats_returns_none_current_when_latest_day_missing(self):
        s = pd.Series([1.0, 2.0, 3.0, None], dtype=float)
        cur, p0, p10, p20, p50, p80, pct = iv._compute_window_stats(s)
        self.assertIsNone(cur)
        self.assertIsNone(pct)
        self.assertEqual(p0, 1.0)
        self.assertEqual(p50, 2.0)

    def test_portable_bound_market_db_token_works_without_linux_fd(self):
        import os
        import sqlite3
        import tempfile
        from unittest.mock import patch
        from web.backend import database as db_mod

        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.realpath(os.path.join(tmp, "market.db"))
            with sqlite3.connect(db_path) as rw:
                rw.execute("CREATE TABLE t (x INTEGER)")
                rw.execute("INSERT INTO t VALUES (1)")
                rw.commit()

            with patch.object(db_mod, "_extract_sqlite_conn_fd", return_value=None):
                conn = db_mod.open_and_bind_readonly_sqlite(db_path, timeout=5)
                try:
                    tok1 = db_mod.verify_bound_market_db_connection(conn, db_path=db_path)
                    self.assertIsNotNone(tok1)
                    # Mutating the underlying file invalidates the bound token.
                    with sqlite3.connect(db_path) as rw2:
                        rw2.execute("INSERT INTO t VALUES (2)")
                        rw2.commit()
                    tok2 = db_mod.verify_bound_market_db_connection(conn, db_path=db_path)
                    self.assertIsNone(tok2)
                finally:
                    db_mod.unbind_market_db_token(conn)
                    conn.close()

    def test_portable_bound_db_rejects_replacement_race_and_none_fd(self):
        import os
        import sqlite3
        import tempfile
        from unittest.mock import patch
        from web.backend import database as db_mod

        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.realpath(os.path.join(tmp, "market.db"))
            replacement_path = os.path.realpath(os.path.join(tmp, "replacement.db"))
            for p, val in ((db_path, 1), (replacement_path, 99)):
                with sqlite3.connect(p) as rw:
                    rw.execute("CREATE TABLE t (x INTEGER)")
                    rw.execute("INSERT INTO t VALUES (?)", (val,))
                    rw.commit()

            def racing_connect(db_uri, uri=True, **kwargs):
                conn = sqlite3.connect(db_uri, uri=uri, timeout=kwargs.get("timeout", 5))
                # Simulate replacing db_path after open() returns the old inode fd.
                os.replace(replacement_path, db_path)
                return conn

            with patch.object(db_mod, "_extract_sqlite_conn_fd", return_value=None):
                conn = db_mod.open_and_bind_readonly_sqlite(db_path, timeout=5, connect_fn=racing_connect)
                try:
                    self.assertIsNone(db_mod.get_bound_market_db_entry(conn))
                    self.assertIsNone(db_mod.verify_bound_market_db_connection(conn, db_path=db_path))
                finally:
                    db_mod.unbind_market_db_token(conn)
                    conn.close()

            # Explicit bound_fd=None must fail closed during verification.
            with patch.object(db_mod, "_extract_sqlite_conn_fd", return_value=None):
                conn2 = sqlite3.connect(db_path)
                try:
                    tok = db_mod.market_db_file_token(db_path)
                    db_mod.bind_market_db_token_value(conn2, tok, bound_fd=None)
                    self.assertIsNone(db_mod.verify_bound_market_db_connection(conn2, db_path=db_path))
                finally:
                    db_mod.unbind_market_db_token(conn2)
                    conn2.close()

    def test_historical_source_digests_exact_detect_same_sum_and_announce_date(self):
        import sqlite3
        conn = sqlite3.connect(":memory:")
        conn.executescript(
            """
            CREATE TABLE daily_valuation (ts_code TEXT, trade_date TEXT, pb REAL, pe_ttm REAL);
            CREATE TABLE market_valuation (ts_code TEXT, trade_date TEXT, pb REAL, pe_ttm REAL, pb_status TEXT, pe_status TEXT);
            CREATE TABLE tdx_financial_history (ts_code TEXT, period_end TEXT, announce_date TEXT, bvps REAL, parent_profit REAL, report_shares REAL);
            CREATE TABLE market_raw_daily (ts_code TEXT, trade_date TEXT, close REAL);
            INSERT INTO daily_valuation VALUES ('000001.SZ', '2026-10-20', 1.0, 10.0);
            INSERT INTO daily_valuation VALUES ('000002.SZ', '2026-10-20', 2.0, 20.0);
            INSERT INTO market_valuation VALUES ('000001.SZ', '2026-11-01', 1.0, 10.0, 'verified', 'verified');
            INSERT INTO market_valuation VALUES ('000002.SZ', '2026-11-01', 2.0, 20.0, 'verified', 'verified');
            INSERT INTO tdx_financial_history VALUES ('000001.SZ', '2026-09-30', '2026-10-25', 10.0, 100.0, 10.0);
            INSERT INTO market_raw_daily VALUES ('000001.SZ', '2014-12-30', 5.0);
            INSERT INTO market_raw_daily VALUES ('000002.SZ', '2014-12-30', 7.0);
            """
        )
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        base = iv._compute_historical_source_digests(conn, tables, "2026-11-02")

        # Same-sum correction (1.0, 2.0) -> (1.5, 1.5) in daily_valuation must change digest.
        conn.execute("UPDATE daily_valuation SET pb = 1.5 WHERE trade_date = '2026-10-20'")
        after_dv = iv._compute_historical_source_digests(conn, tables, "2026-11-02")
        self.assertNotEqual(after_dv["daily_valuation"], base["daily_valuation"])

        # Same-sum cross-stock swap in market_valuation must change digest.
        conn.execute("UPDATE market_valuation SET pb = 2.0 WHERE ts_code = '000001.SZ'")
        conn.execute("UPDATE market_valuation SET pb = 1.0 WHERE ts_code = '000002.SZ'")
        after_mv = iv._compute_historical_source_digests(conn, tables, "2026-11-02")
        self.assertNotEqual(after_mv["market_valuation"], base["market_valuation"])

        # announce_date mutation in tdx_financial_history must change digest.
        conn.execute("UPDATE tdx_financial_history SET announce_date = '2026-10-26' WHERE ts_code = '000001.SZ'")
        after_fin = iv._compute_historical_source_digests(conn, tables, "2026-11-02")
        self.assertNotEqual(after_fin["tdx_financial_history"], base["tdx_financial_history"])

        # Same-sum swap in market_raw_daily <= 2014-12-31 must change digest.
        conn.execute("UPDATE market_raw_daily SET close = 6.0 WHERE ts_code IN ('000001.SZ', '000002.SZ')")
        after_raw = iv._compute_historical_source_digests(conn, tables, "2026-11-02")
        self.assertNotEqual(after_raw["market_raw_daily"], base["market_raw_daily"])
        conn.close()

    def test_background_refresh_burst_spawns_single_thread(self):
        import threading
        from unittest.mock import patch

        started = threading.Event()
        release = threading.Event()
        barrier = threading.Barrier(5)
        call_count = 0
        count_lock = threading.Lock()
        results = []

        def fake_rebuild(**_kwargs):
            nonlocal call_count
            with count_lock:
                call_count += 1
            started.set()
            release.wait(timeout=5.0)
            return {"asof_date": "2026-12-22", "elapsed_sec": 0.01}

        prev_err_ts = iv._BG_REFRESH_LAST_ERROR_TS
        iv._BG_REFRESH_LAST_ERROR_TS = 0.0
        with patch.object(iv, "rebuild_industry_valuation", side_effect=fake_rebuild):
            def caller():
                barrier.wait(timeout=5.0)
                results.append(iv.trigger_background_industry_valuation_refresh())

            threads = [threading.Thread(target=caller) for _ in range(5)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=5.0)
            try:
                self.assertEqual(results, [True] * 5)
                self.assertTrue(iv.is_industry_valuation_refreshing())
                self.assertTrue(started.wait(timeout=5.0))
                self.assertEqual(call_count, 1)
            finally:
                release.set()
                # Wait briefly for daemon job to clear _BG_REFRESH_PENDING.
                deadline = threading.Event()
                for _ in range(50):
                    if not iv.is_industry_valuation_refreshing():
                        break
                    deadline.wait(0.02)
                iv._BG_REFRESH_LAST_ERROR_TS = prev_err_ts
            self.assertFalse(iv.is_industry_valuation_refreshing())
            self.assertEqual(call_count, 1)

    def test_compute_historical_source_digests_detects_mutation_and_reuses_static(self):
        import sqlite3
        conn = sqlite3.connect(":memory:")
        conn.executescript(
            """
            CREATE TABLE daily_valuation (ts_code TEXT, trade_date TEXT, pb REAL, pe_ttm REAL);
            CREATE TABLE market_valuation (ts_code TEXT, trade_date TEXT, pb REAL, pe_ttm REAL, pb_status TEXT, pe_status TEXT);
            CREATE TABLE tdx_financial_history (ts_code TEXT, period_end TEXT, announce_date TEXT, bvps REAL, parent_profit REAL, report_shares REAL);
            CREATE TABLE market_raw_daily (ts_code TEXT, trade_date TEXT, close REAL);
            CREATE TABLE imports (source TEXT, source_key TEXT, sha256 TEXT);
            CREATE TABLE market_publications (source TEXT, as_of TEXT, published_at TEXT, receipt TEXT);
            CREATE TABLE market_metadata (key TEXT, value TEXT);
            INSERT INTO daily_valuation VALUES ('000001.SZ', '2026-10-20', 1.2, 8.0);
            INSERT INTO market_valuation VALUES ('000001.SZ', '2026-11-01', 1.3, 9.0, 'verified', 'verified');
            INSERT INTO tdx_financial_history VALUES ('000001.SZ', '2026-09-30', '2026-10-25', 10.0, 100.0, 10.0);
            INSERT INTO market_raw_daily VALUES ('000001.SZ', '2014-12-30', 5.0);
            INSERT INTO imports VALUES ('financial', '20260930', 'abc');
            INSERT INTO market_publications VALUES ('official', '2026-11-01', '2026-11-01T17:00:00', '{}');
            INSERT INTO market_metadata VALUES ('financial_receipt', '{}');
            """
        )
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        d1 = iv._compute_historical_source_digests(conn, tables, "2026-11-02")
        self.assertIsNotNone(iv._normalize_digest(d1))

        # Reusing d1 for a later cutoff keeps static table hashes identical while refreshing mv/pub hashes.
        conn.execute("INSERT INTO market_valuation VALUES ('000001.SZ', '2026-11-02', 1.4, 9.5, 'verified', 'verified')")
        d2 = iv._compute_historical_source_digests(conn, tables, "2026-11-03", reuse_from=d1)
        self.assertEqual(d2["daily_valuation"], d1["daily_valuation"])
        self.assertEqual(d2["tdx_financial_history"], d1["tdx_financial_history"])
        self.assertEqual(d2["market_raw_daily"], d1["market_raw_daily"])
        self.assertEqual(d2["imports"], d1["imports"])
        self.assertNotEqual(d2["market_valuation"], d1["market_valuation"])

        # Historical mutation in daily_valuation changes its digest.
        conn.execute("UPDATE daily_valuation SET pb = 1.5 WHERE ts_code = '000001.SZ'")
        d3 = iv._compute_historical_source_digests(conn, tables, "2026-11-02")
        self.assertNotEqual(d3["daily_valuation"], d1["daily_valuation"])
        conn.close()

    def test_summary_exposes_live_refreshing_state_without_caching_it(self):
        from unittest.mock import patch

        fake_result = {
            "level": "l2",
            "window_years": 5,
            "asof_date": "2026-12-22",
            "expected_asof_date": "2026-12-22",
            "asof_stale": False,
            "stale_reason": None,
            "source_stamp": "abc",
            "asof_missing": False,
            "pb_available_count": 0,
            "pe_available_count": 0,
            "available_factors": [],
            "updated_at": "",
            "pb_anchor_default": 1.0,
            "pe_anchor_default": 8.0,
            "config_hash": "",
            "items": [],
        }
        slot = ("l2", 5)
        with patch.object(iv, "_SUMMARY_CACHE", {slot: {"key": ("k",), "value": dict(fake_result)}}), \
             patch.object(iv, "_db_write_sig", return_value=None), \
             patch.object(iv, "_stat_sig", return_value=None), \
             patch.object(iv, "sh_date_str", return_value="2026-12-23"), \
             patch("web.backend.services.production_market.as_of_day", return_value="2026-12-22"), \
             patch("web.backend.services.production_market.cache_token", return_value=("tok",)):
            # Inject matching cache key
            iv._SUMMARY_CACHE[slot]["key"] = (None, None, None, None, "2026-12-23", "2026-12-22", ("tok",))
            iv._REBUILD_LOCK.acquire()
            try:
                out_busy = iv.get_industry_valuation_summary(level="l2", window_years=5)
                self.assertTrue(out_busy["refreshing"])
            finally:
                iv._REBUILD_LOCK.release()
            out_idle = iv.get_industry_valuation_summary(level="l2", window_years=5)
            self.assertFalse(out_idle["refreshing"])

    def test_active_industry_signature_ignores_version_rename_when_sha_matches(self):
        import json
        import sqlite3
        import tempfile
        from pathlib import Path
        from operations import data_center_worker as worker

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            r1 = root / "data" / "industry_releases" / "v1"
            r2 = root / "data" / "industry_releases" / "v2"
            r1.mkdir(parents=True)
            r2.mkdir(parents=True)
            csv_bytes = b"ts_code,name,tdx_l1,tdx_l2\n000001.SZ,Test,Bank,National\n"
            (r1 / "stock_industry_base.csv").write_bytes(csv_bytes)
            (r2 / "stock_industry_base.csv").write_bytes(csv_bytes)
            udb = root / "data" / "user_data.db"
            with sqlite3.connect(udb) as conn:
                conn.execute("CREATE TABLE system_settings (key TEXT PRIMARY KEY, value TEXT)")
                conn.execute(
                    "INSERT INTO system_settings VALUES ('industry_sync_version', ?)",
                    (json.dumps({"version": "v1", "csv_rel": "industry_releases/v1/stock_industry_base.csv"}),),
                )
                conn.commit()
            sig1 = worker._active_industry_signature(root)
            with sqlite3.connect(udb) as conn:
                conn.execute(
                    "UPDATE system_settings SET value = ? WHERE key = 'industry_sync_version'",
                    (json.dumps({"version": "v2", "csv_rel": "industry_releases/v2/stock_industry_base.csv"}),),
                )
                conn.commit()
            sig2 = worker._active_industry_signature(root)
            self.assertEqual(sig1, sig2)
            self.assertEqual(sig1[0], "sha256")


if __name__ == "__main__":
    unittest.main()
