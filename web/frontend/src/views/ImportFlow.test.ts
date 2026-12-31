import { beforeEach, describe, expect, it, vi } from 'vitest'
import { shallowMount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import ImportFlow from './ImportFlow.vue'
import { useAccountStore } from '../stores/account'

const mocks = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn(), confirm: vi.fn() }))
vi.mock('../api', () => ({ default: mocks, userMessage: (e: any, f: string) => e?.message || f }))
vi.mock('element-plus', () => ({
  ElMessage: { success: vi.fn(), error: vi.fn(), warning: vi.fn() },
  ElMessageBox: { confirm: mocks.confirm },
}))

beforeEach(() => { vi.resetAllMocks(); sessionStorage.clear() })

describe('ImportFlow account boundaries', () => {
  it('keeps the submitted account in logs and clears the file and result on account change', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const store = useAccountStore()
    store.accounts = [{ id: 'acc1', name: 'A-01', broker_name: '平安证券' }, { id: 'acc2', name: 'A-02', broker_name: '平安证券' }]
    store.switchAccount('acc1')
    vi.spyOn(store, 'fetchAccounts').mockResolvedValue()
    mocks.get.mockResolvedValue({ data: { data: [] } })
    let complete!: (value: any) => void
    mocks.post.mockImplementation(() => new Promise(resolve => { complete = resolve }))
    const wrapper = shallowMount(ImportFlow, { global: { plugins: [pinia] } })
    await flushPromises()
    const vm = wrapper.vm as any
    vm.handleFileChange({ raw: new File(['date,amount'], 'A01.csv') })
    const pending = vm.doImport()
    expect((mocks.post.mock.calls[0]![1] as FormData).get('account_id')).toBe('acc1')
    store.switchAccount('acc2')
    expect(vm.importFile).toBe(null)
    complete({ data: { message: '导入成功', warnings: [] } })
    await pending
    expect(vm.logText).toContain('[A-01] 导入完成')
    expect(vm.logText).not.toContain('[A-02]')
    expect(vm.importResult).toBe(null)
    wrapper.unmount()
  })

  it('displays attribution_warnings separately as already-booked without skipped_sells prompt (R19 P1 #5)', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const store = useAccountStore()
    store.accounts = [{ id: 'acc1', name: 'A-01', broker_name: '华林证券' }]
    store.switchAccount('acc1')
    vi.spyOn(store, 'fetchAccounts').mockResolvedValue()
    mocks.get.mockResolvedValue({ data: { data: [] } })
    mocks.post.mockResolvedValue({
      data: {
        message: '导入完成：交易记录 +1 条',
        warnings: [],
        skipped_bonds_count: 0,
        skipped_sells: [],
        attribution_warnings: ['600991.SH 2025-01-10 股息红利税已入账（现金已扣减），周期归属待核对，无需重复补录'],
      },
    })
    const wrapper = shallowMount(ImportFlow, { global: { plugins: [pinia] } })
    await flushPromises()
    const vm = wrapper.vm as any
    vm.handleFileChange({ raw: new File(['date,amount'], 'hl.csv') })
    await vm.doImport()
    await flushPromises()
    expect(vm.importResult?.attributionWarnings).toHaveLength(1)
    expect(vm.importResult?.skippedSells).toEqual([])
    expect(wrapper.text()).toContain('以下分红/红利税已入账')
    expect(wrapper.text()).not.toContain('笔卖出无对应买入')
    const dlBtns = wrapper.findAll('el-button').filter(b => b.text().includes('下载核对文件'))
    expect(dlBtns.length).toBe(1)
    const { ElMessage } = await import('element-plus')
    expect(ElMessage.warning).toHaveBeenCalledWith(expect.stringContaining('无需重复补录'))
    wrapper.unmount()
  })

  it('freezes capital flow payload, reuses client_request_id on timeout, and aborts 409 retry if account switches', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const store = useAccountStore()
    store.accounts = [
      { id: 'acc1', name: 'A-01', broker_name: '华林证券', broker_id: 1, reserve_cash: 50000 } as any,
      { id: 'acc2', name: 'A-02', broker_name: '华林证券', broker_id: 1, reserve_cash: 0 } as any,
    ]
    store.switchAccount('acc1')
    vi.spyOn(store, 'fetchAccounts').mockResolvedValue()
    mocks.get.mockResolvedValue({ data: { data: [] } })

    const wrapper = shallowMount(ImportFlow, { global: { plugins: [pinia] } })
    await flushPromises()
    const vm = wrapper.vm as any

    // 1) Timeout (no response) followed by retry reuses exact same client_request_id
    vm.capitalForm.amount = 12345
    vm.capitalForm.date = '2026-06-08'
    mocks.post.mockRejectedValueOnce(new Error('Network Timeout'))
    await vm.submitManualCapitalFlow()
    const firstReqId = mocks.post.mock.calls[0]![1].client_request_id
    expect(firstReqId).toMatch(/^mcf-/)

    mocks.post.mockResolvedValueOnce({ data: { status: 'success', id: 1 } })
    await vm.submitManualCapitalFlow()
    expect(mocks.post.mock.calls[1]![1].client_request_id).toBe(firstReqId)

    // 2) 409 DUPLICATE_CAPITAL_FLOW -> if account switches while waiting on confirm, abort retry!
    mocks.post.mockReset()
    vm.capitalForm.amount = 20000
    vm.capitalForm.date = '2026-06-09'
    mocks.post.mockRejectedValueOnce({
      response: { status: 409, data: { detail: { code: 'DUPLICATE_CAPITAL_FLOW', duplicates: [] } } },
    })
    let resolveConfirm!: (v: any) => void
    mocks.confirm.mockImplementationOnce(() => new Promise((r) => { resolveConfirm = r }))
    const pendingDup = vm.submitManualCapitalFlow()
    await flushPromises()
    store.switchAccount('acc2')
    resolveConfirm('confirm')
    await pendingDup
    expect(mocks.post).toHaveBeenCalledTimes(1)

    // 3) Fee preview: respects 0 rates via ?? and exempts ETF stamp tax & transfer fee
    vm.brokers = [
      { id: 1, name: '华林证券', type_key: 'hualin', commission_rate: 0, min_commission: 0, stamp_tax_rate: 0.001, transfer_fee_rate: 0.00002 },
    ]
    vm.tradeForm.trans_type = 'SELL'
    await flushPromises()
    vm.tradeSelectedStock = { ts_code: '510300.SH', name: '沪深300ETF', price: 10.0 }
    await flushPromises()
    vm.tradeForm.price = 10.0
    vm.tradeForm.amount = 1000
    await flushPromises()
    expect(vm.isManualExempt).toBe(true)
    expect(vm.manualEstFee).toBe(0)
    expect(vm.manualEstStampTax).toBe(0)

    vm.tradeSelectedStock = { ts_code: '600519.SH', name: '贵州茅台', price: 10.0 }
    await flushPromises()
    expect(vm.isManualExempt).toBe(false)
    expect(vm.manualEstFee).toBe(0.2)
    expect(vm.manualEstStampTax).toBe(10.0)

    wrapper.unmount()
  })

  it('tracks full canonical payload in manual trade idempotency key and supports 409 retry timeout recovery (R3 P2)', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const store = useAccountStore()
    store.accounts = [
      { id: 'acc1', name: 'A-01', broker_name: '华林证券', broker_id: 1, reserve_cash: 50000 } as any,
    ]
    store.switchAccount('acc1')
    vi.spyOn(store, 'fetchAccounts').mockResolvedValue()
    mocks.get.mockResolvedValue({ data: { data: [] } })

    const wrapper = shallowMount(ImportFlow, { global: { plugins: [pinia] } })
    await flushPromises()
    const vm = wrapper.vm as any

    // 1) Timeout on manual trade -> unchanged retry reuses reqId; changing >4-dec price / remarks / buy_pb rotates reqId; non-dup 409 clears key
    vm.tradeForm.trans_type = 'BUY'
    await flushPromises()
    vm.tradeSelectedStock = { ts_code: '600519.SH', name: '贵州茅台', price: 10.12341, pb: 5.2 }
    await flushPromises()
    vm.tradeForm.price = 10.12341
    vm.tradeForm.amount = 100
    vm.tradeForm.date = '2026-06-10'
    vm.tradeForm.remarks = '首批介入'
    mocks.post.mockRejectedValueOnce(new Error('Network Timeout'))
    await vm.submitManualTrade()
    const req1 = mocks.post.mock.calls[0]![1].client_request_id
    expect(req1).toMatch(/^mt-/)

    // Retry unchanged -> same client_request_id
    mocks.post.mockRejectedValueOnce(new Error('Network Timeout'))
    await vm.submitManualTrade()
    expect(mocks.post.mock.calls[1]![1].client_request_id).toBe(req1)

    // Edit >4-dec price -> new client_request_id
    vm.tradeForm.price = 10.12349
    mocks.post.mockRejectedValueOnce(new Error('Network Timeout'))
    await vm.submitManualTrade()
    const reqPrice = mocks.post.mock.calls[2]![1].client_request_id
    expect(reqPrice).not.toBe(req1)

    // Edit remarks -> new client_request_id
    vm.tradeForm.remarks = '加仓备注'
    mocks.post.mockRejectedValueOnce(new Error('Network Timeout'))
    await vm.submitManualTrade()
    const reqRmk = mocks.post.mock.calls[3]![1].client_request_id
    expect(reqRmk).not.toBe(reqPrice)

    // Edit buy_pb -> new client_request_id; then non-duplicate 409 clears stored key so next attempt rotates
    vm.tradeSelectedStock = { ...vm.tradeSelectedStock, pb: 6.8 }
    await flushPromises()
    vm.tradeForm.price = 10.12349
    mocks.post.mockRejectedValueOnce({
      response: { status: 409, data: { detail: '幂等键冲突，请刷新后重试' } },
    })
    await vm.submitManualTrade()
    const reqPb = mocks.post.mock.calls[4]![1].client_request_id
    expect(reqPb).not.toBe(reqRmk)

    // After non-duplicate 409 cleared key, retrying generates fresh reqId and succeeds
    mocks.post.mockResolvedValueOnce({ data: { cash_change: -1017.37 } })
    await vm.submitManualTrade()
    expect(mocks.post.mock.calls[5]![1].client_request_id).not.toBe(reqPb)

    // 2) 409-confirmed allow_duplicate=true retry timeout recovery (manual trade)
    mocks.post.mockReset()
    vm.tradeForm.trans_type = 'BUY'
    await flushPromises()
    vm.tradeSelectedStock = { ts_code: '600036.SH', name: '招商银行', price: 30.0, pb: 1.0 }
    await flushPromises()
    vm.tradeForm.price = 30.0
    vm.tradeForm.amount = 100
    vm.tradeForm.date = '2026-06-11'
    vm.tradeForm.remarks = '重放测试'
    mocks.post
      .mockRejectedValueOnce({
        response: { status: 409, data: { detail: { code: 'DUPLICATE_TRANSACTION', duplicates: [] } } },
      })
      .mockRejectedValueOnce(new Error('Timeout after server committed allow_duplicate retry'))
    mocks.confirm.mockResolvedValueOnce('confirm')
    await vm.submitManualTrade()
    const dupRetryReqId = mocks.post.mock.calls[1]![1].client_request_id
    expect(mocks.post.mock.calls[1]![1].allow_duplicate).toBe(true)

    // User clicks submit again with same fields -> MUST send stored dupRetryReqId so backend replays idempotently!
    mocks.post.mockResolvedValueOnce({ data: { cash_change: -3005.0 } })
    await vm.submitManualTrade()
    expect(mocks.post.mock.calls[2]![1].client_request_id).toBe(dupRetryReqId)

    // 3) 409-confirmed allow_duplicate=true retry timeout recovery (manual capital flow)
    mocks.post.mockReset()
    vm.capitalForm.flow_type = 'DEPOSIT'
    vm.capitalForm.amount = 50000
    vm.capitalForm.date = '2026-06-12'
    vm.capitalForm.remarks = '二次确认超时'
    mocks.post
      .mockRejectedValueOnce({
        response: { status: 409, data: { detail: { code: 'DUPLICATE_CAPITAL_FLOW', duplicates: [] } } },
      })
      .mockRejectedValueOnce(new Error('Timeout on capital flow retry'))
    mocks.confirm.mockResolvedValueOnce('confirm')
    await vm.submitManualCapitalFlow()
    const cfDupRetryReqId = mocks.post.mock.calls[1]![1].client_request_id
    expect(mocks.post.mock.calls[1]![1].allow_duplicate).toBe(true)

    mocks.post.mockResolvedValueOnce({ data: { status: 'success', id: 99, idempotent_replay: true } })
    await vm.submitManualCapitalFlow()
    expect(mocks.post.mock.calls[2]![1].client_request_id).toBe(cfDupRetryReqId)

    wrapper.unmount()
  })

  it('dynamically sets upload accept and hint by selected broker (Pingan supports .xls/.xlsx/.csv, Hualin supports .xls/.csv)', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const store = useAccountStore()
    store.accounts = [
      { id: 'acc_pa', name: 'A-02', broker_name: '平安证券' } as any,
      { id: 'acc_hl', name: 'B-01', broker_name: '华林证券' } as any,
    ]
    store.switchAccount('acc_pa')
    vi.spyOn(store, 'fetchAccounts').mockResolvedValue()
    mocks.get.mockResolvedValue({ data: { data: [] } })

    const wrapper = shallowMount(ImportFlow, { global: { plugins: [pinia] } })
    await flushPromises()
    const uploadEl = wrapper.find('el-upload')
    expect(uploadEl.attributes('accept')).toContain('.xls')
    expect(uploadEl.attributes('accept')).toContain('.xlsx')
    expect(uploadEl.attributes('accept')).toContain('.csv')
    expect(wrapper.text()).toContain('支持 .xlsx / .xls / .csv')
    expect(wrapper.text()).toContain('首行发生日期')

    store.switchAccount('acc_hl')
    await flushPromises()
    expect(wrapper.find('el-upload').attributes('accept')).toBe('.xls,.csv')
    expect(wrapper.text()).toContain('支持 .xls / .csv')

    wrapper.unmount()
  })
})

describe('ImportFlow reverse repo watermark', () => {
  const makeTableStubs = () => ({
    'el-table': {
      props: ['data'],
      provide() {
        return { getRows: () => (this as any).data || [] }
      },
      template: '<div class="el-table-stub"><slot /></div>',
    },
    'el-table-column': {
      props: ['label', 'prop'],
      inject: ['getRows'],
      template: `
        <div class="el-table-col-stub" :data-label="label">
          <div class="col-header">{{ label }}</div>
          <div v-for="(row, idx) in getRows()" :key="idx" class="col-cell">
            <slot :row="row">{{ prop ? row[prop] : '' }}</slot>
          </div>
        </div>
      `,
    },
  })

  it('renders 最近逆回购 KPI card for CLOSED, OPEN (with ts_code fallback & badge), and empty states', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const store = useAccountStore()
    store.accounts = [{ id: 'acc1', name: 'A-01', broker_name: '华林证券' } as any]
    store.switchAccount('acc1')
    vi.spyOn(store, 'fetchAccounts').mockResolvedValue()

    mocks.get.mockImplementation((url: string) => {
      if (url.endsWith('/ledger-watermark')) {
        return Promise.resolve({
          data: {
            status: 'success',
            latest_repo: {
              id: 1,
              date: '2026-12-01',
              ts_code: '131810.SZ',
              name: '深市1天期',
              principal: 263000,
              rate: 1.465,
              net_profit: 7.93,
              status: 'CLOSED',
            },
            repo_open_count: 0,
            recent_entries: [],
          },
        })
      }
      return Promise.resolve({ data: { status: 'success', data: [] } })
    })

    const wrapper = shallowMount(ImportFlow, { global: { plugins: [pinia] } })
    await flushPromises()

    const findRepoKpi = () => wrapper.findAll('.wm-kpi').find(k => k.text().includes('最近逆回购'))!

    // 1. CLOSED state
    let repoKpi = findRepoKpi()
    expect(repoKpi.text()).toContain('2026-12-01')
    expect(repoKpi.text()).toContain('深市1天期 · 净收益 ¥7.93')
    expect(repoKpi.text()).not.toContain('在途')

    // 2. OPEN state with empty name -> falls back to ts_code, shows 本金 and N在途 badge
    const vm = wrapper.vm as any
    vm.watermark = {
      status: 'success',
      latest_repo: {
        id: 2,
        date: '2026-12-03',
        ts_code: '204001.SH',
        name: '',
        principal: 50000,
        rate: 1.8,
        net_profit: 0,
        status: 'OPEN',
      },
      repo_open_count: 2,
      recent_entries: [],
    }
    await flushPromises()
    repoKpi = findRepoKpi()
    expect(repoKpi.text()).toContain('2026-12-03')
    expect(repoKpi.find('.fee-est-badge').text()).toBe('2在途')
    expect(repoKpi.text()).toContain('204001.SH · 本金 ¥50,000.00')

    // 3. Empty state
    vm.watermark = {
      status: 'success',
      latest_repo: null,
      repo_open_count: 0,
      recent_entries: [],
    }
    await flushPromises()
    repoKpi = findRepoKpi()
    expect(repoKpi.text()).toContain('暂无')
    expect(repoKpi.text()).toContain('暂无逆回购记录')
    expect(repoKpi.find('.fee-est-badge').exists()).toBe(false)

    wrapper.unmount()
  })

  it('renders 最近逆回购 column and N在途 badge in 全账户进度一览 table', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const store = useAccountStore()
    store.accounts = [{ id: 'acc1', name: 'A-01', broker_name: '华林证券' } as any]
    store.switchAccount('acc1')
    vi.spyOn(store, 'fetchAccounts').mockResolvedValue()

    const allRows = [
      {
        account_id: 'acc1',
        account_name: 'A-01',
        broker_name: '华林证券',
        latest_trade_date: '2026-12-01',
        latest_equity_date: null,
        latest_flow_date: '2026-11-30',
        latest_repo_date: '2026-12-01',
        repo_open_count: 2,
        estimated_count: 0,
      },
      {
        account_id: 'acc2',
        account_name: 'A-02',
        broker_name: '平安证券',
        latest_trade_date: '2026-11-28',
        latest_equity_date: null,
        latest_flow_date: null,
        latest_repo_date: '2026-11-30',
        repo_open_count: 0,
        estimated_count: 0,
      },
      {
        account_id: 'acc3',
        account_name: 'A-03',
        broker_name: '民生证券',
        latest_trade_date: null,
        latest_equity_date: null,
        latest_flow_date: null,
        latest_repo_date: null,
        repo_open_count: 0,
        estimated_count: 0,
      },
    ]

    mocks.get.mockImplementation((url: string) => {
      if (url === '/api/accounts-db/ledger-watermarks') {
        return Promise.resolve({ data: { status: 'success', data: allRows } })
      }
      if (url.endsWith('/ledger-watermark')) {
        return Promise.resolve({ data: { status: 'success', latest_repo: null, repo_open_count: 0, recent_entries: [] } })
      }
      return Promise.resolve({ data: { status: 'success', data: [] } })
    })

    const wrapper = shallowMount(ImportFlow, {
      global: {
        plugins: [pinia],
        stubs: makeTableStubs(),
      },
    })
    await flushPromises()

    const allToggle = wrapper.findAll('.wm-toggle-btn').find(b => b.text().includes('全账户进度一览'))!
    await allToggle.trigger('click')
    await flushPromises()

    const repoCol = wrapper.find('.el-table-col-stub[data-label="最近逆回购"]')
    expect(repoCol.exists()).toBe(true)
    const cells = repoCol.findAll('.col-cell')
    expect(cells).toHaveLength(3)
    expect(cells[0]!.text()).toContain('2026-12-01')
    expect(cells[0]!.find('.fee-est-badge').text()).toBe('2在途')
    expect(cells[1]!.text()).toContain('2026-11-30')
    expect(cells[1]!.find('.fee-est-badge').exists()).toBe(false)
    expect(cells[2]!.text()).toContain('暂无')
    expect(cells[2]!.find('.fee-est-badge').exists()).toBe(false)

    wrapper.unmount()
  })

  it('refreshes both single and all watermarks after screenshot import success', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const store = useAccountStore()
    store.accounts = [{ id: 'acc1', name: 'A-01', broker_name: '华林证券' } as any]
    store.switchAccount('acc1')
    vi.spyOn(store, 'fetchAccounts').mockResolvedValue()

    let singleCalls = 0
    let allCalls = 0
    mocks.get.mockImplementation((url: string) => {
      if (url === '/api/accounts-db/acc1/ledger-watermark') {
        singleCalls += 1
        return Promise.resolve({
          data: {
            status: 'success',
            latest_repo: singleCalls === 1
              ? null
              : {
                id: 9,
                date: '2026-12-10',
                ts_code: '131810.SZ',
                name: '深市1天期',
                principal: 100000,
                rate: 1.5,
                net_profit: 4.11,
                status: 'CLOSED',
              },
            repo_open_count: singleCalls === 1 ? 0 : 1,
            recent_entries: [],
          },
        })
      }
      if (url === '/api/accounts-db/ledger-watermarks') {
        allCalls += 1
        return Promise.resolve({
          data: {
            status: 'success',
            data: [
              {
                account_id: 'acc1',
                account_name: 'A-01',
                latest_repo_date: allCalls === 1 ? null : '2026-12-10',
                repo_open_count: allCalls === 1 ? 0 : 1,
                estimated_count: 0,
              },
            ],
          },
        })
      }
      return Promise.resolve({ data: { status: 'success', data: [] } })
    })

    const wrapper = shallowMount(ImportFlow, {
      global: {
        plugins: [pinia],
        stubs: {
          ScreenshotImportPanel: {
            name: 'ScreenshotImportPanel',
            template: '<div class="ss-panel-stub" />',
            emits: ['success'],
          },
        },
      },
    })
    await flushPromises()
    expect(singleCalls).toBe(1)
    expect(allCalls).toBe(1)

    const vm = wrapper.vm as any
    vm.activeMainTab = 'screenshot'
    await flushPromises()

    wrapper.findComponent({ name: 'ScreenshotImportPanel' }).vm.$emit('success', { accountId: 'acc1' })
    await flushPromises()

    expect(singleCalls).toBe(2)
    expect(allCalls).toBe(2)
    expect(vm.watermark.latest_repo.date).toBe('2026-12-10')
    expect(vm.watermark.repo_open_count).toBe(1)
    expect(vm.allWatermarks[0].latest_repo_date).toBe('2026-12-10')
    expect(vm.allWatermarks[0].repo_open_count).toBe(1)

    wrapper.unmount()
  })
})
