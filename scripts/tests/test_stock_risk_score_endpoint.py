# -*- coding: utf-8 -*-
"""单股评分与风险兜底接口 GET /api/analysis/stock-risk-score/{ts_code} 单测。"""
import sqlite3

import pandas as pd
import pytest
from fastapi import HTTPException

from web.backend import database
from web.backend.api import analysis


def _market_row(**overrides):
    row = dict(
        ts_code="600519.SH",
        tdx_l1="主要消费",
        tdx_l2="白酒",
        anchor_industry="白酒",
        pb=1.0,
        pe_ttm=10.0,
        pe_warning=None,
        latest=100.0,
        low_252d=80.0,
        low_756d=60.0,
        low_all=50.0,
        low_all_exact=50.0,
        rise_from_1y_low_pct=25.0,
        rise_from_3y_low_pct=66.67,
        rise_from_all_low_pct=100.0,
        reference_errors={},
        reference_warning=None,
    )
    row.update(overrides)
    return row


def _insert_risk(**overrides):
    row = dict(
        ts_code="600519.SH",
        name="贵州茅台",
        industry="白酒",
        debt_ratio_pct=18.5,
        industry_debt_median=35.0,
        ok_debt=1,
        goodwill_intangibles_pct=12.3,
        ok_goodwill=1,
        controller_pledge_pct=0.0,
        ok_pledge=1,
        is_st=0,
        has_major_event=0,
        major_event_text="",
        risk_level="low",
        negative_count=0,
        updated_at="2026-11-01 08:00:00",
    )
    row.update(overrides)
    conn = sqlite3.connect(database.DB_PATH)
    try:
        cols = ",".join(row.keys())
        ph = ",".join("?" for _ in row)
        conn.execute(f"INSERT OR REPLACE INTO risk_flags ({cols}) VALUES ({ph})", list(row.values()))
        conn.commit()
    finally:
        conn.close()


def _patch_market(monkeypatch, row):
    frame = pd.DataFrame([row]) if row is not None else pd.DataFrame()
    monkeypatch.setattr(analysis, "_call_market_loader", lambda codes: frame)


def test_returns_score_detail_and_risk_fields(monkeypatch):
    _insert_risk()
    _patch_market(monkeypatch, _market_row())

    res = analysis.get_stock_risk_score("600519.SH")
    assert res["status"] == "success"
    data = res["data"]
    assert data["ts_code"] == "600519.SH"
    assert data["score"] is not None and 0 <= data["score"] <= 100
    assert data["score_3y"] is not None
    assert data["pb_score"] is not None
    assert data["pe_score"] is not None
    assert data["dist_score"] is not None
    assert data["dist_score_3y"] is not None
    assert data["anchor_pb"] is not None and data["anchor_pb"] > 0
    assert data["anchor_pe"] is not None and data["anchor_pe"] > 0
    assert data["pe_is_loss"] is False
    assert data["pb"] == 1.0
    assert data["pe_ttm"] == 10.0
    assert data["rise_from_1y_low_pct"] == 25.0
    assert data["rise_from_3y_low_pct"] == 66.67
    assert data["rise_from_all_low_pct"] == 100.0
    assert data["low_252d"] == 80.0
    assert data["low_756d"] == 60.0
    assert data["low_all"] == 50.0
    assert data["score_reason"] is None
    assert data["industry_l1"] == "主要消费"
    assert data["industry"] == "白酒"
    assert data["risk_level"] == "low"
    assert data["debt_ratio_pct"] == 18.5
    assert data["goodwill_intangibles_pct"] == 12.3
    assert data["controller_pledge_pct"] == 0.0
    assert data["ok_debt"] == 1
    assert data["ok_goodwill"] == 1
    assert data["ok_pledge"] == 1
    assert data["is_st"] == 0
    assert data["has_major_event"] == 0
    assert data["risk_updated_at"] == "2026-11-01 08:00:00"


def test_risk_warnings_are_returned(monkeypatch):
    _insert_risk(
        ok_debt=0, debt_ratio_pct=78.2,
        ok_goodwill=0, goodwill_intangibles_pct=42.1,
        ok_pledge=0, controller_pledge_pct=65.0,
        is_st=1, has_major_event=1, risk_level="high", updated_at="2026-12-01",
    )
    _patch_market(monkeypatch, _market_row())

    data = analysis.get_stock_risk_score("600519.SH")["data"]
    assert data["risk_level"] == "high"
    assert (data["ok_debt"], data["ok_goodwill"], data["ok_pledge"]) == (0, 0, 0)
    assert data["is_st"] == 1
    assert data["has_major_event"] == 1
    assert data["debt_ratio_pct"] == 78.2
    assert data["goodwill_intangibles_pct"] == 42.1
    assert data["controller_pledge_pct"] == 65.0
    assert data["risk_updated_at"] == "2026-12-01"


def test_missing_risk_flags_returns_null_risk_fields(monkeypatch):
    # 无 risk_flags 记录：评分仍返回，风险字段为空而不是报错
    _patch_market(monkeypatch, _market_row())

    data = analysis.get_stock_risk_score("600519.SH")["data"]
    assert data["score"] is not None
    assert data["risk_level"] is None
    assert data["debt_ratio_pct"] is None
    assert data["goodwill_intangibles_pct"] is None
    assert data["controller_pledge_pct"] is None
    assert data["ok_debt"] is None
    assert data["ok_goodwill"] is None
    assert data["ok_pledge"] is None
    assert data["is_st"] is None
    assert data["has_major_event"] is None
    assert data["risk_updated_at"] is None


def test_loss_stock_pe_scores_zero(monkeypatch):
    _insert_risk(risk_level="medium", ok_debt=0)
    _patch_market(monkeypatch, _market_row(pe_ttm=-12.5, pe_warning="not_applicable"))

    data = analysis.get_stock_risk_score("600519.SH")["data"]
    assert data["pe_is_loss"] is True
    assert data["pe_ttm"] == -12.5
    assert data["pe_score"] == 0.0
    assert data["score"] is not None


def test_missing_pb_returns_score_reason(monkeypatch):
    _patch_market(monkeypatch, _market_row(pb=None, pe_ttm=None))

    data = analysis.get_stock_risk_score("600519.SH")["data"]
    assert data["score"] is None
    assert data["score_reason"] == "当前PB暂不可用"
    assert data["pb"] is None


def test_unknown_stock_returns_404(monkeypatch):
    _patch_market(monkeypatch, None)
    with pytest.raises(HTTPException) as exc:
        analysis.get_stock_risk_score("999999.SH")
    assert exc.value.status_code == 404


def test_unknown_stock_row_without_any_data_returns_404(monkeypatch):
    _patch_market(monkeypatch, {
        "ts_code": "999999.SH",
        "tdx_l1": "Unknown",
        "tdx_l2": "Unknown",
        "anchor_industry": "",
        "pb": None,
        "pe_ttm": None,
        "latest": 0.0,
        "low_252d": 0.0,
        "low_756d": 0.0,
        "low_all": 0.0,
        "rise_from_1y_low_pct": None,
        "rise_from_3y_low_pct": None,
        "rise_from_all_low_pct": None,
        "reference_errors": {},
        "reference_warning": None,
    })
    with pytest.raises(HTTPException) as exc:
        analysis.get_stock_risk_score("999999.SH")
    assert exc.value.status_code == 404


def test_normalizes_raw_ts_code(monkeypatch):
    _patch_market(monkeypatch, _market_row())
    data = analysis.get_stock_risk_score("600519")["data"]
    assert data["ts_code"] == "600519.SH"


def test_nonpositive_lows_are_normalized_to_none(monkeypatch):
    _patch_market(monkeypatch, _market_row(low_252d=0.0, low_756d=-1.0, low_all=0.0))

    data = analysis.get_stock_risk_score("600519.SH")["data"]
    assert data["low_252d"] is None
    assert data["low_756d"] is None
    assert data["low_all"] is None
    assert data["score"] is not None
