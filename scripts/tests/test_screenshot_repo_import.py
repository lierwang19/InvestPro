# -*- coding: utf-8 -*-
"""
同花顺 App「逆回购记录」截图导入全链路回归测试：
1. 识别判定、真实 OCR 样本解析、月度汇总/噪声行过滤、拆分/合并行容错
2. 全部 18 个沪深品种及代码/别名映射与费用/利息/状态数学核验
3. .SH/.SZ 后缀兼容去重、OPEN -> CLOSED 就地结清、同日多笔 slot 匹配与幂等 trade_no
4. import_screenshot 现金余额变动与 _rebuild_holdings 一致性及缓存失效
5. check_screenshot_duplicates 交互式重查、retained_exclusions、非有限值 400 校验与 parse_screenshot 端到端
"""

import asyncio
from contextlib import contextmanager
from datetime import datetime
import io
import os
import sqlite3
import sys
import tempfile
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

import pytest
from fastapi import HTTPException, UploadFile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from web.backend import database as db_mod
from web.backend.api import accounts_db as accounts_db_mod
from web.backend.api import assets as assets_mod
from web.backend.api import screenshot_import as ss_mod
from web.backend.api.import_flow import _rebuild_holdings
from web.backend.api.screenshot_import import (
    CheckDuplicateItem,
    CheckDuplicatesRequest,
    ImportRequest,
    ImportTransaction,
    RetainedExclusionItem,
    _REPO_VARIETY_SPECS,
    _build_repo_trade_no,
    _compute_repo_fields,
    _is_repo_screenshot,
    _parse_repo_lines,
    _resolve_repo_variety,
    _run_preview_duplicate_check,
    _solve_repo_db_matching,
    check_screenshot_duplicates,
    import_screenshot,
    parse_screenshot,
)

SH_TZ = ZoneInfo("Asia/Shanghai")

REAL_OCR_SAMPLE = [
    "同花顺App",
    "逆回购记录",
    "品种 可用/可取 本金/利率 到期收益",
    "2026年12月 +128.08",
    "2026年11月 +281.62",
    "四",
    "深市1天期 2026-11-30 263000.00",
    "7.93",
    "2026-11-27 2026-12-01 1.465%",
    "深市1天期 2026-11-27 246000.00",
    "25.54",
    "2026-11-26 2026-11-30 1.385%",
]


@pytest.fixture
def isolated_repo_db():
    tmpdir = tempfile.TemporaryDirectory()
    user_db = os.path.join(tmpdir.name, "user_data.db")
    ref_db = os.path.join(tmpdir.name, "reference_data.db")
    orig_db = db_mod.DB_PATH
    orig_user = db_mod.USER_DB_PATH
    orig_ref = db_mod.REFERENCE_DB_PATH
    db_mod.DB_PATH = user_db
    db_mod.USER_DB_PATH = user_db
    db_mod.REFERENCE_DB_PATH = ref_db
    db_mod.init_db()
    with db_mod.get_db() as conn:
        conn.execute(
            "INSERT INTO accounts (id, name, broker_id, cash_balance, created_at) "
            "VALUES ('A-01', '华林A-01', NULL, 500000.0, '2026-01-01 00:00:00')"
        )
        conn.execute(
            "INSERT INTO capital_flows (account_id, flow_type, amount, date, remarks, reserve_cash_delta, created_at) "
            "VALUES ('A-01', 'DEPOSIT', 500000.0, '2026-01-01', '初始入金', 0.0, '2026-01-01 00:00:00')"
        )
        conn.execute(
            "INSERT OR REPLACE INTO asset_history_cache (account_id, days, state_key, payload_json, updated_at) "
            "VALUES ('A-01', 365, 'k1', '{}', '2026-11-28 00:00:00')"
        )
        conn.commit()
    try:
        yield user_db
    finally:
        db_mod.DB_PATH = orig_db
        db_mod.USER_DB_PATH = orig_user
        db_mod.REFERENCE_DB_PATH = orig_ref
        tmpdir.cleanup()


def test_is_repo_screenshot_detection():
    assert _is_repo_screenshot(REAL_OCR_SAMPLE) is True
    # 裁剪掉表头的正文兜底
    assert _is_repo_screenshot([
        "深市1天期 2026-11-27 246000.00",
        "25.54",
        "2026-11-26 2026-11-30 1.385%",
    ]) is True
    # 普通股票交易截图不能误判为逆回购
    assert _is_repo_screenshot([
        "2026-06操作",
        "买入-平安银行 11.200 1120.00",
        "买 06-15 10:25 100 5.00",
        "银行转证券 10000.00",
        "转 06-14 09:00 1",
    ]) is False


def test_all_18_varieties_and_aliases():
    assert len(_REPO_VARIETY_SPECS) == 18
    for market_cn, days, ts_code, name, fee_rate in _REPO_VARIETY_SPECS:
        label = f"{market_cn}{days}天期"
        for query in (label, f"{market_cn}{days}天", ts_code, ts_code.split(".")[0], name):
            spec = _resolve_repo_variety(query)
            assert spec is not None, f"Failed to resolve {query}"
            assert spec["ts_code"] == ts_code
            assert spec["name"] == name
            assert abs(spec["fee_rate"] - fee_rate) < 1e-12
    # 额外常见别名 / 历史后缀错配
    assert _resolve_repo_variety("R-001")["ts_code"] == "131810.SZ"
    assert _resolve_repo_variety("Ｒ-001")["ts_code"] == "131810.SZ"
    assert _resolve_repo_variety("131810.SH")["ts_code"] == "131810.SZ"
    assert _resolve_repo_variety("GC001")["ts_code"] == "204001.SH"
    assert _resolve_repo_variety("204001")["ts_code"] == "204001.SH"
    assert _resolve_repo_variety("600000.SH") is None


def test_parse_real_ocr_sample_math_and_skip_summaries():
    records = _parse_repo_lines(REAL_OCR_SAMPLE, today_sh="2026-12-10")
    assert len(records) == 2

    r0 = records[0]
    assert r0["trans_type"] == "REPO"
    assert r0["ts_code"] == "131810.SZ"
    assert r0["matched_name"] == "Ｒ-001"
    assert r0["repo_variety"] == "深市1天期"
    assert r0["repo_buy_date"] == "2026-11-27"
    assert r0["repo_return_date"] == "2026-11-30"
    assert r0["repo_principal"] == 263000.0
    assert r0["ocr_quantity"] == 2630
    assert r0["repo_rate"] == 1.465
    assert r0["repo_buy_fee"] == 2.63
    assert r0["repo_net_profit"] == 7.93
    assert r0["repo_gross_interest"] == 10.56
    assert r0["repo_return_amount"] == 263010.56
    assert r0["repo_status"] == "CLOSED"

    c0 = _compute_repo_fields("131810.SZ", 263000.0, 1.465, "2026-11-27", "2026-11-30", 7.93, today_sh="2026-12-10")
    assert c0["buy_fund"] == -263002.63
    assert c0["db_return_date"] == "2026-11-30"

    r1 = records[1]
    assert r1["repo_buy_date"] == "2026-11-26"
    assert r1["repo_return_date"] == "2026-11-27"
    assert r1["repo_principal"] == 246000.0
    assert r1["repo_rate"] == 1.385
    assert r1["repo_buy_fee"] == 2.46
    assert r1["repo_net_profit"] == 25.54
    assert r1["repo_gross_interest"] == 28.00
    assert r1["repo_return_amount"] == 246028.00
    assert r1["repo_status"] == "CLOSED"


def test_parse_repo_line_splits_merges_and_open_placeholder():
    # 1) 单行合并 + 千分位 + 带正号收益 + 拆分月度汇总
    merged = [
        "同花顺App",
        "逆回购记录",
        "2026年11月",
        "+281.62",
        "沪市1天期 2026-11-30 100,000.00 +3.90 2026-11-27 2026-12-01 1.500%",
    ]
    res_m = _parse_repo_lines(merged, today_sh="2026-12-10")
    assert len(res_m) == 1
    assert res_m[0]["ts_code"] == "204001.SH"
    assert res_m[0]["repo_principal"] == 100000.0
    assert res_m[0]["repo_net_profit"] == 3.90
    assert res_m[0]["repo_buy_fee"] == 1.00
    assert res_m[0]["repo_gross_interest"] == 4.90

    # 2) 两行（收益在末行）+ 4 行拆分 + 进行中记录（'--' 占位）
    mixed_lines = [
        "逆回购记录",
        "深市7天期 2026-12-04 50000.00",
        "2026-11-27 2026-12-07 1.800% 15.20",
        "GC001",
        "2026-12-28",
        "20000.00",
        "--",
        "2026-12-25 2026-12-29 2.100%",
    ]
    res_x = _parse_repo_lines(mixed_lines, today_sh="2026-12-26")
    assert len(res_x) == 2
    assert res_x[0]["ts_code"] == "131801.SZ"
    assert res_x[0]["repo_status"] == "CLOSED"
    assert res_x[0]["repo_buy_fee"] == 2.50  # 50000 * 0.00005
    assert res_x[0]["repo_net_profit"] == 15.20
    assert res_x[0]["repo_gross_interest"] == 17.70

    assert res_x[1]["ts_code"] == "204001.SH"
    assert res_x[1]["repo_status"] == "OPEN"
    assert res_x[1]["repo_net_profit"] == 0.0
    assert res_x[1]["repo_gross_interest"] == 0.0
    assert res_x[1]["repo_return_amount"] is None
    assert res_x[1]["repo_return_date"] == "2026-12-28"


def test_status_open_vs_closed_and_cash_not_credited_early(isolated_repo_db):
    fake_now = datetime(2026, 11, 28, 15, 30, tzinfo=SH_TZ)
    with patch.object(ss_mod, "sh_now", return_value=fake_now), patch.object(
        ss_mod, "_ocr_to_lines", return_value=REAL_OCR_SAMPLE
    ):
        resp = asyncio.run(
            parse_screenshot(
                file=UploadFile(filename="repo.png", file=io.BytesIO(b"fake-png")),
                year=None,
                account_id="A-01",
                year_explicit=False,
            )
        )

    assert resp["status"] == "success"
    assert resp["detected_year"] == 2026
    assert len(resp["data"]) == 2

    # 2026-11-30 > 2026-11-28 -> OPEN
    row_open = resp["data"][0]
    assert row_open["repo_status"] == "OPEN"
    assert row_open["repo_net_profit"] == 0.0
    assert row_open["repo_gross_interest"] == 0.0
    assert row_open["repo_return_amount"] is None
    assert row_open["repo_action"] == "insert"
    assert row_open["duplicate_status"] == "new"

    # 2026-11-27 <= 2026-11-28 -> CLOSED
    row_closed = resp["data"][1]
    assert row_closed["repo_status"] == "CLOSED"
    assert row_closed["repo_net_profit"] == 25.54
    assert row_closed["repo_gross_interest"] == 28.00
    assert row_closed["repo_return_amount"] == 246028.00
    assert row_closed["repo_action"] == "insert"
    assert row_closed["duplicate_status"] == "new"

    # 导入 OPEN 行：不能提前入账 cash_balance
    with patch.object(ss_mod, "sh_now", return_value=fake_now):
        imp_open = import_screenshot(
            "A-01",
            ImportRequest(
                preview_id="pv-open-1",
                transactions=[
                    ImportTransaction(
                        row_index=0,
                        ts_code=row_open["ts_code"],
                        name=row_open["matched_name"],
                        trans_type="REPO",
                        price=row_open["api_price"],
                        amount=row_open["api_amount"],
                        date=row_open["date"],
                        batch_occurrence_index=row_open["batch_occurrence_index"],
                        batch_sig_hash=row_open["batch_sig_hash"],
                        repo_variety=row_open["repo_variety"],
                        repo_return_date=row_open["repo_return_date"],
                        repo_principal=row_open["repo_principal"],
                        repo_rate=row_open["repo_rate"],
                        repo_net_profit=row_open["repo_net_profit"],
                        repo_ocr_profit=row_open["repo_ocr_profit"],
                        repo_status=row_open["repo_status"],
                        repo_action=row_open["repo_action"],
                    )
                ],
            ),
        )
    assert imp_open["summary"]["created"] == 1
    assert imp_open["summary"]["repo_settled"] == 0
    with db_mod.get_db() as conn:
        cash = conn.execute("SELECT cash_balance FROM accounts WHERE id = 'A-01'").fetchone()[0]
        r_db = conn.execute("SELECT status, return_date, return_amount, gross_interest, net_profit FROM repo_trades WHERE account_id = 'A-01'").fetchone()
    assert abs(float(cash) - 500000.0) < 1e-6
    assert r_db["status"] == "OPEN"
    assert r_db["return_date"] is None
    assert r_db["return_amount"] is None
    assert r_db["gross_interest"] == 0.0
    assert r_db["net_profit"] == 0.0


def test_dedup_suffix_mismatch_open_to_closed_upgrade_and_rebuild_consistency(isolated_repo_db):
    # 预设历史华林数据（注意 .SH 后缀错配）：
    # #1: 131810.SH 2026-11-26 246000 1.385 CLOSED -> 应判定为 duplicate
    # #2: 131810.SH 2026-11-27 263000 1.465 OPEN   -> 应判定为 close_open 并就地升级结清
    # #3: 131810.SH 2026-11-25 100000 1.500 OPEN   -> 另一笔在途
    # #4: 131810.SH 2026-11-25 100000 1.500 CLOSED -> 同日同额已结清
    with db_mod.get_db() as conn:
        conn.executescript(
            """
            INSERT INTO repo_trades (
                id, account_id, ts_code, name, trade_no, return_trade_no, order_no,
                quantity, principal, rate, buy_date, buy_fee, buy_fund,
                return_date, return_amount, gross_interest, net_profit, status
            ) VALUES
                (1, 'A-01', '131810.SH', 'Ｒ-001', 'HL1', 'HL1', 'O1', 2460, 246000.0, 1.385, '2026-11-26', 2.46, -246002.46, '2026-11-27', 246028.00, 28.00, 25.54, 'CLOSED'),
                (2, 'A-01', '131810.SH', 'Ｒ-001', 'HL2', '', 'O2', 2630, 263000.0, 1.465, '2026-11-27', 2.63, -263002.63, NULL, NULL, 0.0, 0.0, 'OPEN'),
                (3, 'A-01', '131810.SH', 'Ｒ-001', 'HL3', '', 'O3', 1000, 100000.0, 1.500, '2026-11-25', 1.00, -100001.00, NULL, NULL, 0.0, 0.0, 'OPEN'),
                (4, 'A-01', '131810.SH', 'Ｒ-001', 'HL4', 'HL4', 'O4', 1000, 100000.0, 1.500, '2026-11-25', 1.00, -100001.00, '2026-11-26', 100004.11, 4.11, 3.11, 'CLOSED');
            UPDATE accounts SET cash_balance = 500028.65 WHERE id = 'A-01';
            """
        )
        conn.commit()

    fake_now = datetime(2026, 12, 10, 10, 0, tzinfo=SH_TZ)
    # 预置一条内存重建缓存验证会被清空
    with assets_mod._RECONSTRUCT_CACHE_LOCK:
        assets_mod._RECONSTRUCT_CACHE[("A-01", 365)] = {"key": "k1", "value": {}}

    lines = REAL_OCR_SAMPLE + [
        # 同日同额两笔 100000：应先消费 #4 CLOSED (duplicate)，再升级 #3 OPEN (close_open)
        "深市1天期 2026-11-26 100000.00",
        "3.11",
        "2026-11-25 2026-11-27 1.500%",
        "深市1天期 2026-11-26 100000.00",
        "3.11",
        "2026-11-25 2026-11-27 1.5005%",  # 利率误差 0.0005 <= 0.001 -> 命中 #3
        # 利率相差 >= 0.005 -> 不匹配，作为新纪录插入
        "深市1天期 2026-11-26 100000.00",
        "4.00",
        "2026-11-25 2026-11-27 1.510%",
        # 全新未到期 OPEN 记录（不增加现金）
        "沪市1天期 2026-12-11 50000.00",
        "--",
        "2026-12-10 2026-12-14 2.000%",
    ]
    with patch.object(ss_mod, "sh_now", return_value=fake_now), patch.object(
        ss_mod, "_ocr_to_lines", return_value=lines
    ):
        parse_resp = asyncio.run(
            parse_screenshot(
                file=UploadFile(filename="repo.png", file=io.BytesIO(b"img")),
                year=None,
                account_id="A-01",
                year_explicit=False,
            )
        )

    rows = parse_resp["data"]
    assert len(rows) == 6
    assert parse_resp["summary"]["repo_close_open"] == 2

    # row 0: 263000 -> close_open #2
    assert rows[0]["duplicate_status"] == "new"
    assert rows[0]["repo_action"] == "close_open"
    assert rows[0]["matched_db_id"] == 2
    # row 1: 246000 -> duplicate #1 (.SH 历史后缀兼容)
    assert rows[1]["duplicate_status"] == "duplicate"
    assert rows[1]["repo_action"] == "duplicate"
    assert rows[1]["matched_db_id"] == 1
    # row 2 & 3: 100000 -> 一笔 duplicate #4，一笔 close_open #3
    pair_actions = {(r["repo_action"], r["matched_db_id"]) for r in rows[2:4]}
    assert pair_actions == {("duplicate", 4), ("close_open", 3)}
    # row 4: 100000 1.510% -> new insert
    assert rows[4]["duplicate_status"] == "new"
    assert rows[4]["repo_action"] == "insert"
    assert rows[4].get("matched_db_id") is None
    # row 5: 50000 OPEN -> new insert
    assert rows[5]["duplicate_status"] == "new"
    assert rows[5]["repo_action"] == "insert"
    assert rows[5]["repo_status"] == "OPEN"

    # 校验导入：只提交非 duplicate 行 + 转发 preview_duplicates
    submit_items = [
        ImportTransaction(
            row_index=r["row_index"],
            ts_code=r["ts_code"],
            name=r["matched_name"],
            trans_type="REPO",
            price=r["api_price"],
            amount=r["api_amount"],
            date=r["date"],
            batch_occurrence_index=r["batch_occurrence_index"],
            batch_sig_hash=r["batch_sig_hash"],
            matched_db_id=r.get("matched_db_id") if r["repo_action"] == "close_open" else None,
            repo_variety=r["repo_variety"],
            repo_return_date=r["repo_return_date"],
            repo_principal=r["repo_principal"],
            repo_rate=r["repo_rate"],
            repo_net_profit=r["repo_net_profit"],
            repo_ocr_profit=r["repo_ocr_profit"],
            repo_status=r["repo_status"],
            repo_action=r["repo_action"],
        )
        for r in rows
        if r["duplicate_status"] != "duplicate"
    ]
    excluded_items = [ImportTransaction(**ex) for ex in parse_resp["preview_duplicates"]]

    with patch.object(ss_mod, "sh_now", return_value=fake_now), patch.object(
        accounts_db_mod, "_clear_accounts_db_response_cache"
    ) as mock_clear_acc:
        imp_resp = import_screenshot(
            "A-01",
            ImportRequest(
                preview_id=parse_resp["preview_id"],
                transactions=submit_items,
                excluded_duplicates=excluded_items,
            ),
        )

    assert imp_resp["status"] == "success"
    assert imp_resp["summary"]["created"] == 4
    assert imp_resp["summary"]["repo_settled"] == 2
    assert imp_resp["summary"]["errors"] == 0
    assert mock_clear_acc.call_count == 1

    # 内存和 SQLite asset_history_cache 均已清空
    with assets_mod._RECONSTRUCT_CACHE_LOCK:
        assert ("A-01", 365) not in assets_mod._RECONSTRUCT_CACHE
    with db_mod.get_db() as conn:
        cache_cnt = conn.execute("SELECT COUNT(*) FROM asset_history_cache WHERE account_id = 'A-01'").fetchone()[0]
        assert cache_cnt == 0

        # 验证 #2 和 #3 原地升级为 CLOSED，未产生重复行
        r2 = conn.execute("SELECT * FROM repo_trades WHERE id = 2").fetchone()
        assert r2["status"] == "CLOSED"
        assert r2["return_date"] == "2026-11-30"
        assert r2["net_profit"] == 7.93
        assert r2["gross_interest"] == 10.56
        assert r2["return_amount"] == 263010.56

        r3 = conn.execute("SELECT * FROM repo_trades WHERE id = 3").fetchone()
        assert r3["status"] == "CLOSED"
        assert r3["return_date"] == "2026-11-26"
        assert r3["net_profit"] == 3.11

        total_rows = conn.execute("SELECT COUNT(*) FROM repo_trades WHERE account_id = 'A-01'").fetchone()[0]
        assert total_rows == 6

        # 验证现金余额：初始 500028.65 + #2(7.93) + #3(3.11) + new_closed(4.00) + new_open(0.00) = 500043.69
        cash_after = float(conn.execute("SELECT cash_balance FROM accounts WHERE id = 'A-01'").fetchone()[0])
        assert abs(cash_after - 500043.69) < 1e-6

        # 验证与 _rebuild_holdings 完全一致
        _rebuild_holdings("A-01", conn)
        cash_rebuilt = float(conn.execute("SELECT cash_balance FROM accounts WHERE id = 'A-01'").fetchone()[0])
        assert abs(cash_rebuilt - cash_after) < 1e-6

    # 再次解析并导入（用新 preview_id）应全部判重、幂等跳过且不改现金
    with patch.object(ss_mod, "sh_now", return_value=fake_now), patch.object(
        ss_mod, "_ocr_to_lines", return_value=lines
    ):
        re_parse = asyncio.run(
            parse_screenshot(
                file=UploadFile(filename="repo.png", file=io.BytesIO(b"img")),
                year=None,
                account_id="A-01",
                year_explicit=False,
            )
        )
    assert all(r["duplicate_status"] == "duplicate" for r in re_parse["data"])
    assert re_parse["summary"]["repo_close_open"] == 0


def test_same_day_identical_inserts_have_distinct_deterministic_trade_no(isolated_repo_db):
    fake_now = datetime(2026, 12, 10, 10, 0, tzinfo=SH_TZ)
    dup_lines = [
        "逆回购记录",
        "深市1天期 2026-11-30 100000.00",
        "3.00",
        "2026-11-27 2026-12-01 1.500%",
        "深市1天期 2026-11-30 100000.00",
        "3.00",
        "2026-11-27 2026-12-01 1.500%",
    ]
    with patch.object(ss_mod, "sh_now", return_value=fake_now), patch.object(
        ss_mod, "_ocr_to_lines", return_value=dup_lines
    ):
        p = asyncio.run(
            parse_screenshot(
                file=UploadFile(filename="r.png", file=io.BytesIO(b"x")),
                year=None,
                account_id="A-01",
                year_explicit=False,
            )
        )
        assert [r["batch_occurrence_index"] for r in p["data"]] == [0, 1]
        imp = import_screenshot(
            "A-01",
            ImportRequest(
                preview_id=p["preview_id"],
                transactions=[
                    ImportTransaction(
                        row_index=r["row_index"],
                        ts_code=r["ts_code"],
                        name=r["matched_name"],
                        trans_type="REPO",
                        price=r["api_price"],
                        amount=r["api_amount"],
                        date=r["date"],
                        batch_occurrence_index=r["batch_occurrence_index"],
                        batch_sig_hash=r["batch_sig_hash"],
                        repo_variety=r["repo_variety"],
                        repo_return_date=r["repo_return_date"],
                        repo_principal=r["repo_principal"],
                        repo_rate=r["repo_rate"],
                        repo_net_profit=r["repo_net_profit"],
                        repo_ocr_profit=r["repo_ocr_profit"],
                        repo_status=r["repo_status"],
                        repo_action=r["repo_action"],
                    )
                    for r in p["data"]
                ],
            ),
        )
    assert imp["summary"]["created"] == 2
    with db_mod.get_db() as conn:
        tnos = [r[0] for r in conn.execute("SELECT trade_no FROM repo_trades WHERE account_id = 'A-01' ORDER BY id").fetchall()]
        cash = float(conn.execute("SELECT cash_balance FROM accounts WHERE id = 'A-01'").fetchone()[0])
    assert tnos == [
        _build_repo_trade_no("A-01", "131810", "2026-11-27", 10000000, 1.5, 0),
        _build_repo_trade_no("A-01", "131810", "2026-11-27", 10000000, 1.5, 1),
    ]
    assert abs(cash - 500006.0) < 1e-6

    # 强制重发相同内容（无 preview_id）应走 trade_no 幂等跳过
    with patch.object(ss_mod, "sh_now", return_value=fake_now):
        re_imp = import_screenshot(
            "A-01",
            ImportRequest(
                transactions=[
                    ImportTransaction(
                        ts_code="131810.SZ",
                        name="Ｒ-001",
                        trans_type="REPO",
                        price=100000.0,
                        amount=1000,
                        date="2026-11-27",
                        repo_return_date="2026-11-30",
                        repo_principal=100000.0,
                        repo_rate=1.5,
                        repo_net_profit=3.0,
                        repo_status="CLOSED",
                    ),
                    ImportTransaction(
                        ts_code="131810.SZ",
                        name="Ｒ-001",
                        trans_type="REPO",
                        price=100000.0,
                        amount=1000,
                        date="2026-11-27",
                        repo_return_date="2026-11-30",
                        repo_principal=100000.0,
                        repo_rate=1.5,
                        repo_net_profit=3.0,
                        repo_status="CLOSED",
                    ),
                ]
            ),
        )
    assert re_imp["summary"]["created"] == 0
    assert re_imp["summary"]["duplicate_skipped"] == 2


def test_open_matches_open_is_duplicate_and_check_duplicates_with_edits(isolated_repo_db):
    fake_now = datetime(2026, 11, 28, 10, 0, tzinfo=SH_TZ)
    with db_mod.get_db() as conn:
        conn.execute(
            "INSERT INTO repo_trades (id, account_id, ts_code, name, trade_no, quantity, principal, rate, buy_date, buy_fee, status) "
            "VALUES (10, 'A-01', '131810.SH', 'Ｒ-001', 'OPEN10', 2630, 263000.0, 1.465, '2026-11-27', 2.63, 'OPEN')"
        )
        conn.commit()

    with patch.object(ss_mod, "sh_now", return_value=fake_now):
        # 1) Incoming OPEN matches existing OPEN -> duplicate
        r_open_dup = check_screenshot_duplicates(
            "A-01",
            CheckDuplicatesRequest(
                records=[
                    CheckDuplicateItem(
                        row_index=0,
                        trans_type="REPO",
                        stock_name="深市1天期",
                        ts_code="131810.SZ",
                        match_status="matched",
                        api_price=263000.0,
                        api_amount=2630,
                        date="2026-11-27",
                        repo_return_date="2026-11-30",  # > 2026-11-28 -> OPEN
                        repo_principal=263000.0,
                        repo_rate=1.465,
                        repo_net_profit=0.0,
                        repo_ocr_profit=7.93,
                    )
                ]
            ),
        )
        assert r_open_dup["data"][0]["duplicate_status"] == "duplicate"
        assert r_open_dup["data"][0]["repo_action"] == "duplicate"
        assert r_open_dup["data"][0]["matched_db_id"] == 10

        # 2) User edits return_date to 2026-11-28 (<= today) -> CLOSED, upgrades to close_open!
        r_edit_close = check_screenshot_duplicates(
            "A-01",
            CheckDuplicatesRequest(
                records=[
                    CheckDuplicateItem(
                        row_index=0,
                        trans_type="REPO",
                        stock_name="深市1天期",
                        ts_code="131810.SZ",
                        match_status="matched",
                        api_price=263000.0,
                        api_amount=2630,
                        date="2026-11-27",
                        repo_return_date="2026-11-28",
                        repo_principal=263000.0,
                        repo_rate=1.465,
                        repo_net_profit=7.93,
                        repo_ocr_profit=7.93,
                    )
                ]
            ),
        )
        assert r_edit_close["data"][0]["duplicate_status"] == "new"
        assert r_edit_close["data"][0]["repo_status"] == "CLOSED"
        assert r_edit_close["data"][0]["repo_action"] == "close_open"
        assert r_edit_close["data"][0]["matched_db_id"] == 10

        # 3) Retained exclusion reserving id=10 -> remaining row becomes insert
        r_ret = check_screenshot_duplicates(
            "A-01",
            CheckDuplicatesRequest(
                records=[
                    CheckDuplicateItem(
                        row_index=1,
                        trans_type="REPO",
                        stock_name="深市1天期",
                        ts_code="131810.SZ",
                        match_status="matched",
                        api_price=263000.0,
                        api_amount=2630,
                        date="2026-11-27",
                        repo_return_date="2026-11-30",
                        repo_principal=263000.0,
                        repo_rate=1.465,
                    )
                ],
                retained_exclusions=[
                    RetainedExclusionItem(
                        row_index=0,
                        ts_code="131810.SZ",
                        name="Ｒ-001",
                        trans_type="REPO",
                        price=263000.0,
                        amount=2630,
                        date="2026-11-27",
                        batch_occurrence_index=0,
                        matched_db_id=10,
                        repo_principal=263000.0,
                        repo_rate=1.465,
                        repo_return_date="2026-11-30",
                        repo_status="OPEN",
                    )
                ],
            ),
        )
        assert r_ret["data"][0]["duplicate_status"] == "new"
        assert r_ret["data"][0]["repo_action"] == "insert"

    # 4) Non-finite REPO input -> 400
    with pytest.raises(HTTPException) as exc:
        check_screenshot_duplicates(
            "A-01",
            CheckDuplicatesRequest(
                records=[
                    CheckDuplicateItem(
                        row_index=0,
                        trans_type="REPO",
                        repo_principal=float("nan"),
                    )
                ]
            ),
        )
    assert exc.value.status_code == 400


def test_p1_rejects_impossible_calendar_dates():
    bad_dates_lines = [
        "逆回购记录",
        "深市1天期 2026-02-31 100000.00",
        "3.50",
        "2026-02-27 2026-03-01 1.500%",
        "深市1天期 2026-04-31 100000.00",
        "3.50",
        "2026-04-29 2026-05-01 1.500%",
        "深市1天期 2026-02-29 100000.00",
        "3.50",
        "2026-02-27 2026-03-02 1.500%",
        "深市1天期 2026-13-01 100000.00",
        "3.50",
        "2026-12-30 2027-01-02 1.500%",
        # 紧邻一条合法记录，验证不会被坏行污染且可正常解析
        "深市1天期 2026-11-27 246000.00",
        "25.54",
        "2026-11-26 2026-11-30 1.385%",
    ]
    rows = _parse_repo_lines(bad_dates_lines, today_sh="2026-12-10")
    assert len(rows) == 1
    assert rows[0]["repo_buy_date"] == "2026-11-26"
    assert rows[0]["repo_return_date"] == "2026-11-27"
    assert rows[0]["repo_principal"] == 246000.0
    assert rows[0]["repo_net_profit"] == 25.54

    # 全为非法日历日期时返回空列表
    only_bad = [
        "逆回购记录",
        "深市1天期 2026-02-31 100000.00",
        "3.50",
        "2026-02-27 2026-03-01 1.500%",
    ]
    assert _parse_repo_lines(only_bad, today_sh="2026-12-10") == []


def test_p1_rejects_stray_numeric_and_ambiguous_principal_profit():
    cases = [
        # 杂项大数 999999 夹在本金 10000.00 与收益 3.90 之间
        [
            "逆回购记录",
            "沪市1天期 2026-11-30 10000.00",
            "999999",
            "3.90",
            "2026-11-27 2026-12-01 1.500%",
        ],
        # 杂项小数 1.23 出现在真实收益 3.90 之前
        [
            "逆回购记录",
            "沪市1天期 2026-11-30 10000.00",
            "1.23",
            "3.90",
            "2026-11-27 2026-12-01 1.500%",
        ],
        # 收益位出现杂项大数 999999
        [
            "逆回购记录",
            "沪市1天期 2026-11-30 10000.00",
            "999999",
            "2026-11-27 2026-12-01 1.500%",
        ],
        # 非 1000 整数倍本金 1234.56
        [
            "逆回购记录",
            "沪市1天期 2026-11-30 1234.56",
            "3.90",
            "2026-11-27 2026-12-01 1.500%",
        ],
        # 非 1000 整数倍本金 999999
        [
            "逆回购记录",
            "沪市1天期 2026-11-30 999999",
            "3.90",
            "2026-11-27 2026-12-01 1.500%",
        ],
    ]
    for bad in cases:
        assert _parse_repo_lines(bad, today_sh="2026-12-10") == [], f"Should reject: {bad!r}"

    # 坏行相邻的合法行仍能精确解析
    with_valid = cases[0] + [
        "深市1天期 2026-11-27 246000.00",
        "25.54",
        "2026-11-26 2026-11-30 1.385%",
    ]
    rows = _parse_repo_lines(with_valid, today_sh="2026-12-10")
    assert len(rows) == 1
    assert rows[0]["ts_code"] == "131810.SZ"
    assert rows[0]["repo_principal"] == 246000.0
    assert rows[0]["repo_net_profit"] == 25.54


def test_p1_stock_screenshot_with_repo_like_amount_not_hijacked(isolated_repo_db):
    stock_lines = [
        "2026-06-15 -0.94%",
        "买入-平安银行 10.00 204001",
        "买 06-15 10:25 20400 5.00",
        "204001.00",
    ]
    assert _is_repo_screenshot(stock_lines) is False

    fake_name_index = {
        "平安银行": {"ts_code": "000001.SZ", "name": "平安银行", "industry": "银行"}
    }
    with patch.object(ss_mod, "_ocr_to_lines", return_value=stock_lines), patch.object(
        ss_mod, "_build_name_index", return_value=fake_name_index
    ):
        resp = asyncio.run(
            parse_screenshot(
                file=UploadFile(filename="stock.png", file=io.BytesIO(b"img")),
                year=2026,
                account_id="A-01",
                year_explicit=True,
            )
        )
    assert resp["status"] == "success"
    assert len(resp["data"]) == 1
    assert resp["data"][0]["trans_type"] == "BUY"
    assert resp["data"][0]["ts_code"] == "000001.SZ"
    assert resp["data"][0]["matched_name"] == "平安银行"

    # 裁剪表头但结构完整的逆回购截图仍可正确识别
    cropped_repo = [
        "深市1天期 2026-11-27 246000.00",
        "25.54",
        "2026-11-26 2026-11-30 1.385%",
    ]
    assert _is_repo_screenshot(cropped_repo) is True


def test_p1_r2_headerless_unsuffixed_6digit_repo_detected_and_stock_not_hijacked(isolated_repo_db):
    fake_now = datetime(2026, 12, 10, 10, 0, tzinfo=SH_TZ)
    cropped_code6 = [
        "131810 2026-11-27 246000.00",
        "25.54",
        "2026-11-26 2026-11-30 1.385%",
    ]
    with patch.object(ss_mod, "sh_now", return_value=fake_now), patch.object(
        ss_mod, "_ocr_to_lines", return_value=cropped_code6
    ):
        assert _is_repo_screenshot(cropped_code6) is True
        resp = asyncio.run(
            parse_screenshot(
                file=UploadFile(filename="cropped_repo.png", file=io.BytesIO(b"img")),
                year=None,
                account_id="A-01",
                year_explicit=False,
            )
        )
    assert resp["status"] == "success"
    assert len(resp["data"]) == 1
    assert resp["data"][0]["trans_type"] == "REPO"
    assert resp["data"][0]["ts_code"] == "131810.SZ"
    assert resp["data"][0]["repo_principal"] == 246000.0
    assert resp["data"][0]["repo_net_profit"] == 25.54
    assert resp["data"][0]["repo_status"] == "CLOSED"

    # 含独立 204001 金额行 + ISO 日期 + 百分比的股票截图仍不得被逆回购检测劫持
    stock_lines = [
        "2026-06-15 -0.94%",
        "买入-平安银行 10.00",
        "204001",
        "买 06-15 10:25 20400 5.00",
    ]
    fake_name_index = {
        "平安银行": {"ts_code": "000001.SZ", "name": "平安银行", "industry": "银行"}
    }
    with patch.object(ss_mod, "sh_now", return_value=fake_now), patch.object(
        ss_mod, "_ocr_to_lines", return_value=stock_lines
    ), patch.object(ss_mod, "_build_name_index", return_value=fake_name_index):
        assert _is_repo_screenshot(stock_lines) is False
        s_resp = asyncio.run(
            parse_screenshot(
                file=UploadFile(filename="stock2.png", file=io.BytesIO(b"img")),
                year=2026,
                account_id="A-01",
                year_explicit=True,
            )
        )
    assert s_resp["status"] == "success"
    assert len(s_resp["data"]) == 1
    assert s_resp["data"][0]["trans_type"] == "BUY"
    assert s_resp["data"][0]["ts_code"] == "000001.SZ"
    assert s_resp["data"][0]["matched_name"] == "平安银行"


def test_p1_unbound_open_exclusion_reserves_closed_db_row_via_priority_tier_zero(isolated_repo_db):
    # 直接验证 _solve_repo_db_matching 保留 priority_tier=0
    db_rows = [(42, "131810", "2026-11-27", 10000000, 1.5, "CLOSED", "2026-11-30", 300, "T42", 1.0)]
    specs = [
        {
            "key": "unbound_ex_open",
            "rate": 1.5,
            "repo_status": "OPEN",
            "return_date": "",
            "net_profit_cents": 0,
            "priority_tier": 0,
            "occ_idx": 0,
            "eligible": True,
        },
        {
            "key": "selected_closed",
            "rate": 1.5,
            "repo_status": "CLOSED",
            "return_date": "2026-11-30",
            "net_profit_cents": 300,
            "priority_tier": 1,
            "occ_idx": 0,
            "eligible": True,
        },
    ]
    rmap = _solve_repo_db_matching(specs, db_rows)
    assert rmap.get("unbound_ex_open") == 42
    assert "selected_closed" not in rmap

    # 端到端 import_screenshot：未绑定 matched_db_id 的 OPEN 排除项先占住库内 CLOSED 记录，选中项正常新增入账而不报 409
    with db_mod.get_db() as conn:
        conn.execute(
            "INSERT INTO repo_trades ("
            "  id, account_id, ts_code, name, trade_no, return_trade_no, order_no, "
            "  quantity, principal, rate, buy_date, buy_fee, buy_fund, "
            "  return_date, return_amount, gross_interest, net_profit, status"
            ") VALUES ("
            "  42, 'A-01', '131810.SZ', 'Ｒ-001', 'EXIST42', 'EXIST42', 'O42', "
            "  1000, 100000.0, 1.500, '2026-11-27', 1.00, -100001.00, "
            "  '2026-11-30', 100004.00, 4.00, 3.00, 'CLOSED'"
            ")"
        )
        conn.execute("UPDATE accounts SET cash_balance = 500003.00 WHERE id = 'A-01'")
        conn.commit()

    fake_now = datetime(2026, 12, 10, 10, 0, tzinfo=SH_TZ)
    with patch.object(ss_mod, "sh_now", return_value=fake_now):
        resp = import_screenshot(
            "A-01",
            ImportRequest(
                preview_id="pv-p1-tier0",
                transactions=[
                    ImportTransaction(
                        row_index=1,
                        ts_code="131810.SZ",
                        name="Ｒ-001",
                        trans_type="REPO",
                        price=100000.0,
                        amount=1000,
                        date="2026-11-27",
                        repo_return_date="2026-11-30",
                        repo_principal=100000.0,
                        repo_rate=1.500,
                        repo_net_profit=3.00,
                        repo_ocr_profit=3.00,
                        repo_status="CLOSED",
                        repo_action="insert",
                    )
                ],
                excluded_duplicates=[
                    ImportTransaction(
                        row_index=0,
                        ts_code="131810.SZ",
                        name="Ｒ-001",
                        trans_type="REPO",
                        price=100000.0,
                        amount=1000,
                        date="2026-11-27",
                        matched_db_id=None,
                        repo_return_date="2026-12-20",
                        repo_principal=100000.0,
                        repo_rate=1.500,
                        repo_net_profit=0.0,
                        repo_status="OPEN",
                        repo_action="duplicate",
                    )
                ],
            ),
        )
    assert resp["status"] == "success"
    assert resp["summary"]["created"] == 1
    assert resp["summary"]["errors"] == 0
    with db_mod.get_db() as conn:
        cnt = conn.execute("SELECT COUNT(*) FROM repo_trades WHERE account_id = 'A-01'").fetchone()[0]
        cash = float(conn.execute("SELECT cash_balance FROM accounts WHERE id = 'A-01'").fetchone()[0])
    assert cnt == 2
    assert abs(cash - 500006.00) < 1e-6


def test_parse_repo_lines_tolerates_window_edge_margin_noise():
    """手机投屏边缘露出背景字母（如 'a 深市1天期...'）或利率行后露出孤立数字（如 '8'）不应导致漏行。"""
    lines = [
        "同花顺App",
        "逆回购记录",
        "品种 可用/可取 本金/利率 到期收益",
        "2026年12月 +9.72",
        "a 深市1天期 2026-12-18 19000.00",
        "1.53",
        "2026-12-17 2026-12-21 1.100%",
        "沪市1天期 2026-12-14 19000.00",
        "0.36",
        "2026-12-11 2026-12-15 1.050%",
        "8",
        "深市1天期 2026-12-11 19000.00",
        "1.75",
        "2026-12-10 2026-12-14 1.245%",
    ]
    recs = _parse_repo_lines(lines, today_sh="2026-12-22")
    assert len(recs) == 3
    assert [r["date"] for r in recs] == ["2026-12-17", "2026-12-11", "2026-12-10"]
    assert [r["repo_net_profit"] for r in recs] == [1.53, 0.36, 1.75]


def test_parse_repo_lines_expands_relative_today_tomorrow_dates():
    """同花顺逆回购截图中的 '今天'/'明天' 相对日期应按上海日期展开，并正确区分已结清与进行中。"""
    lines = [
        "品种 可用/可取 本金/利率 到期收益",
        "2026年12月 +9.72",
        # 今日新做（未到期）：可用=明天(2026-12-24) -> OPEN
        "深市1天期 明天 19000.00",
        "0.40",
        "2026-12-23 后天 1.100%",
        # 昨日做、今日可用：可用=今天(2026-12-23) -> CLOSED
        "深市1天期 今天 19000.00",
        "0.38",
        "2026-12-22 明天 1.090%",
        # 前日做、昨日可用、今日可取 -> CLOSED
        "深市1天期 2026-12-22 19000.00",
        "0.52",
        "2026-12-21 今天 1.370%",
    ]
    recs = _parse_repo_lines(lines, today_sh="2026-12-23")
    assert len(recs) == 3
    assert recs[0]["date"] == "2026-12-23"
    assert recs[0]["repo_return_date"] == "2026-12-24"
    assert recs[0]["repo_status"] == "OPEN"
    assert recs[0]["repo_net_profit"] == 0.0

    assert recs[1]["date"] == "2026-12-22"
    assert recs[1]["repo_return_date"] == "2026-12-23"
    assert recs[1]["repo_status"] == "CLOSED"
    assert recs[1]["repo_net_profit"] == 0.38

    assert recs[2]["date"] == "2026-12-21"
    assert recs[2]["repo_return_date"] == "2026-12-22"
    assert recs[2]["repo_status"] == "CLOSED"
    assert recs[2]["repo_net_profit"] == 0.52


