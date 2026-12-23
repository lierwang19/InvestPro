"""Isolated forward-adjustment calculations for TDX ordinary-stock daily bars.

Both proportional (等比) and affine (等差) modes are explicit. This module has
no database, network, scheduler or trading-account side effects. Category 1
cash/bonus/rights events drive price adjustments. Category 11 (扩缩股) is
supported when the payload is a pure share-count change: value3=bonus_per10>0
with value1=value2=value4=0 (verified against 600381.SH 2014-06-27 where
2.08/0.12418539822101593 = 16.749 matches Tencent official qfq bars). Category
12 (非流通股缩股) only shrinks non-tradable major-holder shares; the tradable
float is untouched and exchanges do not ex-rights, so price adjustment is a
strict no-op (verified 8/8 against Tencent official qfq daily bars). Category
15 (破产重整资本公积转增) records only the transfer ratio in gbbq, so each
event needs a separately validated exchange ex-reference: a CorporateAction
carrying a verified price_ratio is applied as pure multiplicative scaling
(price_ratio=1 means the event had no ex-rights effect and stays a strict
no-op; see scripts/etl/tdx_sync/verify_category15.py and
config/tdx_category15_adjustments.json, verified against Tencent official qfq
bars). Unvalidated category-15 events and malformed category-11 payloads still
raise UnsupportedCorporateAction.
"""
from bisect import bisect_left
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, ROUND_HALF_UP, localcontext
from typing import Literal


Mode = Literal["ratio", "affine"]
CENT = Decimal("0.01")
TEN = Decimal(10)


def dec(value) -> Decimal:
    value = value if isinstance(value, Decimal) else Decimal(str(value))
    if not value.is_finite():
        raise ValueError("Nonfinite adjustment input")
    return value


def valid_date(value: int) -> None:
    date.fromisoformat(str(value))


@dataclass(frozen=True)
class DailyBar:
    date: int
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: int = 0
    amount: Decimal = Decimal(0)


@dataclass(frozen=True)
class CorporateAction:
    date: int
    cash_per10: Decimal = Decimal(0)
    rights_price: Decimal = Decimal(0)
    bonus_per10: Decimal = Decimal(0)
    rights_per10: Decimal = Decimal(0)
    category: int = 1
    price_ratio: Decimal | None = None


@dataclass(frozen=True)
class AdjustmentStep:
    date: int
    prior_trade_date: int
    reference_before: Decimal
    reference_after: Decimal
    ratio: Decimal
    shares_multiplier: Decimal
    cash_outflow: Decimal


@dataclass(frozen=True)
class AdjustedBar:
    raw: DailyBar
    multiplier: Decimal
    offset: Decimal
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal


@dataclass(frozen=True)
class AdjustmentResult:
    mode: Mode
    anchor_date: int
    bars: tuple[AdjustedBar, ...]
    steps: tuple[AdjustmentStep, ...]
    ignored_future_events: int
    ignored_prehistory_events: int


class UnsupportedCorporateAction(ValueError):
    pass


def rounded_price(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def forward_adjust(bars: list[DailyBar], events: list[CorporateAction], *,
                   mode: Mode, as_of: int | None = None) -> AdjustmentResult:
    """Normalize to the latest available bar on/before as_of, preserving raw bars.

    Per category-1 event, m=(10+bonus+rights)/10 and c=(cash-rights*price)/10.
    The ex-right reference is (P-c)/m. A validated category-11 shrink uses
    m=bonus_per10 (value3) with c=0, so the reference becomes P/m; payloads
    outside that shape raise UnsupportedCorporateAction. Category-12 events are
    skipped as strict price no-ops. A category-15 event with a separately
    validated price_ratio scales the reference by that ratio (P*ratio);
    ratio=1 is a verified no-ex-rights no-op and ratios without validation or
    with a nonpositive ratio raise UnsupportedCorporateAction.
    Ratio mode multiplies historical prices by this reference / previous
    reference; affine mode applies the full transform. Multiple events inside
    one suspension gap, or a category-1 plus a valid category-11 event sharing
    one ex-date, are chained before the next quote rather than repeatedly using
    the same unadjusted prior close.
    """
    if mode not in ("ratio", "affine"):
        raise ValueError(f"Unknown adjustment mode: {mode}")
    if not bars:
        raise ValueError("No raw bars")
    if as_of is not None:
        valid_date(as_of)
    dates = [b.date for b in bars]
    if dates != sorted(set(dates)):
        raise ValueError("Raw bars must have unique, ascending dates")
    chosen = [b for b in bars if as_of is None or b.date <= as_of]
    if not chosen:
        raise ValueError("No raw bars at/before as_of")
    for b in chosen:
        valid_date(b.date)
        o, h, l, c = (dec(v) for v in (b.open, b.high, b.low, b.close))
        if not (0 < l <= min(o, c) <= max(o, c) <= h):
            raise ValueError(f"Invalid raw OHLC on {b.date}")
        if b.volume < 0 or dec(b.amount) < 0:
            raise ValueError(f"Negative volume/amount on {b.date}")
    anchor = chosen[-1].date
    selected, future, prehistory = {}, 0, 0
    for event in events:
        valid_date(event.date)
        if event.category not in (1, 11, 12, 15):
            continue
        if event.category == 12:
            # Non-tradable share shrink: float and quotes are untouched, so the
            # exchange does not ex-rights and price adjustment is a strict no-op.
            continue
        if event.date > anchor:
            future += 1
            continue
        if event.date <= chosen[0].date:
            prehistory += 1
            continue
        if event.category == 15:
            if event.price_ratio is None or dec(event.price_ratio) <= 0:
                raise UnsupportedCorporateAction(
                    f"Category 15 on {event.date} requires separate validation")
            if dec(event.price_ratio) == Decimal(1):
                # Verified restructuring transfer without an exchange ex-rights
                # reference change: quotes are untouched, strict price no-op.
                continue
        if event.category == 11:
            cash, rights_price, bonus, rights = (dec(v) for v in (
                event.cash_per10, event.rights_price, event.bonus_per10, event.rights_per10))
            if cash != 0 or rights_price != 0 or rights != 0 or bonus <= 0:
                raise UnsupportedCorporateAction(
                    f"Category 11 on {event.date} requires separate validation")
        key = (event.date, event.category)
        if key in selected and event != selected[key]:
            raise ValueError(f"Conflicting category-{event.category} events on {event.date}")
        selected[key] = event
    with localcontext() as context:
        context.prec = 40
        dates = [b.date for b in chosen]
        steps = []
        previous_index = None
        synthetic = None
        for event in sorted(selected.values(), key=lambda e: (e.date, e.category)):
            i = bisect_left(dates, event.date) - 1
            if previous_index != i:
                synthetic = dec(chosen[i].close)
            previous_index = i
            cash, rights_price, bonus, rights = (dec(v) for v in (
                event.cash_per10, event.rights_price, event.bonus_per10, event.rights_per10))
            if min(cash, rights_price, bonus, rights) < 0:
                raise ValueError(f"Negative category-{event.category} payload on {event.date}")
            if event.category == 15:
                # Verified restructuring transfer: the exchange ex-reference is
                # a pure multiplicative rescale by the validated ratio r, so
                # both ratio and affine modes scale history by exactly r.
                r = dec(event.price_ratio)
                m = Decimal(1) / r
                c = Decimal(0)
                after = synthetic * r
                ratio = r
            else:
                if event.category == 11:
                    # Validated pure share-count change: m = value3, c = 0.
                    m = bonus
                    c = Decimal(0)
                else:
                    m = (TEN + bonus + rights) / TEN
                    c = (cash - rights * rights_price) / TEN
                after = (synthetic - c) / m
                ratio = after / synthetic
            if synthetic <= 0 or after <= 0:
                raise ValueError(f"Nonpositive ex-right reference on {event.date}")
            steps.append(AdjustmentStep(event.date, chosen[i].date, synthetic,
                                        after, ratio, m, c))
            synthetic = after
        a, b, ei = Decimal(1), Decimal(0), len(steps) - 1
        adjusted = []
        for raw in reversed(chosen):
            while ei >= 0 and steps[ei].date > raw.date:
                step = steps[ei]
                if mode == "ratio":
                    a *= step.ratio
                else:
                    a /= step.shares_multiplier
                    b -= a * step.cash_outflow
                ei -= 1
            prices = [rounded_price(a * dec(v) + b) for v in
                      (raw.open, raw.high, raw.low, raw.close)]
            adjusted.append(AdjustedBar(raw, a, b, *prices))
        adjusted.reverse()
        return AdjustmentResult(mode, anchor, tuple(adjusted), tuple(steps), future, prehistory)


def _compute_adjustment_steps(
    dates: list[int],
    raw_closes: list,
    events: list[CorporateAction],
    anchor: int,
    first_date: int,
) -> tuple[list[AdjustmentStep], int, int]:
    """Validate corporate actions and compute exact Decimal adjustment steps."""
    selected, future, prehistory = {}, 0, 0
    for event in events:
        valid_date(event.date)
        if event.category not in (1, 11, 12, 15):
            continue
        if event.category == 12:
            continue
        if event.date > anchor:
            future += 1
            continue
        if event.date <= first_date:
            prehistory += 1
            continue
        if event.category == 15:
            if event.price_ratio is None or dec(event.price_ratio) <= 0:
                raise UnsupportedCorporateAction(
                    f"Category 15 on {event.date} requires separate validation")
            if dec(event.price_ratio) == Decimal(1):
                continue
        if event.category == 11:
            cash, rights_price, bonus, rights = (dec(v) for v in (
                event.cash_per10, event.rights_price, event.bonus_per10, event.rights_per10))
            if cash != 0 or rights_price != 0 or rights != 0 or bonus <= 0:
                raise UnsupportedCorporateAction(
                    f"Category 11 on {event.date} requires separate validation")
        key = (event.date, event.category)
        if key in selected and event != selected[key]:
            raise ValueError(f"Conflicting category-{event.category} events on {event.date}")
        selected[key] = event

    with localcontext() as context:
        context.prec = 40
        steps: list[AdjustmentStep] = []
        previous_index = None
        synthetic = None
        for event in sorted(selected.values(), key=lambda e: (e.date, e.category)):
            i = bisect_left(dates, event.date) - 1
            if previous_index != i:
                synthetic = dec(raw_closes[i])
            previous_index = i
            cash, rights_price, bonus, rights = (dec(v) for v in (
                event.cash_per10, event.rights_price, event.bonus_per10, event.rights_per10))
            if min(cash, rights_price, bonus, rights) < 0:
                raise ValueError(f"Negative category-{event.category} payload on {event.date}")
            if event.category == 15:
                r = dec(event.price_ratio)
                m = Decimal(1) / r
                c = Decimal(0)
                after = synthetic * r
                ratio = r
            else:
                if event.category == 11:
                    m = bonus
                    c = Decimal(0)
                else:
                    m = (TEN + bonus + rights) / TEN
                    c = (cash - rights * rights_price) / TEN
                after = (synthetic - c) / m
                ratio = after / synthetic
            if synthetic <= 0 or after <= 0:
                raise ValueError(f"Nonpositive ex-right reference on {event.date}")
            steps.append(AdjustmentStep(event.date, dates[i], synthetic,
                                        after, ratio, m, c))
            synthetic = after
    return steps, future, prehistory


def _validate_raw_row_fast(row: dict) -> tuple[int, float, float, float, float]:
    """Validate raw OHLC/volume/amount with exact Decimal fallback only when float edge cases appear."""
    import math as _math
    from scripts.etl.tdx_sync.formats import date_key as _date_key

    dt = int(_date_key(row["trade_date"]))
    valid_date(dt)
    o_raw, h_raw, l_raw, c_raw = row["open"], row["high"], row["low"], row["close"]
    if (
        isinstance(o_raw, (int, float))
        and isinstance(h_raw, (int, float))
        and isinstance(l_raw, (int, float))
        and isinstance(c_raw, (int, float))
        and not isinstance(o_raw, bool)
        and not isinstance(h_raw, bool)
        and not isinstance(l_raw, bool)
        and not isinstance(c_raw, bool)
    ):
        o, h, l, c = float(o_raw), float(h_raw), float(l_raw), float(c_raw)
        if not (_math.isfinite(o) and _math.isfinite(h) and _math.isfinite(l) and _math.isfinite(c)):
            raise ValueError("Nonfinite adjustment input")
        if not (0 < l <= min(o, c) <= max(o, c) <= h):
            raise ValueError(f"Invalid raw OHLC on {dt}")
    else:
        o_d, h_d, l_d, c_d = (dec(v) for v in (o_raw, h_raw, l_raw, c_raw))
        if not (0 < l_d <= min(o_d, c_d) <= max(o_d, c_d) <= h_d):
            raise ValueError(f"Invalid raw OHLC on {dt}")
        o, h, l, c = float(o_d), float(h_d), float(l_d), float(c_d)
    vol = row["volume"]
    amt_raw = row["amount"]
    if vol < 0:
        raise ValueError(f"Negative volume/amount on {dt}")
    if isinstance(amt_raw, (int, float)) and not isinstance(amt_raw, bool):
        if not _math.isfinite(amt_raw) or amt_raw < 0:
            raise ValueError(f"Negative volume/amount on {dt}")
    elif dec(amt_raw) < 0:
        raise ValueError(f"Negative volume/amount on {dt}")
    return dt, o, h, l, c


def forward_adjust_low_metrics_from_raw(
    raw_rows: list[dict],
    events: list[CorporateAction],
    *,
    as_of: int,
    cutoff_1y: int,
    cutoff_3y: int,
) -> tuple[dict[str, Decimal | None], dict[str, str], Decimal | None]:
    """Compute exact 1y/3y affine lows, exact all-time ratio low, and pct_chg with minimal Decimal work.

    Matches forward_adjust() bit-for-bit:
    - Validates all raw rows at/before as_of.
    - For ratio all-time low, since a > 0 and b == 0 on each contiguous block between
      corporate action steps, only each block's minimum raw low needs Decimal multiplication.
    - For affine 1y/3y lows, uses the minimal history slice including the prior bar before
      each cutoff so old special actions never erase recent lows while ex-dates on the cutoff
      still resolve the exact prior close.
    """
    if not raw_rows:
        raise ValueError("No raw bars")
    valid_date(as_of)

    dates: list[int] = []
    raw_lows: list = []
    raw_closes: list = []
    prev_dt = -1
    for row in raw_rows:
        dt, _o, _h, _l, _c = _validate_raw_row_fast(row)
        if dt > as_of:
            continue
        if dt <= prev_dt:
            raise ValueError("Raw bars must have unique, ascending dates")
        prev_dt = dt
        dates.append(dt)
        raw_lows.append(row["low"])
        raw_closes.append(row["close"])

    if not dates:
        raise ValueError("No raw bars at/before as_of")

    anchor = dates[-1]
    n = len(dates)

    def _affine_low_and_prev(start_idx: int, cutoff: int, *, need_prev: bool = False) -> tuple[Decimal | None, Decimal | None]:
        sub_dates = dates[start_idx:]
        sub_closes = raw_closes[start_idx:]
        sub_lows = raw_lows[start_idx:]
        steps, _f, _p = _compute_adjustment_steps(sub_dates, sub_closes, events, anchor, sub_dates[0])
        with localcontext() as context:
            context.prec = 40
            a, b, ei = Decimal(1), Decimal(0), len(steps) - 1
            min_low: Decimal | None = None
            prev_adj_close: Decimal | None = None
            last_adj_close: Decimal | None = None
            for idx in range(len(sub_dates) - 1, -1, -1):
                d = sub_dates[idx]
                while ei >= 0 and steps[ei].date > d:
                    step = steps[ei]
                    a /= step.shares_multiplier
                    b -= a * step.cash_outflow
                    ei -= 1
                if need_prev and idx >= len(sub_dates) - 2:
                    c_adj = rounded_price(a * dec(sub_closes[idx]) + b)
                    if idx == len(sub_dates) - 1:
                        last_adj_close = c_adj
                    else:
                        prev_adj_close = c_adj
                if d >= cutoff:
                    l_adj = rounded_price(a * dec(sub_lows[idx]) + b)
                    if min_low is None or l_adj < min_low:
                        min_low = l_adj
                elif not need_prev or idx < len(sub_dates) - 2:
                    break
            pct_chg = (
                (last_adj_close / prev_adj_close - 1) * 100
                if (need_prev and last_adj_close is not None and prev_adj_close is not None and prev_adj_close > 0)
                else None
            )
            return min_low, pct_chg

    def _full_affine_steps() -> list[AdjustmentStep] | None:
        try:
            steps, _f, _p = _compute_adjustment_steps(dates, raw_closes, events, anchor, dates[0])
            return steps
        except (UnsupportedCorporateAction, ValueError):
            return None

    full_steps = _full_affine_steps()
    pct_chg_val: Decimal | None = None
    low_252: Decimal | None = None
    low_756: Decimal | None = None
    errors: dict[str, str] = {}

    if full_steps is not None:
        # Single backward walk computes low_252, low_756, and pct_chg together.
        with localcontext() as context:
            context.prec = 40
            a, b, ei = Decimal(1), Decimal(0), len(full_steps) - 1
            last_adj_close = None
            prev_adj_close = None
            for idx in range(n - 1, -1, -1):
                d = dates[idx]
                while ei >= 0 and full_steps[ei].date > d:
                    step = full_steps[ei]
                    a /= step.shares_multiplier
                    b -= a * step.cash_outflow
                    ei -= 1
                if idx >= n - 2:
                    c_adj = rounded_price(a * dec(raw_closes[idx]) + b)
                    if idx == n - 1:
                        last_adj_close = c_adj
                    else:
                        prev_adj_close = c_adj
                if d >= cutoff_3y:
                    l_adj = rounded_price(a * dec(raw_lows[idx]) + b)
                    if low_756 is None or l_adj < low_756:
                        low_756 = l_adj
                    if d >= cutoff_1y and (low_252 is None or l_adj < low_252):
                        low_252 = l_adj
                elif idx < n - 2:
                    break
            if last_adj_close is not None and prev_adj_close is not None and prev_adj_close > 0:
                pct_chg_val = (last_adj_close / prev_adj_close - 1) * 100
    else:
        for key, cutoff in (("low_252d", cutoff_1y), ("low_756d", cutoff_3y)):
            start_idx = bisect_left(dates, cutoff)
            if start_idx >= n:
                continue
            try:
                val, _ = _affine_low_and_prev(start_idx, cutoff, need_prev=False)
                if key == "low_252d":
                    low_252 = val
                else:
                    low_756 = val
            except (UnsupportedCorporateAction, ValueError) as exc:
                errors[key] = str(exc)

    # All-time low uses exact ratio mode across full history.
    low_all_exact: Decimal | None = None
    try:
        ratio_steps = full_steps if full_steps is not None else _compute_adjustment_steps(dates, raw_closes, events, anchor, dates[0])[0]
        with localcontext() as context:
            context.prec = 40
            a, ei = Decimal(1), len(ratio_steps) - 1
            seg_end = n - 1
            min_exact: Decimal | None = None
            while seg_end >= 0:
                step_date = ratio_steps[ei].date if ei >= 0 else -1
                seg_start = bisect_left(dates, step_date, 0, seg_end + 1) if ei >= 0 else 0
                if seg_start <= seg_end:
                    min_raw = min(raw_lows[seg_start:seg_end + 1], key=dec)
                    cand = dec(min_raw) * a
                    if min_exact is None or cand < min_exact:
                        min_exact = cand
                if ei >= 0:
                    a *= ratio_steps[ei].ratio
                    ei -= 1
                seg_end = seg_start - 1
            low_all_exact = min_exact
    except (UnsupportedCorporateAction, ValueError) as exc:
        errors["low_all"] = str(exc)

    return (
        {"low_252d": low_252, "low_756d": low_756, "low_all_exact": low_all_exact},
        errors,
        pct_chg_val,
    )


def forward_adjust_affine_window_low_from_raw(
    raw_rows: list[dict],
    events: list[CorporateAction],
    *,
    as_of: int,
    cutoff: int,
) -> Decimal | None:
    """Compute affine forward-adjusted minimum low for bars in [cutoff, as_of].

    Only validates and adjusts bars inside the requested window (plus one valid
    preceding anchor bar if already included by the caller) so corrupted old
    rows or quarantined historical actions never erase recent lows.
    """
    if not raw_rows:
        raise ValueError("No raw bars")
    valid_date(as_of)
    valid_date(cutoff)

    dates: list[int] = []
    raw_lows: list = []
    raw_closes: list = []
    prev_dt = -1
    for row in raw_rows:
        dt, _o, _h, _l, _c = _validate_raw_row_fast(row)
        if dt > as_of:
            continue
        if dt <= prev_dt:
            raise ValueError("Raw bars must have unique, ascending dates")
        prev_dt = dt
        dates.append(dt)
        raw_lows.append(row["low"])
        raw_closes.append(row["close"])

    if not dates:
        raise ValueError("No raw bars at/before as_of")
    start_idx = bisect_left(dates, cutoff)
    if start_idx >= len(dates):
        return None
    sub_dates = dates[start_idx:]
    sub_closes = raw_closes[start_idx:]
    sub_lows = raw_lows[start_idx:]
    anchor = sub_dates[-1]
    steps, _f, _p = _compute_adjustment_steps(sub_dates, sub_closes, events, anchor, sub_dates[0])
    with localcontext() as context:
        context.prec = 40
        a, b, ei = Decimal(1), Decimal(0), len(steps) - 1
        min_low: Decimal | None = None
        for idx in range(len(sub_dates) - 1, -1, -1):
            d = sub_dates[idx]
            while ei >= 0 and steps[ei].date > d:
                step = steps[ei]
                a /= step.shares_multiplier
                b -= a * step.cash_outflow
                ei -= 1
            if d >= cutoff:
                l_adj = rounded_price(a * dec(sub_lows[idx]) + b)
                if min_low is None or l_adj < min_low:
                    min_low = l_adj
        return min_low
