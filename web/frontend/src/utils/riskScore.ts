/**
 * 个股「评分与风险评估」卡片共享的字段判定与展示辅助。
 * 与 StockRiskScoreDrawer.vue / 后端 stock-risk-score 接口保持同口径。
 */

const SCORE_DETAIL_KEYS = [
  'score',
  'score_3y',
  'pb_score',
  'pe_score',
  'dist_score',
  'dist_score_3y',
  'rise_from_1y_low_pct',
  'rise_from_3y_low_pct',
  'low_252d',
  'low_756d',
] as const

const RISK_FIELDS_KEYS = [
  'risk_level',
  'debt_ratio_pct',
  'goodwill_intangibles_pct',
  'controller_pledge_pct',
  'ok_debt',
  'ok_goodwill',
  'ok_pledge',
  'is_st',
  'has_major_event',
] as const

function hasKeys(stock: any, keys: readonly string[]): boolean {
  if (!stock || typeof stock !== 'object') return false
  return keys.every((key) => Object.prototype.hasOwnProperty.call(stock, key))
}

/** 是否已自带完整评分明细字段（自选股 / 持仓分析 / 估值选股等入口）。 */
export function hasCompleteScoreDetail(stock: any): boolean {
  return hasKeys(stock, SCORE_DETAIL_KEYS)
}

/** 是否已自带完整财务风险字段。 */
export function hasCompleteRiskFields(stock: any): boolean {
  return hasKeys(stock, RISK_FIELDS_KEYS)
}

/** 是否无需兜底请求即可直接渲染评分与风险卡片。 */
export function hasCompleteRiskScore(stock: any): boolean {
  return hasCompleteScoreDetail(stock) && hasCompleteRiskFields(stock)
}

export interface RiskWarning {
  key: string
  label: string
}

/** 收集任意风险异常项，用于常驻警示标签。 */
export function collectRiskWarnings(stock: any): RiskWarning[] {
  if (!stock || typeof stock !== 'object') return []
  const out: RiskWarning[] = []
  if (stock.ok_debt === 0) out.push({ key: 'debt', label: '资产负债率偏高' })
  if (stock.ok_goodwill === 0) out.push({ key: 'goodwill', label: '商誉/无形偏高' })
  if (stock.ok_pledge === 0) out.push({ key: 'pledge', label: '质押率偏高' })
  if (stock.is_st) out.push({ key: 'st', label: 'ST/退市警示' })
  if (stock.has_major_event) out.push({ key: 'major_event', label: '重大负面事项' })
  return out
}

export function riskLevelLabel(level?: string | null): string {
  if (level === 'low') return '低风险'
  if (level === 'medium') return '中风险'
  if (level === 'high') return '高风险'
  return '未评估'
}

export function riskLevelClass(level?: string | null): string {
  if (level === 'low' || level === 'medium' || level === 'high') return `risk-${level}`
  return 'risk-none'
}

export function getScoreColor(score: number | null | undefined): string {
  if (score == null || !Number.isFinite(Number(score))) return 'var(--text-muted)'
  const v = Number(score)
  if (v >= 80) return 'var(--success-color)'
  if (v >= 60) return 'var(--primary-color)'
  return 'var(--warning-color)'
}

export function getSubScoreColor(score: number | null | undefined): string {
  if (score == null || !Number.isFinite(Number(score))) return 'var(--text-muted)'
  const v = Number(score)
  if (v >= 80) return '#22c55e'
  if (v >= 60) return '#3b82f6'
  return '#f59e0b'
}

export function isFiniteNumber(v: any): boolean {
  return v != null && v !== '' && Number.isFinite(Number(v))
}

export function formatScorePct(score: any): string {
  return isFiniteNumber(score) ? `${Number(score)}%` : '—'
}

export function formatFixed(v: any, digits = 1): string {
  return isFiniteNumber(v) ? Number(v).toFixed(digits) : '—'
}

export function formatRiskPct(v: any, digits = 1): string {
  return isFiniteNumber(v) ? `${Number(v).toFixed(digits)}%` : '—'
}

export function formatSignedPct(v: any, digits = 1): string {
  if (!isFiniteNumber(v)) return '—'
  const n = Number(v)
  return `${n > 0 ? '+' : ''}${n.toFixed(digits)}%`
}

/** 清理行业名：去首尾空白并排除 'Unknown'。 */
export function cleanIndustryName(v: any): string {
  const s = String(v ?? '').trim()
  if (!s || s.toLowerCase() === 'unknown' || s === 'Unknown') return ''
  return s
}
