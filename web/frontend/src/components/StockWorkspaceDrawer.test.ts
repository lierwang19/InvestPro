import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, shallowMount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { defineComponent, h, nextTick } from 'vue'
import StockWorkspaceDrawer from './StockWorkspaceDrawer.vue'
import { useAccountStore } from '../stores/account'

const { mockApi, mockEchartsInit, createdCharts } = vi.hoisted(() => {
  const createdCharts: any[] = []
  const makeChart = () => {
    const chart: any = {
      setOption: vi.fn(),
      getOption: vi.fn(() => ({ dataZoom: [{ startValue: 0, endValue: 1 }] })),
      on: vi.fn(),
      dispose: vi.fn(),
      resize: vi.fn(),
      group: '',
    }
    createdCharts.push(chart)
    return chart
  }
  return {
    mockApi: {
      get: vi.fn(),
      post: vi.fn(),
      put: vi.fn(),
      delete: vi.fn(),
    },
    mockEchartsInit: vi.fn(() => makeChart()),
    createdCharts,
  }
})

vi.mock('../utils/echarts', () => ({
  default: {
    init: mockEchartsInit,
    connect: vi.fn(),
    dispose: vi.fn(),
  },
}))

vi.mock('../api', () => ({
  default: mockApi,
  userMessage: (err: any, fallback: string) => err?.response?.data?.detail || fallback,
}))

const drawerStub = defineComponent({
  props: ['modelValue'],
  emits: ['update:modelValue', 'close'],
  setup(props, { slots }) {
    return () => (props.modelValue ? h('div', { class: 'el-drawer-stub' }, [slots.default?.()]) : null)
  },
})

const elTableStub = defineComponent({
  props: ['data'],
  setup() {
    return () => h('div', { class: 'el-table-stub' })
  },
})

const baseStubs = {
  'el-drawer': drawerStub,
  'el-table': elTableStub,
  'el-table-column': true,
  'el-empty': true,
  'el-tag': true,
  'el-button': true,
  'el-progress': true,
  TradeDialog: true,
}

const klineRows = [
  { date: '2026-01-05', open: 10, close: 10.5, low: 9.8, high: 10.6, volume: 1000 },
  { date: '2026-01-06', open: 10.5, close: 10.8, low: 10.2, high: 11.0, volume: 1200 },
  { date: '2026-01-07', open: 10.8, close: 11.2, low: 10.5, high: 11.5, volume: 900 },
]

const baseTrades = [
  { id: 1, date: '2026-01-05', trans_type: 'BUY', price: 9.9, amount: 100 },
  { id: 2, date: '2026-01-06', trans_type: 'SELL', price: 10.9, amount: 100 },
]

function baseApiResponse(url: string, getTransactions: () => any[] = () => baseTrades) {
  if (url.startsWith('/api/transactions/')) {
    return Promise.resolve({ data: { status: 'success', data: getTransactions() } })
  }
  if (url.includes('/api/stocks/kline/')) {
    return Promise.resolve({ data: { status: 'success', data: klineRows } })
  }
  if (url.includes('/api/stocks/rps/')) {
    return Promise.resolve({ data: { status: 'success', data: [] } })
  }
  if (url.includes('/api/stocks/valuation/')) {
    return Promise.resolve({ data: { status: 'success', data: [] } })
  }
  if (url.includes('/api/analysis/holdings/')) {
    return Promise.resolve({ data: { status: 'success', holdings: [] } })
  }
  if (url.includes('/api/stocks/info/')) {
    return Promise.resolve({ data: { status: 'success', data: { price: 10.8 } } })
  }
  return Promise.resolve({ data: { status: 'success', data: [] } })
}

function installApiMock(getTransactions: () => any[] = () => baseTrades) {
  mockApi.get.mockImplementation((url: string) => {
    if (url.includes('/api/analysis/stock-risk-score/')) {
      return Promise.resolve({ data: { status: 'success', data: null } })
    }
    return baseApiResponse(url, getTransactions)
  })
}

async function settle() {
  await flushPromises()
  await new Promise((r) => setTimeout(r, 70))
  await flushPromises()
}

function klineChart() {
  let found: any = null
  for (const chart of createdCharts) {
    const calls = chart.setOption?.mock?.calls || []
    const hasKlineMain = calls.some(
      (call: any[]) =>
        Array.isArray(call[0]?.series) && call[0].series.some((s: any) => s?.id === 'kline-main')
    )
    if (hasKlineMain) found = chart
  }
  return found
}

function findSeriesOption(chart: any, seriesId: string) {
  const calls = chart?.setOption?.mock?.calls || []
  for (let i = calls.length - 1; i >= 0; i--) {
    const series = calls[i]?.[0]?.series
    if (Array.isArray(series)) {
      const hit = series.find((s: any) => s?.id === seriesId)
      if (hit) return hit
    }
  }
  return null
}

describe('StockWorkspaceDrawer current valuation', () => {
  it('keeps missing current valuation unknown even when historical values are available', async () => {
    const wrapper = shallowMount(StockWorkspaceDrawer, {
      props: { visible: false, stock: { ts_code: '600519.SH', name: '示例', pb: null, pe_ttm: null, pe_is_loss: true } },
      global: { plugins: [createPinia()] },
    })
    const vm = wrapper.vm as any
    vm.valuationData = [{ date: '2026-10-01', pb: 2.2, pe: 11 }]
    expect(vm.effectivePb).toBe(null)
    expect(vm.effectivePe).toBe(null)
    await wrapper.setProps({ stock: { ts_code: '600519.SH', name: '示例', pb: 1.4, pe_ttm: -9.5, pe_is_loss: true } })
    expect(vm.effectivePb).toBe(1.4)
    expect(vm.effectivePe).toBe(-9.5)
    wrapper.unmount()
  })
})

describe('StockWorkspaceDrawer K-line B/S trade markers', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    createdCharts.length = 0
    localStorage.clear()
    installApiMock()
  })

  function setupStore() {
    const pinia = createPinia()
    // shallowMount installs pinia on the app after creation, so set the active instance first.
    const wrapper = shallowMount(StockWorkspaceDrawer, {
      props: { visible: false, stock: { ts_code: '600519.SH', name: '贵州茅台' } },
      global: {
        plugins: [pinia],
        stubs: baseStubs,
        directives: { loading: () => {} },
      },
    })
    const store = useAccountStore(pinia)
    store.accounts = [
      { id: 'acc_a', name: 'A' },
      { id: 'acc_b', name: 'B' },
    ] as any
    store.currentAccountId = 'acc_a'
    return { wrapper, store }
  }

  it('eagerly loads transactions and renders B below low / S above high on the linked K-line tab', async () => {
    const { wrapper } = setupStore()
    await wrapper.setProps({ visible: true })
    await settle()

    const vm = wrapper.vm as any
    expect(vm.activeTab).toBe('linked')
    expect(mockApi.get).toHaveBeenCalledWith(
      '/api/transactions/acc_a',
      expect.objectContaining({ params: { ts_code: '600519.SH' } })
    )

    const chart = klineChart()
    expect(chart).toBeTruthy()
    const buy = findSeriesOption(chart, 'kline-trade-buy')
    const sell = findSeriesOption(chart, 'kline-trade-sell')
    expect(buy).toMatchObject({
      type: 'scatter',
      z: 12,
      symbolOffset: [0, 14],
      label: { formatter: 'B' },
    })
    expect(buy.data).toEqual([{ name: '2026-01-05', value: ['2026-01-05', 9.8] }])
    expect(sell).toMatchObject({
      type: 'scatter',
      z: 12,
      symbolOffset: [0, -14],
      label: { formatter: 'S' },
    })
    expect(sell.data).toEqual([{ name: '2026-01-06', value: ['2026-01-06', 11.0] }])

    // Tooltip formatter includes trade details for trade dates and nothing for other dates.
    const tooltipCall = chart.setOption.mock.calls.find((c: any[]) => c[0]?.tooltip?.formatter)
    const formatter = tooltipCall[0].tooltip.formatter
    const buyTip = formatter([{ dataIndex: 0 }])
    expect(buyTip).toContain('买入')
    expect(buyTip).toContain('成交价')
    expect(buyTip).toContain('9.90')
    expect(buyTip).toContain('100 股')
    const plainTip = formatter([{ dataIndex: 2 }])
    expect(plainTip).not.toContain('交易操作')
    wrapper.unmount()
  })

  it('reloads transactions when switching stocks or accounts and refreshes markers without stale data', async () => {
    const { wrapper, store } = setupStore()
    await wrapper.setProps({ visible: true })
    await settle()
    const vm = wrapper.vm as any
    const chart = klineChart()

    // Account switch reloads even on the linked tab.
    store.switchAccount('acc_b')
    await settle()
    expect(mockApi.get).toHaveBeenCalledWith(
      '/api/transactions/acc_b',
      expect.objectContaining({ params: { ts_code: '600519.SH' } })
    )

    // Refresh after a new trade via onTradeSuccess -> incremental setOption preserving zoom.
    installApiMock(() => [
      { id: 3, date: '2026-01-07', trans_type: 'BUY', price: 10.7, amount: 300 },
    ])
    vm.onTradeSuccess({})
    await flushPromises()
    await settle()

    const lastOption = chart.setOption.mock.calls[chart.setOption.mock.calls.length - 1][0]
    expect(lastOption.dataZoom).toBeUndefined()
    expect(findSeriesOption(chart, 'kline-trade-buy').data).toEqual([
      { name: '2026-01-07', value: ['2026-01-07', 10.5] },
    ])
    expect(findSeriesOption(chart, 'kline-trade-sell').data).toEqual([])
    wrapper.unmount()
  })

  it('ignores stale transaction responses for a previously selected stock', async () => {
    const { wrapper } = setupStore()
    let txCall = 0
    mockApi.get.mockImplementation((url: string) => {
      if (url.startsWith('/api/transactions/')) {
        txCall += 1
        if (txCall === 1) {
          return new Promise((resolve) => {
            setTimeout(() => resolve({ data: { status: 'success', data: baseTrades } }), 50)
          })
        }
        return Promise.resolve({ data: { status: 'success', data: [] } })
      }
      if (url.includes('/api/stocks/kline/')) return Promise.resolve({ data: { status: 'success', data: klineRows } })
      if (url.includes('/api/stocks/rps/')) return Promise.resolve({ data: { status: 'success', data: [] } })
      if (url.includes('/api/stocks/valuation/')) return Promise.resolve({ data: { status: 'success', data: [] } })
      return Promise.resolve({ data: { status: 'success', holdings: [] } })
    })

    await wrapper.setProps({ visible: true })
    await flushPromises()
    // Switch stock before the stale transaction request resolves.
    await wrapper.setProps({ stock: { ts_code: '000001.SZ', name: '平安银行' } })
    await new Promise((r) => setTimeout(r, 80))
    await flushPromises()
    const vm = wrapper.vm as any
    expect(vm.transactions).toEqual([])
    expect(findSeriesOption(klineChart(), 'kline-trade-buy')?.data).toEqual([])
    wrapper.unmount()
  })
})

// ── 评分与风险评估卡片 / 顶栏行业 / RPS 折叠 ──

function completeStock(overrides: Record<string, any> = {}) {
  return {
    ts_code: '600519.SH',
    name: '贵州茅台',
    industry_l1: '主要消费',
    industry: '白酒',
    latest: 100,
    pb: 1.5,
    pe_ttm: 12,
    pe_is_loss: false,
    score: 88.5,
    score_3y: 82.1,
    pb_score: 92,
    pe_score: 85,
    dist_score: 78,
    dist_score_3y: 72,
    anchor_pb: 2.5,
    anchor_pe: 25,
    rise_from_1y_low_pct: 25,
    rise_from_3y_low_pct: 66.67,
    rise_from_all_low_pct: 100,
    low_252d: 80,
    low_756d: 60,
    low_all: 50,
    score_reason: null,
    risk_level: 'low',
    debt_ratio_pct: 18.5,
    goodwill_intangibles_pct: 12.3,
    controller_pledge_pct: 0,
    ok_debt: 1,
    ok_goodwill: 1,
    ok_pledge: 1,
    is_st: 0,
    has_major_event: 0,
    risk_updated_at: '2026-11-01 08:00:00',
    ...overrides,
  }
}

async function mountOpenDrawer(stock: any, extra: Record<string, any> = {}) {
  const pinia = createPinia()
  const wrapper = shallowMount(StockWorkspaceDrawer, {
    props: { visible: false, stock, ...extra },
    global: {
      plugins: [pinia],
      stubs: baseStubs,
      directives: { loading: () => {} },
    },
  })
  await wrapper.setProps({ visible: true })
  return wrapper
}

function customApiMock(riskHandler: (url: string) => any, rpsRows: any[] = []) {
  mockApi.get.mockImplementation((url: string) => {
    if (url.includes('/api/analysis/stock-risk-score/')) {
      return Promise.resolve(riskHandler(url))
    }
    if (url.includes('/api/stocks/rps/')) {
      return Promise.resolve({ data: { status: 'success', data: rpsRows } })
    }
    return baseApiResponse(url)
  })
}

describe('StockWorkspaceDrawer score & risk card', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    createdCharts.length = 0
    localStorage.clear()
    installApiMock()
  })

  it('renders persistent summary and expands/collapses full detail for a complete stock', async () => {
    const stock = completeStock()
    const wrapper = await mountOpenDrawer(stock)
    await settle()

    expect(mockApi.get).not.toHaveBeenCalledWith(expect.stringContaining('/api/analysis/stock-risk-score/'))
    const card = wrapper.find('.ws-card--risk')
    expect(card.exists()).toBe(true)
    expect(card.text()).toContain('评分与风险评估')
    expect(card.findAll('.ws-risk-score-val').map((n) => n.text())).toEqual(['88.5%', '82.1%'])
    expect(card.find('.ws-risk-pill').text()).toBe('低风险')
    expect(card.findAll('.ws-risk-sub-val').map((n) => n.text())).toEqual(['92', '85', '78', '72'])
    expect(card.findAll('.ws-risk-metric-val').map((n) => n.text())).toEqual(['18.5%', '12.3%', '0.0%'])
    expect(card.find('.ws-risk-warnings').exists()).toBe(false)
    expect(card.find('.ws-risk-detail').exists()).toBe(false)

    await card.find('.ws-risk-toggle').trigger('click')
    await nextTick()
    expect(card.find('.ws-risk-toggle').text()).toBe('收起')
    const detail = card.find('.ws-risk-detail')
    expect(detail.exists()).toBe(true)
    expect(detail.text()).toContain('PB 评分（40%）')
    expect(detail.text()).toContain('PE 评分（40%）')
    expect(detail.text()).toContain('距低点评分 · 1年（20%）')
    expect(detail.text()).toContain('距低点评分 · 3年（20%）')
    expect(detail.text()).toContain('当前 PB 1.50')
    expect(detail.text()).toContain('锚点 PB 2.50')
    expect(detail.text()).toContain('锚点 PE 25.00')
    expect(detail.text()).toContain('+25.0%')
    expect(detail.text()).toContain('(¥80.00)')
    expect(detail.text()).toContain('+66.7%')
    expect(detail.text()).toContain('(¥60.00)')
    expect(detail.text()).toContain('公式：综合分')
    expect(detail.text()).toContain('风险指标明细')
    expect(detail.text()).toContain('更新 2026-11-01')

    await card.find('.ws-risk-toggle').trigger('click')
    await nextTick()
    expect(card.find('.ws-risk-toggle').text()).toBe('展开细则')
    expect(card.find('.ws-risk-detail').exists()).toBe(false)
    wrapper.unmount()
  })

  it('highlights all risk anomaly warnings and bad metrics', async () => {
    const stock = completeStock({
      risk_level: 'high',
      ok_debt: 0,
      debt_ratio_pct: 78.2,
      ok_goodwill: 0,
      goodwill_intangibles_pct: 42.1,
      ok_pledge: 0,
      controller_pledge_pct: 65,
      is_st: 1,
      has_major_event: 1,
      risk_updated_at: '2026-12-01 09:00:00',
    })
    const wrapper = await mountOpenDrawer(stock)
    await settle()

    const card = wrapper.find('.ws-card--risk')
    expect(card.find('.ws-risk-pill').text()).toBe('高风险')
    expect(card.findAll('.ws-risk-warn-tag').map((n) => n.text())).toEqual([
      '⚠ 资产负债率偏高',
      '⚠ 商誉/无形偏高',
      '⚠ 质押率偏高',
      '⚠ ST/退市警示',
      '⚠ 重大负面事项',
    ])
    expect(card.findAll('.ws-risk-metric.is-bad').length).toBe(3)

    await card.find('.ws-risk-toggle').trigger('click')
    await nextTick()
    const detail = card.find('.ws-risk-detail')
    expect(detail.text()).toContain('⚠ 偏高')
    expect(detail.text()).toContain('存在 ST / 退市警示')
    expect(detail.text()).toContain('存在重大负面事项')
    expect(detail.find('.ws-risk-detail-risk').findAll('.ws-risk-row-val.is-bad').length).toBeGreaterThanOrEqual(5)
    wrapper.unmount()
  })

  it('shows unevaluated risk state clearly when risk fields are empty', async () => {
    const stock = completeStock({
      risk_level: null,
      debt_ratio_pct: null,
      goodwill_intangibles_pct: null,
      controller_pledge_pct: null,
      ok_debt: null,
      ok_goodwill: null,
      ok_pledge: null,
      is_st: null,
      has_major_event: null,
      risk_updated_at: null,
    })
    const wrapper = await mountOpenDrawer(stock)
    await settle()

    const card = wrapper.find('.ws-card--risk')
    expect(card.find('.ws-risk-pill').text()).toBe('未评估')
    expect(card.find('.ws-risk-hint').text()).toContain('暂未评估财务风险')
    expect(card.findAll('.ws-risk-metric-val').map((n) => n.text())).toEqual(['—', '—', '—'])

    await card.find('.ws-risk-toggle').trigger('click')
    await nextTick()
    expect(card.find('.ws-risk-detail').text()).toContain('暂未扫描该股财务风险')
    wrapper.unmount()
  })

  it('notes loss-making PE as zero score in expanded detail', async () => {
    const stock = completeStock({ pe_ttm: -12.5, pe_is_loss: true, pe_score: 0 })
    const wrapper = await mountOpenDrawer(stock)
    await settle()

    const card = wrapper.find('.ws-card--risk')
    expect(card.findAll('.ws-risk-sub-val').map((n) => n.text())).toEqual(['92', '0', '78', '72'])
    await card.find('.ws-risk-toggle').trigger('click')
    await nextTick()
    expect(card.find('.ws-risk-detail').text()).toContain('亏损，计 0 分')
    wrapper.unmount()
  })

  it('fetches fallback risk-score data for stocks missing score/risk fields', async () => {
    const fallback = completeStock({
      ts_code: '000001.SZ',
      industry_l1: '金融',
      industry: '银行',
    })
    customApiMock(() => ({ data: { status: 'success', data: fallback } }))
    const wrapper = await mountOpenDrawer({ ts_code: '000001.SZ', name: '平安银行', latest: 10 })
    await settle()

    expect(mockApi.get).toHaveBeenCalledWith('/api/analysis/stock-risk-score/000001.SZ')
    const card = wrapper.find('.ws-card--risk')
    expect(card.text()).toContain('88.5%')
    expect(card.text()).toContain('低风险')
    expect(card.findAll('.ws-risk-sub-val').map((n) => n.text())).toEqual(['92', '85', '78', '72'])
    expect(wrapper.find('.ws-ind-tag').text()).toBe('金融/银行')
    wrapper.unmount()
  })

  it('discards stale fallback responses when switching stocks and resets expansion', async () => {
    let resolveFirst: ((v: any) => void) | null = null
    const firstPromise = new Promise<any>((resolve) => {
      resolveFirst = resolve
    })
    const secondFallback = completeStock({ ts_code: '600002.SH', score: 55, score_3y: 50, risk_level: 'high' })
    mockApi.get.mockImplementation((url: string) => {
      if (url.includes('/api/analysis/stock-risk-score/')) {
        if (url.endsWith('/000001.SZ')) return firstPromise
        return Promise.resolve({ data: { status: 'success', data: secondFallback } })
      }
      return baseApiResponse(url)
    })

    const wrapper = await mountOpenDrawer({ ts_code: '000001.SZ', name: '平安银行' })
    await flushPromises()
    await wrapper.find('.ws-risk-toggle').trigger('click')
    await nextTick()
    expect(wrapper.find('.ws-risk-detail').exists()).toBe(true)

    await wrapper.setProps({ stock: { ts_code: '600002.SH', name: '浦发银行' } })
    await settle()
    const card = wrapper.find('.ws-card--risk')
    expect(card.text()).toContain('55%')
    expect(card.text()).toContain('高风险')
    expect(card.find('.ws-risk-toggle').text()).toBe('展开细则')
    expect(card.find('.ws-risk-detail').exists()).toBe(false)

    // 旧股票的慢响应返回后必须被丢弃，不能串股覆盖当前展示
    resolveFirst!({ data: { status: 'success', data: completeStock({ ts_code: '000001.SZ' }) } })
    await settle()
    expect(card.text()).toContain('55%')
    expect(card.text()).toContain('高风险')
    expect(card.text()).not.toContain('88.5%')
    expect(card.text()).not.toContain('低风险')
    wrapper.unmount()
  })

  it('does not render ¥0.00 for zero low-price sentinel values', async () => {
    const wrapper = await mountOpenDrawer(completeStock({ low_252d: 0, low_756d: 0 }))
    await settle()
    const card = wrapper.find('.ws-card--risk')
    await card.find('.ws-risk-toggle').trigger('click')
    await nextTick()
    expect(card.find('.ws-risk-detail').text()).not.toContain('¥0.00')
    expect(card.find('.ws-risk-detail').text()).not.toContain('(¥0.00)')
    wrapper.unmount()
  })
})

describe('StockWorkspaceDrawer header industry label', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    createdCharts.length = 0
    localStorage.clear()
    installApiMock()
  })

  it('shows L1/L2 when both exist and differ', async () => {
    const wrapper = await mountOpenDrawer(completeStock({ industry_l1: '主要消费', industry: '白酒' }))
    await settle()
    expect(wrapper.find('.ws-ind-tag').text()).toBe('主要消费/白酒')
    wrapper.unmount()
  })

  it('does not repeat when L1 and L2 are identical', async () => {
    const wrapper = await mountOpenDrawer(completeStock({ industry_l1: '银行', industry: '银行' }))
    await settle()
    expect(wrapper.find('.ws-ind-tag').text()).toBe('银行')
    wrapper.unmount()
  })

  it('shows whichever industry exists when only one is present', async () => {
    const onlyL1 = await mountOpenDrawer(completeStock({ industry_l1: '银行', industry: '', tdx_l2: '' }))
    await settle()
    expect(onlyL1.find('.ws-ind-tag').text()).toBe('银行')
    onlyL1.unmount()

    const onlyL2 = await mountOpenDrawer(completeStock({ industry_l1: '', tdx_l1: '', industry: '白酒' }))
    await settle()
    expect(onlyL2.find('.ws-ind-tag').text()).toBe('白酒')
    onlyL2.unmount()

    const none = await mountOpenDrawer(completeStock({
      industry_l1: 'Unknown',
      tdx_l1: 'Unknown',
      industry: 'Unknown',
      tdx_l2: 'Unknown',
    }))
    await settle()
    expect(none.find('.ws-ind-tag').exists()).toBe(false)
    none.unmount()
  })

  it('uses tdx_l1/tdx_l2 when primary industry fields are absent', async () => {
    const wrapper = await mountOpenDrawer(completeStock({
      industry_l1: '',
      tdx_l1: ' ',
      industry: '',
      tdx_l2: '银行',
    }))
    await settle()
    expect(wrapper.find('.ws-ind-tag').text()).toBe('银行')
    wrapper.unmount()
  })

  it('ignores stale fallback industry data when fallbackCode does not match active stock', async () => {
    const fallbackA = completeStock({ ts_code: '000001.SZ', industry_l1: '金融', industry: '银行' })
    let pendingResolve: ((v: any) => void) | null = null
    const pending = new Promise<any>((resolve) => {
      pendingResolve = resolve
    })
    mockApi.get.mockImplementation((url: string) => {
      if (url.includes('/api/analysis/stock-risk-score/')) {
        if (url.endsWith('/000001.SZ')) return Promise.resolve({ data: { status: 'success', data: fallbackA } })
        return pending
      }
      return baseApiResponse(url)
    })

    const wrapper = await mountOpenDrawer({ ts_code: '000001.SZ', name: '平安银行' })
    await settle()
    expect(wrapper.find('.ws-ind-tag').text()).toBe('金融/银行')

    await wrapper.setProps({ stock: { ts_code: '600002.SH', name: '浦发银行' } })
    expect(wrapper.find('.ws-ind-tag').exists()).toBe(false)

    // 模拟旧兜底数据仍在但 fallbackCode 与当前股票不一致的瞬时状态
    const vm = wrapper.vm as any
    vm.fallbackData = fallbackA
    vm.fallbackCode = '000001.SZ'
    await nextTick()
    expect(wrapper.find('.ws-ind-tag').exists()).toBe(false)

    pendingResolve!({ data: { status: 'success', data: null } })
    wrapper.unmount()
  })
})

describe('StockWorkspaceDrawer RPS strength collapse/expand', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    createdCharts.length = 0
    localStorage.clear()
    installApiMock()
  })

  it('collapses RPS indicators/chart on click and restores them on second click', async () => {
    customApiMock(
      () => ({ data: { status: 'success', data: completeStock() } }),
      [{ date: '2026-01-07', rps_10: 90, rps_20: 90, rps_50: 95, rps_120: 91, rps_250: 88 }]
    )
    const wrapper = await mountOpenDrawer(completeStock())
    await settle()

    const toggle = wrapper.find('.ws-rps-toggle')
    expect(toggle.exists()).toBe(true)
    expect(toggle.attributes('aria-expanded')).toBe('true')
    expect(toggle.text()).toContain('▾')
    expect(toggle.text()).toContain('RPS强度')
    expect(wrapper.findAll('.ws-rps-pill').length).toBeGreaterThan(0)
    expect(wrapper.find('.ws-rps-latest').exists()).toBe(true)
    expect(wrapper.find('.ws-rps-canvas').exists()).toBe(true)

    await toggle.trigger('click')
    await flushPromises()
    await nextTick()
    await settle()
    expect(wrapper.find('.ws-rps-toggle').attributes('aria-expanded')).toBe('false')
    expect(wrapper.find('.ws-rps-toggle').text()).toContain('▸')
    expect(wrapper.findAll('.ws-rps-pill').length).toBe(0)
    expect(wrapper.find('.ws-rps-latest').exists()).toBe(false)
    expect(wrapper.find('.ws-rps-canvas').exists()).toBe(false)
    expect(wrapper.find('.ws-rps-toggle').exists()).toBe(true)
    // 折叠后 K 线主图自动 resize 占满释放的高度
    expect(klineChart()?.resize).toHaveBeenCalled()

    const initCallsBeforeExpand = mockEchartsInit.mock.calls.length
    await wrapper.find('.ws-rps-toggle').trigger('click')
    await flushPromises()
    await settle()
    expect(wrapper.find('.ws-rps-toggle').attributes('aria-expanded')).toBe('true')
    expect(wrapper.find('.ws-rps-toggle').text()).toContain('▾')
    expect(wrapper.findAll('.ws-rps-pill').length).toBeGreaterThan(0)
    expect(wrapper.find('.ws-rps-latest').exists()).toBe(true)
    expect(wrapper.find('.ws-rps-canvas').exists()).toBe(true)
    // 重新展开后重新初始化 RPS 副图
    expect(mockEchartsInit.mock.calls.length).toBeGreaterThan(initCallsBeforeExpand)
    wrapper.unmount()
  })

  it('restores RPS chart with current stock data after switching stocks while collapsed', async () => {
    customApiMock(
      (url) => ({
        data: {
          status: 'success',
          data: completeStock({ ts_code: url.endsWith('/000001.SZ') ? '000001.SZ' : '600519.SH' }),
        },
      }),
      [{ date: '2026-01-07', rps_10: 90, rps_20: 90, rps_50: 95, rps_120: 91, rps_250: 88 }]
    )
    const wrapper = await mountOpenDrawer(completeStock())
    await settle()

    await wrapper.find('.ws-rps-toggle').trigger('click')
    await flushPromises()
    await nextTick()
    expect(wrapper.find('.ws-rps-canvas').exists()).toBe(false)

    await wrapper.setProps({ stock: completeStock({ ts_code: '000001.SZ', name: '平安银行' }) })
    await settle()
    expect(wrapper.find('.ws-rps-canvas').exists()).toBe(false)
    expect(wrapper.find('.ws-rps-toggle').attributes('aria-expanded')).toBe('false')

    await wrapper.find('.ws-rps-toggle').trigger('click')
    await flushPromises()
    await settle()
    expect(wrapper.find('.ws-rps-canvas').exists()).toBe(true)
    expect(wrapper.find('.ws-rps-toggle').attributes('aria-expanded')).toBe('true')
    const rpsCharts = createdCharts.filter((chart: any) =>
      (chart.setOption?.mock?.calls || []).some((call: any[]) =>
        Array.isArray(call[0]?.series) && call[0].series.some((s: any) => s?.name === 'RPS50')
      )
    )
    expect(rpsCharts.length).toBeGreaterThan(0)
    wrapper.unmount()
  })
})
