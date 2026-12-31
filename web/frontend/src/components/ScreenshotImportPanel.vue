<template>
  <div class="ss-panel">
    <!-- ── Paste / File Zone ── -->
    <div v-if="!parseResult" class="upload-section paste-section">
      <div
        class="paste-zone"
        :class="{ 'paste-zone--focused': pasteFocused, 'paste-zone--ready': !!selectedFile }"
        tabindex="0"
        @paste="handlePaste"
        @focus="pasteFocused = true"
        @blur="pasteFocused = false"
        @click="focusPasteZone"
        ref="pasteZoneRef"
      >
        <template v-if="!selectedFile">
          <el-icon class="paste-icon" size="40"><ScaleToOriginal /></el-icon>
          <p class="paste-title">点击此处激活，然后 <kbd>Ctrl+V</kbd> 粘贴截图</p>
          <p class="paste-hint">支持券商 App 对账单截图（买卖、分红、红利税、送股、配股、银行转证券/证券转银行及同花顺逆回购记录）</p>
        </template>
        <template v-else>
          <el-icon class="paste-icon paste-icon--ok" size="40"><CircleCheck /></el-icon>
          <p class="paste-title paste-title--ok">截图已就绪，点击「开始识别」</p>
          <p class="paste-hint">若需重新粘贴或更换图片，再次 Ctrl+V 或重新选择文件</p>
        </template>
      </div>

      <div class="parse-options">
        <el-form inline label-width="70px">
          <el-form-item label="目标账户">
            <el-select v-model="selectedAccountId" placeholder="选择账户（可选）" clearable style="width:160px">
              <el-option
                v-for="acc in accounts"
                :key="acc.id"
                :label="acc.name"
                :value="acc.id"
              />
            </el-select>
          </el-form-item>
          <el-form-item label="截图年份">
            <el-input-number
              v-model="selectedYear"
              :min="2000"
              :max="2099"
              :controls="false"
              style="width: 90px"
              @change="onYearUserChange"
            />
          </el-form-item>
          <el-form-item>
            <input
              ref="fileInputRef"
              type="file"
              accept="image/png,image/jpeg,image/bmp,image/webp"
              class="hidden-file-input"
              @change="handleFileInput"
            />
            <el-button size="small" @click="triggerFilePick">选择图片文件</el-button>
          </el-form-item>
        </el-form>
      </div>

      <div class="parse-btn-row">
        <el-button v-if="showCancel" @click="emit('cancel')">取消</el-button>
        <el-button
          type="primary"
          size="large"
          :disabled="!selectedFile"
          :loading="parsing"
          @click="doParse"
        >
          <el-icon><Search /></el-icon>
          开始识别
        </el-button>
      </div>
    </div>

    <!-- ── Parse Summary Bar & Account Mismatch Warning ── -->
    <template v-if="parseResult">
      <div v-if="accountMismatch && detectedAccount" class="mismatch-banner">
        <el-alert type="warning" show-icon :closable="false">
          <template #title>
            检测到截图可能属于账户「{{ detectedAccount.name }}」，当前选中目标为「{{ currentTargetAccountName }}」，请核对避免导错账户！
          </template>
          <div class="mismatch-actions">
            <el-button type="warning" size="small" :loading="parsing" @click="switchToDetectedAccount">
              切换为「{{ detectedAccount.name }}」并重新识别
            </el-button>
          </div>
        </el-alert>
      </div>

      <div class="summary-bar">
        <el-tag type="primary" effect="plain">目标账户：{{ currentTargetAccountName }}</el-tag>
        <el-tag type="info">共 {{ liveSummary.total }} 条</el-tag>
        <el-tag type="success">✓ 匹配 {{ liveSummary.matched }}</el-tag>
        <el-tag v-if="appliedYear" type="info" effect="plain">年份 {{ appliedYear }}</el-tag>
        <el-tag v-if="liveSummary.unmatched > 0" type="warning">
          ⚠ 未匹配 {{ liveSummary.unmatched }}
        </el-tag>
        <el-tag v-if="liveSummary.ambiguous > 0" type="warning">
          ⚠ 重名 {{ liveSummary.ambiguous }}
        </el-tag>
        <el-tag v-if="liveSummary.repoCloseOpen > 0" type="warning">
          🔄 结清在途 {{ liveSummary.repoCloseOpen }}
        </el-tag>
        <el-tag v-if="liveSummary.pendingBasis > 0" type="warning">
          📝 待补基数 {{ liveSummary.pendingBasis }}
        </el-tag>
        <el-tag v-if="liveSummary.duplicates > 0" type="danger">
          ✗ 疑似重复 {{ liveSummary.duplicates }}
        </el-tag>
        <div class="summary-spacer" />
        <el-button text size="small" @click="resetUpload">重新粘贴 / 换图</el-button>
      </div>

      <!-- ── Preview Table ── -->
      <el-table
        :data="rows"
        :max-height="inline ? 520 : 460"
        class="preview-table"
        :row-class-name="rowClassName"
      >
        <!-- 勾选列 -->
        <el-table-column width="50" align="center">
          <template #default="{ row }">
            <el-checkbox
              v-model="row._checked"
              :disabled="row.duplicate_status === 'duplicate'"
            />
          </template>
        </el-table-column>

        <template v-if="isPureRepoMode">
          <!-- 类型 / 状态 -->
          <el-table-column label="类型" width="130" align="center">
            <template #default="{ row }">
              <div class="repo-type-cell">
                <el-tag type="primary" size="small">逆回购</el-tag>
                <el-tag :type="row.repo_status === 'CLOSED' ? 'success' : 'info'" size="small" effect="plain">
                  {{ row.repo_status === 'CLOSED' ? '已结清' : '进行中' }}
                </el-tag>
              </div>
            </template>
          </el-table-column>

          <!-- 品种 -->
          <el-table-column label="品种" min-width="190">
            <template #default="{ row }">
              <el-select
                v-model="row.ts_code"
                placeholder="选择逆回购品种"
                size="small"
                :disabled="!!row._origDuplicate"
                style="width:176px"
                @change="(v: string) => onRepoVarietyChange(row, v)"
              >
                <el-option
                  v-for="opt in REPO_VARIETY_OPTIONS"
                  :key="opt.ts_code"
                  :value="opt.ts_code"
                  :label="opt.label"
                />
              </el-select>
            </template>
          </el-table-column>

          <!-- 交易日 -->
          <el-table-column label="交易日" width="140">
            <template #default="{ row }">
              <el-date-picker
                v-model="row.date"
                type="date"
                format="YYYY-MM-DD"
                value-format="YYYY-MM-DD"
                :disabled="!!row._origDuplicate"
                size="small"
                style="width:128px"
                :class="{ 'field-invalid': row._checked && !row.date }"
                @change="() => onRepoFieldEdit(row)"
              />
            </template>
          </el-table-column>

          <!-- 可用日(到期日) -->
          <el-table-column label="可用日(到期日)" width="145">
            <template #default="{ row }">
              <el-date-picker
                v-model="row.repo_return_date"
                type="date"
                format="YYYY-MM-DD"
                value-format="YYYY-MM-DD"
                :disabled="!!row._origDuplicate"
                size="small"
                style="width:128px"
                :class="{ 'field-invalid': row._checked && !!(row.repo_return_date && row.date && row.repo_return_date < row.date) }"
                @change="() => onRepoFieldEdit(row)"
              />
            </template>
          </el-table-column>

          <!-- 本金 -->
          <el-table-column label="本金" width="128">
            <template #default="{ row }">
              <el-input-number
                v-model="row.repo_principal"
                :min="0"
                :precision="2"
                :controls="false"
                :disabled="!!row._origDuplicate"
                size="small"
                style="width:112px"
                :class="{ 'field-invalid': row._checked && !(Number(row.repo_principal) > 0) }"
                @change="() => onRepoFieldEdit(row)"
              />
            </template>
          </el-table-column>

          <!-- 利率(%) -->
          <el-table-column label="利率(%)" width="102">
            <template #default="{ row }">
              <el-input-number
                v-model="row.repo_rate"
                :min="0"
                :precision="3"
                :controls="false"
                :disabled="!!row._origDuplicate"
                size="small"
                style="width:86px"
                :class="{ 'field-invalid': row._checked && !(Number(row.repo_rate) >= 0) }"
                @change="() => onRepoFieldEdit(row)"
              />
            </template>
          </el-table-column>

          <!-- 净收益 -->
          <el-table-column label="净收益" width="118">
            <template #default="{ row }">
              <el-input-number
                v-if="row.repo_status === 'CLOSED'"
                v-model="row.repo_net_profit"
                :precision="2"
                :controls="false"
                :disabled="!!row._origDuplicate"
                size="small"
                style="width:102px"
                @change="() => onRepoFieldEdit(row)"
              />
              <span v-else class="text-muted">进行中(¥0.00)</span>
            </template>
          </el-table-column>
        </template>

        <template v-else>
        <!-- 类型 -->
        <el-table-column label="类型" width="90" align="center">
          <template #default="{ row }">
            <div v-if="isRepoType(row.trans_type)" class="repo-type-cell">
              <el-tag type="primary" size="small">逆回购</el-tag>
              <el-tag :type="row.repo_status === 'CLOSED' ? 'success' : 'info'" size="small" effect="plain">
                {{ row.repo_status === 'CLOSED' ? '已结清' : '进行中' }}
              </el-tag>
            </div>
            <el-tag v-else :type="typeTagType(row.trans_type)" size="small">
              {{ typeLabel(row.trans_type) }}
            </el-tag>
          </template>
        </el-table-column>

        <!-- 股票 / 摘要 -->
        <el-table-column label="股票 / 流水" min-width="200">
          <template #default="{ row }">
            <el-select
              v-if="isRepoType(row.trans_type)"
              v-model="row.ts_code"
              placeholder="选择逆回购品种"
              size="small"
              :disabled="!!row._origDuplicate"
              style="width:176px"
              @change="(v: string) => onRepoVarietyChange(row, v)"
            >
              <el-option
                v-for="opt in REPO_VARIETY_OPTIONS"
                :key="opt.ts_code"
                :value="opt.ts_code"
                :label="opt.label"
              />
            </el-select>
            <span v-else-if="isCapitalFlowType(row.trans_type)" class="stock-matched">
              <span class="stock-name">银证转账</span>
              <span class="stock-code">{{ row.matched_name || row.stock_name }}</span>
            </span>
            <!-- matched -->
            <span v-else-if="row.match_status === 'matched'" class="stock-matched">
              <span class="stock-code">{{ row.ts_code }}</span>
              <span class="stock-name">{{ row.matched_name }}</span>
            </span>
            <!-- unmatched: inline search -->
            <div v-else-if="row.match_status === 'unmatched'" class="stock-unmatched">
              <div class="unmatched-hint">
                <span class="unmatched-label">⚠ "{{ row.stock_name }}" 未自动匹配</span>
                <span class="unmatched-tip">请在下方搜索正确股票</span>
              </div>
              <StockSearch
                mode="market"
                :teleported="true"
                :placeholder="'搜索 ' + row.stock_name"
                @update:modelValue="(s: any) => applyStockSelect(row, s)"
              />
            </div>
            <!-- ambiguous: select from candidates -->
            <div v-else-if="row.match_status === 'ambiguous'" class="stock-ambiguous">
              <el-select
                v-model="row.ts_code"
                placeholder="重名，请选择"
                size="small"
                style="width:190px"
                @change="(v: string) => applyAmbiguousSelect(row, v)"
              >
                <el-option
                  v-for="c in row.candidates"
                  :key="c.ts_code"
                  :value="c.ts_code"
                  :label="`${c.ts_code} ${c.name}`"
                >
                  <span>{{ c.ts_code }}</span>
                  <span class="cand-name">{{ c.name }}</span>
                  <span class="cand-ind">{{ c.industry }}</span>
                </el-option>
              </el-select>
            </div>
            <!-- cache unavailable -->
            <el-tag v-else type="danger" size="small">股票缓存不可用</el-tag>
          </template>
        </el-table-column>

        <!-- 价格 / 金额 -->
        <el-table-column label="价格 / 金额" width="120">
          <template #default="{ row }">
            <el-input-number
              v-if="isRepoType(row.trans_type)"
              v-model="row.repo_principal"
              :min="0"
              :precision="2"
              :controls="false"
              :disabled="!!row._origDuplicate"
              size="small"
              style="width:108px"
              @change="() => onRepoFieldEdit(row)"
            />
            <el-input-number
              v-else
              v-model="row.api_price"
              :min="0"
              :precision="isCapitalFlowType(row.trans_type) || row.trans_type === 'DIVIDEND_TAX' ? 2 : 3"
              :controls="false"
              :disabled="!!row._origDuplicate"
              size="small"
              style="width:108px"
              :class="{
                'field-invalid': row._checked && (
                  isCapitalFlowType(row.trans_type) ? !(row.api_price > 0) : row.api_price < 0
                )
              }"
            />
          </template>
        </el-table-column>

        <!-- 数量 / 持股基数 -->
        <el-table-column label="数量 / 基数" width="130">
          <template #default="{ row }">
            <span v-if="isCapitalFlowType(row.trans_type)" class="text-muted">—</span>
            <div v-else-if="isRepoType(row.trans_type)" class="repo-meta-cell">
              <span class="repo-meta-line">{{ Number(row.repo_rate ?? 0).toFixed(3) }}%</span>
              <span class="repo-meta-line">{{ row.repo_status === 'CLOSED' ? `净利 ¥${Number(row.repo_net_profit ?? 0).toFixed(2)}` : '进行中' }}</span>
            </div>
            <div v-else-if="row.trans_type === 'DIVIDEND_TAX'" class="tax-basis-cell">
              <span class="basis-label">基数</span>
              <el-input-number
                v-model="row._shareBasis"
                :min="0"
                :precision="0"
                :controls="false"
                :disabled="row.duplicate_status === 'duplicate' && !row._canPromoteBasis"
                size="small"
                :placeholder="row._canPromoteBasis ? '可补填' : '未知'"
                style="width:76px"
                @update:model-value="() => syncDuplicateBasisPromotion(row)"
              />
            </div>
            <div v-else class="qty-cell">
              <el-input-number
                v-model="row._displayQty"
                :min="0"
                :precision="0"
                :controls="false"
                :disabled="!!row._origDuplicate"
                size="small"
                style="width:100px"
                :class="{ 'field-invalid': row._checked && !(row._displayQty > 0) }"
              />
              <div
                v-if="row.trans_type === 'DIVIDEND' && Math.abs(Math.round(Number(row._displayQty) || 0)) === 1"
                class="tax-basis-cell"
              >
                <span class="basis-label">基数</span>
                <el-input-number
                  v-model="row._shareBasis"
                  :min="0"
                  :precision="0"
                  :controls="false"
                  :disabled="row.duplicate_status === 'duplicate' && !row._canPromoteBasis"
                  size="small"
                  :placeholder="row._canPromoteBasis ? '可补填' : '未知'"
                  style="width:76px"
                  @update:model-value="() => syncDuplicateBasisPromotion(row)"
                />
              </div>
            </div>
          </template>
        </el-table-column>

        <!-- 日期 -->
        <el-table-column label="日期" width="140">
          <template #default="{ row }">
            <div v-if="isRepoType(row.trans_type)" class="repo-dates-cell">
              <el-date-picker
                v-model="row.date"
                type="date"
                format="YYYY-MM-DD"
                value-format="YYYY-MM-DD"
                :disabled="!!row._origDuplicate"
                size="small"
                style="width:128px"
                @change="() => onRepoFieldEdit(row)"
              />
              <span v-if="row.repo_return_date" class="repo-ret-hint">可用 {{ row.repo_return_date }}</span>
            </div>
            <el-date-picker
              v-else
              v-model="row.date"
              type="date"
              format="YYYY-MM-DD"
              value-format="YYYY-MM-DD"
              :disabled="!!row._origDuplicate"
              size="small"
              style="width:130px"
              :class="{ 'field-invalid': row._checked && !row.date }"
            />
          </template>
        </el-table-column>
        </template>

        <!-- 重复状态 / 导入结果 -->
        <el-table-column label="重复检查" width="140" align="center">
          <template #default="{ row }">
            <div v-if="row._errorMsg" class="row-error-wrap">
              <el-tag type="danger" size="small">❌ 失败</el-tag>
              <div class="row-error-msg">{{ row._errorMsg }}</div>
            </div>
            <el-tag v-else-if="row.duplicate_status === 'duplicate'" type="danger" size="small">
              ❌ 已存在
            </el-tag>
            <el-tag v-else-if="isRepoType(row.trans_type) && row.repo_action === 'close_open'" type="warning" size="small">
              🔄 结清在途
            </el-tag>
            <el-tag v-else-if="row.duplicate_status === 'maybe_duplicate'" type="warning" size="small">
              ⚠ 疑似重复
            </el-tag>
            <el-tag v-else-if="row.duplicate_status === 'pending_basis'" type="warning" size="small">
              📝 待补基数
            </el-tag>
            <el-tag v-else-if="row.duplicate_status === 'new'" type="success" size="small">
              ✓ 新
            </el-tag>
            <el-tag v-else-if="checkingDuplicates && row.match_status === 'matched'" type="info" size="small">
              查重中...
            </el-tag>
            <el-tooltip
              v-else
              :content="selectedAccountId ? '请先选择股票以检查重复' : '未选择账户，跳过重复检查'"
              placement="top"
            >
              <span class="text-muted">未检查</span>
            </el-tooltip>
          </template>
        </el-table-column>

        <!-- 操作 -->
        <el-table-column label="操作" width="70" align="center">
          <template #default="{ $index }">
            <el-button text type="danger" size="small" @click="removeRow($index)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>

      <div class="panel-footer">
        <span v-if="isPureRepoMode" class="panel-fee-tip">已到期（可用日 ≤ 今日）逆回购将直接计入净收益与现金余额；未到期记录按「进行中」导入，后续可再次上传自动结清</span>
        <span v-else class="panel-fee-tip">买入/卖出经截图导入时按暂估税费记账（标「估」），后续导入券商流水将自动核销替换</span>
        <div class="panel-footer-actions">
          <el-button v-if="showCancel" @click="emit('cancel')">取消</el-button>
          <el-button
            type="primary"
            :loading="importing"
            :disabled="checkedValid.length === 0 || checkingDuplicates"
            @click="doImport"
          >
            确认导入 {{ checkedValid.length > 0 ? `(${checkedValid.length} 条)` : '' }}
          </el-button>
        </div>
      </div>
    </template>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, watch, nextTick, onBeforeUnmount } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Search, ScaleToOriginal, CircleCheck } from '@element-plus/icons-vue'
import { storeToRefs } from 'pinia'
import { useAccountStore } from '../stores/account'
import {
  screenshotImportService,
  type ParsedTransaction,
  type ImportTransactionItem,
} from '../services/screenshotImport'
import StockSearch from './StockSearch.vue'

const props = withDefaults(defineProps<{
  inline?: boolean
  showCancel?: boolean
  active?: boolean
  syncStoreOnAccountSwitch?: boolean
}>(), {
  inline: false,
  showCancel: true,
  active: true,
  syncStoreOnAccountSwitch: false,
})

const emit = defineEmits<{
  (e: 'cancel'): void
  (e: 'completed'): void
  (e: 'success', payload: { accountId: string }): void
}>()

const store = useAccountStore()
const { accounts, currentAccountId } = storeToRefs(store)

const selectedFile = ref<File | null>(null)
const selectedYear = ref(new Date().getFullYear())
const yearExplicit = ref(false)
const selectedAccountId = ref<string>(currentAccountId.value || '')
const parsing = ref(false)
const importing = ref(false)
const pasteFocused = ref(false)
const pasteZoneRef = ref<HTMLElement | null>(null)
const fileInputRef = ref<HTMLInputElement | null>(null)

interface RowData extends ParsedTransaction {
  _checked: boolean
  _displayQty: number
  _shareBasis?: number
  _errorMsg?: string
  _origDuplicate?: boolean
  _canPromoteBasis?: boolean
}

const parseResult = ref(false)
const parsedAccountId = ref<string>('')
let parseReqId = 0
let dupCheckReqId = 0
let dupRecheckScheduled = false
let dupRecheckToken = 0
let suppressFingerprintRecheck = false
const pendingResolvedRowIndexes = new Set<number>()
const checkingDuplicates = ref(false)
const rows = ref<RowData[]>([])

const REPO_VARIETY_OPTIONS = [
  { ts_code: '131810.SZ', name: 'Ｒ-001', shortLabel: '深市1天期', label: '深市1天期 (131810.SZ)' },
  { ts_code: '131811.SZ', name: 'Ｒ-002', shortLabel: '深市2天期', label: '深市2天期 (131811.SZ)' },
  { ts_code: '131800.SZ', name: 'Ｒ-003', shortLabel: '深市3天期', label: '深市3天期 (131800.SZ)' },
  { ts_code: '131809.SZ', name: 'Ｒ-004', shortLabel: '深市4天期', label: '深市4天期 (131809.SZ)' },
  { ts_code: '131801.SZ', name: 'Ｒ-007', shortLabel: '深市7天期', label: '深市7天期 (131801.SZ)' },
  { ts_code: '131802.SZ', name: 'Ｒ-014', shortLabel: '深市14天期', label: '深市14天期 (131802.SZ)' },
  { ts_code: '131803.SZ', name: 'Ｒ-028', shortLabel: '深市28天期', label: '深市28天期 (131803.SZ)' },
  { ts_code: '131805.SZ', name: 'Ｒ-091', shortLabel: '深市91天期', label: '深市91天期 (131805.SZ)' },
  { ts_code: '131806.SZ', name: 'Ｒ-182', shortLabel: '深市182天期', label: '深市182天期 (131806.SZ)' },
  { ts_code: '204001.SH', name: 'GC001', shortLabel: '沪市1天期', label: '沪市1天期 (204001.SH)' },
  { ts_code: '204002.SH', name: 'GC002', shortLabel: '沪市2天期', label: '沪市2天期 (204002.SH)' },
  { ts_code: '204003.SH', name: 'GC003', shortLabel: '沪市3天期', label: '沪市3天期 (204003.SH)' },
  { ts_code: '204004.SH', name: 'GC004', shortLabel: '沪市4天期', label: '沪市4天期 (204004.SH)' },
  { ts_code: '204007.SH', name: 'GC007', shortLabel: '沪市7天期', label: '沪市7天期 (204007.SH)' },
  { ts_code: '204014.SH', name: 'GC014', shortLabel: '沪市14天期', label: '沪市14天期 (204014.SH)' },
  { ts_code: '204028.SH', name: 'GC028', shortLabel: '沪市28天期', label: '沪市28天期 (204028.SH)' },
  { ts_code: '204091.SH', name: 'GC091', shortLabel: '沪市91天期', label: '沪市91天期 (204091.SH)' },
  { ts_code: '204182.SH', name: 'GC182', shortLabel: '沪市182天期', label: '沪市182天期 (204182.SH)' },
]

function getShanghaiTodayStr(): string {
  return new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Shanghai' }).format(new Date())
}

function isRepoType(t: string): boolean {
  return t === 'REPO'
}

const isPureRepoMode = computed(() => rows.value.length > 0 && rows.value.every(r => isRepoType(r.trans_type)))

function cancelPendingRecheck() {
  dupCheckReqId++
  dupRecheckToken++
  dupRecheckScheduled = false
  pendingResolvedRowIndexes.clear()
  checkingDuplicates.value = false
}

onBeforeUnmount(() => {
  cancelPendingRecheck()
})
const previewDuplicates = ref<ImportTransactionItem[]>([])
const previewId = ref<string | undefined>(undefined)
const detectedYear = ref<number | null>(null)
const appliedYear = ref<number | undefined>(undefined)
const detectedAccount = ref<{ id: string; name: string } | null>(null)
const accountMismatch = ref(false)

const currentTargetAccountName = computed(() => {
  const found = accounts.value.find((a: any) => a.id === selectedAccountId.value)
  return found?.name || selectedAccountId.value || '未选择'
})

const liveSummary = computed(() => ({
  total: rows.value.length,
  matched: rows.value.filter(r => r.match_status === 'matched').length,
  unmatched: rows.value.filter(r => r.match_status === 'unmatched').length,
  ambiguous: rows.value.filter(r => r.match_status === 'ambiguous').length,
  duplicates: rows.value.filter(r =>
    r.duplicate_status === 'duplicate' || r.duplicate_status === 'maybe_duplicate'
  ).length,
  pendingBasis: rows.value.filter(r => r.duplicate_status === 'pending_basis').length,
  repoCloseOpen: rows.value.filter(r => isRepoType(r.trans_type) && r.repo_action === 'close_open').length,
}))

watch(() => props.active, (v) => {
  if (v) {
    if (currentAccountId.value && !parseResult.value) {
      selectedAccountId.value = currentAccountId.value
    }
    nextTick(() => pasteZoneRef.value?.focus())
  }
}, { immediate: true })

watch(currentAccountId, (id) => {
  if (!props.inline) return
  const nextId = id || ''
  if (nextId === selectedAccountId.value) return
  const hadParse = parseResult.value
  parseReqId++
  cancelPendingRecheck()
  parsing.value = false
  selectedAccountId.value = nextId
  parsedAccountId.value = ''
  previewId.value = undefined
  previewDuplicates.value = []
  rows.value = []
  detectedAccount.value = null
  accountMismatch.value = false
  if (hadParse && selectedFile.value && nextId) {
    void doParse()
  } else {
    parseResult.value = false
  }
})

function isCapitalFlowType(t: string): boolean {
  return t === 'DEPOSIT' || t === 'WITHDRAW' || t === 'FEE'
}

function focusPasteZone() {
  pasteZoneRef.value?.focus()
}

function triggerFilePick() {
  fileInputRef.value?.click()
}

function handleFileInput(e: Event) {
  const input = e.target as HTMLInputElement
  const f = input.files?.[0]
  if (f) {
    selectedFile.value = f
    ElMessage.success(`已选择图片：${f.name}`)
  }
  input.value = ''
}

function onYearUserChange() {
  yearExplicit.value = true
}

function handlePaste(event: ClipboardEvent) {
  const items = event.clipboardData?.items
  if (!items) return
  for (const item of items) {
    if (item.type.startsWith('image/')) {
      const blob = item.getAsFile()
      if (blob) {
        selectedFile.value = blob
        ElMessage.success('已粘贴截图，点击「开始识别」')
        break
      }
    }
  }
}

async function doParse() {
  if (!selectedFile.value) return
  const reqId = ++parseReqId
  cancelPendingRecheck()
  const reqAccountId = selectedAccountId.value
  parsing.value = true
  try {
    const res = await screenshotImportService.parse(
      selectedFile.value,
      selectedYear.value,
      reqAccountId || undefined,
      yearExplicit.value ? true : undefined,
    )
    if (reqId !== parseReqId || selectedAccountId.value !== reqAccountId) return
    if (res.data.status === 'success') {
      parseResult.value = true
      parsedAccountId.value = reqAccountId
      previewId.value = res.data.preview_id
      previewDuplicates.value = res.data.preview_duplicates || []
      detectedYear.value = res.data.detected_year ?? null
      appliedYear.value = res.data.applied_year ?? selectedYear.value
      if (!yearExplicit.value && res.data.applied_year) {
        selectedYear.value = res.data.applied_year
      }
      detectedAccount.value = res.data.detected_account ?? null
      accountMismatch.value = Boolean(res.data.account_mismatch)
      rows.value = res.data.data.map((rec) => {
        const isOrigDup = rec.duplicate_status === 'duplicate'
        const isEquity = rec.trans_type === 'DIVIDEND' || rec.trans_type === 'DIVIDEND_TAX'
        const isRepo = isRepoType(rec.trans_type)
        const canPromoteBasis =
          isOrigDup &&
          isEquity &&
          (rec.matched_db_basis_unknown === true ||
            (rec.matched_db_basis_unknown == null && !(rec.ocr_quantity > 0)))
        const repoPrincipal = isRepo ? (rec.repo_principal ?? rec.api_price ?? 0) : undefined
        const repoRate = isRepo ? (rec.repo_rate ?? rec.ocr_price ?? 0) : undefined
        const repoQty = isRepo ? Math.round((repoPrincipal || 0) / 100) : 0
        return {
          ...rec,
          repo_principal: isRepo ? repoPrincipal : rec.repo_principal,
          repo_rate: isRepo ? repoRate : rec.repo_rate,
          repo_return_date: isRepo ? (rec.repo_return_date ?? null) : rec.repo_return_date,
          repo_net_profit: isRepo ? (rec.repo_net_profit ?? 0) : rec.repo_net_profit,
          repo_ocr_profit: isRepo ? (rec.repo_ocr_profit ?? rec.repo_net_profit ?? 0) : rec.repo_ocr_profit,
          repo_status: isRepo ? (rec.repo_status ?? null) : rec.repo_status,
          repo_action: isRepo ? (rec.repo_action ?? null) : rec.repo_action,
          _checked: (rec.duplicate_status === 'new' || rec.duplicate_status === 'pending_basis') && rec.match_status !== 'cache_unavailable',
          _displayQty: isRepo ? repoQty : ((rec.trans_type === 'DIVIDEND_TAX' || isCapitalFlowType(rec.trans_type)) ? 1 : Math.abs(rec.api_amount)),
          _shareBasis:
            (rec.trans_type === 'DIVIDEND_TAX' ||
              (rec.trans_type === 'DIVIDEND' && Math.abs(Math.round(rec.api_amount)) === 1)) &&
            rec.ocr_quantity > 0
              ? rec.ocr_quantity
              : undefined,
          _errorMsg: undefined,
          _origDuplicate: isOrigDup,
          _canPromoteBasis: canPromoteBasis,
        }
      })
    }
  } catch (e: any) {
    if (reqId === parseReqId) {
      ElMessage.error(e?.response?.data?.detail || '识别失败，请检查图片格式')
    }
  } finally {
    if (reqId === parseReqId) {
      parsing.value = false
    }
  }
}

async function switchToDetectedAccount() {
  if (!detectedAccount.value) return
  selectedAccountId.value = detectedAccount.value.id
  if (props.syncStoreOnAccountSwitch) {
    store.switchAccount(detectedAccount.value.id)
  }
  await doParse()
}

function typeLabel(t: string): string {
  const map: Record<string, string> = {
    BUY: '买入', SELL: '卖出', DIVIDEND: '分红',
    SPLIT: '送股', RIGHTS: '配股', DIVIDEND_TAX: '红利税',
    DEPOSIT: '入金', WITHDRAW: '出金', FEE: '费用', REPO: '逆回购',
  }
  return map[t] || t
}

function typeTagType(t: string): string {
  if (t === 'BUY' || t === 'DEPOSIT') return 'success'
  if (t === 'SELL') return 'danger'
  if (t === 'WITHDRAW' || t === 'FEE') return 'warning'
  if (t === 'DIVIDEND' || t === 'REPO') return 'primary'
  if (t === 'DIVIDEND_TAX') return 'info'
  return ''
}

function rowClassName({ row }: { row: RowData }) {
  if (row.duplicate_status === 'duplicate') return 'row-duplicate'
  if (row.match_status !== 'matched') return 'row-warn'
  return ''
}

const rowsDupFingerprint = computed(() =>
  rows.value
    .map((r) =>
      [
        r.row_index,
        r.ts_code ?? '',
        r.match_status,
        r.api_price,
        r._displayQty,
        r.date,
        r.time ?? '',
        r._shareBasis ?? '',
        r.repo_return_date ?? '',
        r.repo_principal ?? '',
        r.repo_rate ?? '',
        r.repo_net_profit ?? '',
      ].join('|')
    )
    .join('\n')
)

function scheduleReplacementRecheck() {
  dupCheckReqId++
  const myToken = ++dupRecheckToken
  const accountId = selectedAccountId.value
  if (
    !parseResult.value ||
    !accountId ||
    rows.value.length === 0 ||
    (parsedAccountId.value && parsedAccountId.value !== accountId)
  ) {
    dupRecheckScheduled = false
    pendingResolvedRowIndexes.clear()
    checkingDuplicates.value = false
    return
  }
  dupRecheckScheduled = true
  checkingDuplicates.value = true
  const scheduledParseId = parseReqId
  const scheduledPreviewId = previewId.value
  queueMicrotask(() => {
    if (myToken !== dupRecheckToken) return
    dupRecheckScheduled = false
    if (
      scheduledParseId !== parseReqId ||
      selectedAccountId.value !== accountId ||
      previewId.value !== scheduledPreviewId ||
      rows.value.length === 0
    ) {
      pendingResolvedRowIndexes.clear()
      checkingDuplicates.value = false
      return
    }
    void recheckDuplicates()
  })
}

watch(
  rowsDupFingerprint,
  () => {
    if (suppressFingerprintRecheck) return
    if (checkingDuplicates.value || dupRecheckScheduled) {
      scheduleReplacementRecheck()
    }
  },
  { flush: 'sync' },
)

async function recheckDuplicates(resolvedRowIndex?: number) {
  dupRecheckToken++
  dupRecheckScheduled = false
  if (resolvedRowIndex != null) {
    pendingResolvedRowIndexes.add(resolvedRowIndex)
  }
  const accountId = selectedAccountId.value
  if (!accountId || rows.value.length === 0 || (parsedAccountId.value && parsedAccountId.value !== accountId)) {
    pendingResolvedRowIndexes.clear()
    checkingDuplicates.value = false
    return
  }

  const reqId = ++dupCheckReqId
  const reqParseId = parseReqId
  const reqPreviewId = previewId.value
  const reqFingerprint = rowsDupFingerprint.value
  const currentRowIndexes = new Set(rows.value.map((r) => r.row_index))
  const retainedExclusions = previewDuplicates.value.filter(
    (ex) => ex.row_index == null || !currentRowIndexes.has(ex.row_index)
  )
  checkingDuplicates.value = true
  try {
    const payload = rows.value.map((r) => {
      const isEquity = r.trans_type === 'DIVIDEND' || r.trans_type === 'DIVIDEND_TAX'
      const isRepo = isRepoType(r.trans_type)
      const sb = isEquity ? buildShareBasis(r) : undefined
      return {
        row_index: r.row_index,
        trans_type: r.trans_type,
        stock_name: r.stock_name,
        ts_code: r.ts_code,
        matched_name: r.matched_name,
        match_status: r.match_status,
        ocr_quantity: isEquity ? (sb ?? 0) : r.ocr_quantity,
        api_price: isRepo ? (r.repo_principal ?? r.api_price) : r.api_price,
        api_amount: isRepo ? Math.round((r.repo_principal ?? r.api_price ?? 0) / 100) : buildSubmitAmount(r.trans_type, r._displayQty),
        date: r.date,
        time: r.time || '',
        share_basis: sb,
        ...(isRepo
          ? {
              repo_variety: r.repo_variety,
              repo_return_date: r.repo_return_date ?? null,
              repo_principal: r.repo_principal ?? r.api_price,
              repo_rate: r.repo_rate ?? r.ocr_price,
              repo_net_profit: r.repo_net_profit ?? 0,
              repo_ocr_profit: r.repo_ocr_profit ?? r.repo_net_profit ?? 0,
            }
          : {}),
      }
    })
    const res = await screenshotImportService.checkDuplicates(accountId, payload, retainedExclusions)
    if (
      reqId !== dupCheckReqId ||
      reqParseId !== parseReqId ||
      selectedAccountId.value !== accountId ||
      previewId.value !== reqPreviewId ||
      rowsDupFingerprint.value !== reqFingerprint
    ) {
      return
    }
    if (res.data.status === 'success') {
      const resultMap = new Map(res.data.data.map((item) => [item.row_index, item]))
      suppressFingerprintRecheck = true
      try {
        for (const r of rows.value) {
          const upd = resultMap.get(r.row_index)
          if (!upd) continue
          const isResolvedRow = pendingResolvedRowIndexes.has(r.row_index)
          const wasUnknown = r.duplicate_status === 'unknown'

          r.duplicate_status = upd.duplicate_status
          r.matched_db_id = upd.matched_db_id ?? null
          r.matched_db_basis_unknown = upd.matched_db_basis_unknown
          r.batch_occurrence_index = upd.batch_occurrence_index
          r.batch_sig_hash = upd.batch_sig_hash

          if (isRepoType(r.trans_type)) {
            if (upd.ts_code !== undefined) r.ts_code = upd.ts_code
            if (upd.matched_name !== undefined) r.matched_name = upd.matched_name
            if (upd.match_status !== undefined) r.match_status = upd.match_status
            if (upd.repo_status !== undefined) r.repo_status = upd.repo_status
            if (upd.repo_action !== undefined) r.repo_action = upd.repo_action
            if (upd.repo_buy_fee !== undefined) r.repo_buy_fee = upd.repo_buy_fee
            if (upd.repo_gross_interest !== undefined) r.repo_gross_interest = upd.repo_gross_interest
            if (upd.repo_return_amount !== undefined) r.repo_return_amount = upd.repo_return_amount
            if (upd.repo_net_profit !== undefined) r.repo_net_profit = upd.repo_net_profit
            if (upd.repo_ocr_profit !== undefined) r.repo_ocr_profit = upd.repo_ocr_profit
          }

          const isOrigDup = upd.duplicate_status === 'duplicate'
          const isEquity = r.trans_type === 'DIVIDEND' || r.trans_type === 'DIVIDEND_TAX'
          const hasBasis = isEquity ? (buildShareBasis(r) != null) : (r.ocr_quantity > 0)
          const canPromoteBasis =
            isOrigDup &&
            isEquity &&
            (upd.matched_db_basis_unknown === true ||
              (upd.matched_db_basis_unknown == null && !hasBasis))
          r._origDuplicate = isOrigDup
          r._canPromoteBasis = canPromoteBasis

          if (isResolvedRow || wasUnknown) {
            r._checked =
              (upd.duplicate_status === 'new' || upd.duplicate_status === 'pending_basis') &&
              r.match_status !== 'cache_unavailable'
          } else if (upd.duplicate_status === 'duplicate') {
            r._checked = false
          }
        }
      } finally {
        suppressFingerprintRecheck = false
      }
      pendingResolvedRowIndexes.clear()
      previewDuplicates.value = [...retainedExclusions, ...(res.data.preview_duplicates || [])]
    }
  } catch (e: any) {
    if (reqId === dupCheckReqId && reqParseId === parseReqId) {
      ElMessage.warning(e?.response?.data?.detail || '重复检查失败，导入时仍会进行二次去重校验')
    }
  } finally {
    if (reqId === dupCheckReqId && !dupRecheckScheduled) {
      checkingDuplicates.value = false
    }
  }
}

function onRepoVarietyChange(row: RowData, tsCode: string) {
  const opt = REPO_VARIETY_OPTIONS.find((o) => o.ts_code === tsCode)
  if (opt) {
    row.ts_code = opt.ts_code
    row.matched_name = opt.name
    row.stock_name = opt.shortLabel
    row.repo_variety = opt.shortLabel
    row.match_status = 'matched'
  }
  onRepoFieldEdit(row)
}

function onRepoFieldEdit(row: RowData) {
  const principal = Number(row.repo_principal ?? 0)
  const rate = Number(row.repo_rate ?? 0)
  const qty = Number.isFinite(principal) && principal > 0 ? Math.round(principal / 100) : 0
  row.repo_buy_date = row.date
  row.api_price = Number.isFinite(principal) ? principal : 0
  row.ocr_total = row.api_price
  row.ocr_price = Number.isFinite(rate) ? rate : 0
  row.ocr_quantity = qty
  row.api_amount = qty
  row._displayQty = qty

  const retDate = (row.repo_return_date || '').trim()
  if (retDate && retDate <= getShanghaiTodayStr()) {
    const wasOpen = row.repo_status === 'OPEN'
    row.repo_status = 'CLOSED'
    if (wasOpen && Number(row.repo_net_profit ?? 0) === 0 && Number(row.repo_ocr_profit ?? 0) !== 0) {
      row.repo_net_profit = row.repo_ocr_profit
    } else {
      row.repo_ocr_profit = Number(row.repo_net_profit ?? 0)
    }
  } else {
    row.repo_status = 'OPEN'
    row.repo_net_profit = 0
  }

  if (selectedAccountId.value) {
    void recheckDuplicates(row.row_index)
  }
}

function applyStockSelect(row: RowData, stock: any) {
  if (!stock || !stock.ts_code) return
  row.ts_code = stock.ts_code
  row.matched_name = stock.name
  row.match_status = 'matched'
  void recheckDuplicates(row.row_index)
}

function applyAmbiguousSelect(row: RowData, tsCode: string) {
  const cand = row.candidates?.find((c) => c.ts_code === tsCode)
  if (cand) {
    row.ts_code = cand.ts_code
    row.matched_name = cand.name
    row.match_status = 'matched'
    void recheckDuplicates(row.row_index)
  }
}

function syncDuplicateBasisPromotion(row: RowData) {
  if (!row._canPromoteBasis) return
  const validBasis =
    row._shareBasis != null &&
    Number.isFinite(Number(row._shareBasis)) &&
    Math.round(Number(row._shareBasis)) > 0
  if (validBasis) {
    if (row.duplicate_status === 'duplicate') {
      row.duplicate_status = 'pending_basis'
      row._checked = true
    }
  } else if (row._origDuplicate && row.duplicate_status === 'pending_basis') {
    row.duplicate_status = 'duplicate'
    row._checked = false
  }
}

watch(
  rows,
  (list) => {
    for (const r of list) {
      syncDuplicateBasisPromotion(r)
    }
  },
  { deep: true },
)

function removeRow(index: number) {
  const wasChecking = checkingDuplicates.value || dupRecheckScheduled
  const removed = rows.value[index]
  if (removed) {
    pendingResolvedRowIndexes.delete(removed.row_index)
  }
  dupCheckReqId++
  dupRecheckToken++
  dupRecheckScheduled = false
  suppressFingerprintRecheck = true
  try {
    rows.value.splice(index, 1)
  } finally {
    suppressFingerprintRecheck = false
  }
  if (wasChecking && selectedAccountId.value && rows.value.length > 0) {
    void recheckDuplicates()
  } else {
    checkingDuplicates.value = false
  }
}

function buildSubmitAmount(transType: string, displayQty: number): number {
  if (transType === 'SELL') return -Math.abs(displayQty)
  if (transType === 'DIVIDEND_TAX' || isCapitalFlowType(transType)) return 1
  return Math.abs(displayQty)
}

function isRowValid(row: RowData): boolean {
  if (!row._checked) return false
  if (row.duplicate_status === 'duplicate') return false
  if (isRepoType(row.trans_type)) {
    if (!row.ts_code) return false
    const principal = Number(row.repo_principal ?? row.api_price ?? 0)
    const rate = Number(row.repo_rate ?? row.ocr_price ?? 0)
    if (!Number.isFinite(principal) || principal <= 0) return false
    if (!Number.isFinite(rate) || rate < 0) return false
    if (!row.date) return false
    if (row.repo_return_date && row.repo_return_date < row.date) return false
    if (row.repo_status === 'CLOSED' && !Number.isFinite(Number(row.repo_net_profit ?? 0))) return false
    return true
  }
  if (row.match_status !== 'matched') return false
  if (isCapitalFlowType(row.trans_type)) {
    if (!(row.api_price > 0)) return false
  } else {
    if (row.api_price < 0) return false
    if (row.trans_type !== 'DIVIDEND_TAX' && !(row._displayQty > 0)) return false
  }
  if (!row.date) return false
  return true
}

const checkedValid = computed(() => rows.value.filter(isRowValid))

function buildShareBasis(row: RowData): number | undefined {
  const confirmedBasis =
    row._shareBasis != null && Number.isFinite(Number(row._shareBasis)) && Math.round(Number(row._shareBasis)) > 0
      ? Math.round(Number(row._shareBasis))
      : undefined
  if (row.trans_type === 'DIVIDEND_TAX') {
    return confirmedBasis
  }
  if (row.trans_type === 'DIVIDEND') {
    const editedQty = Math.abs(Math.round(Number(row._displayQty) || 0))
    if (editedQty === 1) {
      return confirmedBasis
    }
    return editedQty > 0 ? editedQty : undefined
  }
  return undefined
}

function formatMaybeDupLine(r: RowData): string {
  const lbl = typeLabel(r.trans_type)
  if (isCapitalFlowType(r.trans_type)) {
    return `• ${lbl}  ${r.date}  ¥${Number(r.api_price || 0).toFixed(2)}  (${r.matched_name || r.stock_name})`
  }
  return `• ${r.matched_name || r.stock_name}  ${r.date}  ${lbl}  ¥${r.api_price}  ${Math.abs(r._displayQty)} 股`
}

async function doImport() {
  if (importing.value || checkingDuplicates.value) return
  if (!selectedAccountId.value) {
    ElMessage.warning('请先选择账户')
    return
  }
  if (parsedAccountId.value && parsedAccountId.value !== selectedAccountId.value) {
    ElMessage.warning('目标账户已切换，请先重新识别预览')
    return
  }
  if (checkedValid.value.length === 0) {
    ElMessage.warning('没有可导入的有效条目')
    return
  }

  // 弹窗确认前即冻结目标账户、解析代次、预览会话 ID 与完整载荷快照，防止确认挂起期间切户重解析造成跨账户错导
  const targetAccountId = selectedAccountId.value
  const submitParseId = parseReqId
  const submitPreviewId = previewId.value
  const submittedRows = [...checkedValid.value]
  const transactions: ImportTransactionItem[] = submittedRows.map((row) => {
    if (isRepoType(row.trans_type)) {
      const principal = Number(row.repo_principal ?? row.api_price ?? 0)
      const rate = Number(row.repo_rate ?? row.ocr_price ?? 0)
      const qty = Math.round(principal / 100)
      return {
        row_index: row.row_index,
        ts_code: row.ts_code || '',
        name: row.matched_name || row.stock_name,
        trans_type: 'REPO',
        price: principal,
        amount: qty,
        date: row.date,
        time: '',
        batch_occurrence_index: row.batch_occurrence_index,
        batch_sig_hash: row.batch_sig_hash,
        matched_db_id: row.repo_action === 'close_open' ? (row.matched_db_id ?? undefined) : undefined,
        repo_variety: row.repo_variety,
        repo_return_date: row.repo_return_date ?? null,
        repo_principal: principal,
        repo_rate: rate,
        repo_net_profit: Number(row.repo_net_profit ?? 0),
        repo_ocr_profit: Number(row.repo_ocr_profit ?? row.repo_net_profit ?? 0),
        repo_status: row.repo_status ?? null,
        repo_action: row.repo_action ?? null,
      }
    }
    return {
      row_index: row.row_index,
      ts_code: isCapitalFlowType(row.trans_type) ? '' : (row.ts_code || ''),
      name: row.matched_name || row.stock_name,
      trans_type: row.trans_type,
      price: row.api_price,
      amount: buildSubmitAmount(row.trans_type, row._displayQty),
      date: row.date,
      time: row.time || '',
      batch_occurrence_index: row.batch_occurrence_index,
      batch_sig_hash: row.batch_sig_hash,
      share_basis: buildShareBasis(row),
      matched_db_id:
        row.duplicate_status === 'pending_basis' ||
        (isCapitalFlowType(row.trans_type) && row.duplicate_status === 'maybe_duplicate')
          ? (row.matched_db_id ?? undefined)
          : undefined,
      allow_duplicate: isCapitalFlowType(row.trans_type) && row.duplicate_status === 'maybe_duplicate' ? true : undefined,
    }
  })

  const submittedRowIndexes = new Set(
    submittedRows.map(r => r.row_index).filter((v): v is number => v != null)
  )
  const submittedPendingIds = new Set(
    submittedRows
      .filter(r => r.duplicate_status === 'pending_basis' && r.matched_db_id != null)
      .map(r => r.matched_db_id!)
  )
  const effectiveExcludedDuplicates = previewDuplicates.value.filter(ex => {
    if (ex.row_index != null && submittedRowIndexes.has(ex.row_index)) return false
    if (ex.matched_db_id != null && submittedPendingIds.has(ex.matched_db_id)) return false
    return true
  })

  const maybeRows = submittedRows.filter(r => r.duplicate_status === 'maybe_duplicate')
  importing.value = true
  try {
    if (maybeRows.length > 0) {
      const lines = maybeRows.map(formatMaybeDupLine).join('\n')
      try {
        await ElMessageBox.confirm(
          `以下 ${maybeRows.length} 条记录在同日存在相同价格/金额的记录，疑似重复：\n\n${lines}\n\n确认仍要导入？`,
          '疑似重复，请确认',
          {
            type: 'warning',
            confirmButtonText: '仍要导入',
            cancelButtonText: '取消',
            customClass: 'dup-confirm-box',
          }
        )
      } catch {
        return
      }
      if (
        submitParseId !== parseReqId ||
        selectedAccountId.value !== targetAccountId ||
        (parsedAccountId.value && parsedAccountId.value !== targetAccountId) ||
        previewId.value !== submitPreviewId
      ) {
        ElMessage.warning('目标账户或预览结果已变更，已取消导入，请重新核对预览')
        return
      }
    }

    try {
      const res = await screenshotImportService.importTrades(
        targetAccountId,
        transactions,
        effectiveExcludedDuplicates,
        submitPreviewId,
      )
      if (res.data.status === 'success' || res.data.status === 'partial') {
        const staleView =
          submitParseId !== parseReqId ||
          selectedAccountId.value !== targetAccountId ||
          previewId.value !== submitPreviewId
        const { created, duplicate_skipped, errors, basis_backfilled = 0, repo_settled = 0 } = res.data.summary
        const backfillText = basis_backfilled > 0 ? `，补写基数 ${basis_backfilled} 条` : ''
        const settledText = repo_settled > 0 ? `（含结清在途 ${repo_settled} 条）` : ''
        const resList: any[] = Array.isArray(res.data.results) ? res.data.results : []
        if (staleView) {
          if (created > 0 || basis_backfilled > 0 || repo_settled > 0) {
            emit('success', { accountId: targetAccountId })
          }
          ElMessage.success(`原账户(${targetAccountId})导入完成：成功 ${created} 条${settledText}，跳过重复 ${duplicate_skipped} 条${backfillText}，失败 ${errors} 条`)
          return
        }
        const failedRowSet = new Set<RowData>()
        const failedReasons: string[] = []
        const doneRowSet = new Set<RowData>()
        const completedExclusions: ImportTransactionItem[] = []
        submittedRows.forEach((row, idx) => {
          const itemRes = resList[idx]
          if (itemRes?.status === 'error') {
            row._errorMsg = itemRes.message || '导入失败'
            failedRowSet.add(row)
            failedReasons.push(`${row.matched_name || row.stock_name}：${row._errorMsg}`)
          } else {
            row._errorMsg = undefined
            doneRowSet.add(row)
            const doneDbId = itemRes?.id ?? itemRes?.matched_db_id ?? row.matched_db_id ?? null
            const submittedItem = transactions[idx]
            if (submittedItem && !isCapitalFlowType(submittedItem.trans_type)) {
              completedExclusions.push({
                ...submittedItem,
                batch_sig_hash: undefined,
                matched_db_id: doneDbId,
              })
            }
          }
        })
        if (failedRowSet.size > 0 || errors > 0) {
          if (created > 0 || basis_backfilled > 0 || repo_settled > 0) {
            emit('success', { accountId: targetAccountId })
          }
          if (completedExclusions.length > 0) {
            previewDuplicates.value = [...previewDuplicates.value, ...completedExclusions]
          }
          rows.value = rows.value.filter(r => !doneRowSet.has(r))
          const reasonSummary = failedReasons.length > 0 ? `：${failedReasons.join('；')}` : ''
          ElMessage.error(
            `导入未全部完成（成功 ${created} 条${settledText}，跳过 ${duplicate_skipped} 条${backfillText}，失败 ${errors} 条）${reasonSummary}`
          )
          return
        }
        const warnings = resList
          .map((r: any) => r?.warning)
          .filter((w: any): w is string => typeof w === 'string' && w.length > 0)
        if (warnings.length > 0) {
          ElMessage.warning(`导入完成（成功 ${created} 条${settledText}，跳过 ${duplicate_skipped} 条${backfillText}），请核对：${warnings.join('；')}`)
        } else {
          ElMessage.success(`导入完成：成功 ${created} 条${settledText}，跳过重复 ${duplicate_skipped} 条${backfillText}，失败 ${errors} 条`)
        }
        emit('success', { accountId: targetAccountId })
        resetUpload()
        importing.value = false
        emit('completed')
      }
    } catch (e: any) {
      const rawDetail = e?.response?.data?.detail
      const detailText = typeof rawDetail === 'string'
        ? rawDetail
        : (rawDetail?.message || '导入失败')
      ElMessage.error(detailText)
    }
  } finally {
    importing.value = false
  }
}

function resetUpload() {
  parseReqId++
  cancelPendingRecheck()
  parsing.value = false
  parseResult.value = false
  parsedAccountId.value = ''
  rows.value = []
  previewDuplicates.value = []
  previewId.value = undefined
  selectedFile.value = null
  yearExplicit.value = false
  detectedYear.value = null
  appliedYear.value = undefined
  detectedAccount.value = null
  accountMismatch.value = false
}

defineExpose({
  selectedFile,
  selectedYear,
  yearExplicit,
  selectedAccountId,
  parsedAccountId,
  parsing,
  checkingDuplicates,
  importing,
  parseResult,
  rows,
  previewDuplicates,
  previewId,
  detectedYear,
  appliedYear,
  detectedAccount,
  accountMismatch,
  liveSummary,
  checkedValid,
  doParse,
  doImport,
  resetUpload,
  switchToDetectedAccount,
  syncDuplicateBasisPromotion,
  removeRow,
  applyStockSelect,
  applyAmbiguousSelect,
  onRepoVarietyChange,
  onRepoFieldEdit,
  isPureRepoMode,
  recheckDuplicates,
  focusPasteZone,
  handlePaste,
})
</script>

<style scoped>
.upload-section {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.paste-zone {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 10px;
  padding: 40px 24px;
  border: 2px dashed var(--border-color);
  border-radius: 12px;
  cursor: pointer;
  outline: none;
  transition: border-color 0.2s, background 0.2s;
  background: rgba(255,255,255,0.02);
  min-height: 160px;
}

.paste-zone--focused {
  border-color: var(--primary-color);
  background: rgba(var(--primary-rgb, 64,158,255), 0.06);
  box-shadow: 0 0 0 3px rgba(var(--primary-rgb, 64,158,255), 0.15);
}

.paste-zone--ready {
  border-color: var(--success-color);
  background: rgba(var(--success-rgb, 103,194,58), 0.05);
}

.paste-icon {
  color: var(--text-muted);
  transition: color 0.2s;
}
.paste-zone--focused .paste-icon { color: var(--primary-color); }
.paste-icon--ok { color: var(--success-color) !important; }

.paste-title {
  font-size: 15px;
  font-weight: 500;
  color: var(--text-color);
  margin: 0;
}
.paste-title--ok { color: var(--success-color); }

.paste-hint {
  font-size: 13px;
  color: var(--text-secondary);
  margin: 0;
  text-align: center;
}

kbd {
  background: rgba(255,255,255,0.12);
  border: 1px solid var(--border-color);
  border-radius: 4px;
  padding: 1px 6px;
  font-size: 12px;
  font-family: monospace;
}

.parse-options {
  padding: 0 4px;
}

.hidden-file-input {
  display: none;
}

.parse-btn-row {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
  padding: 0 4px;
}

.mismatch-banner {
  margin-bottom: 10px;
}

.mismatch-actions {
  margin-top: 6px;
}

.summary-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 0 12px;
  flex-wrap: wrap;
}

.summary-spacer {
  flex: 1;
}

.preview-table {
  width: 100%;
}

:deep(.row-duplicate td) {
  background-color: rgba(255, 59, 48, 0.06) !important;
  opacity: 0.6;
}

:deep(.row-warn td) {
  background-color: rgba(255, 159, 10, 0.06) !important;
}

.stock-matched {
  display: flex;
  align-items: center;
  gap: 6px;
}

.stock-code {
  font-size: 12px;
  color: var(--text-secondary);
  font-family: monospace;
}

.stock-name {
  font-size: 13px;
  color: var(--text-color);
}

.stock-unmatched, .stock-ambiguous {
  width: 100%;
}

.unmatched-hint {
  display: flex;
  flex-direction: column;
  gap: 1px;
  margin-bottom: 4px;
}

.unmatched-label {
  font-size: 12px;
  color: var(--el-color-warning);
  font-weight: 500;
}

.unmatched-tip {
  font-size: 11px;
  color: var(--text-secondary);
}

.cand-name {
  margin-left: 8px;
  font-size: 13px;
}

.cand-ind {
  margin-left: 8px;
  font-size: 11px;
  color: var(--text-secondary);
}

.tax-basis-cell {
  display: flex;
  align-items: center;
  gap: 4px;
  margin-top: 4px;
}

.repo-type-cell {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 4px;
  flex-wrap: wrap;
}

.repo-meta-cell,
.repo-dates-cell {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.repo-meta-line,
.repo-ret-hint {
  font-size: 11px;
  color: var(--text-secondary);
  line-height: 1.3;
}

.basis-label {
  font-size: 11px;
  color: var(--text-secondary);
}

.row-error-wrap {
  display: flex;
  flex-direction: column;
  gap: 2px;
  align-items: center;
}

.row-error-msg {
  font-size: 11px;
  color: var(--el-color-danger);
  line-height: 1.3;
}

:deep(.field-invalid .el-input__wrapper) {
  box-shadow: 0 0 0 1px var(--el-color-danger) inset !important;
}

.text-muted {
  color: var(--text-muted);
  font-size: 12px;
}

.panel-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-top: 14px;
  flex-wrap: wrap;
}

.panel-fee-tip {
  font-size: 12px;
  color: var(--text-secondary);
}

.panel-footer-actions {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
}
</style>

<style>
.dup-confirm-box .el-message-box__message {
  white-space: pre-line;
  font-size: 13px;
  line-height: 1.8;
}
</style>
