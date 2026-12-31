# -*- coding: utf-8 -*-
"""
交易日历工具 — 判断各市场交易日

支持：
  - A 股（XSHG，上交所日历，同步适用深交所）：
    优先读取本地官方休市公告日历 ``config/tdx_trading_calendar.json``（覆盖 2026/2027+，
    解决 exchange-calendars 内置 XSHG 节假日仅硬编码到 2026 年导致 2027+ 越界的问题）；
    本地未覆盖的历史年份（如 2025 及以前）回退到 exchange-calendars 的 XSHG 日历。
  - 港股（XHKG）：直接走 exchange-calendars 规则型日历。

如果两者均未覆盖或不可用，自动降级为"仅周末过滤"模式，不影响基本功能。

使用方式：
    from web.backend.services.trading_calendar import is_a_trading_day, is_hk_trading_day

    if not is_a_trading_day():
        return  # 今日非交易日，跳过

依赖：pip install exchange-calendars>=4.0,<5.0
"""

import json
import logging
import os
import sys
import threading
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)
CST = timezone(timedelta(hours=8))

_CODE_ROOT = Path(__file__).resolve().parents[3]
_CALENDAR_FILENAME = "tdx_trading_calendar.json"

try:
    import exchange_calendars as xcals
    _XCALS_AVAILABLE = True
    logger.info("[trading_calendar] exchange-calendars 已加载")
except ImportError:
    xcals = None  # type: ignore[assignment]
    _XCALS_AVAILABLE = False
    logger.warning("[trading_calendar] exchange-calendars 未安装，降级为周末过滤模式（节假日不检测）")


_cache_lock = threading.Lock()
_cache_generation = 0

# 日期级缓存：仅缓存 exchange-calendars / 降级路径结果（key: "XHKG:2027-01-01"）
# A 股本地官方日历走 _local_calendar_cache（按 mtime_ns/size 自动感知磁盘热更新），不写死在此处。
_cache: dict[str, bool] = {}

# 本地 A 股官方日历缓存：path_str -> ((mtime_ns, ctime_ns, size, ino), {year_str: [(start_iso, end_iso), ...]})
_local_calendar_cache: dict[str, tuple[tuple[int, int, int, int], dict[str, list[tuple[str, str]]]]] = {}

# 降级告警限频：每个 (market_code, year) 仅打印一次
_degraded_warned: set[tuple[str, int]] = set()


def clear_calendar_cache() -> None:
    """清空交易日历内存缓存（线程安全，主要用于测试隔离或手动重置）。"""
    global _cache_generation
    with _cache_lock:
        _cache_generation += 1
        _cache.clear()
        _local_calendar_cache.clear()
        _degraded_warned.clear()


def _calendar_file_candidates() -> list[Path]:
    """返回 A 股官方节假日 JSON 候选路径（用户工作区优先，打包/镜像内置兜底）。"""
    candidates: list[Path] = []
    seen: set[Path] = set()

    def _add(p: Path) -> None:
        try:
            resolved = p.resolve()
        except OSError:
            resolved = p
        if resolved not in seen:
            seen.add(resolved)
            candidates.append(p)

    env_root = os.environ.get("MIS_PROJECT_ROOT", "").strip()
    if env_root:
        _add(Path(env_root) / "config" / _CALENDAR_FILENAME)
    meipass = getattr(sys, "_MEIPASS", None)
    if getattr(sys, "frozen", False) and meipass:
        _add(Path(meipass) / "config" / _CALENDAR_FILENAME)
    _add(_CODE_ROOT / "config" / _CALENDAR_FILENAME)
    # 镜像构建时保存在 /app/config 挂载点之外的只读兜底副本，防止宿主卷挂载遮蔽内置更新
    _add(_CODE_ROOT / ".bundled_config" / _CALENDAR_FILENAME)
    return candidates


def _parse_iso_date_strict(raw: object) -> Optional[date]:
    if not isinstance(raw, str) or len(raw) != 10:
        return None
    try:
        d = date.fromisoformat(raw)
    except ValueError:
        return None
    return d if d.isoformat() == raw else None


def _load_local_cn_a_calendar(path: Path) -> Optional[dict[str, list[tuple[str, str]]]]:
    """加载并缓存本地 A 股日历文件；文件不存在或根结构损坏时返回 None，单年语义异常则跳过该年并告警。"""
    try:
        st = path.stat()
    except OSError:
        return None

    key = str(path)
    stat_sig = (st.st_mtime_ns, st.st_ctime_ns, st.st_size, st.st_ino)
    with _cache_lock:
        gen = _cache_generation
        cached = _local_calendar_cache.get(key)
    if cached is not None and cached[0] == stat_sig:
        return cached[1]

    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("root is not a JSON object")
        years_raw = raw.get("years")
        if not isinstance(years_raw, dict):
            raise ValueError("missing or invalid 'years' mapping")

        parsed: dict[str, list[tuple[str, str]]] = {}
        for year_key_raw, spec in years_raw.items():
            year_key = str(year_key_raw)
            if not (len(year_key) == 4 and year_key.isdigit()):
                logger.warning(f"[trading_calendar] 忽略非法年份键 ({path}, year={year_key_raw!r})")
                continue
            year_int = int(year_key)
            if not isinstance(spec, dict):
                logger.warning(f"[trading_calendar] 忽略损坏的年度配置 ({path}, year={year_key}): spec 不是对象")
                continue
            ranges_raw = spec.get("closed_ranges")
            if not isinstance(ranges_raw, list):
                logger.warning(f"[trading_calendar] 忽略损坏的年度配置 ({path}, year={year_key}): closed_ranges 不是列表")
                continue
            ranges: list[tuple[str, str]] = []
            valid = True
            for item in ranges_raw:
                if not (isinstance(item, (list, tuple)) and len(item) == 2):
                    valid = False
                    break
                start_d = _parse_iso_date_strict(item[0])
                end_d = _parse_iso_date_strict(item[1])
                if (
                    start_d is None
                    or end_d is None
                    or start_d > end_d
                    or start_d.year != year_int
                    or end_d.year != year_int
                ):
                    valid = False
                    break
                ranges.append((item[0], item[1]))
            if valid and ranges:
                parsed[year_key] = ranges
            else:
                reason = "空休市区间列表" if valid and not ranges else "含非法日期区间"
                logger.warning(
                    f"[trading_calendar] 忽略{reason}的年度配置 ({path}, year={year_key})，将尝试下一来源"
                )

        with _cache_lock:
            if gen == _cache_generation:
                _local_calendar_cache[key] = (stat_sig, parsed)
        return parsed
    except Exception as e:
        logger.warning(f"[trading_calendar] 本地 A 股日历解析失败 ({path}): {e}")
        return None


def _is_cn_a_trading_day_from_local(dt: date) -> Optional[bool]:
    """
    使用本地官方公告日历 (config/tdx_trading_calendar.json) 判断 A 股交易日。
    命中年份返回 True/False；未命中年份返回 None，交由 exchange-calendars 回退。
    """
    year_key = str(dt.year)
    iso = dt.isoformat()
    for path in _calendar_file_candidates():
        years = _load_local_cn_a_calendar(path)
        if years is None or year_key not in years:
            continue
        if dt.weekday() >= 5:
            return False
        closed_ranges = years[year_key]
        return not any(start <= iso <= end for start, end in closed_ranges)
    return None


def _today_cst() -> date:
    return datetime.now(CST).date()


def is_trading_day(market_code: str, dt: Optional[date] = None) -> bool:
    """
    判断给定日期是否为指定市场交易日。

    Args:
        market_code: 'XSHG'（A 股上交所）或 'XHKG'（港交所）
        dt: 日期，默认当天（CST）

    Returns:
        True = 交易日，False = 非交易日（含周末、节假日）
    """
    if dt is None:
        dt = _today_cst()
    elif isinstance(dt, datetime):
        dt = dt.date()

    # A 股优先走本地官方日历（按文件 mtime/size 缓存，不经过 _cache，确保磁盘热更新即时生效）
    if market_code == "XSHG":
        local_result = _is_cn_a_trading_day_from_local(dt)
        if local_result is not None:
            return local_result

    cache_key = f"{market_code}:{dt}"
    with _cache_lock:
        gen = _cache_generation
        cached = _cache.get(cache_key)
    if cached is not None:
        return cached

    if not _XCALS_AVAILABLE:
        warn_key = (market_code, dt.year)
        with _cache_lock:
            should_warn = warn_key not in _degraded_warned
            if should_warn:
                _degraded_warned.add(warn_key)
        if should_warn:
            logger.warning(
                f"[trading_calendar] {market_code} 无法使用 exchange-calendars 且本地日历未覆盖 {dt.year} 年"
                f"（日期 {dt}），降级为仅周末过滤"
            )
        # 降级：只过滤周末，不检测节假日
        result = dt.weekday() < 5
        with _cache_lock:
            if gen == _cache_generation:
                _cache[cache_key] = result
        return result

    try:
        cal = xcals.get_calendar(market_code)
        result = bool(cal.is_session(str(dt)))
        with _cache_lock:
            if gen == _cache_generation:
                _cache[cache_key] = result
        return result
    except Exception as e:
        logger.warning(f"[trading_calendar] {market_code} 日历查询失败 ({dt}): {e}，降级为周末过滤")
        result = dt.weekday() < 5
        with _cache_lock:
            if gen == _cache_generation:
                _cache[cache_key] = result
        return result


def is_a_trading_day(dt: Optional[date] = None) -> bool:
    """当天是否为 A 股交易日（含节假日检测）"""
    return is_trading_day('XSHG', dt)


def is_hk_trading_day(dt: Optional[date] = None) -> bool:
    """当天是否为港股交易日（含节假日检测）"""
    return is_trading_day('XHKG', dt)


DEFAULT_GAP_WINDOW_CAL_DAYS = 30


def normalize_iso_date(raw: Optional[str]) -> str:
    """将 YYYYMMDD 或 YYYY-MM-DD 规范为 YYYY-MM-DD；无效返回空串。"""
    s = str(raw or "").strip()
    if not s:
        return ""
    digits = s.replace("-", "")
    if len(digits) >= 8 and digits[:8].isdigit():
        return f"{digits[:4]}-{digits[4:6]}-{digits[6:8]}"
    return ""


def compute_daily_price_gaps(
    con,
    universe_list_dates: dict[str, str],
    end_date_iso: str,
    *,
    window_cal_days: int = DEFAULT_GAP_WINDOW_CAL_DAYS,
) -> dict:
    """
    统一计算 daily_price 在近 window_cal_days 自然日内的 A 股交易日缺口。

    口径（调度跳过、补漏选股、ETL 起点回补、采后验收共用）：
    - 严格限定在 universe_list_dates 键集合内（不被清单外证券掩盖）；
    - 按个股 list_date 自动排除上市前日期（d < list_date）；
    - 若 market.db 存在 market_aggregate_suspension 表，自动排除已核实停牌日期
      （since <= d 且 (valid_through 为空或 d <= valid_through)）。
    """
    end_iso = normalize_iso_date(end_date_iso)
    if not end_iso or not universe_list_dates:
        return {
            "expected_days": [],
            "gaps_by_code": {},
            "gaps_by_day": {},
            "expected_count_by_day": {},
            "target_day_missing": set(),
            "target_day_expected_count": 0,
        }

    end_d = date.fromisoformat(end_iso)
    start_d = end_d - timedelta(days=max(0, int(window_cal_days)))
    expected_days: list[str] = []
    cur = start_d
    while cur <= end_d:
        if is_a_trading_day(cur):
            expected_days.append(cur.isoformat())
        cur += timedelta(days=1)
    if not expected_days:
        expected_days = [end_iso]

    # 读取已核实停牌证据（如存在）
    suspensions: dict[str, tuple[str, str]] = {}
    try:
        has_susp = con.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='market_aggregate_suspension'"
        ).fetchone()
        if has_susp:
            cols = {str(r[1]) for r in con.execute("PRAGMA table_info(market_aggregate_suspension)").fetchall()}
            if "ts_code" in cols and "since" in cols:
                if "valid_through" in cols:
                    srows = con.execute(
                        "SELECT ts_code, since, valid_through FROM market_aggregate_suspension"
                    ).fetchall()
                else:
                    srows = [
                        (r[0], r[1], "")
                        for r in con.execute("SELECT ts_code, since FROM market_aggregate_suspension").fetchall()
                    ]
                for code, since_raw, vt_raw in srows:
                    c = str(code or "").strip()
                    since_iso = normalize_iso_date(since_raw)
                    vt_iso = normalize_iso_date(vt_raw)
                    if c and since_iso:
                        suspensions[c] = (since_iso, vt_iso)
    except Exception:
        suspensions = {}

    # 一次性读取窗口内已有行情（兼容 YYYY-MM-DD 与 YYYYMMDD）
    start_iso = expected_days[0]
    start_compact = start_iso.replace("-", "")
    end_compact = end_iso.replace("-", "")
    have_by_code: dict[str, set[str]] = {}
    rows = con.execute(
        """
        SELECT ts_code, trade_date FROM daily_price
        WHERE (trade_date >= ? AND trade_date <= ?)
           OR (trade_date >= ? AND trade_date <= ?)
        """,
        (start_iso, end_iso, start_compact, end_compact),
    ).fetchall()
    for code, td in rows:
        if code in universe_list_dates:
            td_iso = normalize_iso_date(td)
            if td_iso:
                have_by_code.setdefault(code, set()).add(td_iso)

    gaps_by_code: dict[str, list[str]] = {}
    gaps_by_day: dict[str, list[str]] = {}
    expected_count_by_day: dict[str, int] = {d: 0 for d in expected_days}

    for code, list_raw in universe_list_dates.items():
        list_iso = normalize_iso_date(list_raw)
        susp = suspensions.get(code)
        have = have_by_code.get(code, set())
        for d in expected_days:
            if list_iso and d < list_iso:
                continue
            if susp is not None:
                s_since, s_vt = susp
                if d >= s_since and (not s_vt or d <= s_vt):
                    continue
            expected_count_by_day[d] += 1
            if d not in have:
                gaps_by_code.setdefault(code, []).append(d)
                gaps_by_day.setdefault(d, []).append(code)

    target_day_missing = set(gaps_by_day.get(end_iso, []))
    target_day_expected_count = expected_count_by_day.get(end_iso, 0)
    return {
        "expected_days": expected_days,
        "gaps_by_code": gaps_by_code,
        "gaps_by_day": gaps_by_day,
        "expected_count_by_day": expected_count_by_day,
        "target_day_missing": target_day_missing,
        "target_day_expected_count": target_day_expected_count,
    }
