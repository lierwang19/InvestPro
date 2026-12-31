# -*- coding: utf-8 -*-
"""
导入解析层回归测试：
1. 平安 CSV 的“红股派息”应按送股 + 现金分红拆成两笔
2. 华林 CSV 的“红利入账/配股缴款/股息红利差异扣税”应映射到正确交易语义
3. 截图导入二次去重应区分 new / maybe_duplicate / duplicate
"""

import os
import sqlite3
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from contextlib import contextmanager
from unittest.mock import patch

import pytest
from fastapi import HTTPException

from web.backend.api.import_flow import parse_hualin_csv, parse_pingan_csv
from web.backend.api.screenshot_import import (
    CheckDuplicateItem,
    CheckDuplicatesRequest,
    RetainedExclusionItem,
    _build_name_index,
    _check_duplicate,
    _match_stock,
    _normalize_stock_name,
    check_screenshot_duplicates,
)


def test_pingan_csv_bonus_issue_splits_into_split_and_dividend():
    content = """记账日期,业务摘要,资产账户,股东帐号,证券代码,证券名称,成交股数,成交价格,成交金额,利息金额,发生金额,资金余额,手续费,印花税,过户费等,财汇局交易征费,币种,港股汇率
2026-04-15,红股派息,acct,holder,600000,浦发银行,100,0,0,0,23.45,0,0,0,0,0,CNY,1
""".encode("utf-8")

    transactions, capital_flows, warnings, skipped = parse_pingan_csv(content)

    assert capital_flows == []
    assert warnings == []
    assert skipped == []
    assert len(transactions) == 2

    split_tx = next(tx for tx in transactions if tx["trans_type"] == "SPLIT")
    dividend_tx = next(tx for tx in transactions if tx["trans_type"] == "DIVIDEND")

    assert split_tx["ts_code"] == "600000.SH"
    assert split_tx["amount"] == 100
    assert split_tx["total_amt"] == 0.0

    assert dividend_tx["ts_code"] == "600000.SH"
    assert dividend_tx["amount"] == 0
    assert dividend_tx["total_amt"] == 23.45
    assert dividend_tx["remarks"] == "红股派息"


def test_hualin_csv_maps_dividend_rights_and_tax_correctly():
    content = """日    期,业务标志,证券代码,证券名称,价    格,发 生 数,发生金额,手 续 费,印 花 税,过 户 费,财汇局征费
2026-04-15,红利入账,600000,浦发银行,0,1200,36.00,0,0,0,0
2026-04-16,配股缴款,600000,浦发银行,8,100,-802.00,2,0,0,0
2026-04-17,股息红利差异扣税,600000,浦发银行,0,0,-3.60,0,0,0,0
""".encode("utf-8")

    transactions, capital_flows, warnings, skipped = parse_hualin_csv(content)

    assert capital_flows == []
    assert warnings == []
    assert skipped == []
    assert len(transactions) == 3

    dividend_tx = next(tx for tx in transactions if tx["trans_type"] == "DIVIDEND")
    rights_tx = next(tx for tx in transactions if tx["trans_type"] == "RIGHTS")
    tax_tx = next(tx for tx in transactions if tx["trans_type"] == "DIVIDEND_TAX")

    assert dividend_tx["amount"] == 0
    assert dividend_tx["price"] == 0.0
    assert dividend_tx["total_amt"] == 36.0

    assert rights_tx["amount"] == 100
    assert rights_tx["price"] == 8.0
    assert rights_tx["total_amt"] == 800.0
    assert rights_tx["fee"] == 2.0
    assert rights_tx["remarks"] == "配股缴款"

    assert tax_tx["amount"] == 0
    assert tax_tx["total_amt"] == 3.6
    assert tax_tx["remarks"] == "股息红利差异扣税"


def test_screenshot_duplicate_check_distinguishes_duplicate_levels():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    c = conn.cursor()
    c.execute(
        """
        CREATE TABLE transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            account_id TEXT NOT NULL,
            ts_code TEXT NOT NULL,
            trans_type TEXT NOT NULL,
            date TEXT NOT NULL,
            price REAL NOT NULL,
            amount INTEGER NOT NULL,
            remarks TEXT
        )
        """
    )
    c.execute(
        """
        INSERT INTO transactions (account_id, ts_code, trans_type, date, price, amount, remarks)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        ("acc1", "600000.SH", "BUY", "2026-04-15", 10.0, 100, "截图导入 10:31"),
    )
    conn.commit()

    assert _check_duplicate(conn, "acc1", "600000.SH", "BUY", "2026-04-15", 10.0, 100, "11:05") == "maybe_duplicate"
    assert _check_duplicate(conn, "acc1", "600000.SH", "BUY", "2026-04-15", 10.0, 100, "10:31") == "duplicate"
    assert _check_duplicate(conn, "acc1", "600000.SH", "BUY", "2026-04-15", 10.2, 100, "10:31") == "new"

    conn.close()


def test_fullwidth_stock_name_normalization_and_ts_code_dedup():
    assert _normalize_stock_name("深天马Ａ") == "深天马A"
    assert _normalize_stock_name("深天马 A") == "深天马A"
    assert _normalize_stock_name("深天马a") == "深天马A"
    assert _normalize_stock_name("ＳＴ 康美") == "ST康美"

    user_conn = sqlite3.connect(":memory:")
    user_conn.row_factory = sqlite3.Row
    user_conn.executescript(
        """
        CREATE TABLE stock_industry (ts_code TEXT, name TEXT, tdx_l1 TEXT);
        CREATE TABLE holdings (ts_code TEXT, name TEXT);
        CREATE TABLE transactions (ts_code TEXT, name TEXT);
        INSERT INTO stock_industry (ts_code, name, tdx_l1) VALUES
            ('000050.SZ', '深天马Ａ', '电子'),
            ('000050.SZ', '深天马A', '电子'),
            ('002466.SZ', '天齐锂业', '有色金属');
        INSERT INTO holdings (ts_code, name) VALUES
            ('000050.SZ', '深天马A');
        """
    )

    ref_conn = sqlite3.connect(":memory:")
    ref_conn.row_factory = sqlite3.Row
    ref_conn.executescript(
        """
        CREATE TABLE hk_stocks (ts_code TEXT, name TEXT);
        INSERT INTO hk_stocks (ts_code, name) VALUES
            ('09696.HK', '天齐锂业');
        """
    )

    @contextmanager
    def _fake_user_db():
        yield user_conn

    @contextmanager
    def _fake_ref_db():
        yield ref_conn

    with patch("web.backend.api.screenshot_import.get_db", _fake_user_db), patch(
        "web.backend.database.get_reference_db", _fake_ref_db
    ):
        name_index = _build_name_index()

    assert name_index is not None

    # Fullwidth DB name '深天马Ａ' + same-ts_code variant '深天马A' deduplicates cleanly -> matched
    ts_code, candidates, status = _match_stock("深天马A", name_index)
    assert status == "matched"
    assert ts_code == "000050.SZ"
    assert candidates is None

    # Fullwidth query also matches
    ts_code_fw, _, status_fw = _match_stock("深天马Ａ", name_index)
    assert status_fw == "matched"
    assert ts_code_fw == "000050.SZ"

    # Genuine A+H dual-listed stocks with different ts_codes remain ambiguous
    ts_code_ah, candidates_ah, status_ah = _match_stock("天齐锂业", name_index)
    assert status_ah == "ambiguous"
    assert ts_code_ah is None
    assert candidates_ah is not None
    assert {c["ts_code"] for c in candidates_ah} == {"002466.SZ", "09696.HK"}

    user_conn.close()
    ref_conn.close()


def test_check_screenshot_duplicates_rechecks_resolved_rows_and_builds_preview_duplicates():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            account_id TEXT NOT NULL,
            ts_code TEXT NOT NULL,
            trans_type TEXT NOT NULL,
            date TEXT NOT NULL,
            price REAL NOT NULL,
            amount INTEGER NOT NULL,
            total_amt REAL,
            share_basis INTEGER,
            remarks TEXT
        );
        CREATE TABLE capital_flows (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            account_id TEXT NOT NULL,
            flow_type TEXT NOT NULL,
            date TEXT NOT NULL,
            amount REAL NOT NULL
        );
        INSERT INTO transactions (id, account_id, ts_code, trans_type, date, price, amount, total_amt, share_basis, remarks)
        VALUES
            (101, 'acc1', '002466.SZ', 'BUY', '2026-04-15', 32.5, 200, 6500.0, NULL, '截图导入 10:15'),
            (102, 'acc1', '000050.SZ', 'DIVIDEND', '2026-04-16', 0.0, 0, 50.0, NULL, 'CSV导入');
        """
    )

    @contextmanager
    def _fake_db():
        yield conn

    req = CheckDuplicatesRequest(
        records=[
            # Resolved ambiguous row matching DB id=101 -> duplicate
            CheckDuplicateItem(
                row_index=0,
                trans_type="BUY",
                stock_name="天齐锂业",
                ts_code="002466.SZ",
                matched_name="天齐锂业",
                match_status="matched",
                ocr_quantity=200,
                api_price=32.5,
                api_amount=200,
                date="2026-04-15",
                time="10:15",
            ),
            # Resolved equity row matching DB id=102 with unknown basis -> pending_basis
            CheckDuplicateItem(
                row_index=1,
                trans_type="DIVIDEND",
                stock_name="深天马A",
                ts_code="000050.SZ",
                matched_name="深天马Ａ",
                match_status="matched",
                ocr_quantity=500,
                api_price=50.0,
                api_amount=1,
                date="2026-04-16",
                time="",
                share_basis=500,
            ),
            # New trade
            CheckDuplicateItem(
                row_index=2,
                trans_type="BUY",
                stock_name="天齐锂业",
                ts_code="002466.SZ",
                matched_name="天齐锂业",
                match_status="matched",
                ocr_quantity=100,
                api_price=33.0,
                api_amount=100,
                date="2026-04-17",
                time="11:00",
            ),
            # Still unmatched row -> unknown
            CheckDuplicateItem(
                row_index=3,
                trans_type="BUY",
                stock_name="未知股",
                ts_code=None,
                matched_name=None,
                match_status="unmatched",
                ocr_quantity=100,
                api_price=10.0,
                api_amount=100,
                date="2026-04-17",
                time="11:05",
            ),
        ]
    )

    with patch("web.backend.api.screenshot_import.get_db", _fake_db):
        resp = check_screenshot_duplicates("acc1", req)

    assert resp["status"] == "success"
    by_idx = {item["row_index"]: item for item in resp["data"]}

    assert by_idx[0]["duplicate_status"] == "duplicate"
    assert by_idx[0]["matched_db_id"] == 101
    assert by_idx[0]["batch_occurrence_index"] == 0
    assert by_idx[0]["batch_sig_hash"]

    assert by_idx[1]["duplicate_status"] == "pending_basis"
    assert by_idx[1]["matched_db_id"] == 102
    assert by_idx[1]["matched_db_basis_unknown"] is True

    assert by_idx[2]["duplicate_status"] == "new"
    assert by_idx[2]["matched_db_id"] is None

    assert by_idx[3]["duplicate_status"] == "unknown"

    assert len(resp["preview_duplicates"]) == 1
    assert resp["preview_duplicates"][0]["row_index"] == 0
    assert resp["preview_duplicates"][0]["ts_code"] == "002466.SZ"
    assert resp["preview_duplicates"][0]["matched_db_id"] == 101

    conn.close()


def test_check_screenshot_duplicates_respects_retained_exclusions_and_occurrence_quota():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            account_id TEXT NOT NULL,
            ts_code TEXT NOT NULL,
            trans_type TEXT NOT NULL,
            date TEXT NOT NULL,
            price REAL NOT NULL,
            amount INTEGER NOT NULL,
            total_amt REAL,
            share_basis INTEGER,
            remarks TEXT
        );
        CREATE TABLE capital_flows (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            account_id TEXT NOT NULL,
            flow_type TEXT NOT NULL,
            date TEXT NOT NULL,
            amount REAL NOT NULL
        );
        INSERT INTO transactions (id, account_id, ts_code, trans_type, date, price, amount, total_amt, share_basis, remarks)
        VALUES
            (201, 'acc1', '002466.SZ', 'BUY', '2026-04-15', 32.5, 200, 6500.0, NULL, '截图导入 10:15'),
            (202, 'acc1', '000001.SZ', 'SELL', '2026-04-15', 11.0, -100, 1100.0, NULL, '截图导入 14:30');
        INSERT INTO capital_flows (id, account_id, flow_type, date, amount)
        VALUES
            (301, 'acc1', 'DEPOSIT', '2026-04-15', 10000.0);
        """
    )

    @contextmanager
    def _fake_db():
        yield conn

    # Retained exclusions:
    # - row 0 (deleted duplicate BUY bound to DB id=201, occ=0)
    # - row 2 (unbound SELL exclusion without matched_db_id, should reserve DB id=202 via priority_tier=0)
    # - row 5 (completed/deleted DEPOSIT bound to CF id=301, occ=0)
    req = CheckDuplicatesRequest(
        records=[
            CheckDuplicateItem(
                row_index=1,
                trans_type="BUY",
                stock_name="天齐锂业",
                ts_code="002466.SZ",
                matched_name="天齐锂业",
                match_status="matched",
                ocr_quantity=200,
                api_price=32.5,
                api_amount=200,
                date="2026-04-15",
                time="10:15",
            ),
            CheckDuplicateItem(
                row_index=3,
                trans_type="SELL",
                stock_name="平安银行",
                ts_code="000001.SZ",
                matched_name="平安银行",
                match_status="matched",
                ocr_quantity=100,
                api_price=11.0,
                api_amount=-100,
                date="2026-04-15",
                time="14:30",
            ),
            CheckDuplicateItem(
                row_index=6,
                trans_type="DEPOSIT",
                stock_name="银行转证券",
                ts_code="",
                matched_name="银行转证券",
                match_status="matched",
                ocr_quantity=0,
                api_price=10000.0,
                api_amount=1,
                date="2026-04-15",
                time="",
            ),
        ],
        retained_exclusions=[
            RetainedExclusionItem(
                row_index=0,
                ts_code="002466.SZ",
                name="天齐锂业",
                trans_type="BUY",
                price=32.5,
                amount=200,
                date="2026-04-15",
                time="10:15",
                batch_occurrence_index=0,
                matched_db_id=201,
            ),
            RetainedExclusionItem(
                row_index=2,
                ts_code="000001.SZ",
                name="平安银行",
                trans_type="SELL",
                price=11.0,
                amount=-100,
                date="2026-04-15",
                time="14:30",
                batch_occurrence_index=0,
                matched_db_id=None,
            ),
            RetainedExclusionItem(
                row_index=5,
                ts_code="",
                name="银行转证券",
                trans_type="DEPOSIT",
                price=10000.0,
                amount=1,
                date="2026-04-15",
                time="",
                batch_occurrence_index=0,
                matched_db_id=301,
            ),
        ],
    )

    with patch("web.backend.api.screenshot_import.get_db", _fake_db):
        resp = check_screenshot_duplicates("acc1", req)

    by_idx = {item["row_index"]: item for item in resp["data"]}

    # Row 1 must NOT reclaim DB id=201 and must get batch_occurrence_index=1
    assert by_idx[1]["duplicate_status"] == "new"
    assert by_idx[1]["matched_db_id"] is None
    assert by_idx[1]["batch_occurrence_index"] == 1

    # Row 3 must NOT reclaim DB id=202 (reserved by unbound exclusion) and must get batch_occurrence_index=1
    assert by_idx[3]["duplicate_status"] == "new"
    assert by_idx[3]["matched_db_id"] is None
    assert by_idx[3]["batch_occurrence_index"] == 1

    # Row 6 must NOT reclaim CF id=301 and must get batch_occurrence_index=1
    assert by_idx[6]["duplicate_status"] == "new"
    assert by_idx[6]["matched_db_id"] is None
    assert by_idx[6]["batch_occurrence_index"] == 1
    assert resp["preview_duplicates"] == []

    conn.close()


def test_check_screenshot_duplicates_rejects_invalid_input():
    # Duplicate row_index -> 400
    dup_req = CheckDuplicatesRequest(
        records=[
            CheckDuplicateItem(row_index=0, trans_type="BUY", api_price=10.0, api_amount=100, date="2026-04-15"),
            CheckDuplicateItem(row_index=0, trans_type="BUY", api_price=10.0, api_amount=100, date="2026-04-15"),
        ]
    )
    with pytest.raises(HTTPException) as exc_dup:
        check_screenshot_duplicates("acc1", dup_req)
    assert exc_dup.value.status_code == 400

    # Non-finite api_price -> 400
    nan_req = CheckDuplicatesRequest(
        records=[
            CheckDuplicateItem(row_index=0, trans_type="BUY", api_price=float("nan"), api_amount=100, date="2026-04-15"),
        ]
    )
    with pytest.raises(HTTPException) as exc_nan:
        check_screenshot_duplicates("acc1", nan_req)
    assert exc_nan.value.status_code == 400

    # Non-finite retained_exclusions.price -> 400
    inf_ex_req = CheckDuplicatesRequest(
        records=[],
        retained_exclusions=[
            RetainedExclusionItem(row_index=0, trans_type="BUY", price=float("inf"), amount=100, date="2026-04-15"),
        ],
    )
    with pytest.raises(HTTPException) as exc_inf:
        check_screenshot_duplicates("acc1", inf_ex_req)
    assert exc_inf.value.status_code == 400
