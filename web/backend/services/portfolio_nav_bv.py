# -*- coding: utf-8 -*-
"""
Read-only share-based Account NAV & Underlying Net Assets (BV / Tangible BV) service.

Key guarantees:
1. Per-account independent calculation (also supports account_id='all' across real accounts,
   strictly excluding orphan/test accounts not present in `accounts` table).
2. Share-based unit NAV & Cash-flow-neutral Underlying BV Compounding Index:
   - Raw per-share `bv = total_bv / shares` preserves `NAV'_t / BV'_t == PB_all_t` in raw PB view.
   - Separate share-method `bv_comp` / `tbv_comp` indices (`B_pre = total_bv - cf_t`) eliminate
     pure cash deposit/withdrawal dilution in normalized compounding view and return attribution.
   - Empty-account hiatus (`S_{t-1} == 0`) flatlines `NAV_last` / `BV_comp_last` and resumes cleanly.
   - `capital_flows.flow_type == 'FEE'` deducts cash directly as internal expense (never in `CF_t`).
   - Absorption mergers (`MERGE_OUT` + 0-cost allotment `BUY` within 25 days) align to `MERGE_OUT` date.
3. Strictly point-in-time (zero look-ahead):
   - Multi-version financials preserved by `(ts_code, period_end, announce_date)` with `announce_date <= t`.
   - A-share overall curve & PB historical percentiles strictly filtered by `effective_date <= t` / `end_date`.
   - ROE breakdown evaluated at actual `end_date` over consistent non-null TTM sample; `ex_top3_loss`
     only excludes actual loss-makers (`ttm_profit < 0`).
4. Snapshot baseline reconciliation & HK raw unadjusted pricing:
   - Reconciles against `holdings`, `accounts.cash_balance`, and `stock_cost_baselines` so snapshot-seeded
     accounts do not drop baseline positions or fabricate cash on subsequent sells.
   - Reads unadjusted HK closes + explicit currency from `reference_data.db -> hk_raw_daily` without
     cross-counter silent substitution.
"""
from __future__ import annotations

import bisect
import calendar
from copy import deepcopy
import json
import math
import re
import sqlite3
import statistics
from collections import defaultdict
from datetime import date, timedelta
from typing import Any, Optional

from scripts.etl.tdx_sync.capital_review import CAPITAL_CATEGORIES
from web.backend.services.asset_history import quantity_delta
from web.backend.utils import from_cents, to_cents, tx_cash_cents

CALENDAR_PROXY_CODES = ("000001.SZ", "600519.SH", "601398.SH", "601318.SH")
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def is_a_share(code: str) -> bool:
    return (
        (code.endswith(".SZ") and code.startswith(("00", "30")))
        or (code.endswith(".SH") and code.startswith(("60", "68")))
        or code.endswith(".BJ")
    )


def _validate_iso_date(val: Optional[str], field_name: str) -> Optional[str]:
    if val is None or val == "":
        return None
    s = str(val).strip()
    if not _ISO_DATE_RE.match(s):
        raise ValueError(f"{field_name} 日期格式无效（要求 YYYY-MM-DD）: {val!r}")
    try:
        date.fromisoformat(s)
    except ValueError as exc:
        raise ValueError(f"{field_name} 不是合法日历日期: {val!r}") from exc
    return s


def _month_end_iso(ym: str) -> str:
    y, m = int(ym[:4]), int(ym[5:7])
    last_d = calendar.monthrange(y, m)[1]
    return f"{y:04d}-{m:02d}-{last_d:02d}"


def _has_table(conn: Optional[sqlite3.Connection], name: str) -> bool:
    if conn is None:
        return False
    return bool(
        conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
        ).fetchone()
    )


def _table_cols(conn: sqlite3.Connection, name: str) -> set[str]:
    if not _has_table(conn, name):
        return set()
    return {str(r[1]) for r in conn.execute(f"PRAGMA table_info({name})").fetchall()}


def _calc_xirr(cashflows: list[tuple[date, float]]) -> Optional[float]:
    if not cashflows or len(cashflows) < 2:
        return None
    t0 = cashflows[0][0]
    days = [(d - t0).days / 365.0 for d, _ in cashflows]
    amts = [a for _, a in cashflows]
    if all(a >= 0 for a in amts) or all(a <= 0 for a in amts):
        return None

    def npv(r: float) -> float:
        return sum(a / ((1.0 + r) ** t) for a, t in zip(amts, days))

    lo, hi = -0.95, 5.0
    f_lo, f_hi = npv(lo), npv(hi)
    if f_lo * f_hi > 0:
        return None
    for _ in range(100):
        mid = (lo + hi) / 2.0
        f_mid = npv(mid)
        if abs(f_mid) < 1e-6 or (hi - lo) < 1e-8:
            return mid
        if f_lo * f_mid <= 0:
            hi, f_hi = mid, f_mid
        else:
            lo, f_lo = mid, f_mid
    return (lo + hi) / 2.0


def _max_drawdown(series: list[tuple[str, float]]) -> dict[str, Any]:
    peak = -1.0
    peak_d = ""
    mdd = 0.0
    mdd_peak = ""
    mdd_trough = ""
    for d, v in series:
        if v > peak:
            peak = v
            peak_d = d
        dd = (v - peak) / peak if peak > 0 else 0.0
        if dd < mdd:
            mdd = dd
            mdd_peak = peak_d
            mdd_trough = d
    return {
        "pct": round(mdd * 100.0, 2),
        "peak_date": mdd_peak or None,
        "trough_date": mdd_trough or None,
    }


def _percentile(sorted_vals: list[float], p: float) -> Optional[float]:
    if not sorted_vals:
        return None
    k = (len(sorted_vals) - 1) * p
    f = math.floor(k)
    c = math.ceil(k)
    return sorted_vals[f] + (sorted_vals[c] - sorted_vals[f]) * (k - f)


def _align_merger_allotments(tx_rows: list[dict]) -> list[dict]:
    """
    Two-pass 1-to-1 alignment of absorption merger allotment rows (`MERGE_IN` or 0-amount `BUY`)
    to their paired `MERGE_OUT` date:
      Pass 1: Lock all valid explicit `merge_peer_id` pairs (forward or reverse, same account, 0..45 days)
              so tag candidates can never preempt an explicit peer link.
      Pass 2: Among remaining unmatched rows with non-empty `pair_tag`, filter unconsumed `MERGE_OUT`
              candidates by valid 0..45 day window first, and match only when unambiguous (1-to-1).
    """
    merge_outs_by_id: dict[int, dict] = {}
    merge_outs_by_tag: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for r in tx_rows:
        if r.get("trans_type") == "MERGE_OUT":
            rid = r.get("id")
            if rid is not None:
                merge_outs_by_id[int(rid)] = r
            tag = str(r.get("pair_tag") or "").strip()
            if tag:
                merge_outs_by_tag[(str(r["account_id"]), tag)].append(r)

    rev_peer: dict[int, list[dict]] = defaultdict(list)
    for mo in merge_outs_by_id.values():
        peer_id = mo.get("merge_peer_id")
        if peer_id is not None:
            try:
                rev_peer[int(peer_id)].append(mo)
            except (TypeError, ValueError):
                pass

    def _is_valid_window(mo_row: dict, in_row: dict) -> bool:
        mo_dt = date.fromisoformat(str(mo_row["date"]))
        in_dt = date.fromisoformat(str(in_row["date"]))
        return 0 <= (in_dt - mo_dt).days <= 45

    def _is_allotment_candidate(row: dict) -> bool:
        tt = row.get("trans_type")
        return tt == "MERGE_IN" or (tt == "BUY" and float(row.get("total_amt") or 0.0) == 0.0)

    consumed_mo_ids: set[int] = set()
    matched_mo_by_idx: dict[int, dict] = {}

    # Pass 1: Explicit merge_peer_id matching
    for idx, r in enumerate(tx_rows):
        if not _is_allotment_candidate(r):
            continue
        matched_mo: Optional[dict] = None
        peer_id = r.get("merge_peer_id")
        if peer_id is not None:
            try:
                cand = merge_outs_by_id.get(int(peer_id))
                if (
                    cand
                    and str(cand["account_id"]) == str(r["account_id"])
                    and int(cand["id"]) not in consumed_mo_ids
                    and _is_valid_window(cand, r)
                ):
                    matched_mo = cand
            except (TypeError, ValueError):
                pass
        if matched_mo is None and r.get("id") is not None:
            for cand in rev_peer.get(int(r["id"]), []):
                if (
                    str(cand["account_id"]) == str(r["account_id"])
                    and int(cand["id"]) not in consumed_mo_ids
                    and _is_valid_window(cand, r)
                ):
                    matched_mo = cand
                    break
        if matched_mo is not None:
            consumed_mo_ids.add(int(matched_mo["id"]))
            matched_mo_by_idx[idx] = matched_mo

    # Pass 2: Unambiguous date-valid pair_tag matching among remaining unmatched candidates
    unmatched_by_tag: dict[tuple[str, str], list[int]] = defaultdict(list)
    for idx, r in enumerate(tx_rows):
        if idx in matched_mo_by_idx or not _is_allotment_candidate(r):
            continue
        tag = str(r.get("pair_tag") or "").strip()
        if tag:
            unmatched_by_tag[(str(r["account_id"]), tag)].append(idx)

    for (aid, tag), idxs in unmatched_by_tag.items():
        if len(idxs) != 1:
            # Ambiguous multiple unmatched allotments sharing the same pair_tag -> skip automatic shift
            continue
        idx = idxs[0]
        r = tx_rows[idx]
        valid_cands = [
            cand
            for cand in merge_outs_by_tag.get((aid, tag), [])
            if int(cand["id"]) not in consumed_mo_ids and _is_valid_window(cand, r)
        ]
        if len(valid_cands) == 1:
            chosen = valid_cands[0]
            consumed_mo_ids.add(int(chosen["id"]))
            matched_mo_by_idx[idx] = chosen

    out: list[dict] = []
    for idx, r in enumerate(tx_rows):
        rc = dict(r)
        matched = matched_mo_by_idx.get(idx)
        if matched is not None:
            rc["orig_date"] = rc["date"]
            rc["date"] = str(matched["date"])
        out.append(rc)

    out.sort(
        key=lambda x: (
            str(x["date"]),
            int(x["source_seq"]) if x.get("source_seq") is not None else int(x.get("id") or 0),
            int(x.get("id") or 0),
        )
    )
    return out


def _load_financials_for_codes(
    target_codes: set[str], mconn: sqlite3.Connection
) -> dict[str, tuple[list[str], list[dict]]]:
    """
    Load multi-version point-in-time financials strictly indexed by announce_date <= t.
    Revisions of the same period_end with a later announce_date never overwrite earlier
    versions prior to the revision's announce_date.
    """
    if not target_codes or not _has_table(mconn, "tdx_financial_history"):
        return {}
    versions_by_key: dict[tuple[str, str, str], dict] = {}
    ph = ",".join("?" * len(target_codes))
    sorted_codes = sorted(target_codes)

    cols = _table_cols(mconn, "tdx_financial_history")
    sel_gw = "goodwill" if "goodwill" in cols else "NULL AS goodwill"
    sel_ttm = "parent_profit_ttm" if "parent_profit_ttm" in cols else "NULL AS parent_profit_ttm"
    sel_ver = "announce_date_verified" if "announce_date_verified" in cols else "1 AS announce_date_verified"

    for r in mconn.execute(
        f"""SELECT ts_code, period_end, announce_date, parent_equity, report_shares,
                   {sel_gw}, {sel_ttm}, {sel_ver}
            FROM tdx_financial_history
            WHERE ts_code IN ({ph}) AND parent_equity IS NOT NULL""",
        sorted_codes,
    ):
        code = str(r["ts_code"])
        pe = str(r["period_end"])
        ann = str(r["announce_date"])
        if not pe or not ann or ann < pe:
            continue
        versions_by_key[(code, pe, ann)] = {
            "period_end": pe,
            "announce_date": ann,
            "announce_date_verified": bool(r["announce_date_verified"]),
            "parent_equity": float(r["parent_equity"]),
            "goodwill": float(r["goodwill"]) if r["goodwill"] is not None else 0.0,
            "parent_profit_ttm": float(r["parent_profit_ttm"]) if r["parent_profit_ttm"] is not None else None,
            "report_shares": float(r["report_shares"]) if r["report_shares"] else None,
        }

    # Overlay from records(source='financial'), keyed by (code, pe, ann) so later revisions coexist!
    if _has_table(mconn, "records"):
        for code, raw in mconn.execute(
            f"SELECT ts_code, payload FROM records WHERE source='financial' AND ts_code IN ({ph})",
            sorted_codes,
        ):
            rec = json.loads(raw)
            pe = str(rec.get("period_end") or "")
            ann = str(rec.get("announce_date") or "")
            eq = rec.get("parent_equity")
            if not pe or not ann or eq is None or ann < pe:
                continue
            versions_by_key[(str(code), pe, ann)] = {
                "period_end": pe,
                "announce_date": ann,
                "announce_date_verified": True,
                "parent_equity": float(eq),
                "goodwill": float(rec["goodwill"]) if rec.get("goodwill") is not None else 0.0,
                "parent_profit_ttm": float(rec["parent_profit_ttm"]) if rec.get("parent_profit_ttm") is not None else None,
                "report_shares": float(rec["report_shares"]) if rec.get("report_shares") else None,
            }

    grouped: dict[str, list[dict]] = defaultdict(list)
    for (code, _, _), rec in versions_by_key.items():
        grouped[code].append(rec)

    # Build monotonic effective-state step function per stock as announce_date advances:
    # At any announce_date `a`, the active report is the one among all versions with `ann <= a`
    # that maximizes `(period_end, announce_date)`.
    indexed: dict[str, tuple[list[str], list[dict]]] = {}
    for code, items in grouped.items():
        items.sort(key=lambda x: (x["announce_date"], x["period_end"]))
        dates: list[str] = []
        vals: list[dict] = []
        best: Optional[dict] = None
        for item in items:
            if best is None or (item["period_end"], item["announce_date"]) >= (
                best["period_end"],
                best["announce_date"],
            ):
                best = item
                if dates and dates[-1] == item["announce_date"]:
                    vals[-1] = best
                else:
                    dates.append(item["announce_date"])
                    vals.append(best)
        if dates:
            indexed[code] = (dates, vals)
    return indexed


def _load_gbbq_capital(
    target_codes: set[str], mconn: sqlite3.Connection
) -> dict[str, tuple[list[str], list[float]]]:
    if not target_codes or not _has_table(mconn, "records"):
        return {}
    ph = ",".join("?" * len(target_codes))
    per_stock: dict[str, dict[str, float]] = {}
    for code, raw in mconn.execute(
        f"SELECT ts_code, payload FROM records WHERE source='gbbq' AND ts_code IN ({ph})",
        sorted(target_codes),
    ):
        item = json.loads(raw)
        if item.get("category") not in CAPITAL_CATEGORIES:
            continue
        ev_date = item.get("event_date") or ""
        v4 = item.get("value4")
        if not ev_date or v4 is None:
            continue
        shares = float(v4) * 10000.0
        if shares > 0:
            per_stock.setdefault(str(code), {})[str(ev_date)] = shares
    out = {}
    for code, mp in per_stock.items():
        ds = sorted(mp.keys())
        out[code] = (ds, [mp[d] for d in ds])
    return out


def _get_latest_fin(code: str, day: str, fin_map: dict[str, tuple[list[str], list[dict]]]) -> Optional[dict]:
    entry = fin_map.get(code)
    if not entry:
        return None
    ds, vals = entry
    idx = bisect.bisect_right(ds, day) - 1
    return vals[idx] if idx >= 0 else None


def _get_total_shares(
    code: str,
    day: str,
    gbbq_map: dict[str, tuple[list[str], list[float]]],
    fin_rec: Optional[dict],
) -> Optional[float]:
    gbbq_sh = None
    gbbq_dt = ""
    entry = gbbq_map.get(code)
    if entry:
        ds, vals = entry
        idx = bisect.bisect_right(ds, day) - 1
        if idx >= 0:
            gbbq_dt = ds[idx]
            gbbq_sh = vals[idx]
    rep_sh = fin_rec["report_shares"] if (fin_rec and fin_rec.get("report_shares")) else None
    rep_dt = fin_rec["period_end"] if fin_rec else ""
    if gbbq_sh is not None and gbbq_sh > 0:
        if rep_sh and rep_sh > 0 and rep_dt > gbbq_dt:
            return rep_sh
        return gbbq_sh
    return rep_sh


def _load_market_point_in_time(
    mconn: sqlite3.Connection, cutoff_date: Optional[str] = None
) -> dict[str, Any]:
    """
    Build strictly point-in-time A-share market series with zero look-ahead:
    - ALL raw inputs are pre-filtered by `effective_date <= cutoff_date` BEFORE monthly grouping,
      so adding future intra-month observations after `cutoff_date` can NEVER overwrite or drop
      an earlier visible observation!
    """
    monthly_by_ym: dict[str, dict[str, Any]] = {}
    if _has_table(mconn, "csindex_history_monthly"):
        cols = _table_cols(mconn, "csindex_history_monthly")
        sel_td = "trade_date" if "trade_date" in cols else "NULL AS trade_date"
        for r in mconn.execute(
            f"""SELECT year_month, {sel_td}, total_mv_high, total_mv_low, pb_close, net_assets
                FROM csindex_history_monthly
                WHERE year_month >= '2003-11'
                ORDER BY year_month ASC"""
        ):
            ym = str(r["year_month"])
            td = str(r["trade_date"])[:10] if r["trade_date"] else _month_end_iso(ym)
            if cutoff_date and td > cutoff_date:
                continue
            pb = float(r["pb_close"]) if r["pb_close"] is not None else None
            eq = float(r["net_assets"]) if r["net_assets"] is not None else None
            mv = (eq * pb) if (eq and pb) else (float(r["total_mv_high"]) if r["total_mv_high"] is not None else None)
            monthly_by_ym[ym] = {"eff_date": td, "ym": ym, "pb": pb, "mv": mv, "net_assets": eq}

    daily_off_pb: dict[str, float] = {}
    if _has_table(mconn, "csindex_official_pb"):
        cols = _table_cols(mconn, "csindex_official_pb")
        where_extra = " AND industry_name = '沪深市场'" if "industry_name" in cols else ""
        cutoff_sql = " AND substr(trade_date, 1, 10) <= ?" if cutoff_date else ""
        params = (cutoff_date,) if cutoff_date else ()
        for r in mconn.execute(
            f"SELECT trade_date, pb FROM csindex_official_pb WHERE pb IS NOT NULL{where_extra}{cutoff_sql} ORDER BY trade_date ASC",
            params,
        ):
            td = str(r["trade_date"])[:10]
            daily_off_pb[td] = float(r["pb"])
            ym = td[:7]
            if ym in monthly_by_ym and td >= monthly_by_ym[ym]["eff_date"]:
                monthly_by_ym[ym]["eff_date"] = td
                monthly_by_ym[ym]["pb"] = float(r["pb"])
                if monthly_by_ym[ym]["net_assets"]:
                    monthly_by_ym[ym]["mv"] = monthly_by_ym[ym]["net_assets"] * float(r["pb"])

    daily_agg: dict[str, dict[str, float]] = {}
    if _has_table(mconn, "market_aggregate_run") and _has_table(mconn, "market_aggregate_current"):
        cutoff_sql = " WHERE substr(r.trade_date, 1, 10) <= ?" if cutoff_date else ""
        params = (cutoff_date,) if cutoff_date else ()
        for r in mconn.execute(
            f"SELECT r.trade_date, r.payload FROM market_aggregate_current c JOIN market_aggregate_run r ON r.id=c.run_id{cutoff_sql} ORDER BY r.trade_date ASC",
            params,
        ):
            td = str(r["trade_date"])[:10]
            if cutoff_date and td > cutoff_date:
                continue
            p = json.loads(r["payload"])
            csi = p.get("csindex") or {}
            am = csi.get("all_market") or {}
            if csi.get("pb") is not None and am.get("market_value") and am.get("parent_equity"):
                pb_v = daily_off_pb.get(td, float(csi["pb"]))
                eq_v = float(am["parent_equity"]) / 1e12
                mv_v = float(am["market_value"]) / 1e12
                daily_agg[td] = {"eff_date": td, "pb": pb_v, "mv": mv_v, "net_assets": eq_v}
                ym = td[:7]
                if ym not in monthly_by_ym or td >= monthly_by_ym[ym]["eff_date"]:
                    monthly_by_ym[ym] = {"eff_date": td, "ym": ym, "pb": pb_v, "mv": mv_v, "net_assets": eq_v}

    pit_map: dict[str, dict[str, Optional[float]]] = {}
    for item in sorted(monthly_by_ym.values(), key=lambda x: x["eff_date"]):
        pit_map[item["eff_date"]] = {
            "pb": item["pb"],
            "mv": item["mv"],
            "net_assets": item["net_assets"],
        }

    eq_anchors = sorted(
        [(d, v["net_assets"]) for d, v in pit_map.items() if v.get("net_assets") is not None]
        + [(d, v["net_assets"]) for d, v in daily_agg.items() if v.get("net_assets") is not None],
        key=lambda x: x[0],
    )
    eq_dates = [x[0] for x in eq_anchors]
    eq_vals = [x[1] for x in eq_anchors]

    for td, pb_v in sorted(daily_off_pb.items()):
        idx = bisect.bisect_right(eq_dates, td) - 1
        eq_v = eq_vals[idx] if idx >= 0 else None
        mv_v = (eq_v * pb_v) if (eq_v is not None) else None
        prev = pit_map.get(td)
        pit_map[td] = {
            "pb": pb_v,
            "net_assets": prev["net_assets"] if (prev and prev.get("net_assets") is not None) else eq_v,
            "mv": (prev["net_assets"] * pb_v) if (prev and prev.get("net_assets") is not None) else mv_v,
        }

    for td, item in sorted(daily_agg.items()):
        pit_map[td] = {"pb": item["pb"], "mv": item["mv"], "net_assets": item["net_assets"]}

    pit_dates = sorted(pit_map.keys())
    pit_vals = [pit_map[d] for d in pit_dates]
    monthly_samples = sorted(monthly_by_ym.values(), key=lambda x: x["eff_date"])

    return {
        "pit_dates": pit_dates,
        "pit_vals": pit_vals,
        "monthly_samples": monthly_samples,
    }


def _compute_pb_percentiles_as_of(monthly_samples: list[dict], cutoff_date: str) -> dict[str, Any]:
    """Compute historical A-share PB percentiles strictly using monthly observations with eff_date <= cutoff_date."""
    eligible = [m for m in monthly_samples if m["eff_date"] <= cutoff_date and m.get("pb") is not None]
    sorted_pbs = sorted(float(m["pb"]) for m in eligible)
    return {
        "p20": round(_percentile(sorted_pbs, 0.20), 4) if sorted_pbs else None,
        "p50": round(_percentile(sorted_pbs, 0.50), 4) if sorted_pbs else None,
        "p80": round(_percentile(sorted_pbs, 0.80), 4) if sorted_pbs else None,
        "sample_months": len(sorted_pbs),
        "start_month": eligible[0]["ym"] if eligible else None,
        "end_month": eligible[-1]["ym"] if eligible else None,
    }


def _load_benchmark_h00300(rconn: Optional[sqlite3.Connection]) -> tuple[list[str], list[float]]:
    if not _has_table(rconn, "benchmark_daily"):
        return [], []
    rows = rconn.execute(
        "SELECT trade_date, close FROM benchmark_daily WHERE code='H00300' AND close > 0 ORDER BY trade_date ASC"
    ).fetchall()
    return [str(r["trade_date"]) for r in rows], [float(r["close"]) for r in rows]


def _compute_roe_detail_from_items(
    roe_items: list[tuple[str, str, float, float, Optional[float]]]
) -> Optional[dict[str, Any]]:
    """
    Compute multi-caliber ROE(TTM) strictly over holdings that have non-null TTM profit and positive equity.
    `roe_items` tuples: (ts_code, name, mv_i, eq_i, ttm_i_or_none).
    """
    valid = [
        (code, nm, mv_i, eq_i, ttm_i, ttm_i / eq_i * 100.0)
        for code, nm, mv_i, eq_i, ttm_i in roe_items
        if ttm_i is not None and eq_i > 0
    ]
    if not valid:
        return None
    tot_eq = sum(x[3] for x in valid)
    tot_ttm = sum(x[4] for x in valid)
    tot_mv = sum(x[2] for x in valid)
    roes = [x[5] for x in valid]
    mv_w_roe = (sum(x[2] * x[5] for x in valid) / tot_mv) if tot_mv > 0 else None

    # Exclude ONLY actual loss-makers (ttm_i < 0), up to top 3 largest negative TTM drags
    by_ttm = sorted(valid, key=lambda x: x[4])
    loss_drags = [x for x in by_ttm if x[4] < 0][:3]
    drag_codes = {x[0] for x in loss_drags}
    kept = [x for x in valid if x[0] not in drag_codes]
    kept_eq = sum(x[3] for x in kept)
    ex3_roe = (sum(x[4] for x in kept) / kept_eq * 100.0) if kept_eq > 0 else (tot_ttm / tot_eq * 100.0 if tot_eq > 0 else None)

    return {
        "equity_weighted": round(tot_ttm / tot_eq * 100.0, 2) if tot_eq > 0 else None,
        "mv_weighted": round(mv_w_roe, 2) if mv_w_roe is not None else None,
        "median": round(statistics.median(roes), 2) if roes else None,
        "ex_top3_loss": round(ex3_roe, 2) if ex3_roe is not None else None,
        "covered_count": len(valid),
        "top3_drags": [
            {
                "ts_code": x[0],
                "name": x[1],
                "ttm_profit": round(x[4], 2),
                "roe": round(x[5], 1),
            }
            for x in loss_drags
        ],
    }


def build_account_base_series(
    uconn: sqlite3.Connection,
    mconn: sqlite3.Connection,
    rconn: Optional[sqlite3.Connection],
    account_id: str,
) -> dict[str, Any]:
    """Build full-history daily share-based base series for one account (or 'all' real accounts)."""
    real_accounts = [
        dict(r)
        for r in uconn.execute(
            "SELECT id, name, cash_balance, reserve_cash FROM accounts ORDER BY display_order, id"
        )
    ]
    real_ids = [a["id"] for a in real_accounts]
    if account_id == "all":
        target_accs = real_accounts
        target_ids = real_ids
        account_name = "全部账户"
    else:
        matched = [a for a in real_accounts if a["id"] == account_id]
        if not matched:
            raise ValueError(f"账户不存在: {account_id}")
        target_accs = matched
        target_ids = [account_id]
        account_name = matched[0]["name"]

    if not target_ids:
        return {
            "account_id": account_id,
            "account_name": account_name,
            "first_valid_date": None,
            "latest_date": None,
            "daily": [],
            "rebalances": [],
            "reconciliation": {"has_snapshot_baseline": False, "truncated_reason": None},
        }

    ph_acc = ",".join("?" * len(target_ids))
    tx_rows = [
        dict(r)
        for r in uconn.execute(
            f"""SELECT * FROM transactions
                WHERE account_id IN ({ph_acc})
                  AND COALESCE(is_unbooked, 0) = 0
                ORDER BY date ASC, COALESCE(source_seq, id) ASC, id ASC""",
            target_ids,
        )
    ]
    tx_rows = _align_merger_allotments(tx_rows)

    flow_rows = [
        dict(r)
        for r in uconn.execute(
            f"SELECT * FROM capital_flows WHERE account_id IN ({ph_acc}) ORDER BY date ASC, id ASC",
            target_ids,
        )
    ]
    repo_rows = (
        [
            dict(r)
            for r in uconn.execute(
                f"""SELECT * FROM repo_trades
                    WHERE account_id IN ({ph_acc})
                      AND status='CLOSED' AND return_date IS NOT NULL
                    ORDER BY return_date ASC, id ASC""",
                target_ids,
            )
        ]
        if _has_table(uconn, "repo_trades")
        else []
    )

    # Read current holdings & explicit stock_cost_baselines anchors
    has_holdings_tbl = _has_table(uconn, "holdings")
    holdings_cols = _table_cols(uconn, "holdings")
    cur_holdings: dict[tuple[str, str], int] = {}
    cur_holding_costs: dict[tuple[str, str], float] = {}
    holding_snaps: dict[tuple[str, str], str] = {}
    snapshot_dates: list[str] = []

    if has_holdings_tbl:
        sel_snap = "snapshot_as_of" if "snapshot_as_of" in holdings_cols else "NULL AS snapshot_as_of"
        sel_cost = "total_cost" if "total_cost" in holdings_cols else "0.0 AS total_cost"
        for r in uconn.execute(
            f"SELECT account_id, ts_code, quantity, {sel_cost}, {sel_snap} FROM holdings WHERE account_id IN ({ph_acc})",
            target_ids,
        ):
            q = int(r["quantity"] or 0)
            k = (str(r["account_id"]), str(r["ts_code"]))
            if q != 0:
                cur_holdings[k] = q
                cur_holding_costs[k] = float(r["total_cost"] or 0.0)
            if r["snapshot_as_of"]:
                s_dt = str(r["snapshot_as_of"])[:10]
                holding_snaps[k] = s_dt
                snapshot_dates.append(s_dt)

    explicit_baselines: dict[tuple[str, str], dict[str, Any]] = {}
    if _has_table(uconn, "stock_cost_baselines"):
        b_cols = _table_cols(uconn, "stock_cost_baselines")
        sel_b_snap = "snapshot_as_of" if "snapshot_as_of" in b_cols else "NULL AS snapshot_as_of"
        sel_b_cost = "baseline_cost" if "baseline_cost" in b_cols else "0.0 AS baseline_cost"
        for r in uconn.execute(
            f"SELECT account_id, ts_code, baseline_qty, {sel_b_cost}, {sel_b_snap} FROM stock_cost_baselines WHERE account_id IN ({ph_acc})",
            target_ids,
        ):
            k = (str(r["account_id"]), str(r["ts_code"]))
            s_dt = str(r["snapshot_as_of"])[:10] if r["snapshot_as_of"] else None
            explicit_baselines[k] = {
                "qty": int(r["baseline_qty"] or 0),
                "cost": float(r["baseline_cost"] or 0.0),
                "as_of": s_dt,
            }
            if s_dt:
                snapshot_dates.append(s_dt)

    # Determine per-position snapshot anchor cutoff date ONLY when a persisted baseline quantity anchor exists
    # (or when holdings.snapshot_as_of has zero subsequent transactions so holdings.quantity IS the persisted anchor).
    post_snap_tx_cnt: dict[tuple[str, str], int] = defaultdict(int)
    for r in tx_rows:
        k = (str(r["account_id"]), str(r["ts_code"]))
        s_dt = holding_snaps.get(k)
        ledger_d = str(r.get("orig_date") or r["date"])
        if s_dt and k not in explicit_baselines and ledger_d > s_dt:
            post_snap_tx_cnt[k] += 1

    anchor_cutoff_by_key: dict[tuple[str, str], str] = {}
    unanchored_snap_keys: set[tuple[str, str]] = set()
    for k, b_info in explicit_baselines.items():
        if b_info["as_of"]:
            anchor_cutoff_by_key[k] = b_info["as_of"]
    for k, s_dt in holding_snaps.items():
        if k not in explicit_baselines and s_dt:
            if post_snap_tx_cnt[k] == 0:
                # No trades after snapshot_as_of -> current holdings.quantity & total_cost ARE the immutable snapshot anchor
                explicit_baselines[k] = {
                    "qty": cur_holdings.get(k, 0),
                    "cost": cur_holding_costs.get(k, 0.0),
                    "as_of": s_dt,
                }
                anchor_cutoff_by_key[k] = s_dt
            else:
                # Has holdings.snapshot_as_of + subsequent trades, but missing stock_cost_baselines initial anchor!
                anchor_cutoff_by_key[k] = s_dt
                unanchored_snap_keys.add(k)

    account_anchor_floor = max(snapshot_dates) if snapshot_dates else ""

    events: dict[str, dict[str, Any]] = defaultdict(lambda: {"cash": 0, "cf": 0, "tx_list": []})
    replay_cash_by_acc: dict[str, int] = defaultdict(int)
    replay_qty_by_key: dict[tuple[str, str], int] = defaultdict(int)
    replay_cost_delta_by_key: dict[tuple[str, str], float] = defaultdict(float)
    zero_amt_merges: set[tuple[str, str]] = set()

    for r in tx_rows:
        d = str(r["date"])
        ledger_d = str(r.get("orig_date") or r["date"])
        aid = str(r["account_id"])
        code = str(r["ts_code"])
        k = (aid, code)
        # Cash is reconciled at account level from current cash_balance;
        # Whether a transaction is already baked into a broker snapshot depends on its actual ledger booking date
        # (`orig_date` before merger valuation shift), NEVER the shifted valuation date!
        c_delta = tx_cash_cents(r["trans_type"], r["total_amt"], r["fee"], r["stamp_tax"])
        events[ledger_d]["cash"] += c_delta
        replay_cash_by_acc[aid] += c_delta
        if k in anchor_cutoff_by_key and ledger_d <= anchor_cutoff_by_key[k]:
            continue
        events[d]["tx_list"].append(r)
        if r["trans_type"] == "MERGE_OUT":
            amt = abs(int(r["amount"] or 0))
            if amt > 0:
                replay_qty_by_key[k] -= amt
            else:
                zero_amt_merges.add(k)
        else:
            dq = quantity_delta(r)
            replay_qty_by_key[k] += dq
            if r["trans_type"] == "BUY":
                replay_cost_delta_by_key[k] += float(r.get("total_amt") or 0.0) + float(r.get("inherited_cost") or 0.0)
            elif r["trans_type"] == "MERGE_IN":
                replay_cost_delta_by_key[k] += float(r.get("inherited_cost") or 0.0)

    for r in flow_rows:
        d = str(r["date"])
        aid = str(r["account_id"])
        c = to_cents(r["amount"])
        ft = r["flow_type"]
        if ft == "DEPOSIT":
            events[d]["cash"] += c
            events[d]["cf"] += c
            replay_cash_by_acc[aid] += c
        elif ft == "WITHDRAW":
            events[d]["cash"] -= c
            events[d]["cf"] -= c
            replay_cash_by_acc[aid] -= c
        else:
            events[d]["cash"] -= c
            replay_cash_by_acc[aid] -= c

    for r in repo_rows:
        d = str(r["return_date"])
        aid = str(r["account_id"])
        c = to_cents(r["net_profit"] or 0)
        events[d]["cash"] += c
        replay_cash_by_acc[aid] += c

    # Reconcile initial pre-ledger baseline with explicit anchor precedence & terminal verification
    init_cash_c = 0
    init_pos: dict[tuple[str, str], int] = defaultdict(int)
    init_cost: dict[tuple[str, str], float] = defaultdict(float)
    has_snapshot_baseline = bool(explicit_baselines or snapshot_dates)
    terminal_mismatches: list[str] = []

    if has_holdings_tbl:
        for acc in target_accs:
            aid = str(acc["id"])
            cur_c = to_cents(acc.get("cash_balance") or 0.0)
            diff_c = cur_c - replay_cash_by_acc[aid]
            if abs(diff_c) > 0:
                init_cash_c += diff_c
                if abs(diff_c) >= 100:
                    has_snapshot_baseline = True

        all_keys = set(cur_holdings.keys()) | set(replay_qty_by_key.keys()) | set(explicit_baselines.keys())
        for k in sorted(all_keys):
            if k in zero_amt_merges:
                continue
            cur_q = cur_holdings.get(k, 0)
            rep_dq = replay_qty_by_key.get(k, 0)
            if k in explicit_baselines:
                # Anchor strictly to known stock_cost_baselines quantity & cost; never backfill terminal errors!
                b_qty = explicit_baselines[k]["qty"]
                b_cost = explicit_baselines[k]["cost"]
                if b_qty != 0:
                    init_pos[k] = b_qty
                    init_cost[k] = b_cost
                expected_end_q = b_qty + rep_dq
                if expected_end_q != cur_q:
                    terminal_mismatches.append(
                        f"{k[1]}(快照锚定回放期末={expected_end_q}股 vs 当前持仓={cur_q}股)"
                    )
            else:
                if k in unanchored_snap_keys:
                    terminal_mismatches.append(
                        f"{k[1]}(仅记录快照日 {holding_snaps[k]} 但缺少 stock_cost_baselines 初始数量锚，后续有成交无法独立对账)"
                    )
                diff_q = cur_q - rep_dq
                if diff_q > 0:
                    init_pos[k] = diff_q
                    has_snapshot_baseline = True
                    est_init_cost = max(0.0, cur_holding_costs.get(k, 0.0) - replay_cost_delta_by_key.get(k, 0.0))
                    init_cost[k] = est_init_cost
                elif diff_q < 0:
                    # Do NOT seed a bogus negative initial position; flag terminal mismatch explicitly!
                    terminal_mismatches.append(
                        f"{k[1]}(流水回放期末={rep_dq}股 vs 当前持仓={cur_q}股)"
                    )

    latest_mkt_row = mconn.execute("SELECT MAX(trade_date) FROM market_raw_daily").fetchone()
    latest_mkt_day = str(latest_mkt_row[0]) if (latest_mkt_row and latest_mkt_row[0]) else None

    if not events and not cur_holdings and abs(init_cash_c) < 10000:
        return {
            "account_id": account_id,
            "account_name": account_name,
            "first_valid_date": None,
            "latest_date": None,
            "daily": [],
            "rebalances": [],
            "reconciliation": {"has_snapshot_baseline": False, "truncated_reason": None},
        }

    ev_dates = sorted(events.keys())
    if ev_dates:
        first_ev = ev_dates[0]
        if snapshot_dates:
            first_ev = min(first_ev, min(snapshot_dates))
        elif has_snapshot_baseline and (any(q > 0 for q in init_pos.values()) or init_cash_c >= 10000):
            ph_cal_pre = ",".join("?" * len(CALENDAR_PROXY_CODES))
            prev_td = mconn.execute(
                f"SELECT MAX(trade_date) FROM market_raw_daily WHERE ts_code IN ({ph_cal_pre}) AND trade_date < ?",
                (*CALENDAR_PROXY_CODES, first_ev),
            ).fetchone()
            if prev_td and prev_td[0]:
                first_ev = str(prev_td[0])
    elif snapshot_dates:
        first_ev = min(snapshot_dates)
    elif latest_mkt_day:
        first_ev = (date.fromisoformat(latest_mkt_day) - timedelta(days=30)).isoformat()
    else:
        return {
            "account_id": account_id,
            "account_name": account_name,
            "first_valid_date": None,
            "latest_date": None,
            "daily": [],
            "rebalances": [],
            "reconciliation": {"has_snapshot_baseline": has_snapshot_baseline, "truncated_reason": None},
        }

    # Multi-stock union trading calendar
    ph_cal = ",".join("?" * len(CALENDAR_PROXY_CODES))
    trade_dates = [
        str(r[0])
        for r in mconn.execute(
            f"""SELECT DISTINCT trade_date FROM market_raw_daily
                WHERE ts_code IN ({ph_cal}) AND trade_date >= ?
                ORDER BY trade_date ASC""",
            (*CALENDAR_PROXY_CODES, first_ev),
        )
    ]
    if not trade_dates:
        return {
            "account_id": account_id,
            "account_name": account_name,
            "first_valid_date": None,
            "latest_date": None,
            "daily": [],
            "rebalances": [],
            "reconciliation": {"has_snapshot_baseline": has_snapshot_baseline, "truncated_reason": None},
        }

    all_codes = sorted({r["ts_code"] for r in tx_rows} | {code for (_, code) in cur_holdings.keys()})
    a_codes = {c for c in all_codes if is_a_share(c)}
    hk_codes = {c for c in all_codes if c.endswith(".HK")}

    # Load A-share daily prices (with 45-day warmup before first_ev)
    warmup_start = (date.fromisoformat(first_ev) - timedelta(days=45)).isoformat()
    price_map: dict[str, tuple[list[str], list[float]]] = {}
    if a_codes:
        ph_a = ",".join("?" * len(a_codes))
        tmp_p: dict[str, list[tuple[str, float]]] = defaultdict(list)
        for code, td, cl in mconn.execute(
            f"""SELECT ts_code, trade_date, close FROM market_raw_daily
                WHERE ts_code IN ({ph_a}) AND trade_date >= ? AND close > 0
                ORDER BY ts_code, trade_date ASC""",
            (*sorted(a_codes), warmup_start),
        ):
            tmp_p[str(code)].append((str(td), float(cl)))
        for code, pairs in tmp_p.items():
            price_map[code] = ([p[0] for p in pairs], [p[1] for p in pairs])

    # Load HK unadjusted prices + explicit currency from reference_data.db -> hk_raw_daily
    hk_fx_dates: list[str] = []
    hk_fx_vals: list[float] = []
    if hk_codes and _has_table(rconn, "fx_rates"):
        for r in rconn.execute(
            "SELECT trade_date, mid_rate FROM fx_rates WHERE pair='HKDCNY' ORDER BY trade_date ASC"
        ):
            td = str(r["trade_date"])
            iso = f"{td[:4]}-{td[4:6]}-{td[6:8]}" if len(td) == 8 else td
            hk_fx_dates.append(iso)
            hk_fx_vals.append(float(r["mid_rate"]))

    hk_price_map: dict[str, tuple[list[str], list[float], list[str]]] = {}
    if hk_codes and _has_table(rconn, "hk_raw_daily"):
        for hk in hk_codes:
            rows = rconn.execute(
                "SELECT trade_date, close, currency FROM hk_raw_daily WHERE ts_code=? AND close > 0 ORDER BY trade_date ASC",
                (hk,),
            ).fetchall()
            if rows:
                hk_price_map[hk] = (
                    [str(r["trade_date"]) for r in rows],
                    [float(r["close"]) for r in rows],
                    [str(r["currency"] or "HKD").upper() for r in rows],
                )

    def get_fx(day: str) -> Optional[float]:
        if not hk_fx_dates:
            return 0.92
        idx = bisect.bisect_right(hk_fx_dates, day) - 1
        return hk_fx_vals[idx] if idx >= 0 else None

    def get_price_cny(code: str, day: str) -> Optional[float]:
        if code.endswith(".HK"):
            entry_hk = hk_price_map.get(code)
            if not entry_hk:
                return None
            ds, vals, currs = entry_hk
            idx = bisect.bisect_right(ds, day) - 1
            if idx < 0:
                return None
            p = vals[idx]
            curr = currs[idx]
            if curr == "CNY":
                return p
            fx = get_fx(day)
            return (p * fx) if fx is not None else None

        entry = price_map.get(code)
        if not entry:
            return None
        ds, vals = entry
        idx = bisect.bisect_right(ds, day) - 1
        if idx < 0:
            return None
        return vals[idx]

    fin_map = _load_financials_for_codes(a_codes, mconn)
    gbbq_map = _load_gbbq_capital(a_codes, mconn)

    name_map: dict[str, str] = {}
    if has_holdings_tbl and "name" in holdings_cols:
        for r in uconn.execute(
            f"SELECT ts_code, name FROM holdings WHERE account_id IN ({ph_acc}) AND name IS NOT NULL",
            target_ids,
        ):
            if r["name"]:
                name_map[str(r["ts_code"])] = str(r["name"])
    for r in tx_rows:
        if r.get("name"):
            name_map[str(r["ts_code"])] = str(r["name"])

    # Pre-scan for any date with unreconciled negative position/cash or pre-snapshot date
    min_valid_cutoff = max(snapshot_dates) if snapshot_dates else ""
    scan_ei = 0
    scan_cash = init_cash_c
    scan_pos: dict[tuple[str, str], int] = defaultdict(int, init_pos)
    last_invalid_day = ""
    for td in trade_dates:
        while scan_ei < len(ev_dates) and ev_dates[scan_ei] <= td:
            d = ev_dates[scan_ei]
            ev = events[d]
            scan_cash += ev["cash"]
            for r in ev["tx_list"]:
                k = (str(r["account_id"]), str(r["ts_code"]))
                if r["trans_type"] == "MERGE_OUT":
                    amt = abs(int(r["amount"] or 0))
                    scan_pos[k] = (scan_pos[k] - amt) if amt > 0 else 0
                else:
                    scan_pos[k] += quantity_delta(r)
            scan_ei += 1
        if scan_cash < -500 or any(q < 0 for q in scan_pos.values()):
            last_invalid_day = td

    truncated_reason: Optional[str] = None
    effective_start_floor = ""
    if min_valid_cutoff and last_invalid_day:
        effective_start_floor = max(min_valid_cutoff, last_invalid_day)
    elif min_valid_cutoff:
        effective_start_floor = min_valid_cutoff
    elif last_invalid_day:
        effective_start_floor = last_invalid_day

    # Forward replay from beginning, starting share tracking only once td >= effective_start_floor (and > last_invalid_day)
    ei = 0
    cash_c = init_cash_c
    cum_cf_c = init_cash_c
    pos_acc: dict[tuple[str, str], int] = defaultdict(int, init_pos)
    cost_acc: dict[tuple[str, str], float] = defaultdict(float, init_cost)

    nav_last = 1.0
    shares = 0.0
    nav_eq_last = 1.0
    eq_shares = 0.0
    bv_eq_base = 0.0
    tbv_eq_base = 0.0
    bv_comp_last = 1.0
    tbv_comp_last = 1.0
    bv_trade_comp_last = 1.0
    l1_org_comp_last = 1.0
    l2_pb_comp_last = 1.0
    l3_ops_comp_last = 1.0
    l3_exec_comp_last = 1.0
    l3_cash_comp_last = 1.0
    attr_gap_count = 0
    prev_mv_inv = 0.0
    prev_bv_inv = 0.0

    def _apply_tx_to_holdings(
        p_map: dict[tuple[str, str], int],
        c_map: dict[tuple[str, str], float],
        r: dict,
    ) -> None:
        k = (str(r["account_id"]), str(r["ts_code"]))
        tt = r["trans_type"]
        if tt == "MERGE_OUT":
            amt = abs(int(r["amount"] or 0))
            p_map[k] = (p_map[k] - amt) if amt > 0 else 0
            if p_map[k] <= 0:
                c_map[k] = 0.0
        else:
            dq = quantity_delta(r)
            old_q = p_map[k]
            new_q = old_q + dq
            if tt in ("BUY", "MERGE_IN"):
                c_map[k] += float(r["total_amt"] or 0.0) + max(0.0, float(r.get("inherited_cost") or 0.0))
            elif tt == "SELL" and old_q > 0:
                c_map[k] *= (1.0 - min(1.0, abs(dq) / old_q))
            p_map[k] = new_q
            if new_q <= 0:
                c_map[k] = 0.0

    def _eval_sleeve(
        p_acc: dict[tuple[str, str], int],
        c_acc: dict[tuple[str, str], float],
        day: str,
    ) -> dict[str, Any]:
        p_by_code: dict[str, int] = defaultdict(int)
        c_by_code: dict[str, float] = defaultdict(float)
        for (_aid, code), q in p_acc.items():
            if q > 0:
                p_by_code[code] += q
                c_by_code[code] += c_acc[(_aid, code)]

        mv_a_fin = 0.0
        mv_a_unverified_ann = 0.0
        mv_a_nofin = 0.0
        mv_hk = 0.0
        mv_other = 0.0
        bv_a = 0.0
        tbv_a = 0.0
        profit_ttm_a = 0.0
        bv_a_for_roe = 0.0
        n_a_stocks = 0
        a_pos_snapshot: dict[str, int] = {}

        for code, qty in p_by_code.items():
            if is_a_share(code):
                n_a_stocks += 1
                a_pos_snapshot[code] = qty
                p = get_price_cny(code, day)
                if p is None:
                    mv_other += c_by_code[code]
                    continue
                mv_i = qty * p
                fin = _get_latest_fin(code, day, fin_map)
                sh = _get_total_shares(code, day, gbbq_map, fin)
                if fin and sh and sh > 0:
                    ratio = qty / sh
                    eq_i = ratio * fin["parent_equity"]
                    gw_i = ratio * max(fin["goodwill"], 0.0)
                    mv_a_fin += mv_i
                    if not fin.get("announce_date_verified", True):
                        mv_a_unverified_ann += mv_i
                    bv_a += eq_i
                    tbv_a += (eq_i - gw_i)
                    if fin["parent_profit_ttm"] is not None and eq_i > 0:
                        profit_ttm_a += ratio * fin["parent_profit_ttm"]
                        bv_a_for_roe += eq_i
                else:
                    mv_a_nofin += mv_i
            elif code.endswith(".HK"):
                p = get_price_cny(code, day)
                mv_hk += (qty * p) if p is not None else c_by_code[code]
            else:
                mv_other += c_by_code[code]

        uncovered_mv = mv_a_nofin + mv_hk + mv_other
        total_mv = mv_a_fin + uncovered_mv
        bv_inv = bv_a + uncovered_mv
        tbv_inv = tbv_a + uncovered_mv
        return {
            "mv_a_fin": mv_a_fin,
            "mv_a_unverified_ann": mv_a_unverified_ann,
            "mv_a_nofin": mv_a_nofin,
            "mv_hk": mv_hk,
            "mv_other": mv_other,
            "bv_a": bv_a,
            "tbv_a": tbv_a,
            "profit_ttm_a": profit_ttm_a,
            "bv_a_for_roe": bv_a_for_roe,
            "n_a_stocks": n_a_stocks,
            "a_pos_snapshot": a_pos_snapshot,
            "uncovered_mv": uncovered_mv,
            "total_mv": total_mv,
            "bv_inv": bv_inv,
            "tbv_inv": tbv_inv,
        }

    started = False
    first_valid_date: Optional[str] = None
    daily: list[dict[str, Any]] = []
    rebalances: list[dict[str, Any]] = []

    for td in trade_dates:
        day_cf_c = 0
        day_txs: list[dict] = []
        # Snapshot pre-trade holdings only if active BUY/SELL occurs today (for exact fixed-holdings counterfactual)
        has_active_trade_today = False
        pre_ei = ei
        while pre_ei < len(ev_dates) and ev_dates[pre_ei] <= td:
            for r in events[ev_dates[pre_ei]]["tx_list"]:
                if r["trans_type"] in ("BUY", "SELL") and float(r["total_amt"] or 0.0) > 0:
                    has_active_trade_today = True
                    break
            if has_active_trade_today:
                break
            pre_ei += 1

        pre_trade_pos_acc: Optional[dict[tuple[str, str], int]] = (
            defaultdict(int, pos_acc) if (started and has_active_trade_today) else None
        )
        pre_trade_cost_acc: Optional[dict[tuple[str, str], float]] = (
            defaultdict(float, cost_acc) if (started and has_active_trade_today) else None
        )

        while ei < len(ev_dates) and ev_dates[ei] <= td:
            d = ev_dates[ei]
            ev = events[d]
            cash_c += ev["cash"]
            cum_cf_c += ev["cf"]
            day_cf_c += ev["cf"]
            day_txs.extend(ev["tx_list"])
            for r in ev["tx_list"]:
                _apply_tx_to_holdings(pos_acc, cost_acc, r)
                if pre_trade_pos_acc is not None and pre_trade_cost_acc is not None:
                    # Apply only corporate actions (BONUS/MERGE/SPLIT) to counterfactual pre-trade holdings;
                    # exclude active BUY/SELL so counterfactual reflects pure buy-and-hold of yesterday's book.
                    if not (r["trans_type"] in ("BUY", "SELL") and float(r["total_amt"] or 0.0) > 0):
                        _apply_tx_to_holdings(pre_trade_pos_acc, pre_trade_cost_acc, r)
            ei += 1

        if last_invalid_day and td <= last_invalid_day:
            continue
        if min_valid_cutoff and td < min_valid_cutoff:
            continue

        cash = from_cents(cash_c)
        cum_cf = from_cents(cum_cf_c)
        cf_t = from_cents(day_cf_c)
        # Net GROSS principal flowing from cash into invested securities sleeve today:
        # Exclude fee, stamp_tax, and DIVIDEND_TAX so transaction friction stays 100% in cash_fee attribution
        # and never creates artificial negative BV compounding on buy/sell days.
        cf_inv_t = -from_cents(
            sum(
                tx_cash_cents(r["trans_type"], r["total_amt"], 0.0, 0.0)
                for r in day_txs
                if r["trans_type"] != "DIVIDEND_TAX"
            )
        )
        cf_trade_t = -from_cents(
            sum(
                tx_cash_cents(r["trans_type"], r["total_amt"], 0.0, 0.0)
                for r in day_txs
                if r["trans_type"] in ("BUY", "SELL") and float(r["total_amt"] or 0.0) > 0
            )
        )
        cf_div_t = cf_inv_t - cf_trade_t

        sl = _eval_sleeve(pos_acc, cost_acc, td)
        mv_a_fin = sl["mv_a_fin"]
        mv_a_unverified_ann = sl["mv_a_unverified_ann"]
        mv_hk = sl["mv_hk"]
        bv_a = sl["bv_a"]
        tbv_a = sl["tbv_a"]
        profit_ttm_a = sl["profit_ttm_a"]
        bv_a_for_roe = sl["bv_a_for_roe"]
        n_a_stocks = sl["n_a_stocks"]
        a_pos_snapshot = sl["a_pos_snapshot"]
        uncovered_mv = sl["uncovered_mv"]
        total_mv = sl["total_mv"]
        bv_inv = sl["bv_inv"]
        tbv_inv = sl["tbv_inv"]
        total_assets = total_mv + cash
        total_bv = bv_a + uncovered_mv + cash
        total_tbv = tbv_a + uncovered_mv + cash

        # Share-based NAV + Cash-flow-neutral BV/tBV Compounding + Fixed-Holdings 3-Layer Attribution
        is_empty = False
        if not started:
            if total_assets >= 100.0:
                started = True
                first_valid_date = td
                if effective_start_floor and td >= effective_start_floor and has_snapshot_baseline:
                    truncated_reason = (
                        f"检测到账户存在期初快照底仓或早期未记账差额，净值起点已对齐至账本闭合日 {td}"
                    )
                nav_t = 1.0
                nav_last = 1.0
                shares = total_assets

                bv_comp_t = 1.0
                bv_comp_last = 1.0
                tbv_comp_t = 1.0
                tbv_comp_last = 1.0
                bv_trade_comp_t = 1.0
                bv_trade_comp_last = 1.0
                l1_org_comp_t = 1.0
                l1_org_comp_last = 1.0
                l2_pb_comp_t = 1.0
                l2_pb_comp_last = 1.0
                l3_ops_comp_t = 1.0
                l3_ops_comp_last = 1.0
                l3_exec_comp_t = 1.0
                l3_exec_comp_last = 1.0
                l3_cash_comp_t = 1.0
                l3_cash_comp_last = 1.0
                if total_mv >= 100.0 and bv_inv > 10.0:
                    nav_eq_last = 1.0
                    eq_shares = total_mv
                    bv_eq_base = bv_inv / eq_shares
                    tbv_eq_base = max(tbv_inv / eq_shares, 1e-6)
                else:
                    eq_shares = 0.0
                prev_mv_inv = total_mv
                prev_bv_inv = bv_inv
            else:
                continue
        else:
            prev_nav = nav_last
            prev_nav_eq = nav_eq_last
            eq_shares_prev = eq_shares
            if shares > 1e-6:
                a_pre = total_assets - cf_t
                if a_pre > 1.0:
                    nav_t = a_pre / shares
                    nav_last = nav_t
                    shares = shares + (cf_t / nav_t)
                    if total_assets < 10.0 or shares < 1e-6:
                        shares = 0.0
                        is_empty = True
                else:
                    nav_t = nav_last
                    if total_assets >= 10.0:
                        shares = total_assets / nav_t
                    else:
                        shares = 0.0
                        is_empty = True

                # Equity-sleeve share method for cash-flow-neutral BV/tBV compounding
                bv_trade_comp_t = bv_trade_comp_last
                if eq_shares > 1e-6:
                    mv_pre = total_mv - cf_inv_t
                    if mv_pre > 1.0:
                        nav_eq_last = mv_pre / eq_shares
                        eq_shares = eq_shares + (cf_inv_t / nav_eq_last)
                    elif total_mv >= 10.0 and nav_eq_last > 1e-6:
                        eq_shares = total_mv / nav_eq_last
                    else:
                        eq_shares = 0.0

                    if total_mv < 10.0 or eq_shares <= 1e-6 or bv_inv <= 10.0:
                        eq_shares = 0.0
                        bv_comp_t = bv_comp_last
                        tbv_comp_t = tbv_comp_last
                    else:
                        bv_comp_t = (bv_inv / eq_shares) / bv_eq_base
                        bv_comp_last = bv_comp_t
                        tbv_comp_t = ((tbv_inv / eq_shares) / tbv_eq_base) if tbv_inv > 0 else tbv_comp_last
                        tbv_comp_last = tbv_comp_t
                else:
                    bv_comp_t = bv_comp_last
                    tbv_comp_t = tbv_comp_last
                    if total_mv >= 100.0 and bv_inv > 10.0:
                        if bv_eq_base <= 0:
                            nav_eq_last = 1.0
                            eq_shares = total_mv
                            bv_eq_base = bv_inv / eq_shares
                            tbv_eq_base = max(tbv_inv / eq_shares, 1e-6)
                        else:
                            eq_shares = (bv_inv / bv_eq_base) / bv_comp_last
                            nav_eq_last = total_mv / eq_shares
                            if tbv_inv > 0 and tbv_comp_last > 0:
                                tbv_eq_base = (tbv_inv / eq_shares) / tbv_comp_last
            else:
                nav_t = nav_last
                bv_comp_t = bv_comp_last
                tbv_comp_t = tbv_comp_last
                bv_trade_comp_t = bv_trade_comp_last
                if total_assets >= 100.0:
                    shares = total_assets / nav_last
                    if total_mv >= 100.0 and bv_inv > 10.0:
                        if bv_eq_base <= 0:
                            nav_eq_last = 1.0
                            eq_shares = total_mv
                            bv_eq_base = bv_inv / eq_shares
                            tbv_eq_base = max(tbv_inv / eq_shares, 1e-6)
                        else:
                            eq_shares = (bv_inv / bv_eq_base) / bv_comp_last
                            nav_eq_last = total_mv / eq_shares
                            if tbv_inv > 0 and tbv_comp_last > 0:
                                tbv_eq_base = (tbv_inv / eq_shares) / tbv_comp_last
                else:
                    shares = 0.0
                    eq_shares = 0.0
                    is_empty = True

            # Fixed-holdings counterfactual 3-layer attribution:
            # Uses identical _eval_sleeve() on pre-trade holdings AND counterfactual nav_hold_t
            # (strictly independent of live trade execution prices / nav_eq_last!) so:
            #   Layer 1 (r_org):  pure enterprise BV growth + dividend reinvestment
            #   Layer 2 (r_pb):   pure fixed-holdings valuation/PB change (zero swap composition pollution)
            #   Layer 3 (r_ops):  r_exec (intraday execution vs close) * r_cash (cash buffer + repo - fees)
            # Exact daily identities:
            #   r_org * r_pb * r_ops === nav_t / prev_nav
            #   r_exec * r_cash === r_ops
            r_nav_day = (nav_t / prev_nav) if prev_nav > 1e-12 else 1.0
            r_eq_day = (nav_eq_last / prev_nav_eq) if (prev_nav_eq > 1e-12 and eq_shares_prev > 1e-6) else 1.0
            if eq_shares_prev > 1e-6 and prev_mv_inv > 10.0 and prev_bv_inv > 10.0:
                if pre_trade_pos_acc is not None and pre_trade_cost_acc is not None:
                    sl_hold = _eval_sleeve(pre_trade_pos_acc, pre_trade_cost_acc, td)
                    mv_hold = sl_hold["total_mv"]
                    bv_hold = sl_hold["bv_inv"]
                else:
                    mv_hold = total_mv
                    bv_hold = bv_inv

                mv_hold_ex_div = mv_hold - cf_div_t
                nav_hold_t = (mv_hold_ex_div / eq_shares_prev) if mv_hold_ex_div > 10.0 else 0.0
                s_org = (eq_shares_prev + (cf_div_t / nav_hold_t)) if nav_hold_t > 1e-12 else 0.0
                if s_org > 1e-6 and bv_hold > 10.0 and mv_hold_ex_div > 10.0:
                    r_org = (bv_hold / s_org) / (prev_bv_inv / eq_shares_prev)
                    r_hold_price = mv_hold_ex_div / prev_mv_inv
                    r_pb = r_hold_price / r_org
                    r_ops = r_nav_day / r_hold_price
                    r_exec = (r_eq_day / r_hold_price) if r_eq_day > 0 else 1.0
                    r_cash = (r_ops / r_exec) if r_exec > 0 else r_ops

                    l1_org_comp_t = l1_org_comp_last * r_org
                    l2_pb_comp_t = l2_pb_comp_last * r_pb
                    l3_ops_comp_t = l3_ops_comp_last * r_ops
                    l3_exec_comp_t = l3_exec_comp_last * r_exec
                    l3_cash_comp_t = l3_cash_comp_last * r_cash
                    l1_org_comp_last = l1_org_comp_t
                    l2_pb_comp_last = l2_pb_comp_t
                    l3_ops_comp_last = l3_ops_comp_t
                    l3_exec_comp_last = l3_exec_comp_t
                    l3_cash_comp_last = l3_cash_comp_t

                    # Active swap / trading BV accretion (all valid positive ratios preserved, no artificial cap)
                    if has_active_trade_today:
                        if eq_shares > 1e-6 and bv_inv > 10.0:
                            r_trade = (bv_inv / eq_shares) / (bv_hold / s_org)
                            if r_trade > 0:
                                bv_trade_comp_t = bv_trade_comp_last * r_trade
                                bv_trade_comp_last = bv_trade_comp_t
                            else:
                                attr_gap_count += 1
                        else:
                            # Full liquidation / residual position prevents defining swap BV accretion
                            attr_gap_count += 1
                else:
                    attr_gap_count += 1
                    l1_org_comp_t = l1_org_comp_last
                    l2_pb_comp_t = l2_pb_comp_last
                    l3_ops_comp_t = l3_ops_comp_last * r_nav_day
                    l3_exec_comp_t = l3_exec_comp_last
                    l3_cash_comp_t = l3_cash_comp_last * r_nav_day
                    l3_ops_comp_last = l3_ops_comp_t
                    l3_cash_comp_last = l3_cash_comp_t
            else:
                if abs(r_nav_day - 1.0) > 1e-9 or has_active_trade_today:
                    attr_gap_count += 1
                l1_org_comp_t = l1_org_comp_last
                l2_pb_comp_t = l2_pb_comp_last
                l3_ops_comp_t = l3_ops_comp_last * r_nav_day
                l3_exec_comp_t = l3_exec_comp_last
                l3_cash_comp_t = l3_cash_comp_last * r_nav_day
                l3_ops_comp_last = l3_ops_comp_t
                l3_cash_comp_last = l3_cash_comp_t

            prev_mv_inv = total_mv
            prev_bv_inv = bv_inv

        bv_t = (total_bv / shares) if shares > 1e-6 else None
        tbv_t = (total_tbv / shares) if shares > 1e-6 else None
        pb_all = (nav_t / bv_t) if (bv_t and bv_t > 0) else None
        pb_stock = (mv_a_fin / bv_a) if bv_a > 0 else None
        roe_ttm = (profit_ttm_a / bv_a_for_roe * 100.0) if bv_a_for_roe > 0 else None
        uncov_pct = (uncovered_mv / total_assets * 100.0) if total_assets > 0 else 0.0
        unver_ann_pct = (mv_a_unverified_ann / total_assets * 100.0) if total_assets > 0 else 0.0
        hk_pct = (mv_hk / total_assets * 100.0) if total_assets > 0 else 0.0

        # Same-day A-share rebalance BV accretion check
        buys_a = [r for r in day_txs if r["trans_type"] == "BUY" and is_a_share(r["ts_code"]) and float(r["total_amt"] or 0) > 0]
        sells_a = [r for r in day_txs if r["trans_type"] == "SELL" and is_a_share(r["ts_code"]) and float(r["total_amt"] or 0) > 0]
        if buys_a and sells_a and shares > 1e-6 and bv_t:
            delta_bv = 0.0
            delta_cash = 0.0
            s_list, b_list = [], []
            ok = True
            for r in sells_a:
                c = r["ts_code"]
                q = abs(int(r["amount"] or 0))
                fin = _get_latest_fin(c, td, fin_map)
                sh = _get_total_shares(c, td, gbbq_map, fin)
                p = get_price_cny(c, td)
                if not (fin and sh and sh > 0 and p):
                    ok = False
                    continue
                bv_i = (q / sh) * fin["parent_equity"]
                pb_i = (q * p) / bv_i if bv_i > 0 else None
                delta_bv -= bv_i
                delta_cash += from_cents(tx_cash_cents("SELL", r["total_amt"], r["fee"], r["stamp_tax"]))
                s_list.append({"code": c, "name": r.get("name") or c, "pb": round(pb_i, 2) if pb_i else None})
            for r in buys_a:
                c = r["ts_code"]
                q = abs(int(r["amount"] or 0))
                fin = _get_latest_fin(c, td, fin_map)
                sh = _get_total_shares(c, td, gbbq_map, fin)
                p = get_price_cny(c, td)
                if not (fin and sh and sh > 0 and p):
                    ok = False
                    continue
                bv_i = (q / sh) * fin["parent_equity"]
                pb_i = (q * p) / bv_i if bv_i > 0 else None
                delta_bv += bv_i
                delta_cash += from_cents(tx_cash_cents("BUY", r["total_amt"], r["fee"], r["stamp_tax"]))
                b_list.append({"code": c, "name": r.get("name") or c, "pb": round(pb_i, 2) if pb_i else None})
            if ok and s_list and b_list:
                net_gain = delta_bv + delta_cash
                rebalances.append({
                    "date": td,
                    "net_bv_gain": round(net_gain, 2),
                    "pct_per_share": round((net_gain / shares) / bv_t * 100.0, 3),
                    "sells": s_list[:3],
                    "buys": b_list[:3],
                })

        daily.append({
            "date": td,
            "nav": nav_t,
            "nav_eq": nav_eq_last,
            "bv": bv_t,
            "tbv": tbv_t,
            "bv_comp": bv_comp_t,
            "tbv_comp": tbv_comp_t,
            "bv_trade_comp": bv_trade_comp_t,
            "l1_org_comp": l1_org_comp_t,
            "l2_pb_comp": l2_pb_comp_t,
            "l3_ops_comp": l3_ops_comp_t,
            "l3_exec_comp": l3_exec_comp_t,
            "l3_cash_comp": l3_cash_comp_t,
            "attr_gap_count": attr_gap_count,
            "shares": shares,
            "is_empty": is_empty,
            "total_assets": round(total_assets, 2),
            "total_mv": round(total_mv, 2),
            "cash": round(cash, 2),
            "cf_t": round(cf_t, 2),
            "cum_cf": round(cum_cf, 2),
            "mv_a": round(mv_a_fin, 2),
            "bv_a": round(bv_a, 2),
            "tbv_a": round(tbv_a, 2),
            "mv_hk": round(mv_hk, 2),
            "total_bv": round(total_bv, 2),
            "total_tbv": round(total_tbv, 2),
            "pb_all": round(pb_all, 4) if pb_all is not None else None,
            "pb_stock": round(pb_stock, 4) if pb_stock is not None else None,
            "roe_ttm": round(roe_ttm, 2) if roe_ttm is not None else None,
            "uncov_pct": round(uncov_pct, 2),
            "unver_ann_pct": round(unver_ann_pct, 2),
            "hk_pct": round(hk_pct, 2),
            "n_a_stocks": n_a_stocks,
            "_a_pos": a_pos_snapshot,
        })

    def eval_roe_at(target_day: str, a_pos: dict[str, int]) -> Optional[dict[str, Any]]:
        if not a_pos:
            return None
        items: list[tuple[str, str, float, float, Optional[float]]] = []
        for code, qty in a_pos.items():
            p = get_price_cny(code, target_day)
            if p is None:
                continue
            fin = _get_latest_fin(code, target_day, fin_map)
            sh = _get_total_shares(code, target_day, gbbq_map, fin)
            if fin and sh and sh > 0:
                ratio = qty / sh
                eq_i = ratio * fin["parent_equity"]
                ttm_i = (ratio * fin["parent_profit_ttm"]) if fin["parent_profit_ttm"] is not None else None
                items.append((code, name_map.get(code, code), qty * p, eq_i, ttm_i))
        return _compute_roe_detail_from_items(items)

    return {
        "account_id": account_id,
        "account_name": account_name,
        "first_valid_date": first_valid_date,
        "latest_date": daily[-1]["date"] if daily else None,
        "daily": daily,
        "rebalances": rebalances,
        "reconciliation": {
            "has_snapshot_baseline": has_snapshot_baseline,
            "truncated_reason": truncated_reason,
            "terminal_mismatches": terminal_mismatches,
        },
        "_eval_roe_at": eval_roe_at,
    }


def rebase_nav_bv_series(
    base: dict[str, Any],
    mconn: sqlite3.Connection,
    rconn: Optional[sqlite3.Connection],
    baseline: Optional[str] = None,
    end_date: Optional[str] = None,
) -> dict[str, Any]:
    """O(N) dynamic baseline rebasing with point-in-time market & H00300 alignment."""
    raw_bl = (baseline or "").strip()
    rel_preset: Optional[str] = None
    if raw_bl.startswith("relative:"):
        rel_preset = raw_bl.split(":", 1)[1].strip().lower()
        if rel_preset not in ("1y", "3y", "5y", "ytd"):
            raise ValueError(f"不支持的相对基准预设: {baseline}")
        clean_baseline = None
    else:
        clean_baseline = _validate_iso_date(baseline, "baseline")

    clean_end_date = _validate_iso_date(end_date, "end_date")
    if clean_baseline and clean_end_date and clean_baseline > clean_end_date:
        raise ValueError(f"基准日 ({clean_baseline}) 不能晚于截止日 ({clean_end_date})")

    daily_all = base.get("daily") or []
    if not daily_all:
        return {
            "account_id": base["account_id"],
            "account_name": base["account_name"],
            "first_valid_date": None,
            "latest_date": None,
            "baseline_requested": clean_baseline,
            "baseline_effective": None,
            "baseline_adjusted": False,
            "baseline_adjust_reason": None,
            "series": [],
            "summary": None,
            "market": None,
        }

    if clean_end_date:
        daily_all = [r for r in daily_all if r["date"] <= clean_end_date]
    if not daily_all:
        raise ValueError("所选截止日期早于账户首个有效交易日")

    if rel_preset is not None:
        anchor_dt = date.fromisoformat(daily_all[-1]["date"])
        if rel_preset == "ytd":
            clean_baseline = f"{anchor_dt.year:04d}-01-01"
        else:
            shift_yrs = int(rel_preset[:-1])
            try:
                shifted = anchor_dt.replace(year=anchor_dt.year - shift_yrs)
            except ValueError:
                shifted = anchor_dt.replace(year=anchor_dt.year - shift_yrs, day=28)
            clean_baseline = shifted.isoformat()

    req_baseline = clean_baseline or base["first_valid_date"]
    baseline_adjusted = False
    baseline_adjust_reason = None

    idx0 = None
    for i, r in enumerate(daily_all):
        if r["date"] >= req_baseline and not r["is_empty"] and r["bv"] is not None:
            idx0 = i
            break

    if idx0 is None:
        raise ValueError(
            f"所选基准日 ({req_baseline}) 之后无有效持仓份额（账户处于空仓清零期或晚于最新交易日）"
        )

    eff_baseline = daily_all[idx0]["date"]
    if clean_baseline and eff_baseline != clean_baseline:
        if clean_baseline < base["first_valid_date"]:
            baseline_adjusted = True
            baseline_adjust_reason = f"所选基准日 {clean_baseline} 早于账户首个有效交易日，已自动顺延至 {eff_baseline}"
        else:
            has_empty_between = any(
                r["is_empty"] for r in daily_all[:idx0] if r["date"] >= clean_baseline
            )
            if has_empty_between:
                baseline_adjusted = True
                baseline_adjust_reason = f"所选基准日 {clean_baseline} 处于账户空仓清零期，已自动顺延至恢复入金后的首个交易日 {eff_baseline}"

    sub = daily_all[idx0:]
    r0 = sub[0]
    rT = sub[-1]
    nav0 = r0["nav"]
    bv_comp0 = r0["bv_comp"]
    tbv_comp0 = r0["tbv_comp"] or bv_comp0

    # Strictly point-in-time H00300 & A-share overall curve (pre-filtered by <= rT["date"])
    h_dates, h_vals = _load_benchmark_h00300(rconn)
    mkt_pit = _load_market_point_in_time(mconn, cutoff_date=rT["date"])
    pit_dates = mkt_pit["pit_dates"]
    pit_vals = mkt_pit["pit_vals"]

    def lookup_h00300(d: str) -> Optional[float]:
        if not h_dates:
            return None
        idx = bisect.bisect_right(h_dates, d) - 1
        return h_vals[idx] if idx >= 0 else None

    def lookup_mkt(d: str) -> Optional[dict]:
        if not pit_dates:
            return None
        idx = bisect.bisect_right(pit_dates, d) - 1
        return pit_vals[idx] if idx >= 0 else None

    h0 = lookup_h00300(r0["date"])
    m0 = lookup_mkt(r0["date"])
    a_mv0 = m0["mv"] if (m0 and m0.get("mv")) else None
    a_eq0 = m0["net_assets"] if (m0 and m0.get("net_assets")) else None

    out_series: list[dict[str, Any]] = []
    nav_pairs: list[tuple[str, float]] = []
    h_pairs: list[tuple[str, float]] = []

    for r in sub:
        nav_raw = r["nav"] / nav0
        bv_raw = (r["bv"] / nav0) if r["bv"] is not None else None
        tbv_raw = (r["tbv"] / nav0) if r["tbv"] is not None else None

        # Normalized compounding series uses cash-flow-neutral bv_comp / tbv_comp (zero cash dilution!)
        nav_norm = nav_raw
        bv_norm = (r["bv_comp"] / bv_comp0) if bv_comp0 else None
        tbv_norm = (r["tbv_comp"] / tbv_comp0) if tbv_comp0 else None

        hv = lookup_h00300(r["date"])
        h_norm = (hv / h0) if (hv and h0) else None

        mv_row = lookup_mkt(r["date"])
        a_pb = mv_row["pb"] if mv_row else None
        a_mv_norm = (mv_row["mv"] / a_mv0) if (mv_row and mv_row.get("mv") and a_mv0) else None
        a_eq_norm = (mv_row["net_assets"] / a_eq0) if (mv_row and mv_row.get("net_assets") and a_eq0) else None

        nav_pairs.append((r["date"], nav_raw))
        if h_norm is not None:
            h_pairs.append((r["date"], h_norm))

        out_series.append({
            "date": r["date"],
            "nav": round(nav_raw, 4),
            "bv": round(bv_raw, 4) if bv_raw is not None else None,
            "tbv": round(tbv_raw, 4) if tbv_raw is not None else None,
            "nav_norm": round(nav_norm, 4),
            "bv_norm": round(bv_norm, 4) if bv_norm is not None else None,
            "tbv_norm": round(tbv_norm, 4) if tbv_norm is not None else None,
            "h00300_norm": round(h_norm, 4) if h_norm is not None else None,
            "a_mv_norm": round(a_mv_norm, 4) if a_mv_norm is not None else None,
            "a_eq_norm": round(a_eq_norm, 4) if a_eq_norm is not None else None,
            "a_pb": round(a_pb, 4) if a_pb is not None else None,
            "pb_stock": r["pb_stock"],
            "pb_all": r["pb_all"],
            "roe_ttm": r["roe_ttm"],
            "total_assets": r["total_assets"],
            "total_bv": r["total_bv"],
            "cum_cf": r["cum_cf"],
            "cash": r["cash"],
            "is_empty": r["is_empty"],
        })

    s0, sT = out_series[0], out_series[-1]
    pb_percentiles = _compute_pb_percentiles_as_of(mkt_pit["monthly_samples"], sT["date"])

    years = max((date.fromisoformat(sT["date"]) - date.fromisoformat(s0["date"])).days / 365.25, 1.0 / 365.25)
    nav_ret = sT["nav"] - 1.0
    nav_cagr = (sT["nav"] ** (1.0 / years) - 1.0) if (years >= 0.25 and sT["nav"] > 0) else None
    bv_ret = (sT["bv_norm"] - 1.0) if sT["bv_norm"] is not None else None
    bv_cagr = (sT["bv_norm"] ** (1.0 / years) - 1.0) if (years >= 0.25 and sT["bv_norm"] and sT["bv_norm"] > 0) else None
    tbv_ret = (sT["tbv_norm"] - 1.0) if sT["tbv_norm"] is not None else None
    bv_per_share_ret = ((sT["bv"] / s0["bv"]) - 1.0) if (sT["bv"] and s0["bv"]) else None
    h_ret = (sT["h00300_norm"] - 1.0) if sT["h00300_norm"] is not None else None
    excess_ret = (nav_ret - h_ret) if h_ret is not None else None

    # XIRR over [eff_baseline, sT["date"]]
    xirr_cfs = [(date.fromisoformat(r0["date"]), -r0["total_assets"])]
    for r in sub[1:]:
        if abs(r["cf_t"]) > 1e-4:
            xirr_cfs.append((date.fromisoformat(r["date"]), -r["cf_t"]))
    xirr_cfs.append((date.fromisoformat(rT["date"]), rT["total_assets"]))
    xirr_val = _calc_xirr(xirr_cfs) if years >= 0.1 else None

    # Exact unrounded Dashu 3-Layer Fixed-Holdings Return Attribution:
    #   Layer 1 (Enterprise Organic Compounding): l1_org_comp_T / l1_org_comp_0
    #   Layer 2 (Pure Valuation / PB Reversion):  l2_pb_comp_T / l2_pb_comp_0  (fixed-holdings, zero swap pollution)
    #   Layer 3 (Portfolio Ops & Cash/Fees):      l3_ops_comp_T / l3_ops_comp_0
    #   Exact Multiplicative Closure: L1 * L2 * L3 === nav_exact (unrounded rT["nav"] / r0["nav"])
    #   Plus standalone active swap BV accretion factor: bv_trade_comp_T / bv_trade_comp_0
    attr_bv_pct, attr_pb_pct, attr_cash_fee_pct = None, None, None
    attr_organic_pct, attr_rebal_bv_pct, attr_ops_pct = None, None, None
    eff_pb_change_pct, cash_fee_effect_pct = None, None
    organic_bv_pct, rebalance_bv_pct, portfolio_ops_pct = None, None, None
    nav_exact = (rT["nav"] / nav0) if nav0 > 0 else 1.0
    bv_norm_exact = (rT["bv_comp"] / bv_comp0) if bv_comp0 > 0 else 1.0
    nav_eq0 = r0.get("nav_eq") or 1.0
    nav_eqT = rT.get("nav_eq") or 1.0
    eq_nav_ratio = (nav_eqT / nav_eq0) if nav_eq0 > 0 else 1.0

    l1_0 = r0.get("l1_org_comp") or 1.0
    l1_T = rT.get("l1_org_comp") or 1.0
    l2_0 = r0.get("l2_pb_comp") or 1.0
    l2_T = rT.get("l2_pb_comp") or 1.0
    l3_0 = r0.get("l3_ops_comp") or 1.0
    l3_T = rT.get("l3_ops_comp") or 1.0
    l3_exec0 = r0.get("l3_exec_comp") or 1.0
    l3_execT = rT.get("l3_exec_comp") or 1.0
    l3_cash0 = r0.get("l3_cash_comp") or 1.0
    l3_cashT = rT.get("l3_cash_comp") or 1.0
    bv_trade0 = r0.get("bv_trade_comp") or 1.0
    bv_tradeT = rT.get("bv_trade_comp") or 1.0

    organic_factor = (l1_T / l1_0) if l1_0 > 0 else None
    pb_factor = (l2_T / l2_0) if l2_0 > 0 else None
    ops_factor = (l3_T / l3_0) if l3_0 > 0 else None
    exec_factor = (l3_execT / l3_exec0) if l3_exec0 > 0 else None
    cash_fee_factor = (l3_cashT / l3_cash0) if l3_cash0 > 0 else None
    trade_factor = (bv_tradeT / bv_trade0) if bv_trade0 > 0 else None
    attr_incomplete = bool((rT.get("attr_gap_count", 0) - r0.get("attr_gap_count", 0)) > 0)
    exec_pct = None

    if attr_incomplete:
        # When the window crosses empty/cash-only entry or full liquidation,
        # fixed-holdings sub-decomposition of Layer 3 (intraday execution vs cash/fees) is undefined;
        # expose None instead of misattributing entry execution gains to cash/fees.
        exec_factor = None
        cash_fee_factor = None
        exec_pct = None
        cash_fee_effect_pct = None

    if (
        nav_exact > 0
        and bv_norm_exact > 0
        and eq_nav_ratio > 0
        and organic_factor and organic_factor > 0
        and pb_factor and pb_factor > 0
        and ops_factor and ops_factor > 0
        and trade_factor and trade_factor > 0
    ):
        organic_bv_pct = round((organic_factor - 1.0) * 100.0, 2)
        eff_pb_change_pct = round((pb_factor - 1.0) * 100.0, 2)
        portfolio_ops_pct = round((ops_factor - 1.0) * 100.0, 2)
        rebalance_bv_pct = round((trade_factor - 1.0) * 100.0, 2)
        if not attr_incomplete and exec_factor and exec_factor > 0 and cash_fee_factor and cash_fee_factor > 0:
            exec_pct = round((exec_factor - 1.0) * 100.0, 2)
            cash_fee_effect_pct = round((cash_fee_factor - 1.0) * 100.0, 2)

        ln_nav = math.log(nav_exact)
        ln_bv = math.log(bv_norm_exact)
        ln_org = math.log(organic_factor)
        ln_pb = math.log(pb_factor)
        ln_ops = math.log(ops_factor)
        ln_trd = math.log(trade_factor)
        if abs(ln_nav) > 1e-4:
            attr_bv_pct = round(ln_bv / ln_nav * 100.0, 1)
            attr_organic_pct = round(ln_org / ln_nav * 100.0, 1)
            attr_pb_pct = round(ln_pb / ln_nav * 100.0, 1)
            attr_ops_pct = round(ln_ops / ln_nav * 100.0, 1)
            attr_rebal_bv_pct = round(ln_trd / ln_nav * 100.0, 1)
            if not attr_incomplete and cash_fee_factor and cash_fee_factor > 0:
                attr_cash_fee_pct = round(math.log(cash_fee_factor) / ln_nav * 100.0, 1)

    # Rebalance accretion within [eff_baseline, sT["date"]] (deep-copied to prevent cache mutation)
    rebal_sub = [
        rb for rb in (base.get("rebalances") or [])
        if eff_baseline <= rb["date"] <= sT["date"]
    ]
    rebal_sorted = sorted(rebal_sub, key=lambda x: x["net_bv_gain"], reverse=True)
    rebal_summary = {
        "total_days": len(rebal_sub),
        "positive_days": sum(1 for x in rebal_sub if x["net_bv_gain"] > 0),
        "total_bv_gain": round(sum(x["net_bv_gain"] for x in rebal_sub), 2),
        "top_examples": deepcopy(rebal_sorted[:5]),
    }

    # Evaluate ROE strictly as of sT["date"] (not global latest_date!)
    eval_roe_fn = base.get("_eval_roe_at")
    roe_detail = deepcopy(eval_roe_fn(rT["date"], rT.get("_a_pos") or {})) if callable(eval_roe_fn) else None

    mv_a_now = rT["mv_a"]
    bv_a_now = rT["bv_a"]
    tbv_a_now = rT["tbv_a"]
    bv_per_1rmb = round(bv_a_now / mv_a_now, 4) if mv_a_now > 0 else None
    tbv_per_1rmb = round(tbv_a_now / mv_a_now, 4) if mv_a_now > 0 else None
    safety_margin = round(bv_a_now - mv_a_now, 2)
    tangible_safety_margin = round(tbv_a_now - mv_a_now, 2)
    goodwill_pct = round((bv_a_now - tbv_a_now) / bv_a_now * 100.0, 2) if bv_a_now > 0 else 0.0

    uncovs = [r["uncov_pct"] for r in sub]
    unver_anns = [r["unver_ann_pct"] for r in sub]
    n_stocks_list = [r["n_a_stocks"] for r in sub if not r["is_empty"]]
    has_hk = any(r["mv_hk"] > 0 for r in sub)
    hk_pct_now = rT["hk_pct"]
    empty_days_in_win = sum(1 for r in sub if r["is_empty"])
    recon = base.get("reconciliation") or {}

    return {
        "account_id": base["account_id"],
        "account_name": base["account_name"],
        "first_valid_date": base["first_valid_date"],
        "latest_date": sT["date"],
        "baseline_requested": clean_baseline,
        "baseline_effective": eff_baseline,
        "baseline_adjusted": baseline_adjusted,
        "baseline_adjust_reason": baseline_adjust_reason,
        "series": out_series,
        "market": {
            "pb_percentiles": pb_percentiles,
            "caliber_note": "A股整体总市值与归母净资产采用中证V1.1全市场汇总口径（含IPO/定增扩容与退市影响）；账户净值与复利净资产指数采用份额法，已完全剔除外部出入金。",
        },
        "summary": {
            "start_date": s0["date"],
            "end_date": sT["date"],
            "trading_days": len(out_series),
            "years": round(years, 2),
            "nav_end": sT["nav"],
            "nav_ret_pct": round(nav_ret * 100.0, 2),
            "nav_cagr_pct": round(nav_cagr * 100.0, 2) if nav_cagr is not None else None,
            "bv_start": s0["bv"],
            "bv_end": sT["bv"],
            "bv_ret_pct": round(bv_ret * 100.0, 2) if bv_ret is not None else None,
            "bv_per_share_ret_pct": round(bv_per_share_ret * 100.0, 2) if bv_per_share_ret is not None else None,
            "bv_cagr_pct": round(bv_cagr * 100.0, 2) if bv_cagr is not None else None,
            "tbv_end": sT["tbv"],
            "tbv_ret_pct": round(tbv_ret * 100.0, 2) if tbv_ret is not None else None,
            "h00300_ret_pct": round(h_ret * 100.0, 2) if h_ret is not None else None,
            "excess_ret_pct": round(excess_ret * 100.0, 2) if excess_ret is not None else None,
            "xirr_pct": round(xirr_val * 100.0, 2) if xirr_val is not None else None,
            "max_drawdown": _max_drawdown(nav_pairs),
            "benchmark_max_drawdown": _max_drawdown(h_pairs) if h_pairs else None,
            "pb_stock": rT["pb_stock"],
            "pb_all": rT["pb_all"],
            "a_pb_now": sT["a_pb"],
            "mv_a_now": mv_a_now,
            "bv_a_now": bv_a_now,
            "tbv_a_now": tbv_a_now,
            "bv_per_1rmb": bv_per_1rmb,
            "tbv_per_1rmb": tbv_per_1rmb,
            "safety_margin": safety_margin,
            "tangible_safety_margin": tangible_safety_margin,
            "goodwill_pct": goodwill_pct,
            "total_assets_now": rT["total_assets"],
            "total_bv_now": rT["total_bv"],
            "cum_cf_now": rT["cum_cf"],
            "attribution": {
                "bv_growth_pct": round((bv_norm_exact - 1.0) * 100.0, 2) if bv_norm_exact is not None else None,
                "organic_bv_pct": organic_bv_pct,
                "rebalance_bv_pct": rebalance_bv_pct,
                "pb_change_pct": eff_pb_change_pct,
                "cash_fee_pct": cash_fee_effect_pct,
                "exec_pct": exec_pct,
                "portfolio_ops_pct": portfolio_ops_pct,
                "nav_factor": nav_exact,
                "organic_bv_factor": organic_factor,
                "pb_change_factor": pb_factor,
                "portfolio_ops_factor": ops_factor,
                "exec_factor": exec_factor,
                "cash_fee_factor": cash_fee_factor,
                "rebalance_bv_factor": trade_factor,
                "incomplete": attr_incomplete,
                "bv_share_pct": attr_bv_pct,
                "organic_bv_share_pct": attr_organic_pct,
                "rebalance_bv_share_pct": attr_rebal_bv_pct,
                "pb_share_pct": attr_pb_pct,
                "cash_fee_share_pct": attr_cash_fee_pct,
                "portfolio_ops_share_pct": attr_ops_pct,
            },
            "roe": roe_detail,
            "rebalance": rebal_summary,
            "data_quality": {
                "avg_uncovered_pct": round(sum(uncovs) / len(uncovs), 2) if uncovs else 0.0,
                "max_uncovered_pct": round(max(uncovs), 2) if uncovs else 0.0,
                "max_unverified_ann_pct": round(max(unver_anns), 2) if unver_anns else 0.0,
                "min_a_stocks": min(n_stocks_list) if n_stocks_list else 0,
                "max_a_stocks": max(n_stocks_list) if n_stocks_list else 0,
                "has_hk_holdings": has_hk,
                "hk_mv_pct": hk_pct_now,
                "empty_hiatus_days": empty_days_in_win,
                "has_snapshot_baseline": bool(recon.get("has_snapshot_baseline")),
                "truncated_reason": recon.get("truncated_reason"),
                "terminal_mismatches": deepcopy(recon.get("terminal_mismatches") or []),
            },
        },
    }
