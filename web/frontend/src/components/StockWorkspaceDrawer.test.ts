import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, shallowMount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { defineComponent, h } from 'vue'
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

function installApiMock(getTransactions: () => any[] = () => baseTrades) {
  mockApi.get.mockImplementation((url: string) => {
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
