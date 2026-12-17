# -*- coding: utf-8 -*-
"""Stock pool ST-only hard filter tests (Plan A).

Covers:
  - production config/scoring.yaml (hard_filter: false) keeps high-score non-ST
    stocks with financial risk flags / major events in stock_pool while still
    hard-excluding ST stocks (by name or risk_flags.is_st).
  - omitted hard_filter defaults to True (backward compatibility).
  - settings YAML validation enforces bool type for negatives.hard_filter and
    major_events.hard_filter.
"""
from __future__ import annotations

import copy
import sqlite3
import sys
from pathlib import Path

import pandas as pd
import pytest
import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[1]
for extra in (
    str(PROJECT_ROOT),
    str(PROJECT_ROOT / "scripts" / "scoring"),
):
    if extra not in sys.path:
        sys.path.insert(0, extra)

import scoring
from web.backend import database as db_mod
from web.backend.api import settings as settings_api


def _minimal_cfg(*, min_total_score: float = 70.0) -> dict:
    """Synthetic config WITHOUT hard_filter keys (defaults must stay True)."""
    return {
        "positives": {
            "weights": {"pb": 0.4, "pe_ttm": 0.4, "distance_from_1y_low": 0.2},
            "pb": {
                "field": "pb",
                "direction": "lower_better",
                "industry_field_for_anchor": "anchor_industry",
                "anchor_default": 1.0,
                "ignore_if_le_zero": True,
                "tiers_mode": "additive",
                "tiers": [
                    {"delta": 0.0, "score": 100},
                    {"delta": 0.1, "score": 90},
                    {"else": 25},
                ],
                "anchors_by_industry": {"银行": 0.5},
            },
            "pe_ttm": {
                "field": "pe_ttm",
                "direction": "lower_better",
                "industry_field_for_anchor": "anchor_industry",
                "anchor_default": 8.0,
                "ignore_if_le_zero": True,
                "tiers_mode": "additive",
                "tiers": [
                    {"delta": 0.0, "score": 100},
                    {"delta": 2.0, "score": 90},
                    {"else": 25},
                ],
                "anchors_by_industry": {"银行": 4.0},
            },
            "distance_from_1y_low": {
                "field": "rise_from_1y_low_pct",
                "direction": "lower_better",
                "buckets": [
                    {"max": 3.0, "score": 100},
                    {"max": 10.0, "score": 80},
                    {"else": 25},
                ],
            },
        },
        "negatives": {
            "treat_missing_as_pass": True,
            "debt_ratio": {
                "field_pct": "debt_ratio_pct",
                "by_industry_field": "tdx_l1",
                "condition": "below_industry_median",
            },
            "goodwill_intangibles": {"field_pct": "goodwill_intangibles_pct", "max_pct": 30.0},
            "controller_pledge": {"field_pct": "controller_pledge_pct", "max_pct": 30.0},
        },
        "major_events": {
            "source_file": "risk_basics.csv",
            "st_flag_field": "st_flag",
            "major_flag_field": "major_event_flag",
            "keywords": ["造假"],
        },
        "exclusions": {
            "exclude_if_st_in_name": True,
            "min_price": 0,
            "min_market_cap": 0,
        },
        "outputs": {"min_total_score": min_total_score},
    }


def _write_inputs(tmp_path: Path) -> tuple[Path, Path, Path]:
    base_csv = tmp_path / "base.csv"
    enriched_csv = tmp_path / "enriched.csv"
    user_db = tmp_path / "user_data.db"

    stocks = [
        ("600001.SH", "正常优质"),
        ("600002.SH", "财务风险股"),
        ("600003.SH", "重大事件股"),
        ("600004.SH", "*ST风险股"),
        ("600005.SH", "风险标记股"),
        ("600006.SH", "造假关键词股"),
    ]
    pd.DataFrame(
        [
            {"ts_code": code, "name": name, "tdx_l1": "银行", "tdx_l2": "银行", "anchor_industry": "银行"}
            for code, name in stocks
        ]
    ).to_csv(base_csv, index=False)
    # All six score 100 on every positive factor (pb 0.5 <= 0.5, pe 4.0 <= 4.0, rise 1.0 <= 3.0)
    pd.DataFrame(
        [
            {"ts_code": code, "pb": 0.5, "pe_ttm": 4.0, "rise_from_1y_low_pct": 1.0}
            for code, _ in stocks
        ]
    ).to_csv(enriched_csv, index=False)

    conn = sqlite3.connect(str(user_db))
    db_mod._create_tables(conn)
    conn.executemany(
        """
        INSERT INTO risk_flags
            (ts_code, name, industry, debt_ratio_pct, goodwill_intangibles_pct,
             controller_pledge_pct, is_st, has_major_event, major_event_text, risk_level)
        VALUES (?, ?, '银行', ?, ?, ?, ?, ?, ?, 'low')
        """,
        [
            # safe
            ("600001.SH", "正常优质", 10.0, 1.0, 5.0, 0, 0, ""),
            # fails all three negatives
            ("600002.SH", "财务风险股", 90.0, 80.0, 80.0, 0, 0, ""),
            # non-ST major event flag
            ("600003.SH", "重大事件股", 10.0, 1.0, 5.0, 0, 1, ""),
            # ST only via name
            ("600004.SH", "*ST风险股", 10.0, 1.0, 5.0, 0, 0, ""),
            # ST only via risk_flags.is_st
            ("600005.SH", "风险标记股", 10.0, 1.0, 5.0, 1, 0, ""),
            # major event keyword only (matches production keyword "造假")
            ("600006.SH", "造假关键词股", 10.0, 1.0, 5.0, 0, 0, "公司涉嫌财务造假"),
        ],
    )
    conn.commit()
    conn.close()
    return base_csv, enriched_csv, user_db


def _write_cfg(tmp_path: Path, cfg: dict) -> Path:
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    cfg_path = cfg_dir / "scoring.yaml"
    cfg_path.write_text(yaml.safe_dump(cfg, allow_unicode=True), encoding="utf-8")
    return cfg_path


def test_production_config_keeps_risk_flags_but_excludes_st(tmp_path):
    """config/scoring.yaml (hard_filter: false) excludes only ST; risk flags stay in pool."""
    prod_cfg = yaml.safe_load((PROJECT_ROOT / "config" / "scoring.yaml").read_text(encoding="utf-8"))
    assert prod_cfg["negatives"]["hard_filter"] is False
    assert prod_cfg["major_events"]["hard_filter"] is False
    assert prod_cfg["exclusions"]["exclude_if_st_in_name"] is True

    cfg_path = tmp_path / "scoring.yaml"
    cfg_path.write_text((PROJECT_ROOT / "config" / "scoring.yaml").read_text(encoding="utf-8"), encoding="utf-8")
    base_csv, enriched_csv, user_db = _write_inputs(tmp_path)

    res = scoring.run_scoring(
        config_path=str(cfg_path),
        base_path=str(base_csv),
        enriched_path=str(enriched_csv),
        user_db_path=str(user_db),
        write_csv=False,
    )
    codes = {r["ts_code"] for r in res["data"]}
    # Non-ST stocks with negative financial flags / major events / keywords are KEPT
    assert {"600001.SH", "600002.SH", "600003.SH", "600006.SH"} <= codes
    # ST stocks are hard-excluded by name and by risk_flags.is_st
    assert "600004.SH" not in codes
    assert "600005.SH" not in codes

    conn = sqlite3.connect(str(user_db))
    db_codes = {r[0] for r in conn.execute("SELECT ts_code FROM stock_pool").fetchall()}
    conn.close()
    assert db_codes == {"600001.SH", "600002.SH", "600003.SH", "600006.SH"}


def test_hard_filter_omitted_defaults_true_for_backward_compatibility(tmp_path):
    cfg = _minimal_cfg()
    assert "hard_filter" not in cfg["negatives"]
    assert "hard_filter" not in cfg["major_events"]
    cfg_path = _write_cfg(tmp_path, cfg)
    base_csv, enriched_csv, user_db = _write_inputs(tmp_path)

    res = scoring.run_scoring(
        config_path=str(cfg_path),
        base_path=str(base_csv),
        enriched_path=str(enriched_csv),
        user_db_path=str(user_db),
        write_csv=False,
    )
    codes = {r["ts_code"] for r in res["data"]}
    assert codes == {"600001.SH"}


def test_st_flag_still_excluded_when_name_exclusion_disabled_and_filters_soft(tmp_path):
    """R1-1: risk_flags.is_st independently hard-excludes even if exclude_if_st_in_name=false."""
    cfg = _minimal_cfg()
    cfg["negatives"]["hard_filter"] = False
    cfg["major_events"]["hard_filter"] = False
    cfg["exclusions"]["exclude_if_st_in_name"] = False
    cfg_path = _write_cfg(tmp_path, cfg)
    base_csv, enriched_csv, user_db = _write_inputs(tmp_path)

    res = scoring.run_scoring(
        config_path=str(cfg_path),
        base_path=str(base_csv),
        enriched_path=str(enriched_csv),
        user_db_path=str(user_db),
        write_csv=False,
    )
    codes = {r["ts_code"] for r in res["data"]}
    # is_st=1 in risk_flags is still hard-excluded independently of name matching
    assert "600005.SH" not in codes
    # name-based ST gating is disabled, and soft risk flags no longer hard-exclude
    assert codes == {"600001.SH", "600002.SH", "600003.SH", "600004.SH", "600006.SH"}


def test_settings_validation_hard_filter_bool_only():
    base_cfg = yaml.safe_load((PROJECT_ROOT / "config" / "scoring.yaml").read_text(encoding="utf-8"))
    for section in ("negatives", "major_events"):
        for valid in (True, False):
            cfg = copy.deepcopy(base_cfg)
            cfg[section]["hard_filter"] = valid
            settings_api._validate_scoring_yaml(cfg)
        for bad in ("false", 123, None, [], {}):
            cfg = copy.deepcopy(base_cfg)
            cfg[section]["hard_filter"] = bad
            with pytest.raises(ValueError):
                settings_api._validate_scoring_yaml(cfg)
