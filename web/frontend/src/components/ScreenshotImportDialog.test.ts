import { beforeEach, describe, expect, it, vi } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import ScreenshotImportDialog from './ScreenshotImportDialog.vue'
import ScreenshotImportPanel from './ScreenshotImportPanel.vue'
import StockSearch from './StockSearch.vue'
import { useAccountStore } from '../stores/account'

const mocks = vi.hoisted(() => ({
  parse: vi.fn(),
  checkDuplicates: vi.fn(),
  importTrades: vi.fn(),
}))

vi.mock('../services/screenshotImport', () => ({
  screenshotImportService: {
    parse: mocks.parse,
    checkDuplicates: mocks.checkDuplicates,
    importTrades: mocks.importTrades,
  },
}))

vi.mock('element-plus', () => ({
  ElMessage: { success: vi.fn(), error: vi.fn(), warning: vi.fn(), info: vi.fn() },
  ElMessageBox: { confirm: vi.fn() },
}))

function mountDialog() {
  const pinia = createPinia()
  setActivePinia(pinia)
  const store = useAccountStore()
  store.accounts = [{ id: 'acc1', name: '主账户' } as any]
  store.switchAccount('acc1')

  return mount(ScreenshotImportDialog, {
    props: { visible: true },
    global: {
      plugins: [pinia],
      stubs: {
        'el-dialog': { template: '<div><slot /><slot name="footer" /></div>' },
        'el-select': true,
        'el-option': true,
        'el-button': { template: '<button><slot /></button>' },
        'el-upload': true,
        'el-icon': true,
        'el-table': true,
        'el-table-column': true,
        'el-checkbox': true,
        'el-tag': true,
        'el-input-number': true,
        'el-date-picker': true,
        'el-alert': true,
      },
    },
  })
}

describe('ScreenshotImportDialog submit contract', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('forwards preview_duplicates as excluded_duplicates and ocr_quantity as share_basis', async () => {
    const previewDup = {
      ts_code: '000001.SZ',
      name: '平安银行',
      trans_type: 'BUY',
      price: 15.0,
      amount: 100,
      date: '2025-07-12',
      time: '10:00',
      batch_occurrence_index: 0,
      batch_sig_hash: 'abcd1234abcd1234',
      matched_db_id: 101,
    }
    mocks.parse.mockResolvedValue({
      data: {
        status: 'success',
        preview_id: 'pv-r12-001',
        data: [
          {
            row_index: 0,
            trans_type: 'BUY',
            stock_name: '平安银行',
            ts_code: '000001.SZ',
            matched_name: '平安银行',
            match_status: 'matched',
            duplicate_status: 'duplicate',
            ocr_price: 15.0,
            ocr_quantity: 100,
            ocr_total: 1500.0,
            api_price: 15.0,
            api_amount: 100,
            date: '2025-07-12',
            time: '10:00',
            batch_occurrence_index: 0,
            batch_sig_hash: 'abcd1234abcd1234',
          },
          {
            row_index: 1,
            trans_type: 'BUY',
            stock_name: '平安银行',
            ts_code: '000001.SZ',
            matched_name: '平安银行',
            match_status: 'matched',
            duplicate_status: 'new',
            ocr_price: 15.0,
            ocr_quantity: 100,
            ocr_total: 1500.0,
            api_price: 15.0,
            api_amount: 100,
            date: '2025-07-12',
            time: '',
            batch_occurrence_index: 0,
            batch_sig_hash: 'efgh5678efgh5678',
          },
          {
            row_index: 2,
            trans_type: 'DIVIDEND',
            stock_name: '平安银行',
            ts_code: '000001.SZ',
            matched_name: '平安银行',
            match_status: 'matched',
            duplicate_status: 'new',
            ocr_price: 0.0333,
            ocr_quantity: 3000,
            ocr_total: 100.0,
            api_price: 100.0,
            api_amount: 1,
            date: '2025-07-12',
            time: '',
            batch_occurrence_index: 0,
            batch_sig_hash: 'div12345div12345',
          },
        ],
        preview_duplicates: [previewDup],
        summary: { total: 3, matched: 3, unmatched: 0, ambiguous: 0, duplicates: 1, errors: 0 },
      },
    })
    mocks.importTrades.mockResolvedValue({
      data: {
        status: 'success',
        results: [
          { ts_code: '000001.SZ', name: '平安银行', status: 'created' },
          { ts_code: '000001.SZ', name: '平安银行', status: 'created', warning: '请手工核对归属' },
        ],
        summary: { created: 2, duplicate_skipped: 0, errors: 0 },
      },
    })

    const wrapper = mountDialog()
    const vm = wrapper.vm as any
    vm.selectedAccountId = 'acc1'
    vm.selectedFile = new File(['png'], 'shot.png', { type: 'image/png' })
    await vm.doParse()
    await flushPromises()
    await vm.doImport()
    await flushPromises()

    expect(mocks.importTrades).toHaveBeenCalledWith(
      'acc1',
      [
        expect.objectContaining({
          ts_code: '000001.SZ',
          trans_type: 'BUY',
          time: '',
          amount: 100,
        }),
        expect.objectContaining({
          ts_code: '000001.SZ',
          trans_type: 'DIVIDEND',
          price: 100.0,
          amount: 1,
          share_basis: 3000,
        }),
      ],
      [previewDup],
      'pv-r12-001',
    )
    const { ElMessage } = await import('element-plus')
    expect(ElMessage.warning).toHaveBeenCalledWith(expect.stringContaining('请手工核对归属'))
    wrapper.unmount()
  })

  it('submits user-edited dividend _displayQty as share_basis instead of stale ocr_quantity (R17 P0 #3)', async () => {
    mocks.parse.mockResolvedValue({
      data: {
        status: 'success',
        preview_id: 'pv-r18-001',
        data: [
          {
            row_index: 0,
            trans_type: 'DIVIDEND',
            stock_name: '平安银行',
            ts_code: '000001.SZ',
            matched_name: '平安银行',
            match_status: 'matched',
            duplicate_status: 'new',
            ocr_price: 0.25,
            ocr_quantity: 200,
            ocr_total: 50.0,
            api_price: 0.25,
            api_amount: 200,
            date: '2025-07-12',
            time: '',
            batch_occurrence_index: 0,
            batch_sig_hash: 'div-edit-200-100',
          },
          {
            row_index: 1,
            trans_type: 'DIVIDEND',
            stock_name: '招商银行',
            ts_code: '600036.SH',
            matched_name: '招商银行',
            match_status: 'matched',
            duplicate_status: 'new',
            ocr_price: 0.0333,
            ocr_quantity: 3000,
            ocr_total: 100.0,
            api_price: 100.0,
            api_amount: 1,
            date: '2025-07-12',
            time: '',
            batch_occurrence_index: 0,
            batch_sig_hash: 'div-indivisible-3000',
          },
          {
            row_index: 2,
            trans_type: 'DIVIDEND',
            stock_name: '中国平安',
            ts_code: '601318.SH',
            matched_name: '中国平安',
            match_status: 'matched',
            duplicate_status: 'new',
            ocr_price: 50.0,
            ocr_quantity: 0,
            ocr_total: 50.0,
            api_price: 50.0,
            api_amount: 1,
            date: '2025-07-12',
            time: '',
            batch_occurrence_index: 0,
            batch_sig_hash: 'div-total-only',
          },
          {
            row_index: 3,
            trans_type: 'DIVIDEND',
            stock_name: '工商银行',
            ts_code: '601398.SH',
            matched_name: '工商银行',
            match_status: 'matched',
            duplicate_status: 'new',
            ocr_price: 0.25,
            ocr_quantity: 200,
            ocr_total: 50.0,
            api_price: 0.25,
            api_amount: 200,
            date: '2025-07-12',
            time: '',
            batch_occurrence_index: 0,
            batch_sig_hash: 'div-switch-total',
          },
        ],
        preview_duplicates: [],
        summary: { total: 4, matched: 4, unmatched: 0, ambiguous: 0, duplicates: 0, errors: 0 },
      },
    })
    mocks.importTrades.mockResolvedValue({
      data: {
        status: 'success',
        results: [
          { ts_code: '000001.SZ', name: '平安银行', status: 'created' },
          { ts_code: '600036.SH', name: '招商银行', status: 'created' },
          { ts_code: '601318.SH', name: '中国平安', status: 'created' },
          { ts_code: '601398.SH', name: '工商银行', status: 'created' },
        ],
        summary: { created: 4, duplicate_skipped: 0, errors: 0 },
      },
    })

    const wrapper = mountDialog()
    const vm = wrapper.vm as any
    vm.selectedAccountId = 'acc1'
    vm.selectedFile = new File(['png'], 'shot.png', { type: 'image/png' })
    await vm.doParse()
    await flushPromises()

    // User corrects misread dividend quantity 200 -> 100 (and per-share price 0.25 -> 0.5)
    vm.rows[0]._displayQty = 100
    vm.rows[0].api_price = 0.5
    // User switches row 3 from 200 shares to total-amount mode (qty=1, price=50.0)
    vm.rows[3]._displayQty = 1
    vm.rows[3].api_price = 50.0

    await vm.doImport()
    await flushPromises()

    expect(mocks.importTrades).toHaveBeenCalledWith(
      'acc1',
      [
        expect.objectContaining({
          ts_code: '000001.SZ',
          trans_type: 'DIVIDEND',
          price: 0.5,
          amount: 100,
          share_basis: 100,
        }),
        expect.objectContaining({
          ts_code: '600036.SH',
          trans_type: 'DIVIDEND',
          price: 100.0,
          amount: 1,
          share_basis: 3000,
        }),
        expect.objectContaining({
          ts_code: '601318.SH',
          trans_type: 'DIVIDEND',
          price: 50.0,
          amount: 1,
          share_basis: undefined,
        }),
        expect.objectContaining({
          ts_code: '601398.SH',
          trans_type: 'DIVIDEND',
          price: 50.0,
          amount: 1,
          share_basis: undefined,
        }),
      ],
      [],
      'pv-r18-001',
    )
    wrapper.unmount()
  })

  it('allows submitting single-row pending_basis screenshot and then subsequent distinct-basis screenshot (R22 P0 #2)', async () => {
    mocks.parse
      .mockResolvedValueOnce({
        data: {
          status: 'success',
          preview_id: 'pv-r23-b1',
          data: [
            {
              row_index: 0,
              trans_type: 'DIVIDEND_TAX',
              stock_name: '广汽',
              ts_code: '600991.SH',
              matched_name: '广汽',
              match_status: 'matched',
              duplicate_status: 'pending_basis',
              matched_db_id: 42,
              ocr_price: 0.1,
              ocr_quantity: 100,
              ocr_total: 10.0,
              api_price: 10.0,
              api_amount: 1,
              date: '2025-01-10',
              time: '15:00',
              batch_occurrence_index: 0,
              batch_sig_hash: 'tax100-hash-0001',
            },
          ],
          preview_duplicates: [],
          summary: { total: 1, matched: 1, unmatched: 0, ambiguous: 0, duplicates: 0, pending_basis: 1, errors: 0 },
        },
      })
      .mockResolvedValueOnce({
        data: {
          status: 'success',
          preview_id: 'pv-r23-b2',
          data: [
            {
              row_index: 0,
              trans_type: 'DIVIDEND_TAX',
              stock_name: '广汽',
              ts_code: '600991.SH',
              matched_name: '广汽',
              match_status: 'matched',
              duplicate_status: 'new',
              ocr_price: 0.2,
              ocr_quantity: 50,
              ocr_total: 10.0,
              api_price: 10.0,
              api_amount: 1,
              date: '2025-01-10',
              time: '15:05',
              batch_occurrence_index: 0,
              batch_sig_hash: 'tax050-hash-0002',
            },
          ],
          preview_duplicates: [],
          summary: { total: 1, matched: 1, unmatched: 0, ambiguous: 0, duplicates: 0, pending_basis: 0, errors: 0 },
        },
      })

    mocks.importTrades
      .mockResolvedValueOnce({
        data: {
          status: 'success',
          results: [{ ts_code: '600991.SH', name: '广汽', status: 'duplicate_skipped', basis_backfilled: true }],
          summary: { created: 0, duplicate_skipped: 1, basis_backfilled: 1, errors: 0 },
        },
      })
      .mockResolvedValueOnce({
        data: {
          status: 'success',
          results: [{ ts_code: '600991.SH', name: '广汽', status: 'created' }],
          summary: { created: 1, duplicate_skipped: 0, basis_backfilled: 0, errors: 0 },
        },
      })

    const wrapper = mountDialog()
    const vm = wrapper.vm as any
    vm.selectedAccountId = 'acc1'

    // Screenshot 1: only 1 pending_basis row -> auto-checked & confirm button enabled!
    vm.selectedFile = new File(['png1'], 'tax100.png', { type: 'image/png' })
    await vm.doParse()
    await flushPromises()
    expect(vm.rows[0]._checked).toBe(true)
    expect(vm.checkedValid.length).toBe(1)
    const confirmBtn1 = wrapper.findAll('button').find(b => b.text().includes('确认导入'))
    expect(confirmBtn1?.attributes('disabled')).toBeUndefined()

    await vm.doImport()
    await flushPromises()
    expect(mocks.importTrades).toHaveBeenNthCalledWith(
      1,
      'acc1',
      [expect.objectContaining({ ts_code: '600991.SH', trans_type: 'DIVIDEND_TAX', price: 10.0, amount: 1, share_basis: 100 })],
      [],
      'pv-r23-b1',
    )
    const { ElMessage } = await import('element-plus')
    expect(ElMessage.success).toHaveBeenCalledWith(expect.stringContaining('补写基数 1 条'))

    // Screenshot 2: distinct share_basis=50 -> now 'new', submitted cleanly!
    vm.selectedFile = new File(['png2'], 'tax50.png', { type: 'image/png' })
    await vm.doParse()
    await flushPromises()
    expect(vm.checkedValid.length).toBe(1)
    await vm.doImport()
    await flushPromises()
    expect(mocks.importTrades).toHaveBeenNthCalledWith(
      2,
      'acc1',
      [expect.objectContaining({ ts_code: '600991.SH', trans_type: 'DIVIDEND_TAX', price: 10.0, amount: 1, share_basis: 50 })],
      [],
      'pv-r23-b2',
    )
    wrapper.unmount()
  })

  it('exposes editable _shareBasis for DIVIDEND_TAX and keeps preview open on partial/409 errors (R24 P1 #2/#3)', async () => {
    mocks.parse.mockResolvedValue({
      data: {
        status: 'success',
        preview_id: 'pv-r25-001',
        data: [
          {
            row_index: 0,
            trans_type: 'DIVIDEND_TAX',
            stock_name: '广汽',
            ts_code: '600991.SH',
            matched_name: '广汽',
            match_status: 'matched',
            duplicate_status: 'pending_basis',
            matched_db_id: 99,
            ocr_price: 0.1,
            ocr_quantity: 100,
            ocr_total: 10.0,
            api_price: 10.0,
            api_amount: 1,
            date: '2025-01-10',
            time: '15:00',
            batch_occurrence_index: 0,
            batch_sig_hash: 'tax-edit-basis-1',
          },
          {
            row_index: 1,
            trans_type: 'SELL',
            stock_name: '平安银行',
            ts_code: '000001.SZ',
            matched_name: '平安银行',
            match_status: 'matched',
            duplicate_status: 'new',
            ocr_price: 12.0,
            ocr_quantity: 100,
            ocr_total: 1200.0,
            api_price: 12.0,
            api_amount: -100,
            date: '2025-01-10',
            time: '14:30',
            batch_occurrence_index: 0,
            batch_sig_hash: 'sell-conflict-2',
          },
        ],
        preview_duplicates: [],
        summary: { total: 2, matched: 2, unmatched: 0, ambiguous: 0, duplicates: 0, pending_basis: 1, errors: 0 },
      },
    })
    mocks.importTrades.mockResolvedValue({
      data: {
        status: 'partial',
        results: [
          { ts_code: '600991.SH', name: '广汽', status: 'duplicate_skipped', basis_backfilled: true },
          { ts_code: '000001.SZ', name: '平安银行', status: 'error', status_code: 409, message: '旧归档缺少可核验底仓基线' },
        ],
        summary: { created: 0, duplicate_skipped: 1, basis_backfilled: 1, errors: 1 },
      },
    })

    const wrapper = mountDialog()
    const vm = wrapper.vm as any
    vm.selectedAccountId = 'acc1'
    vm.selectedFile = new File(['png'], 'mix.png', { type: 'image/png' })
    await vm.doParse()
    await flushPromises()

    // User verifies & edits visible share basis for DIVIDEND_TAX from 100 -> 200
    expect(vm.rows[0]._shareBasis).toBe(100)
    vm.rows[0]._shareBasis = 200

    await vm.doImport()
    await flushPromises()

    expect(mocks.importTrades).toHaveBeenCalledWith(
      'acc1',
      [
        expect.objectContaining({ ts_code: '600991.SH', trans_type: 'DIVIDEND_TAX', share_basis: 200 }),
        expect.objectContaining({ ts_code: '000001.SZ', trans_type: 'SELL', amount: -100 }),
      ],
      [],
      'pv-r25-001',
    )
    const { ElMessage } = await import('element-plus')
    expect(ElMessage.error).toHaveBeenCalledWith(expect.stringContaining('旧归档缺少可核验底仓基线'))
    // Dialog stays open (parseResult remains true) with ONLY the failed row retained and annotated!
    expect(vm.parseResult).toBe(true)
    expect(vm.rows.length).toBe(1)
    expect(vm.rows[0].ts_code).toBe('000001.SZ')
    expect(vm.rows[0]._errorMsg).toBe('旧归档缺少可核验底仓基线')
    expect(wrapper.emitted('update:visible')).toBeUndefined()
    wrapper.unmount()
  })

  it('always renders editable _shareBasis input in lump-sum DIVIDEND mode (OCR missing basis & switching from per-share) (R25 P1 #1)', async () => {
    mocks.parse.mockResolvedValue({
      data: {
        status: 'success',
        preview_id: 'pv-r26-basis-001',
        data: [
          {
            row_index: 0,
            trans_type: 'DIVIDEND',
            stock_name: '中国平安',
            ts_code: '601318.SH',
            matched_name: '中国平安',
            match_status: 'matched',
            duplicate_status: 'new',
            ocr_price: 50.0,
            ocr_quantity: 0,
            ocr_total: 50.0,
            api_price: 50.0,
            api_amount: 1,
            date: '2025-07-12',
            time: '',
            batch_occurrence_index: 0,
            batch_sig_hash: 'div-ocr-empty',
          },
          {
            row_index: 1,
            trans_type: 'DIVIDEND',
            stock_name: '工商银行',
            ts_code: '601398.SH',
            matched_name: '工商银行',
            match_status: 'matched',
            duplicate_status: 'new',
            ocr_price: 0.25,
            ocr_quantity: 200,
            ocr_total: 50.0,
            api_price: 0.25,
            api_amount: 200,
            date: '2025-07-12',
            time: '',
            batch_occurrence_index: 0,
            batch_sig_hash: 'div-pershare-200',
          },
        ],
        preview_duplicates: [],
        summary: { total: 2, matched: 2, unmatched: 0, ambiguous: 0, duplicates: 0, errors: 0 },
      },
    })
    mocks.importTrades.mockResolvedValue({
      data: {
        status: 'success',
        results: [
          { ts_code: '601318.SH', name: '中国平安', status: 'created', id: 201 },
          { ts_code: '601398.SH', name: '工商银行', status: 'created', id: 202 },
        ],
        summary: { created: 2, duplicate_skipped: 0, errors: 0 },
      },
    })

    const pinia = createPinia()
    setActivePinia(pinia)
    const store = useAccountStore()
    store.accounts = [{ id: 'acc1', name: '主账户' } as any]
    store.switchAccount('acc1')

    // Mount with slot-rendering table/column/input stubs so we directly manipulate real rendered preview table inputs!
    const ElTableStub = {
      name: 'ElTable',
      props: ['data'],
      provide() {
        return { tableDataRef: () => this.data }
      },
      template: '<div class="stub-table"><slot /></div>',
    }
    const ElTableColumnStub = {
      name: 'ElTableColumn',
      props: ['label'],
      inject: ['tableDataRef'],
      template: `<div class="stub-col" :data-label="label"><div v-for="(r, i) in tableDataRef()" :key="i" class="stub-cell" :data-row="i"><slot :row="r" :$index="i" /></div></div>`,
    }
    const ElInputNumberStub = {
      name: 'ElInputNumber',
      props: ['modelValue', 'placeholder'],
      emits: ['update:modelValue'],
      template: `<input class="stub-num-input" :placeholder="placeholder || ''" :value="modelValue ?? ''" @input="$emit('update:modelValue', $event.target.value === '' ? undefined : Number($event.target.value))" />`,
    }

    const wrapper = mount(ScreenshotImportDialog, {
      props: { visible: true },
      global: {
        plugins: [pinia],
        stubs: {
          'el-dialog': { template: '<div><slot /><slot name="footer" /></div>' },
          'el-select': true,
          'el-option': true,
          'el-button': { template: '<button><slot /></button>' },
          'el-upload': true,
          'el-icon': true,
          'el-table': ElTableStub,
          'el-table-column': ElTableColumnStub,
          'el-checkbox': true,
          'el-tag': true,
          'el-input-number': ElInputNumberStub,
          'el-date-picker': true,
          'el-tooltip': true,
          'el-alert': true,
        },
      },
    })
    const vm = wrapper.vm as any
    vm.selectedAccountId = 'acc1'
    vm.selectedFile = new File(['png'], 'div.png', { type: 'image/png' })
    await vm.doParse()
    await flushPromises()

    const qtyCol = wrapper.find('.stub-col[data-label="数量 / 基数"]')
    const row0Cell = qtyCol.find('.stub-cell[data-row="0"]')
    const row1Cell = qtyCol.find('.stub-cell[data-row="1"]')

    // Row 0 (OCR api_amount=1, ocr_quantity=0): basis input MUST already be rendered even though _shareBasis is empty!
    const row0BasisInput = row0Cell.find('.tax-basis-cell input.stub-num-input')
    expect(row0BasisInput.exists()).toBe(true)
    expect((row0BasisInput.element as HTMLInputElement).value).toBe('')

    // Row 1 (per-share api_amount=200): basis input NOT shown initially; after user edits qty input to 1, basis input appears EMPTY (not stale 200)!
    expect(row1Cell.find('.tax-basis-cell input.stub-num-input').exists()).toBe(false)
    const row1QtyInput = row1Cell.find('.qty-cell > input.stub-num-input')
    await row1QtyInput.setValue('1')
    await flushPromises()
    const row1BasisInput = row1Cell.find('.tax-basis-cell input.stub-num-input')
    expect(row1BasisInput.exists()).toBe(true)
    expect((row1BasisInput.element as HTMLInputElement).value).toBe('')

    // User fills 800 into Row 0 basis input and 150 into Row 1 basis input (and updates Row 1 price to total 50)
    await row0BasisInput.setValue('800')
    await row1BasisInput.setValue('150')
    vm.rows[1].api_price = 50.0
    await flushPromises()

    await vm.doImport()
    await flushPromises()

    expect(mocks.importTrades).toHaveBeenCalledWith(
      'acc1',
      [
        expect.objectContaining({
          row_index: 0,
          ts_code: '601318.SH',
          trans_type: 'DIVIDEND',
          price: 50.0,
          amount: 1,
          share_basis: 800,
        }),
        expect.objectContaining({
          row_index: 1,
          ts_code: '601398.SH',
          trans_type: 'DIVIDEND',
          price: 50.0,
          amount: 1,
          share_basis: 150,
        }),
      ],
      [],
      'pv-r26-basis-001',
    )
    wrapper.unmount()
  })

  it('carries completed split-order matched_db_id & row_index into previewDuplicates on partial failure retry (R25 P0 #3)', async () => {
    mocks.parse.mockResolvedValue({
      data: {
        status: 'success',
        preview_id: 'pv-r26-retry-001',
        data: [
          {
            row_index: 0,
            trans_type: 'SELL',
            stock_name: '广汽',
            ts_code: '600991.SH',
            matched_name: '广汽',
            match_status: 'matched',
            duplicate_status: 'new',
            ocr_price: 12.0,
            ocr_quantity: 100,
            ocr_total: 1200.0,
            api_price: 12.0,
            api_amount: -100,
            date: '2025-01-10',
            time: '14:30',
            batch_occurrence_index: 0,
            batch_sig_hash: 'sell-same-min-hash',
          },
          {
            row_index: 1,
            trans_type: 'SELL',
            stock_name: '广汽',
            ts_code: '600991.SH',
            matched_name: '广汽',
            match_status: 'matched',
            duplicate_status: 'new',
            ocr_price: 12.0,
            ocr_quantity: 100,
            ocr_total: 1200.0,
            api_price: 12.0,
            api_amount: -100,
            date: '2025-01-10',
            time: '14:30',
            batch_occurrence_index: 1,
            batch_sig_hash: 'sell-same-min-hash',
          },
        ],
        preview_duplicates: [],
        summary: { total: 2, matched: 2, unmatched: 0, ambiguous: 0, duplicates: 0, errors: 0 },
      },
    })
    mocks.importTrades
      .mockResolvedValueOnce({
        data: {
          status: 'partial',
          results: [
            { ts_code: '600991.SH', name: '广汽', status: 'error', status_code: 400, message: '可卖持仓不足' },
            { ts_code: '600991.SH', name: '广汽', status: 'created', id: 55 },
          ],
          summary: { created: 1, duplicate_skipped: 0, errors: 1 },
        },
      })
      .mockResolvedValueOnce({
        data: {
          status: 'success',
          results: [{ ts_code: '600991.SH', name: '广汽', status: 'created', id: 56 }],
          summary: { created: 1, duplicate_skipped: 0, errors: 0 },
        },
      })

    const wrapper = mountDialog()
    const vm = wrapper.vm as any
    vm.selectedAccountId = 'acc1'
    vm.selectedFile = new File(['png'], 'split.png', { type: 'image/png' })
    await vm.doParse()
    await flushPromises()

    // Attempt 1: Row 0 fails, Row 1 succeeds (id=55)
    await vm.doImport()
    await flushPromises()
    expect(vm.parseResult).toBe(true)
    expect(vm.rows.length).toBe(1)
    expect(vm.rows[0].row_index).toBe(0)
    expect(vm.rows[0]._errorMsg).toBe('可卖持仓不足')
    expect(vm.previewDuplicates).toEqual([
      expect.objectContaining({
        row_index: 1,
        ts_code: '600991.SH',
        batch_occurrence_index: 1,
        matched_db_id: 55,
      }),
    ])

    // Attempt 2: retry failed Row 0 -> MUST forward Row 1 (matched_db_id=55) in excluded_duplicates & same preview_id!
    await vm.doImport()
    await flushPromises()
    expect(mocks.importTrades).toHaveBeenNthCalledWith(
      2,
      'acc1',
      [
        expect.objectContaining({
          row_index: 0,
          ts_code: '600991.SH',
          amount: -100,
          batch_occurrence_index: 0,
        }),
      ],
      [
        expect.objectContaining({
          row_index: 1,
          ts_code: '600991.SH',
          amount: -100,
          batch_occurrence_index: 1,
          matched_db_id: 55,
        }),
      ],
      'pv-r26-retry-001',
    )
    wrapper.unmount()
  })

  it('promotes unknown-basis duplicate DIVIDEND to pending_basis when user enters share_basis in DOM input and disables known-basis duplicate input (R26 P1 #1)', async () => {
    const dupUnk = {
      row_index: 0,
      ts_code: '601318.SH',
      name: '中国平安',
      trans_type: 'DIVIDEND',
      price: 50.0,
      amount: 1,
      date: '2025-07-12',
      time: '',
      batch_occurrence_index: 0,
      batch_sig_hash: 'div-dup-unk',
      share_basis: undefined,
      matched_db_id: 42,
    }
    const dupKnown = {
      row_index: 1,
      ts_code: '600036.SH',
      name: '招商银行',
      trans_type: 'DIVIDEND',
      price: 60.0,
      amount: 1,
      date: '2025-07-12',
      time: '',
      batch_occurrence_index: 0,
      batch_sig_hash: 'div-dup-known',
      share_basis: 300,
      matched_db_id: 43,
    }
    mocks.parse.mockResolvedValue({
      data: {
        status: 'success',
        preview_id: 'pv-r27-promote-001',
        data: [
          {
            row_index: 0,
            trans_type: 'DIVIDEND',
            stock_name: '中国平安',
            ts_code: '601318.SH',
            matched_name: '中国平安',
            match_status: 'matched',
            duplicate_status: 'duplicate',
            matched_db_id: 42,
            matched_db_basis_unknown: true,
            ocr_price: 50.0,
            ocr_quantity: 0,
            ocr_total: 50.0,
            api_price: 50.0,
            api_amount: 1,
            date: '2025-07-12',
            time: '',
            batch_occurrence_index: 0,
            batch_sig_hash: 'div-dup-unk',
          },
          {
            row_index: 1,
            trans_type: 'DIVIDEND',
            stock_name: '招商银行',
            ts_code: '600036.SH',
            matched_name: '招商银行',
            match_status: 'matched',
            duplicate_status: 'duplicate',
            matched_db_id: 43,
            matched_db_basis_unknown: false,
            ocr_price: 60.0,
            ocr_quantity: 300,
            ocr_total: 60.0,
            api_price: 60.0,
            api_amount: 1,
            date: '2025-07-12',
            time: '',
            batch_occurrence_index: 0,
            batch_sig_hash: 'div-dup-known',
          },
          {
            row_index: 2,
            trans_type: 'BUY',
            stock_name: '平安银行',
            ts_code: '000001.SZ',
            matched_name: '平安银行',
            match_status: 'matched',
            duplicate_status: 'new',
            ocr_price: 10.0,
            ocr_quantity: 100,
            ocr_total: 1000.0,
            api_price: 10.0,
            api_amount: 100,
            date: '2025-07-12',
            time: '10:00',
            batch_occurrence_index: 0,
            batch_sig_hash: 'buy-new-1',
          },
        ],
        preview_duplicates: [dupUnk, dupKnown],
        summary: { total: 3, matched: 3, unmatched: 0, ambiguous: 0, duplicates: 2, errors: 0 },
      },
    })
    mocks.importTrades.mockResolvedValue({
      data: {
        status: 'success',
        results: [
          { ts_code: '601318.SH', name: '中国平安', status: 'duplicate_skipped', matched_db_id: 42, basis_backfilled: true },
          { ts_code: '000001.SZ', name: '平安银行', status: 'created', id: 301 },
        ],
        summary: { created: 1, duplicate_skipped: 1, basis_backfilled: 1, errors: 0 },
      },
    })

    const pinia = createPinia()
    setActivePinia(pinia)
    const store = useAccountStore()
    store.accounts = [{ id: 'acc1', name: '主账户' } as any]
    store.switchAccount('acc1')

    const ElTableStub = {
      name: 'ElTable',
      props: ['data'],
      provide() {
        return { tableDataRef: () => this.data }
      },
      template: '<div class="stub-table"><slot /></div>',
    }
    const ElTableColumnStub = {
      name: 'ElTableColumn',
      props: ['label'],
      inject: ['tableDataRef'],
      template: `<div class="stub-col" :data-label="label"><div v-for="(r, i) in tableDataRef()" :key="i" class="stub-cell" :data-row="i"><slot :row="r" :$index="i" /></div></div>`,
    }
    const ElInputNumberStub = {
      name: 'ElInputNumber',
      props: ['modelValue', 'placeholder', 'disabled'],
      emits: ['update:modelValue'],
      template: `<input class="stub-num-input" :disabled="!!disabled" :placeholder="placeholder || ''" :value="modelValue ?? ''" @input="$emit('update:modelValue', $event.target.value === '' ? undefined : Number($event.target.value))" />`,
    }

    const wrapper = mount(ScreenshotImportDialog, {
      props: { visible: true },
      global: {
        plugins: [pinia],
        stubs: {
          'el-dialog': { template: '<div><slot /><slot name="footer" /></div>' },
          'el-select': true,
          'el-option': true,
          'el-button': { template: '<button><slot /></button>' },
          'el-upload': true,
          'el-icon': true,
          'el-table': ElTableStub,
          'el-table-column': ElTableColumnStub,
          'el-checkbox': true,
          'el-tag': true,
          'el-input-number': ElInputNumberStub,
          'el-date-picker': true,
          'el-tooltip': true,
          'el-alert': true,
        },
      },
    })
    const vm = wrapper.vm as any
    vm.selectedAccountId = 'acc1'
    vm.selectedFile = new File(['png'], 'dup_basis.png', { type: 'image/png' })
    await vm.doParse()
    await flushPromises()

    const qtyCol = wrapper.find('.stub-col[data-label="数量 / 基数"]')
    const row0BasisInput = qtyCol.find('.stub-cell[data-row="0"] .tax-basis-cell input.stub-num-input')
    const row1BasisInput = qtyCol.find('.stub-cell[data-row="1"] .tax-basis-cell input.stub-num-input')
    // Unknown-basis duplicate input is enabled; known-basis duplicate input is disabled!
    expect((row0BasisInput.element as HTMLInputElement).disabled).toBe(false)
    expect((row1BasisInput.element as HTMLInputElement).disabled).toBe(true)

    // User types 800 into Row 0 -> auto-promotes to pending_basis & auto-checks!
    await row0BasisInput.setValue('800')
    await flushPromises()
    expect(vm.rows[0].duplicate_status).toBe('pending_basis')
    expect(vm.rows[0]._checked).toBe(true)

    // Clearing back to blank reverts to duplicate & unchecked
    await row0BasisInput.setValue('')
    await flushPromises()
    expect(vm.rows[0].duplicate_status).toBe('duplicate')
    expect(vm.rows[0]._checked).toBe(false)

    // Enter 800 again and submit!
    await row0BasisInput.setValue('800')
    await flushPromises()
    await vm.doImport()
    await flushPromises()

    expect(mocks.importTrades).toHaveBeenCalledWith(
      'acc1',
      [
        expect.objectContaining({
          row_index: 0,
          ts_code: '601318.SH',
          trans_type: 'DIVIDEND',
          price: 50.0,
          amount: 1,
          share_basis: 800,
          matched_db_id: 42,
        }),
        expect.objectContaining({
          row_index: 2,
          ts_code: '000001.SZ',
          trans_type: 'BUY',
          amount: 100,
        }),
      ],
      [dupKnown],
      'pv-r27-promote-001',
    )
    wrapper.unmount()
  })

  it('guards inline ScreenshotImportPanel against mid-parse account switch and sends matched_db_id + allow_duplicate for capital flows', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const store = useAccountStore()
    store.accounts = [
      { id: 'acc1', name: 'A-01' } as any,
      { id: 'acc2', name: 'A-02' } as any,
    ]
    store.switchAccount('acc1')

    let resolveAcc1!: (v: any) => void
    mocks.parse.mockImplementationOnce(
      () => new Promise((resolve) => { resolveAcc1 = resolve }),
    )

    const panel = mount(ScreenshotImportPanel, {
      props: { inline: true, active: true, showCancel: false },
      global: {
        plugins: [pinia],
        stubs: {
          'el-select': true,
          'el-option': true,
          'el-button': { template: '<button><slot /></button>' },
          'el-upload': true,
          'el-icon': true,
          'el-table': true,
          'el-table-column': true,
          'el-checkbox': true,
          'el-tag': { template: '<span class="tag-stub"><slot /></span>' },
          'el-input-number': true,
          'el-date-picker': true,
          'el-alert': true,
        },
      },
    })
    const vm = panel.vm as any
    vm.selectedFile = new File(['png'], 'cf.png', { type: 'image/png' })
    const parsePending = vm.doParse()
    // Switch account while acc1 parse is still in-flight
    store.switchAccount('acc2')
    resolveAcc1({
      data: {
        status: 'success',
        preview_id: 'pv-stale-acc1',
        data: [
          {
            row_index: 0, trans_type: 'DEPOSIT', stock_name: '银行转证券', ts_code: '',
            matched_name: '银行转证券', match_status: 'matched', duplicate_status: 'maybe_duplicate',
            matched_db_id: 99, ocr_price: 0, ocr_quantity: 0, ocr_total: 40000,
            api_price: 40000, api_amount: 1, date: '2026-06-08', time: '',
          },
        ],
        summary: { total: 1, matched: 1, unmatched: 0, ambiguous: 0, duplicates: 1, errors: 0 },
      },
    })
    await parsePending
    await flushPromises()
    expect(vm.selectedAccountId).toBe('acc2')
    expect(vm.parseResult).toBe(false)
    expect(vm.rows).toEqual([])

    // Fresh parse under acc2 with maybe_duplicate DEPOSIT + post-parse switch back triggers auto re-parse cleanly
    mocks.parse.mockResolvedValueOnce({
      data: {
        status: 'success',
        preview_id: 'pv-acc2-cf',
        applied_year: 2026,
        data: [
          {
            row_index: 0, trans_type: 'DEPOSIT', stock_name: '银行转证券', ts_code: '',
            matched_name: '银行转证券', match_status: 'matched', duplicate_status: 'maybe_duplicate',
            matched_db_id: 77, ocr_price: 0, ocr_quantity: 0, ocr_total: 30000,
            api_price: 30000, api_amount: 1, date: '2026-06-04', time: '',
          },
        ],
        preview_duplicates: [
          {
            row_index: 0, ts_code: '', name: '银行转证券', trans_type: 'DEPOSIT',
            price: 30000, amount: 1, date: '2026-06-04', time: '', matched_db_id: 77,
          },
        ],
        summary: { total: 1, matched: 1, unmatched: 0, ambiguous: 0, duplicates: 1, errors: 0 },
      },
    })
    await vm.doParse()
    await flushPromises()
    expect(vm.parsedAccountId).toBe('acc2')
    expect(panel.find('.summary-bar').text()).toContain('目标账户：A-02')

    const { ElMessageBox } = await import('element-plus')
    vi.mocked(ElMessageBox.confirm).mockResolvedValue('confirm' as any)
    mocks.importTrades.mockResolvedValueOnce({
      data: {
        status: 'success',
        results: [{ ts_code: '', name: '银行转证券', status: 'created', id: 88, entry_kind: 'capital_flow' }],
        summary: { created: 1, duplicate_skipped: 0, errors: 0 },
      },
    })
    vm.rows[0]._checked = true
    await vm.doImport()
    await flushPromises()
    expect(mocks.importTrades).toHaveBeenCalledWith(
      'acc2',
      [expect.objectContaining({ trans_type: 'DEPOSIT', matched_db_id: 77, allow_duplicate: true })],
      [],
      'pv-acc2-cf',
    )
    panel.unmount()
  })

  it('aborts ScreenshotImportPanel submit if global account switches & auto-reparses while duplicate confirm dialog is open (R3 P1)', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const store = useAccountStore()
    store.accounts = [
      { id: 'acc1', name: 'A-01' } as any,
      { id: 'acc2', name: 'A-02' } as any,
    ]
    store.switchAccount('acc1')

    mocks.parse
      .mockResolvedValueOnce({
        data: {
          status: 'success',
          preview_id: 'pv-acc1-dup',
          applied_year: 2026,
          data: [
            {
              row_index: 0, trans_type: 'DEPOSIT', stock_name: '银行转证券', ts_code: '',
              matched_name: '银行转证券', match_status: 'matched', duplicate_status: 'maybe_duplicate',
              matched_db_id: 11, ocr_price: 0, ocr_quantity: 0, ocr_total: 25000,
              api_price: 25000, api_amount: 1, date: '2026-06-08', time: '',
            },
          ],
          preview_duplicates: [
            {
              row_index: 0, ts_code: '', name: '银行转证券', trans_type: 'DEPOSIT',
              price: 25000, amount: 1, date: '2026-06-08', time: '', matched_db_id: 11,
            },
          ],
          summary: { total: 1, matched: 1, unmatched: 0, ambiguous: 0, duplicates: 1, errors: 0 },
        },
      })
      .mockResolvedValueOnce({
        data: {
          status: 'success',
          preview_id: 'pv-acc2-reparse',
          applied_year: 2026,
          data: [
            {
              row_index: 0, trans_type: 'DEPOSIT', stock_name: '银行转证券', ts_code: '',
              matched_name: '银行转证券', match_status: 'matched', duplicate_status: 'new',
              ocr_price: 0, ocr_quantity: 0, ocr_total: 88000,
              api_price: 88000, api_amount: 1, date: '2026-06-09', time: '',
            },
          ],
          preview_duplicates: [],
          summary: { total: 1, matched: 1, unmatched: 0, ambiguous: 0, duplicates: 0, errors: 0 },
        },
      })

    const panel = mount(ScreenshotImportPanel, {
      props: { inline: true, active: true, showCancel: false },
      global: {
        plugins: [pinia],
        stubs: {
          'el-select': true,
          'el-option': true,
          'el-button': { template: '<button><slot /></button>' },
          'el-upload': true,
          'el-icon': true,
          'el-table': true,
          'el-table-column': true,
          'el-checkbox': true,
          'el-tag': { template: '<span class="tag-stub"><slot /></span>' },
          'el-input-number': true,
          'el-date-picker': true,
          'el-alert': true,
        },
      },
    })
    const vm = panel.vm as any
    vm.selectedFile = new File(['png'], 'dup.png', { type: 'image/png' })
    await vm.doParse()
    await flushPromises()
    vm.rows[0]._checked = true

    const { ElMessageBox, ElMessage } = await import('element-plus')
    let resolveConfirm!: (v: any) => void
    vi.mocked(ElMessageBox.confirm).mockImplementationOnce(
      () => new Promise((r) => { resolveConfirm = r }),
    )

    const pendingImport = vm.doImport()
    await flushPromises()

    // While confirm modal is suspended, user switches account -> inline watch auto-reparses acc2!
    store.switchAccount('acc2')
    await flushPromises()
    expect(mocks.parse).toHaveBeenCalledTimes(2)
    expect(vm.previewId).toBe('pv-acc2-reparse')

    // User clicks "confirm" on the suspended modal -> MUST abort without calling importTrades!
    resolveConfirm('confirm')
    await pendingImport
    await flushPromises()
    expect(mocks.importTrades).not.toHaveBeenCalled()
    expect(ElMessage.warning).toHaveBeenCalledWith(expect.stringContaining('已取消导入'))
    expect(vm.importing).toBe(false)
    panel.unmount()
  })

  it('prevents concurrent duplicate confirm dialogs & re-entrant doImport calls while confirm is open (R4 P2)', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const store = useAccountStore()
    store.accounts = [{ id: 'acc1', name: 'A-01' } as any]
    store.switchAccount('acc1')

    mocks.parse.mockResolvedValue({
      data: {
        status: 'success',
        preview_id: 'pv-lock-001',
        applied_year: 2026,
        data: [
          {
            row_index: 0, trans_type: 'DEPOSIT', stock_name: '银行转证券', ts_code: '',
            matched_name: '银行转证券', match_status: 'matched', duplicate_status: 'maybe_duplicate',
            matched_db_id: 21, ocr_price: 0, ocr_quantity: 0, ocr_total: 10000,
            api_price: 10000, api_amount: 1, date: '2026-06-08', time: '',
          },
        ],
        preview_duplicates: [
          {
            row_index: 0, ts_code: '', name: '银行转证券', trans_type: 'DEPOSIT',
            price: 10000, amount: 1, date: '2026-06-08', time: '', matched_db_id: 21,
          },
        ],
        summary: { total: 1, matched: 1, unmatched: 0, ambiguous: 0, duplicates: 1, errors: 0 },
      },
    })

    const panel = mount(ScreenshotImportPanel, {
      props: { inline: true, active: true, showCancel: false },
      global: {
        plugins: [pinia],
        stubs: {
          'el-select': true,
          'el-option': true,
          'el-button': { template: '<button><slot /></button>' },
          'el-upload': true,
          'el-icon': true,
          'el-table': true,
          'el-table-column': true,
          'el-checkbox': true,
          'el-tag': true,
          'el-input-number': true,
          'el-date-picker': true,
          'el-alert': true,
        },
      },
    })
    const vm = panel.vm as any
    vm.selectedFile = new File(['png'], 'lock.png', { type: 'image/png' })
    await vm.doParse()
    await flushPromises()
    vm.rows[0]._checked = true

    const { ElMessageBox } = await import('element-plus')
    let rejectConfirm!: (err: any) => void
    vi.mocked(ElMessageBox.confirm).mockImplementationOnce(
      () => new Promise((_, rej) => { rejectConfirm = rej }),
    )

    // Invoke twice concurrently while confirm is open -> 2nd call blocked immediately, importing=true!
    const pCancel = vm.doImport()
    const pBlocked = vm.doImport()
    expect(vm.importing).toBe(true)
    await pBlocked
    expect(ElMessageBox.confirm).toHaveBeenCalledTimes(1)

    // User cancels -> importing resets to false so subsequent doImport can proceed
    rejectConfirm('cancel')
    await pCancel
    await flushPromises()
    expect(vm.importing).toBe(false)
    expect(mocks.importTrades).not.toHaveBeenCalled()

    // Subsequent call after cancel works and submits once even if double-clicked while confirm open
    let resolveConfirm!: (v: any) => void
    vi.mocked(ElMessageBox.confirm).mockImplementationOnce(
      () => new Promise((res) => { resolveConfirm = res }),
    )
    mocks.importTrades.mockResolvedValueOnce({
      data: {
        status: 'success',
        results: [{ ts_code: '', name: '银行转证券', status: 'created', id: 99, entry_kind: 'capital_flow' }],
        summary: { created: 1, duplicate_skipped: 0, errors: 0 },
      },
    })
    const p1 = vm.doImport()
    const p2 = vm.doImport()
    expect(ElMessageBox.confirm).toHaveBeenCalledTimes(2)
    resolveConfirm('confirm')
    await Promise.all([p1, p2])
    await flushPromises()
    expect(mocks.importTrades).toHaveBeenCalledTimes(1)
    expect(vm.importing).toBe(false)
    panel.unmount()
  })

  it('re-checks duplicates after resolving ambiguous or unmatched rows, preserves other row _checked, and guards stale responses', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const store = useAccountStore()
    store.accounts = [{ id: 'acc1', name: 'A-01' } as any, { id: 'acc2', name: 'A-02' } as any]
    store.switchAccount('acc1')

    mocks.parse.mockResolvedValue({
      data: {
        status: 'success',
        preview_id: 'pv-recheck-001',
        applied_year: 2026,
        data: [
          {
            row_index: 0,
            trans_type: 'BUY',
            stock_name: '天齐锂业',
            ts_code: null,
            matched_name: null,
            match_status: 'ambiguous',
            duplicate_status: 'unknown',
            candidates: [
              { ts_code: '002466.SZ', name: '天齐锂业', industry: '有色金属' },
              { ts_code: '09696.HK', name: '天齐锂业', industry: '港股' },
            ],
            ocr_price: 32.5,
            ocr_quantity: 200,
            ocr_total: 6500,
            api_price: 32.5,
            api_amount: 200,
            date: '2026-04-15',
            time: '10:15',
          },
          {
            row_index: 1,
            trans_type: 'BUY',
            stock_name: '深天马',
            ts_code: null,
            matched_name: null,
            match_status: 'unmatched',
            duplicate_status: 'unknown',
            ocr_price: 9.8,
            ocr_quantity: 100,
            ocr_total: 980,
            api_price: 9.8,
            api_amount: 100,
            date: '2026-04-15',
            time: '10:20',
          },
          {
            row_index: 2,
            trans_type: 'BUY',
            stock_name: '平安银行',
            ts_code: '000001.SZ',
            matched_name: '平安银行',
            match_status: 'matched',
            duplicate_status: 'new',
            ocr_price: 11.2,
            ocr_quantity: 100,
            ocr_total: 1120,
            api_price: 11.2,
            api_amount: 100,
            date: '2026-04-15',
            time: '10:25',
            batch_occurrence_index: 0,
            batch_sig_hash: 'pab-0001',
          },
        ],
        preview_duplicates: [],
        summary: { total: 3, matched: 1, unmatched: 1, ambiguous: 1, duplicates: 0, errors: 0 },
      },
    })

    const panel = mount(ScreenshotImportPanel, {
      props: { inline: true, active: true, showCancel: false },
      global: {
        plugins: [pinia],
        stubs: {
          'el-select': true,
          'el-option': true,
          'el-button': { template: '<button><slot /></button>' },
          'el-upload': true,
          'el-icon': true,
          'el-table': true,
          'el-table-column': true,
          'el-checkbox': true,
          'el-tag': true,
          'el-input-number': true,
          'el-date-picker': true,
          'el-tooltip': true,
          'el-alert': true,
          StockSearch: true,
        },
      },
    })
    const vm = panel.vm as any
    vm.selectedFile = new File(['png'], 'recheck.png', { type: 'image/png' })
    await vm.doParse()
    await flushPromises()

    // User manually unchecks row 2 before resolving row 0
    vm.rows[2]._checked = false

    // 1) Resolve ambiguous row 0 -> returns 'duplicate'
    mocks.checkDuplicates.mockResolvedValueOnce({
      data: {
        status: 'success',
        data: [
          {
            row_index: 0,
            duplicate_status: 'duplicate',
            matched_db_id: 501,
            batch_occurrence_index: 0,
            batch_sig_hash: 'tql-dup-501',
          },
          { row_index: 1, duplicate_status: 'unknown' },
          {
            row_index: 2,
            duplicate_status: 'new',
            batch_occurrence_index: 0,
            batch_sig_hash: 'pab-0001',
          },
        ],
        preview_duplicates: [
          {
            row_index: 0,
            ts_code: '002466.SZ',
            name: '天齐锂业',
            trans_type: 'BUY',
            price: 32.5,
            amount: 200,
            date: '2026-04-15',
            time: '10:15',
            batch_occurrence_index: 0,
            batch_sig_hash: 'tql-dup-501',
            matched_db_id: 501,
          },
        ],
      },
    })

    vm.applyAmbiguousSelect(vm.rows[0], '002466.SZ')
    await flushPromises()

    expect(mocks.checkDuplicates).toHaveBeenCalledTimes(1)
    expect(mocks.checkDuplicates).toHaveBeenCalledWith(
      'acc1',
      expect.arrayContaining([
        expect.objectContaining({ row_index: 0, ts_code: '002466.SZ', match_status: 'matched' }),
      ]),
      [],
    )
    expect(vm.rows[0].duplicate_status).toBe('duplicate')
    expect(vm.rows[0]._checked).toBe(false)
    expect(vm.rows[0]._origDuplicate).toBe(true)
    expect(vm.rows[0].matched_db_id).toBe(501)
    expect(vm.rows[0].batch_sig_hash).toBe('tql-dup-501')
    expect(vm.previewDuplicates).toHaveLength(1)
    expect(vm.previewDuplicates[0].matched_db_id).toBe(501)
    // User's unchecked preference on row 2 MUST be preserved!
    expect(vm.rows[2]._checked).toBe(false)

    // 2) Staleness guard: fire two re-checks where first resolves AFTER second
    let resolveStale!: (val: any) => void
    let resolveFresh!: (val: any) => void
    mocks.checkDuplicates
      .mockImplementationOnce(() => new Promise((res) => { resolveStale = res }))
      .mockImplementationOnce(() => new Promise((res) => { resolveFresh = res }))

    vm.applyStockSelect(vm.rows[1], { ts_code: '000050.SZ', name: '深天马Ａ' })
    vm.applyStockSelect(vm.rows[1], { ts_code: '000050.SZ', name: '深天马Ａ' })

    // Fresh response resolves first with 'new'
    resolveFresh({
      data: {
        status: 'success',
        data: [
          { row_index: 0, duplicate_status: 'duplicate', matched_db_id: 501, batch_occurrence_index: 0, batch_sig_hash: 'tql-dup-501' },
          { row_index: 1, duplicate_status: 'new', batch_occurrence_index: 0, batch_sig_hash: 'stm-new-001' },
          { row_index: 2, duplicate_status: 'new', batch_occurrence_index: 0, batch_sig_hash: 'pab-0001' },
        ],
        preview_duplicates: [
          { row_index: 0, ts_code: '002466.SZ', name: '天齐锂业', trans_type: 'BUY', price: 32.5, amount: 200, date: '2026-04-15', time: '10:15', matched_db_id: 501 },
        ],
      },
    })
    await flushPromises()
    expect(vm.rows[1].duplicate_status).toBe('new')
    expect(vm.rows[1]._checked).toBe(true)

    // Stale response resolves later with 'duplicate' -> MUST be ignored!
    resolveStale({
      data: {
        status: 'success',
        data: [
          { row_index: 0, duplicate_status: 'duplicate', matched_db_id: 501 },
          { row_index: 1, duplicate_status: 'duplicate', matched_db_id: 999 },
          { row_index: 2, duplicate_status: 'new' },
        ],
        preview_duplicates: [],
      },
    })
    await flushPromises()
    expect(vm.rows[1].duplicate_status).toBe('new')
    expect(vm.rows[1]._checked).toBe(true)
    expect(vm.rows[1].matched_db_id).toBeNull()

    panel.unmount()
  })

  it('guards doImport while checkingDuplicates, discards stale responses after field edit/removeRow, and forwards retained_exclusions (R1-1 & R1-2)', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const store = useAccountStore()
    store.accounts = [{ id: 'acc1', name: 'A-01' } as any]
    store.switchAccount('acc1')

    const retainedDup = {
      row_index: 0,
      ts_code: '002466.SZ',
      name: '天齐锂业',
      trans_type: 'BUY',
      price: 32.5,
      amount: 200,
      date: '2026-04-15',
      time: '10:15',
      batch_occurrence_index: 0,
      batch_sig_hash: 'tql-dup-201',
      matched_db_id: 201,
    }

    mocks.parse.mockResolvedValue({
      data: {
        status: 'success',
        preview_id: 'pv-r1-001',
        applied_year: 2026,
        data: [
          {
            row_index: 0,
            trans_type: 'BUY',
            stock_name: '天齐锂业',
            ts_code: '002466.SZ',
            matched_name: '天齐锂业',
            match_status: 'matched',
            duplicate_status: 'duplicate',
            matched_db_id: 201,
            ocr_price: 32.5,
            ocr_quantity: 200,
            ocr_total: 6500,
            api_price: 32.5,
            api_amount: 200,
            date: '2026-04-15',
            time: '10:15',
            batch_occurrence_index: 0,
            batch_sig_hash: 'tql-dup-201',
          },
          {
            row_index: 1,
            trans_type: 'BUY',
            stock_name: '天齐锂业',
            ts_code: null,
            matched_name: null,
            match_status: 'ambiguous',
            duplicate_status: 'unknown',
            candidates: [
              { ts_code: '002466.SZ', name: '天齐锂业', industry: '有色金属' },
              { ts_code: '09696.HK', name: '天齐锂业', industry: '港股' },
            ],
            ocr_price: 32.5,
            ocr_quantity: 200,
            ocr_total: 6500,
            api_price: 32.5,
            api_amount: 200,
            date: '2026-04-15',
            time: '10:15',
          },
          {
            row_index: 2,
            trans_type: 'BUY',
            stock_name: '平安银行',
            ts_code: '000001.SZ',
            matched_name: '平安银行',
            match_status: 'matched',
            duplicate_status: 'new',
            ocr_price: 11.2,
            ocr_quantity: 100,
            ocr_total: 1120,
            api_price: 11.2,
            api_amount: 100,
            date: '2026-04-15',
            time: '10:25',
            batch_occurrence_index: 0,
            batch_sig_hash: 'pab-0001',
          },
        ],
        preview_duplicates: [retainedDup],
        summary: { total: 3, matched: 2, unmatched: 0, ambiguous: 1, duplicates: 1, errors: 0 },
      },
    })

    const panel = mount(ScreenshotImportPanel, {
      props: { inline: true, active: true, showCancel: false },
      global: {
        plugins: [pinia],
        stubs: {
          'el-select': true,
          'el-option': true,
          'el-button': { template: '<button><slot /></button>' },
          'el-upload': true,
          'el-icon': true,
          'el-table': true,
          'el-table-column': true,
          'el-checkbox': true,
          'el-tag': true,
          'el-input-number': true,
          'el-date-picker': true,
          'el-tooltip': true,
          'el-alert': true,
          StockSearch: true,
        },
      },
    })
    const vm = panel.vm as any
    vm.selectedFile = new File(['png'], 'r1.png', { type: 'image/png' })
    await vm.doParse()
    await flushPromises()

    // Delete duplicate row 0 -> row 0 stays in previewDuplicates as retained exclusion
    vm.removeRow(0)
    expect(vm.rows.map((r: any) => r.row_index)).toEqual([1, 2])

    // Resolve row 1 while keeping request pending
    let resolvePendingEdit!: (val: any) => void
    let resolveReplacementEdit!: (val: any) => void
    mocks.checkDuplicates
      .mockImplementationOnce(() => new Promise((res) => { resolvePendingEdit = res }))
      .mockImplementationOnce(() => new Promise((res) => { resolveReplacementEdit = res }))
    vm.applyAmbiguousSelect(vm.rows[0], '002466.SZ')

    // In-flight guard: checkingDuplicates=true and doImport() is blocked!
    expect(vm.checkingDuplicates).toBe(true)
    await vm.doImport()
    expect(mocks.importTrades).not.toHaveBeenCalled()

    // Verify retainedDup (deleted row 0) was forwarded as 3rd argument to checkDuplicates!
    expect(mocks.checkDuplicates).toHaveBeenCalledWith(
      'acc1',
      expect.arrayContaining([expect.objectContaining({ row_index: 1, ts_code: '002466.SZ' })]),
      [retainedDup],
    )

    // Edit api_price on row 1 while request #1 is in flight -> invalidates #1, keeps checkingDuplicates=true, schedules replacement #2
    vm.rows[0].api_price = 33.8
    expect(vm.checkingDuplicates).toBe(true)
    await vm.doImport()
    expect(mocks.importTrades).not.toHaveBeenCalled()

    // Late response #1 arrives claiming row 1 is duplicate -> MUST be discarded, and checkingDuplicates stays true!
    resolvePendingEdit({
      data: {
        status: 'success',
        data: [
          { row_index: 1, duplicate_status: 'duplicate', matched_db_id: 999 },
          { row_index: 2, duplicate_status: 'new' },
        ],
        preview_duplicates: [],
      },
    })
    await flushPromises()
    expect(vm.rows[0].duplicate_status).toBe('unknown')
    expect(vm.rows[0]._origDuplicate).toBeFalsy()
    expect(vm.checkingDuplicates).toBe(true)

    // Replacement re-check #2 was issued with the edited api_price=33.8 and [retainedDup]
    expect(mocks.checkDuplicates).toHaveBeenCalledTimes(2)
    expect(mocks.checkDuplicates).toHaveBeenNthCalledWith(
      2,
      'acc1',
      expect.arrayContaining([expect.objectContaining({ row_index: 1, ts_code: '002466.SZ', api_price: 33.8 })]),
      [retainedDup],
    )
    // doImport remains guarded while replacement re-check #2 is in flight
    await vm.doImport()
    expect(mocks.importTrades).not.toHaveBeenCalled()

    // Replacement re-check #2 resolves -> row 1 settles to 'new' with _checked=true (NOT stuck at 'unknown')!
    resolveReplacementEdit({
      data: {
        status: 'success',
        data: [
          { row_index: 1, duplicate_status: 'new', batch_occurrence_index: 1, batch_sig_hash: 'tql-edited-338' },
          { row_index: 2, duplicate_status: 'new', batch_occurrence_index: 0, batch_sig_hash: 'pab-0001' },
        ],
        preview_duplicates: [],
      },
    })
    await flushPromises()
    expect(vm.checkingDuplicates).toBe(false)
    expect(vm.rows[0].duplicate_status).toBe('new')
    expect(vm.rows[0]._checked).toBe(true)
    expect(vm.rows[0].batch_occurrence_index).toBe(1)
    expect(vm.rows[0].batch_sig_hash).toBe('tql-edited-338')
    expect(vm.previewDuplicates).toEqual([retainedDup])

    // Now test removeRow while a re-check is in flight -> discards stale response and triggers fresh re-check
    let resolveStaleRemove!: (val: any) => void
    let resolveFreshRemove!: (val: any) => void
    mocks.checkDuplicates
      .mockImplementationOnce(() => new Promise((res) => { resolveStaleRemove = res }))
      .mockImplementationOnce(() => new Promise((res) => { resolveFreshRemove = res }))

    void vm.recheckDuplicates(1)
    expect(vm.checkingDuplicates).toBe(true)
    // Remove row 2 while in flight -> triggers fresh re-check for remaining row 1
    vm.removeRow(1)
    expect(vm.rows.map((r: any) => r.row_index)).toEqual([1])
    expect(mocks.checkDuplicates).toHaveBeenCalledTimes(4)

    // Stale response for [1, 2] arrives -> discarded
    resolveStaleRemove({
      data: {
        status: 'success',
        data: [
          { row_index: 1, duplicate_status: 'duplicate', matched_db_id: 888 },
          { row_index: 2, duplicate_status: 'duplicate', matched_db_id: 889 },
        ],
        preview_duplicates: [],
      },
    })
    await flushPromises()
    expect(vm.rows[0].duplicate_status).toBe('new')
    expect(vm.rows[0].matched_db_id).toBeNull()

    // Fresh response for [1] arrives -> applied cleanly and preserves retainedDup
    resolveFreshRemove({
      data: {
        status: 'success',
        data: [
          { row_index: 1, duplicate_status: 'new', batch_occurrence_index: 1, batch_sig_hash: 'tql-new-1' },
        ],
        preview_duplicates: [],
      },
    })
    await flushPromises()
    expect(vm.checkingDuplicates).toBe(false)
    expect(vm.rows[0].duplicate_status).toBe('new')
    expect(vm.rows[0]._checked).toBe(true)
    expect(vm.rows[0].batch_occurrence_index).toBe(1)
    expect(vm.rows[0].batch_sig_hash).toBe('tql-new-1')
    expect(vm.previewDuplicates).toEqual([retainedDup])

    panel.unmount()
  })

  it('closes teleported StockSearch popup when anchor scrolls out of scroll container and clamps within viewport (R1-3)', async () => {
    const scrollHost = document.createElement('div')
    scrollHost.style.overflowY = 'auto'
    document.body.appendChild(scrollHost)

    const wrapper = mount(StockSearch, {
      attachTo: scrollHost,
      props: {
        mode: 'holdings',
        holdingsList: [{ ts_code: '000050.SZ', name: '深天马Ａ', quantity: 100 }],
        teleported: true,
      },
    })

    const origInnerW = window.innerWidth
    const origInnerH = window.innerHeight
    Object.defineProperty(window, 'innerWidth', { value: 400, configurable: true })
    Object.defineProperty(window, 'innerHeight', { value: 300, configurable: true })

    vi.spyOn(scrollHost, 'getBoundingClientRect').mockReturnValue({
      top: 50,
      bottom: 260,
      left: 0,
      right: 380,
      width: 380,
      height: 210,
      x: 0,
      y: 50,
      toJSON: () => ({}),
    } as DOMRect)

    const inputWrap = wrapper.find('.ss-input-wrap').element as HTMLElement
    const rectSpy = vi.spyOn(inputWrap, 'getBoundingClientRect').mockReturnValue({
      top: 100,
      bottom: 130,
      left: 300,
      right: 360,
      width: 60,
      height: 30,
      x: 300,
      y: 100,
      toJSON: () => ({}),
    } as DOMRect)

    const input = wrapper.find('input.ss-input')
    await input.trigger('focus')
    await input.setValue('深天马')
    await flushPromises()

    const dropdown = document.body.querySelector('.ss-dropdown--teleported') as HTMLElement | null
    expect(dropdown).not.toBeNull()
    // Clamped left: 400 - 8 - 220 = 172px (does not overflow right edge of 400px viewport)
    expect(parseInt(dropdown!.style.left, 10)).toBeLessThanOrEqual(400 - 8 - 220)
    expect(parseInt(dropdown!.style.left, 10)).toBeGreaterThanOrEqual(8)

    // Scroll anchor above scrollHost.top (50) -> dropdown MUST auto-close!
    rectSpy.mockReturnValue({
      top: 10,
      bottom: 40,
      left: 300,
      right: 360,
      width: 60,
      height: 30,
      x: 300,
      y: 10,
      toJSON: () => ({}),
    } as DOMRect)
    window.dispatchEvent(new Event('scroll'))
    await flushPromises()

    expect(document.body.querySelector('.ss-dropdown--teleported')).toBeNull()

    Object.defineProperty(window, 'innerWidth', { value: origInnerW, configurable: true })
    Object.defineProperty(window, 'innerHeight', { value: origInnerH, configurable: true })
    wrapper.unmount()
    scrollHost.remove()
  })

  it('renders pure REPO preview badges, rechecks duplicates on edit, and submits REPO payload with close_open matched_db_id', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const store = useAccountStore()
    store.accounts = [{ id: 'acc1', name: 'A-01' } as any]
    store.switchAccount('acc1')

    const repoDup = {
      row_index: 2,
      ts_code: '131810.SZ',
      name: 'Ｒ-001',
      trans_type: 'REPO',
      price: 246000.0,
      amount: 2460,
      date: '2026-11-26',
      time: '',
      batch_occurrence_index: 0,
      batch_sig_hash: 'repo-dup-hash',
      matched_db_id: 301,
      repo_variety: '深市1天期',
      repo_return_date: '2026-11-27',
      repo_principal: 246000.0,
      repo_rate: 1.385,
      repo_net_profit: 25.54,
      repo_status: 'CLOSED',
      repo_action: 'duplicate',
    }

    mocks.parse.mockResolvedValue({
      data: {
        status: 'success',
        preview_id: 'pv-repo-001',
        detected_year: 2026,
        applied_year: 2026,
        data: [
          {
            row_index: 0,
            trans_type: 'REPO',
            stock_name: '深市1天期',
            ts_code: '131810.SZ',
            matched_name: 'Ｒ-001',
            match_status: 'matched',
            duplicate_status: 'new',
            matched_db_id: 202,
            ocr_price: 1.465,
            ocr_quantity: 2630,
            ocr_total: 263000.0,
            api_price: 263000.0,
            api_amount: 2630,
            date: '2026-11-27',
            time: '',
            batch_occurrence_index: 0,
            batch_sig_hash: 'repo-close-open',
            repo_variety: '深市1天期',
            repo_buy_date: '2026-11-27',
            repo_return_date: '2026-11-30',
            repo_principal: 263000.0,
            repo_rate: 1.465,
            repo_net_profit: 7.93,
            repo_ocr_profit: 7.93,
            repo_buy_fee: 2.63,
            repo_gross_interest: 10.56,
            repo_return_amount: 263010.56,
            repo_status: 'CLOSED',
            repo_action: 'close_open',
          },
          {
            row_index: 1,
            trans_type: 'REPO',
            stock_name: '沪市1天期',
            ts_code: '204001.SH',
            matched_name: 'GC001',
            match_status: 'matched',
            duplicate_status: 'new',
            ocr_price: 2.1,
            ocr_quantity: 500,
            ocr_total: 50000.0,
            api_price: 50000.0,
            api_amount: 500,
            date: '2026-12-22',
            time: '',
            batch_occurrence_index: 0,
            batch_sig_hash: 'repo-open-new',
            repo_variety: '沪市1天期',
            repo_buy_date: '2026-12-22',
            repo_return_date: '2099-01-01',
            repo_principal: 50000.0,
            repo_rate: 2.1,
            repo_net_profit: 0.0,
            repo_ocr_profit: 0.0,
            repo_status: 'OPEN',
            repo_action: 'insert',
          },
          {
            row_index: 2,
            trans_type: 'REPO',
            stock_name: '深市1天期',
            ts_code: '131810.SZ',
            matched_name: 'Ｒ-001',
            match_status: 'matched',
            duplicate_status: 'duplicate',
            matched_db_id: 301,
            ocr_price: 1.385,
            ocr_quantity: 2460,
            ocr_total: 246000.0,
            api_price: 246000.0,
            api_amount: 2460,
            date: '2026-11-26',
            time: '',
            batch_occurrence_index: 0,
            batch_sig_hash: 'repo-dup-hash',
            repo_variety: '深市1天期',
            repo_buy_date: '2026-11-26',
            repo_return_date: '2026-11-27',
            repo_principal: 246000.0,
            repo_rate: 1.385,
            repo_net_profit: 25.54,
            repo_ocr_profit: 25.54,
            repo_status: 'CLOSED',
            repo_action: 'duplicate',
          },
        ],
        preview_duplicates: [repoDup],
        summary: { total: 3, matched: 3, unmatched: 0, ambiguous: 0, duplicates: 1, repo_close_open: 1, errors: 0 },
      },
    })

    const ElTableStub = {
      name: 'ElTable',
      props: ['data'],
      provide() {
        return { tableDataRef: () => this.data }
      },
      template: '<div class="stub-table"><slot /></div>',
    }
    const ElTableColumnStub = {
      name: 'ElTableColumn',
      props: ['label'],
      inject: ['tableDataRef'],
      template: `<div class="stub-col" :data-label="label || ''"><div v-for="(r, i) in tableDataRef()" :key="i" class="stub-cell" :data-row="i"><slot :row="r" :$index="i" /></div></div>`,
    }
    const ElTagStub = { template: '<span class="stub-tag"><slot /></span>' }
    const ElCheckboxStub = {
      props: ['modelValue', 'disabled'],
      template: '<input type="checkbox" class="stub-cb" :checked="modelValue" :disabled="disabled" />',
    }

    const panel = mount(ScreenshotImportPanel, {
      props: { inline: true, active: true, showCancel: false },
      global: {
        plugins: [pinia],
        stubs: {
          'el-select': true,
          'el-option': true,
          'el-button': { template: '<button><slot /></button>' },
          'el-upload': true,
          'el-icon': true,
          'el-table': ElTableStub,
          'el-table-column': ElTableColumnStub,
          'el-checkbox': ElCheckboxStub,
          'el-tag': ElTagStub,
          'el-input-number': true,
          'el-date-picker': true,
          'el-tooltip': true,
          'el-alert': true,
          'el-form': true,
          'el-form-item': true,
          StockSearch: true,
        },
      },
    })
    const vm = panel.vm as any
    vm.selectedFile = new File(['png'], 'repo.png', { type: 'image/png' })
    await vm.doParse()
    await flushPromises()

    expect(vm.isPureRepoMode).toBe(true)
    expect(vm.liveSummary.repoCloseOpen).toBe(1)
    expect(vm.rows[0]._checked).toBe(true)
    expect(vm.rows[1]._checked).toBe(true)
    expect(vm.rows[2]._checked).toBe(false)

    // Verify rendered badges and disabled checkbox on duplicate row
    const html = panel.html()
    expect(html).toContain('逆回购')
    expect(html).toContain('已结清')
    expect(html).toContain('进行中')
    expect(html).toContain('结清在途')
    const checkboxes = panel.findAll('input.stub-cb')
    expect(checkboxes[2].attributes('disabled')).toBeDefined()

    // Editing a REPO field triggers checkDuplicates with repo payload
    mocks.checkDuplicates.mockResolvedValueOnce({
      data: {
        status: 'success',
        data: [
          {
            row_index: 0,
            duplicate_status: 'new',
            matched_db_id: 202,
            batch_occurrence_index: 0,
            batch_sig_hash: 'repo-close-open-edited',
            ts_code: '131810.SZ',
            matched_name: 'Ｒ-001',
            match_status: 'matched',
            repo_status: 'CLOSED',
            repo_action: 'close_open',
            repo_net_profit: 8.15,
            repo_ocr_profit: 8.15,
          },
          {
            row_index: 1,
            duplicate_status: 'new',
            batch_occurrence_index: 0,
            batch_sig_hash: 'repo-open-new',
            ts_code: '204001.SH',
            matched_name: 'GC001',
            match_status: 'matched',
            repo_status: 'OPEN',
            repo_action: 'insert',
            repo_net_profit: 0.0,
            repo_ocr_profit: 0.0,
          },
          {
            row_index: 2,
            duplicate_status: 'duplicate',
            matched_db_id: 301,
            batch_occurrence_index: 0,
            batch_sig_hash: 'repo-dup-hash',
            ts_code: '131810.SZ',
            matched_name: 'Ｒ-001',
            match_status: 'matched',
            repo_status: 'CLOSED',
            repo_action: 'duplicate',
            repo_net_profit: 25.54,
            repo_ocr_profit: 25.54,
          },
        ],
        preview_duplicates: [repoDup],
      },
    })

    vm.rows[0].repo_net_profit = 8.15
    vm.onRepoFieldEdit(vm.rows[0])
    await flushPromises()

    expect(mocks.checkDuplicates).toHaveBeenCalledWith(
      'acc1',
      expect.arrayContaining([
        expect.objectContaining({
          row_index: 0,
          trans_type: 'REPO',
          ts_code: '131810.SZ',
          repo_principal: 263000.0,
          repo_rate: 1.465,
          repo_net_profit: 8.15,
        }),
      ]),
      [],
    )
    expect(vm.rows[0].batch_sig_hash).toBe('repo-close-open-edited')

    // Submit REPO rows
    mocks.importTrades.mockResolvedValueOnce({
      data: {
        status: 'success',
        results: [
          { ts_code: '131810.SZ', name: 'Ｒ-001', status: 'created', id: 202, entry_kind: 'repo_trade', repo_action: 'close_open', repo_status: 'CLOSED' },
          { ts_code: '204001.SH', name: 'GC001', status: 'created', id: 305, entry_kind: 'repo_trade', repo_action: 'insert', repo_status: 'OPEN' },
        ],
        summary: { created: 2, duplicate_skipped: 0, basis_backfilled: 0, repo_settled: 1, errors: 0 },
      },
    })

    await vm.doImport()
    await flushPromises()

    expect(mocks.importTrades).toHaveBeenCalledWith(
      'acc1',
      [
        expect.objectContaining({
          row_index: 0,
          trans_type: 'REPO',
          ts_code: '131810.SZ',
          matched_db_id: 202,
          repo_principal: 263000.0,
          repo_rate: 1.465,
          repo_return_date: '2026-11-30',
          repo_net_profit: 8.15,
          repo_action: 'close_open',
        }),
        expect.objectContaining({
          row_index: 1,
          trans_type: 'REPO',
          ts_code: '204001.SH',
          matched_db_id: undefined,
          repo_principal: 50000.0,
          repo_rate: 2.1,
          repo_status: 'OPEN',
          repo_action: 'insert',
        }),
      ],
      [repoDup],
      'pv-repo-001',
    )
    expect(panel.emitted('success')).toEqual([[{ accountId: 'acc1' }]])
    const { ElMessage } = await import('element-plus')
    expect(ElMessage.success).toHaveBeenCalledWith(expect.stringContaining('含结清在途 1 条'))

    panel.unmount()
  })
})
