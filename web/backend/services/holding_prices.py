"""Display prices use the live quote service; daily files only provide a fallback."""
import logging
import math

logger = logging.getLogger(__name__)


def live_prices(stocks):
    from web.backend.api.quotes import get_realtime_quotes
    try:
        quotes = get_realtime_quotes(','.join(dict.fromkeys(stocks)))['data']
        return {code: q for code, q in quotes.items()
                if math.isfinite(float(q.get('price', 0))) and float(q['price']) > 0}
    except Exception as exc:
        logger.warning('Live holding prices unavailable: %s', exc)
        return {}


def quote_fingerprint(quote):
    """Every field a holding or account response can consume from one live quote."""
    if not isinstance(quote, dict):
        return None
    return (
        quote.get("price"),
        quote.get("change_pct"),
        quote.get("change_amt"),
        quote.get("prev_close"),
        quote.get("pb"),
        quote.get("pe_ttm"),
        quote.get("quote_time"),
        quote.get("time"),
    )


def display_prices(stocks, fallback, quote_meta_out=None):
    from web.backend.services import production_market
    prices = dict(fallback)
    # A missing daily download must never prevent the live service from being used.
    try:
        if production_market.enabled():
            prices.update({c: q['price'] for c, q in production_market.raw_prices(stocks).items()})
    except Exception as exc:
        logger.warning('Daily holding fallback unavailable: %s', exc)
    quotes = live_prices(stocks)
    if quote_meta_out is not None:
        codes = tuple(sorted(dict.fromkeys(stocks or ())))
        quote_meta_out["codes"] = codes
        quote_meta_out["snap"] = tuple((code, quote_fingerprint(quotes.get(code))) for code in codes)
    prices.update({c: q['price'] for c, q in quotes.items()})
    return prices
