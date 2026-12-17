/**
 * Pure helpers for rendering BUY/SELL trade markers ("B" / "S") on the
 * StockWorkspaceDrawer K-line chart and for formatting trade details in the
 * K-line tooltip.
 *
 * Kept free of Vue / ECharts runtime dependencies so it can be unit tested.
 */

export type TradeDirection = 'BUY' | 'SELL'

export interface TradeRecordLike {
  id?: string | number
  date?: string | null
  trans_type?: string | null
  price?: number | string | null
  amount?: number | string | null
  remarks?: string | null
}

export interface KlinePointLike {
  date?: string | null
  low?: number | string | null
  high?: number | string | null
}

export interface NormalizedKlineTrade {
  id?: string | number
  date: string
  direction: TradeDirection
  price: number
  amount: number
  remarks?: string
}

export interface TradeMarkerPoint {
  /** Normalized YYYY-MM-DD date key used for matching/tooltip lookup. */
  date: string
  /** Original K-line row.date category string used as the marker X coordinate. */
  categoryDate: string
  value: [string, number]
  trades: NormalizedKlineTrade[]
  totalShares: number
  count: number
}

export interface KlineTradeMarkers {
  buy: TradeMarkerPoint[]
  sell: TradeMarkerPoint[]
  tradesByDate: Map<string, NormalizedKlineTrade[]>
}

export const BUY_MARKER_OFFSET_Y = 14
export const SELL_MARKER_OFFSET_Y = -14
export const BUY_MARKER_SERIES_ID = 'kline-trade-buy'
export const SELL_MARKER_SERIES_ID = 'kline-trade-sell'

const DEFAULT_COLOR_UP = '#ef4444'
const DEFAULT_COLOR_DOWN = '#22c55e'

export function normalizeDateKey(value: unknown): string {
  if (value == null) return ''
  const raw = String(value).trim()
  if (!raw) return ''
  // Support both "YYYY-MM-DD" and timestamps like "YYYY-MM-DD 00:00:00" / ISO.
  return raw.length >= 10 ? raw.slice(0, 10) : raw
}

/**
 * Coerce a value to a finite number, rejecting null/undefined, blank strings
 * and non-numeric values instead of letting Number() fabricate 0.
 */
function toFiniteNumber(value: unknown): number {
  if (value == null) return NaN
  if (typeof value === 'number') return Number.isFinite(value) ? value : NaN
  if (typeof value === 'string') {
    const trimmed = value.trim()
    if (!trimmed) return NaN
    const n = Number(trimmed)
    return Number.isFinite(n) ? n : NaN
  }
  return NaN
}

/**
 * Format an actual trade price without losing sub-cent precision (e.g. funds),
 * while always showing at least 2 decimal places.
 */
export function formatTradePrice(value: number): string {
  if (!Number.isFinite(value)) return '—'
  const trimmed = value.toFixed(4).replace(/0+$/, '').replace(/\.$/, '')
  const [intPart, decPart = ''] = trimmed.split('.')
  return `${intPart}.${decPart.padEnd(2, '0')}`
}

export function escapeHtml(value: unknown): string {
  return String(value ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;')
}

function addToGroupedMap(
  map: Map<string, NormalizedKlineTrade[]>,
  key: string,
  trade: NormalizedKlineTrade
) {
  const list = map.get(key)
  if (list) list.push(trade)
  else map.set(key, [trade])
}

function makeMarker(
  date: string,
  categoryDate: string,
  price: number,
  trades: NormalizedKlineTrade[]
): TradeMarkerPoint {
  const totalShares = trades.reduce((sum, t) => sum + (Number.isFinite(t.amount) ? Math.abs(t.amount) : 0), 0)
  return {
    date,
    categoryDate,
    value: [categoryDate, price],
    trades,
    totalShares,
    count: trades.length,
  }
}

/**
 * Build deduplicated BUY / SELL marker points for the K-line chart.
 *
 * - Only BUY / SELL transactions are considered.
 * - Trades whose date is not present in `klineData` are ignored.
 * - Same-day, same-direction trades collapse into one marker, while all trades
 *   remain in `tradesByDate` for the tooltip.
 * - Same-day BUY + SELL produce both markers: BUY anchored to the candle low,
 *   SELL anchored to the candle high (separated visually via symbolOffset).
 */
export function buildKlineTradeMarkers(
  klineData: KlinePointLike[] | null | undefined,
  transactions: TradeRecordLike[] | null | undefined
): KlineTradeMarkers {
  const klineByDate = new Map<string, { row: KlinePointLike; categoryDate: string }>()
  for (const kd of klineData || []) {
    const date = normalizeDateKey(kd?.date)
    if (!date) continue
    const categoryDate = kd?.date != null ? String(kd.date) : date
    klineByDate.set(date, { row: kd, categoryDate })
  }

  const tradesByDate = new Map<string, NormalizedKlineTrade[]>()
  const buyGroups = new Map<string, NormalizedKlineTrade[]>()
  const sellGroups = new Map<string, NormalizedKlineTrade[]>()

  for (const raw of transactions || []) {
    const direction = String(raw?.trans_type ?? '').trim().toUpperCase()
    if (direction !== 'BUY' && direction !== 'SELL') continue
    const date = normalizeDateKey(raw?.date)
    if (!date || !klineByDate.has(date)) continue

    const amount = toFiniteNumber(raw?.amount)
    const trade: NormalizedKlineTrade = {
      date,
      direction: direction as TradeDirection,
      price: toFiniteNumber(raw?.price),
      amount: Number.isFinite(amount) ? Math.abs(amount) : NaN,
    }
    if (raw?.id != null) trade.id = raw.id
    if (raw?.remarks != null && String(raw.remarks).trim() !== '') {
      trade.remarks = String(raw.remarks)
    }

    addToGroupedMap(tradesByDate, date, trade)
    addToGroupedMap(direction === 'BUY' ? buyGroups : sellGroups, date, trade)
  }

  const buy: TradeMarkerPoint[] = []
  const sell: TradeMarkerPoint[] = []
  for (const [date, entry] of klineByDate) {
    const buyTrades = buyGroups.get(date)
    if (buyTrades?.length) {
      const low = toFiniteNumber(entry.row?.low)
      if (Number.isFinite(low)) buy.push(makeMarker(date, entry.categoryDate, low, buyTrades))
    }
    const sellTrades = sellGroups.get(date)
    if (sellTrades?.length) {
      const high = toFiniteNumber(entry.row?.high)
      if (Number.isFinite(high)) sell.push(makeMarker(date, entry.categoryDate, high, sellTrades))
    }
  }

  return { buy, sell, tradesByDate }
}

function buildMarkerSeries(
  id: string,
  name: string,
  letter: 'B' | 'S',
  color: string,
  offsetY: number,
  points: TradeMarkerPoint[]
) {
  return {
    id,
    name,
    type: 'scatter' as const,
    xAxisIndex: 0,
    yAxisIndex: 0,
    z: 12,
    silent: true,
    animation: false,
    symbol: 'circle',
    symbolSize: 18,
    symbolOffset: [0, offsetY],
    itemStyle: {
      color,
      borderColor: '#ffffff',
      borderWidth: 1.5,
      shadowBlur: 4,
      shadowColor: 'rgba(0, 0, 0, 0.25)',
    },
    label: {
      show: true,
      position: 'inside' as const,
      formatter: letter,
      color: '#ffffff',
      fontSize: 12,
      fontWeight: 700 as const,
    },
    emphasis: { disabled: true },
    data: points.map((p) => ({ name: p.categoryDate, value: [p.categoryDate, p.value[1]] })),
  }
}

export function buildBuyMarkerSeries(points: TradeMarkerPoint[], colorUp = DEFAULT_COLOR_UP) {
  return buildMarkerSeries(BUY_MARKER_SERIES_ID, '买入 B', 'B', colorUp, BUY_MARKER_OFFSET_Y, points)
}

export function buildSellMarkerSeries(points: TradeMarkerPoint[], colorDown = DEFAULT_COLOR_DOWN) {
  return buildMarkerSeries(SELL_MARKER_SERIES_ID, '卖出 S', 'S', colorDown, SELL_MARKER_OFFSET_Y, points)
}

/**
 * Render the trade-operation block appended to the K-line tooltip HTML.
 * Returns an empty string when there are no trades on that date.
 */
export function formatTradeTooltipHtml(
  trades: NormalizedKlineTrade[] | null | undefined,
  colorUp = DEFAULT_COLOR_UP,
  colorDown = DEFAULT_COLOR_DOWN
): string {
  if (!trades || trades.length === 0) return ''
  const rows = trades
    .map((t) => {
      const isBuy = t.direction === 'BUY'
      const label = isBuy ? '买入' : '卖出'
      const color = escapeHtml(isBuy ? colorUp : colorDown)
      const priceStr = formatTradePrice(t.price)
      const shares = Number.isFinite(t.amount) ? Math.abs(t.amount) : '—'
      const remarks = t.remarks ? ` <span style="opacity:0.65">（${escapeHtml(t.remarks)}）</span>` : ''
      return (
        `<div style="margin-top:2px">` +
        `<span style="color:${color};font-weight:700">${label}</span> ` +
        `<span style="opacity:0.75">成交价</span> ${escapeHtml(priceStr)} ` +
        `<span style="opacity:0.75">×</span> ${escapeHtml(shares)} 股` +
        `${remarks}` +
        `</div>`
      )
    })
    .join('')
  return (
    `<div class="ws-kline-trade-tip" style="margin-top:6px;padding-top:4px;border-top:1px dashed rgba(128,128,128,0.35)">` +
    `<div style="font-weight:600;opacity:0.85">交易操作</div>` +
    rows +
    `</div>`
  )
}
