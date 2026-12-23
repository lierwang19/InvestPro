import { describe, expect, it } from 'vitest'
import {
  BUY_MARKER_OFFSET_Y,
  SELL_MARKER_OFFSET_Y,
  buildBuyMarkerSeries,
  buildKlineTradeMarkers,
  buildSellMarkerSeries,
  escapeHtml,
  formatTradeTooltipHtml,
  normalizeDateKey,
} from './klineTradeMarkers'

const kline = [
  { date: '2026-01-05', low: 10.0, high: 11.0, open: 10.2, close: 10.8 },
  { date: '2026-01-06', low: 9.5, high: 10.5, open: 10.8, close: 9.8 },
  { date: '2026-01-07', low: 9.0, high: 10.0, open: 9.8, close: 9.9 },
]

describe('buildKlineTradeMarkers', () => {
  it('returns empty markers and lookup when there are no trades', () => {
    const res = buildKlineTradeMarkers(kline, [])
    expect(res.buy).toEqual([])
    expect(res.sell).toEqual([])
    expect(res.tradesByDate.size).toBe(0)
    expect(buildKlineTradeMarkers(kline, null).buy).toEqual([])
    expect(buildKlineTradeMarkers(null, [{ date: '2026-01-05', trans_type: 'BUY', price: 10, amount: 100 }]).buy).toEqual([])
  })

  it('places a single BUY marker at the candle low', () => {
    const res = buildKlineTradeMarkers(kline, [
      { id: 1, date: '2026-01-05', trans_type: 'BUY', price: 10.2, amount: 200 },
    ])
    expect(res.buy).toHaveLength(1)
    expect(res.buy[0]).toMatchObject({
      date: '2026-01-05',
      value: ['2026-01-05', 10.0],
      totalShares: 200,
      count: 1,
    })
    expect(res.sell).toEqual([])
    expect(res.tradesByDate.get('2026-01-05')).toHaveLength(1)
  })

  it('places a single SELL marker at the candle high', () => {
    const res = buildKlineTradeMarkers(kline, [
      { id: 2, date: '2026-01-06', trans_type: 'SELL', price: 10.4, amount: 300 },
    ])
    expect(res.buy).toEqual([])
    expect(res.sell).toHaveLength(1)
    expect(res.sell[0]).toMatchObject({
      date: '2026-01-06',
      value: ['2026-01-06', 10.5],
      totalShares: 300,
      count: 1,
    })
  })

  it('collapses same-day same-direction trades into one marker and keeps all trades', () => {
    const res = buildKlineTradeMarkers(kline, [
      { id: 1, date: '2026-01-05', trans_type: 'BUY', price: 10.1, amount: 100 },
      { id: 2, date: '2026-01-05', trans_type: 'BUY', price: 10.3, amount: -200 },
      { id: 3, date: '2026-01-05', trans_type: 'BUY', price: 10.25, amount: 50 },
    ])
    expect(res.buy).toHaveLength(1)
    expect(res.buy[0].count).toBe(3)
    expect(res.buy[0].totalShares).toBe(350)
    expect(res.buy[0].value).toEqual(['2026-01-05', 10.0])
    expect(res.tradesByDate.get('2026-01-05')?.map((t) => t.id)).toEqual([1, 2, 3])
  })

  it('keeps both BUY and SELL markers on the same day (T-trade)', () => {
    const res = buildKlineTradeMarkers(kline, [
      { id: 1, date: '2026-01-05', trans_type: 'BUY', price: 10.1, amount: 100 },
      { id: 2, date: '2026-01-05', trans_type: 'SELL', price: 10.8, amount: 100 },
    ])
    expect(res.buy).toHaveLength(1)
    expect(res.sell).toHaveLength(1)
    expect(res.buy[0].value).toEqual(['2026-01-05', 10.0])
    expect(res.sell[0].value).toEqual(['2026-01-05', 11.0])
    expect(res.tradesByDate.get('2026-01-05')?.map((t) => t.direction)).toEqual(['BUY', 'SELL'])
  })

  it('ignores non BUY/SELL transaction types', () => {
    const res = buildKlineTradeMarkers(kline, [
      { date: '2026-01-05', trans_type: 'DIVIDEND', price: 0.1, amount: 100 },
      { date: '2026-01-05', trans_type: 'SPLIT', price: 0, amount: 100 },
      { date: '2026-01-05', trans_type: 'RIGHTS', price: 5, amount: 100 },
      { date: '2026-01-05', trans_type: 'DIVIDEND_TAX', price: 0.02, amount: -20 },
      { date: '2026-01-05', trans_type: 'TRANSFER_OUT', price: 10, amount: -100 },
    ])
    expect(res.buy).toEqual([])
    expect(res.sell).toEqual([])
    expect(res.tradesByDate.size).toBe(0)
  })

  it('ignores trades whose date is not present in K-line dates', () => {
    const res = buildKlineTradeMarkers(kline, [
      { id: 1, date: '2025-12-31', trans_type: 'BUY', price: 10, amount: 100 },
      { id: 2, date: '2026-01-05', trans_type: 'BUY', price: 10, amount: 100 },
    ])
    expect(res.buy).toHaveLength(1)
    expect(res.tradesByDate.has('2025-12-31')).toBe(false)
    expect(res.tradesByDate.has('2026-01-05')).toBe(true)
  })

  it('matches timestamp K-line dates with date-only trades and preserves the original category date', () => {
    const res = buildKlineTradeMarkers(
      [
        { date: '2026-01-05 00:00:00', low: 10, high: 11 },
        { date: '2026-01-06T00:00:00', low: 9.5, high: 10.5 },
      ],
      [
        { date: '2026-01-05', trans_type: 'BUY', price: 10.1, amount: 100 },
        { date: '2026-01-06T09:30:00', trans_type: 'SELL', price: 10.4, amount: -250 },
      ]
    )
    expect(res.buy[0]).toMatchObject({
      date: '2026-01-05',
      categoryDate: '2026-01-05 00:00:00',
      value: ['2026-01-05 00:00:00', 10],
      totalShares: 100,
    })
    expect(res.sell[0]).toMatchObject({
      date: '2026-01-06',
      categoryDate: '2026-01-06T00:00:00',
      value: ['2026-01-06T00:00:00', 10.5],
      totalShares: 250,
    })
    // Tooltip lookup uses the normalized date key for both sides.
    expect(res.tradesByDate.get(normalizeDateKey('2026-01-05 00:00:00'))?.map((t) => t.id)).toEqual([undefined])
    expect(res.tradesByDate.get('2026-01-06')).toHaveLength(1)
  })

  it('matches date-only K-line rows with timestamp trades', () => {
    const res = buildKlineTradeMarkers(
      [{ date: '2026-01-05', low: 10, high: 11 }],
      [{ date: '2026-01-05 09:30:00', trans_type: 'BUY', price: 10.1, amount: 100 }]
    )
    expect(res.buy).toHaveLength(1)
    expect(res.buy[0].value).toEqual(['2026-01-05', 10])
    expect(res.tradesByDate.get('2026-01-05')).toHaveLength(1)
  })

  it('skips markers when candle low/high is null, blank or non-numeric', () => {
    const res = buildKlineTradeMarkers(
      [
        { date: '2026-01-05', low: null, high: null },
        { date: '2026-01-06', low: '', high: '   ' },
        { date: '2026-01-07', low: 'abc', high: 11 },
      ],
      [
        { id: 1, date: '2026-01-05', trans_type: 'BUY', price: 10, amount: 100 },
        { id: 2, date: '2026-01-05', trans_type: 'SELL', price: 10.5, amount: 100 },
        { id: 3, date: '2026-01-06', trans_type: 'BUY', price: 10, amount: 100 },
        { id: 4, date: '2026-01-06', trans_type: 'SELL', price: 10.5, amount: 100 },
        { id: 5, date: '2026-01-07', trans_type: 'BUY', price: 10, amount: 100 },
        { id: 6, date: '2026-01-07', trans_type: 'SELL', price: 10.5, amount: 100 },
      ]
    )
    // Null/blank candles produce no zero-anchored markers.
    expect(res.buy).toEqual([])
    expect(res.sell).toHaveLength(1)
    expect(res.sell[0]).toMatchObject({
      date: '2026-01-07',
      value: ['2026-01-07', 11],
    })
    // Trades still exist for tooltip history even when marker anchor is unusable.
    expect(res.tradesByDate.get('2026-01-05')).toHaveLength(2)
    expect(res.tradesByDate.get('2026-01-06')).toHaveLength(2)
  })

  it('does not fabricate 0.00 prices or 0 shares for missing/blank inputs', () => {
    const res = buildKlineTradeMarkers(
      [{ date: '2026-01-05', low: 10, high: 11 }],
      [
        { id: 1, date: '2026-01-05', trans_type: 'BUY', price: null, amount: null },
        { id: 2, date: '2026-01-05', trans_type: 'BUY', price: '', amount: '' },
        { id: 3, date: '2026-01-05', trans_type: 'BUY', price: '   ', amount: '   ' },
        { id: 4, date: '2026-01-05', trans_type: 'BUY', price: 'not-a-number', amount: 'abc' },
      ]
    )
    const trades = res.tradesByDate.get('2026-01-05')
    expect(trades).toHaveLength(4)
    for (const trade of trades!) {
      expect(Number.isNaN(trade.price)).toBe(true)
      expect(Number.isNaN(trade.amount)).toBe(true)
    }
    expect(res.buy[0].totalShares).toBe(0)
    const html = formatTradeTooltipHtml(trades)
    expect(html).toContain('成交价</span> —')
    expect(html).toContain('— 股')
    expect(html).not.toContain('0.00')
  })
})

describe('marker series builders', () => {
  it('builds scatter series with B below the low and S above the high', () => {
    const markers = buildKlineTradeMarkers(kline, [
      { id: 1, date: '2026-01-05', trans_type: 'BUY', price: 10.1, amount: 100 },
      { id: 2, date: '2026-01-06', trans_type: 'SELL', price: 10.4, amount: 100 },
    ])
    const buySeries = buildBuyMarkerSeries(markers.buy, '#ef4444')
    const sellSeries = buildSellMarkerSeries(markers.sell, '#22c55e')
    expect(buySeries).toMatchObject({
      id: 'kline-trade-buy',
      type: 'scatter',
      z: 12,
      symbolOffset: [0, BUY_MARKER_OFFSET_Y],
      itemStyle: { color: '#ef4444' },
      label: { formatter: 'B' },
    })
    expect(sellSeries).toMatchObject({
      id: 'kline-trade-sell',
      type: 'scatter',
      z: 12,
      symbolOffset: [0, SELL_MARKER_OFFSET_Y],
      itemStyle: { color: '#22c55e' },
      label: { formatter: 'S' },
    })
    expect(BUY_MARKER_OFFSET_Y).toBeGreaterThan(0)
    expect(SELL_MARKER_OFFSET_Y).toBeLessThan(0)
    expect(buySeries.data).toEqual([{ name: '2026-01-05', value: ['2026-01-05', 10.0] }])
    expect(sellSeries.data).toEqual([{ name: '2026-01-06', value: ['2026-01-06', 10.5] }])
  })

  it('uses the original K-line category string for timestamp-formatted series data', () => {
    const markers = buildKlineTradeMarkers(
      [{ date: '2026-01-05 00:00:00', low: 10, high: 11 }],
      [
        { id: 1, date: '2026-01-05', trans_type: 'BUY', price: 10.1, amount: 100 },
        { id: 2, date: '2026-01-05', trans_type: 'SELL', price: 10.8, amount: 100 },
      ]
    )
    expect(buildBuyMarkerSeries(markers.buy).data).toEqual([
      { name: '2026-01-05 00:00:00', value: ['2026-01-05 00:00:00', 10] },
    ])
    expect(buildSellMarkerSeries(markers.sell).data).toEqual([
      { name: '2026-01-05 00:00:00', value: ['2026-01-05 00:00:00', 11] },
    ])
  })
})

describe('formatTradeTooltipHtml', () => {
  it('returns empty string when there are no trades', () => {
    expect(formatTradeTooltipHtml([])).toBe('')
    expect(formatTradeTooltipHtml(undefined)).toBe('')
  })

  it('formats direction, actual trade price and share quantity', () => {
    const trades = buildKlineTradeMarkers(kline, [
      { id: 1, date: '2026-01-05', trans_type: 'BUY', price: 10.2, amount: 200 },
      { id: 2, date: '2026-01-05', trans_type: 'SELL', price: 10.75, amount: -100 },
    ]).tradesByDate.get('2026-01-05')
    const html = formatTradeTooltipHtml(trades, '#ef4444', '#22c55e')
    expect(html).toContain('交易操作')
    expect(html).toContain('买入')
    expect(html).toContain('成交价')
    expect(html).toContain('10.20')
    expect(html).toContain('200 股')
    expect(html).toContain('卖出')
    expect(html).toContain('10.75')
    expect(html).toContain('100 股')
    expect(html).toContain('#ef4444')
    expect(html).toContain('#22c55e')
  })

  it('escapes dynamic remarks in HTML output', () => {
    const trades = buildKlineTradeMarkers(kline, [
      {
        id: 1,
        date: '2026-01-05',
        trans_type: 'BUY',
        price: 10,
        amount: 100,
        remarks: '<img src=x onerror="alert(1)"> & \'test\'',
      },
    ]).tradesByDate.get('2026-01-05')
    const html = formatTradeTooltipHtml(trades)
    expect(html).not.toContain('<img')
    expect(html).toContain('&lt;img src=x onerror=&quot;alert(1)&quot;&gt; &amp; &#39;test&#39;')
  })

  it('escapes helper output', () => {
    expect(escapeHtml('<b>&"\'')).toBe('&lt;b&gt;&amp;&quot;&#39;')
  })
})
