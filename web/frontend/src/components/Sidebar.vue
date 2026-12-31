<template>
  <div class="sidebar">
    <!-- Brand Area -->
    <div class="brand-area">
      <div class="brand-icon">
        <img src="/favicon.png" alt="InvestPro" class="brand-icon-img" />
      </div>
      <div class="brand-text">
        <span class="brand-name">InvestPro</span>
        <span class="brand-sub">智能投资系统</span>
      </div>
    </div>

    <el-menu
      :default-active="activePath"
      class="el-menu-vertical-demo custom-menu"
      router
      background-color="transparent"
      text-color="var(--text-secondary)"
      active-text-color="var(--primary-color)"
    >
      <!-- ── 决策主线 ── -->
      <div class="menu-group-title"><span class="group-dot" style="background:#0a84ff"></span>决策主线</div>
      <el-menu-item index="/market-overview">
        <el-icon><TrendCharts /></el-icon>
        <span>组合总览</span>
      </el-menu-item>
      <el-menu-item index="/nav-bv-compound">
        <el-icon><DataLine /></el-icon>
        <span>账户净值分析</span>
      </el-menu-item>
      <el-menu-item index="/holdings">
        <el-icon><Wallet /></el-icon>
        <span>持仓分析</span>
      </el-menu-item>
      <el-menu-item index="/strategy/signals">
        <el-icon><DataLine /></el-icon>
        <span>操作建议</span>
      </el-menu-item>
      <el-menu-item index="/watchlist">
        <el-icon><Star /></el-icon>
        <span>自选股跟踪</span>
      </el-menu-item>
      <el-menu-item index="/stock-pool">
        <el-icon><Aim /></el-icon>
        <span>估值选股</span>
      </el-menu-item>
      <el-menu-item index="/rps-screener">
        <el-icon><DataAnalysis /></el-icon>
        <span>RPS强度选股</span>
      </el-menu-item>
      <el-menu-item index="/t-trading">
        <el-icon><TrendCharts /></el-icon>
        <span>做T分析</span>
      </el-menu-item>
      <el-menu-item index="/account-overview">
        <el-icon><Grid /></el-icon>
        <span>账户总览</span>
      </el-menu-item>

      <!-- ── 数据管理 ── -->
      <div class="menu-group-title"><span class="group-dot" style="background:#48484a"></span>数据管理</div>
      <el-sub-menu index="/account-data">
        <template #title>
          <el-icon><FolderOpened /></el-icon>
          <span>账户数据</span>
        </template>
        <el-menu-item index="/data-center/import-flow">
          <el-icon><Upload /></el-icon>
          <span>账单录入</span>
        </el-menu-item>
        <el-menu-item index="/capital-flows">
          <el-icon><Money /></el-icon>
          <span>资金流水</span>
        </el-menu-item>
        <el-menu-item index="/archived">
          <el-icon><Box /></el-icon>
          <span>已清仓归档</span>
        </el-menu-item>
      </el-sub-menu>
      <el-sub-menu index="/data-center">
        <template #title>
          <el-icon><DataLine /></el-icon>
          <span>基础数据</span>
        </template>
        <el-menu-item index="/data-center/market-etl">
          <el-icon><DataLine /></el-icon>
          <span>行情与财务</span>
        </el-menu-item>
        <el-menu-item index="/data-center/industry">
          <el-icon><Grid /></el-icon>
          <span>行业分类</span>
        </el-menu-item>
        <el-menu-item index="/data-center/industry-valuation">
          <el-icon><Histogram /></el-icon>
          <span>行业估值</span>
        </el-menu-item>
      </el-sub-menu>

      <!-- ── 策略工具（可折叠） ── -->
      <el-sub-menu index="/strategy-tools">
        <template #title>
          <el-icon><Histogram /></el-icon>
          <span>策略工具</span>
        </template>
        <el-menu-item index="/portfolio">
          <el-icon><PieChart /></el-icon>
          <span>投资组合</span>
        </el-menu-item>
        <el-menu-item index="/backtest">
          <el-icon><Histogram /></el-icon>
          <span>回测中心</span>
        </el-menu-item>
        <el-menu-item index="/strategy/config">
          <el-icon><Setting /></el-icon>
          <span>策略配置</span>
        </el-menu-item>
      </el-sub-menu>

      <!-- ── 系统 ── -->
      <div class="menu-group-title"><span class="group-dot" style="background:#48484a"></span>系统</div>
      <el-menu-item index="/accounts-manage">
        <el-icon><User /></el-icon>
        <span>账户管理</span>
      </el-menu-item>
      <el-menu-item index="/brokers">
        <el-icon><Setting /></el-icon>
        <span>券商管理</span>
      </el-menu-item>
      <el-menu-item index="/system-settings">
        <el-icon><Tools /></el-icon>
        <span>系统设置</span>
      </el-menu-item>
      <div class="sidebar-action">
          <button type="button" class="sponsor-entry-btn" @click="openSponsorDialog">
              <span class="sponsor-heart" aria-hidden="true">♡</span>
              <span>赞助支持</span>
          </button>
          <button
            type="button"
            class="version-entry-btn"
            :title="updateInfo?.has_update ? `发现新版本 v${updateInfo.latest_version}` : '查看版本与检查更新'"
            @click="openUpdateDialog"
          >
              <span class="version-text">系统版本 v{{ appVersion }}</span>
              <template v-if="updateInfo?.has_update">
                <span class="version-update-dot" aria-hidden="true"></span>
                <span class="version-update-badge">可升级</span>
              </template>
          </button>
          <button
            type="button"
            class="tutorial-entry-btn"
            @click="openTutorialDialog"
          >
              <el-icon class="tutorial-icon" aria-hidden="true"><Reading /></el-icon>
              <span>系统教程</span>
          </button>
          <div class="theme-switcher" role="group" aria-label="主题切换">
              <button
                v-for="opt in themeOptions"
                :key="opt.value"
                type="button"
                class="theme-icon-btn"
                :class="{ active: currentTheme === opt.value }"
                :title="opt.title"
                :aria-label="opt.title"
                :aria-pressed="currentTheme === opt.value"
                @click="setTheme(opt.value)"
              >
                <el-icon><component :is="opt.icon" /></el-icon>
              </button>
          </div>
          <div class="status-container" v-if="dataDate || dbDate">
              <div class="status-text" v-if="dataDate">估值更新 {{ dataDate }}</div>
              <div class="status-text" v-if="dbDate">行情入库 {{ dbDate }}</div>
          </div>
      </div>

    </el-menu>

    <el-dialog
      v-model="sponsorDialogVisible"
      title="赞助支持 InvestPro"
      width="420px"
      append-to-body
      destroy-on-close
    >
      <p class="sponsor-intro">
        InvestPro 是完全免费开源的本地投资分析与账单管理工具。如果它对你的个人研究有帮助，欢迎自愿请作者喝杯咖啡，支持项目持续维护。
      </p>
      <div class="sponsor-single">
        <div class="sponsor-card">
          <div class="sponsor-card-title is-wechat">微信赞赏码</div>
          <img
            v-if="!wechatQrMissing"
            src="/sponsor/wechat.png"
            alt="Invest.Pro赞赏码"
            class="sponsor-qr-img"
            @error="wechatQrMissing = true"
          />
          <div v-else class="sponsor-qr-placeholder">
            尚未配置二维码<br />
            <code>public/sponsor/wechat.png</code>
          </div>
        </div>
      </div>
      <div class="sponsor-disclaimer">
        <strong>免责与合规声明：</strong>本工具仅供个人账单管理与公开市场数据分析研究，不构成任何证券投资建议。赞助完全自愿、无任何对价，不附带功能解锁特权或任何形式的投资咨询服务。
      </div>
    </el-dialog>

    <el-dialog
      v-model="tutorialDialogVisible"
      title="系统教程"
      width="420px"
      append-to-body
      destroy-on-close
    >
      <p class="tutorial-intro">
        微信扫码关注公众号「小散翻倍之路」直达公众号主页，获取最新使用说明与功能更新；也可直接点击下方按钮在浏览器中阅读完整系统教程合集。
      </p>
      <div class="sponsor-single">
        <div class="sponsor-card">
          <div class="sponsor-card-title is-wechat">微信公众号 · 小散翻倍之路</div>
          <img
            v-if="!tutorialQrMissing"
            src="/tutorial/wechat-official.jpg"
            alt="小散翻倍之路微信公众号二维码"
            class="sponsor-qr-img"
            @error="tutorialQrMissing = true"
          />
          <div v-else class="sponsor-qr-placeholder">
            尚未配置二维码<br />
            <code>public/tutorial/wechat-official.jpg</code>
          </div>
        </div>
      </div>
      <div class="tutorial-actions">
        <a
          class="tutorial-album-btn"
          :href="TUTORIAL_ALBUM_URL"
          target="_blank"
          rel="noopener noreferrer"
        >
          打开微信教程文章合集 ↗
        </a>
      </div>
    </el-dialog>

    <el-dialog
      v-model="updateDialogVisible"
      title="版本与更新"
      width="460px"
      append-to-body
      @close="stopInstallPolling"
    >
      <div class="update-dialog-body">
        <div class="update-meta-grid">
          <div class="update-meta-item">
            <span class="update-meta-label">当前版本</span>
            <span class="update-meta-value">v{{ appVersion }}</span>
          </div>
          <div v-if="updateInfo?.latest_version" class="update-meta-item">
            <span class="update-meta-label">最新版本</span>
            <span class="update-meta-value" :class="{ 'is-highlight': updateInfo.has_update }">
              v{{ updateInfo.latest_version }}
            </span>
          </div>
          <div v-if="updateInfo?.source_label" class="update-meta-item">
            <span class="update-meta-label">更新源</span>
            <span class="update-source-badge">{{ updateInfo.source_label }}</span>
          </div>
          <div v-if="formattedPublishedAt" class="update-meta-item">
            <span class="update-meta-label">发布时间</span>
            <span class="update-meta-value">{{ formattedPublishedAt }}</span>
          </div>
        </div>

        <div v-if="updateChecking" class="update-state-box">正在检查更新...</div>

        <div v-else-if="updateError" class="update-state-box is-error">
          <div class="update-error-text">{{ updateError }}</div>
          <div class="update-actions">
            <el-button size="small" @click="checkUpdate(true)">重试</el-button>
            <a
              class="update-link-btn"
              :href="safeReleaseUrl"
              target="_blank"
              rel="noopener noreferrer"
            >打开下载页</a>
          </div>
        </div>

        <template v-else-if="updateInfo">
          <div v-if="updateInfo.has_update" class="update-notes-block">
            <div class="update-notes-title">更新说明</div>
            <pre class="update-notes-content">{{ updateInfo.notes || '暂无更新说明' }}</pre>
          </div>

          <div v-else class="update-state-box is-latest">
            <span>当前已是最新版本</span>
          </div>

          <div v-if="showProgressArea" class="update-progress-box">
            <el-progress
              :percentage="progressPercent"
              :status="progressStatus"
              :stroke-width="10"
            />
            <div class="update-progress-text">{{ installStatusMessage }}</div>
          </div>

          <div v-if="installStatus?.state === 'error' && installStatus.error" class="update-error-text">
            {{ installStatus.error }}
          </div>

          <div class="update-actions">
            <el-button
              v-if="updateInfo.has_update && updateInfo.can_auto_upgrade"
              type="primary"
              :loading="isInstalling"
              :disabled="isInstalling"
              @click="startAutoUpgrade"
            >
              {{ upgradeButtonLabel }}
            </el-button>
            <el-button
              v-if="!updateInfo.has_update"
              size="small"
              :loading="updateChecking"
              @click="checkUpdate(true)"
            >
              重新检查
            </el-button>
            <a
              class="update-link-btn"
              :href="safeReleaseUrl"
              target="_blank"
              rel="noopener noreferrer"
            >打开下载页</a>
          </div>
        </template>
      </div>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch, onMounted, onUnmounted } from 'vue'
import { useRoute } from 'vue-router'
import { DataLine, DataAnalysis, PieChart, TrendCharts, Wallet, Setting, User, Box, Tools, Aim, Money, Upload, Grid, Histogram, Star, FolderOpened, Sunny, Moon, Monitor, Reading } from '@element-plus/icons-vue'
import api from '../api'
import { settingsService } from '../services/settings'

type ThemeMode = 'light' | 'dark' | 'system'

const themeOptions: Array<{ value: ThemeMode; label: string; title: string; icon: any }> = [
  { value: 'light', label: '浅色', title: '浅色主题', icon: Sunny },
  { value: 'dark', label: '深色', title: '深色主题', icon: Moon },
  { value: 'system', label: '自动', title: '跟随系统主题', icon: Monitor },
]

const route = useRoute()
const activePath = computed(() => {
  if (route.path.startsWith('/system-settings/')) return '/system-settings'
  return route.path
})

const dataDate = ref('')
const dbDate = ref('')
const currentTheme = ref<ThemeMode>((localStorage.getItem('invest-theme') as ThemeMode) || 'light')
const sponsorDialogVisible = ref(false)
const wechatQrMissing = ref(false)
const tutorialDialogVisible = ref(false)
const tutorialQrMissing = ref(false)
const TUTORIAL_ALBUM_URL = 'https://mp.weixin.qq.com/mp/appmsgalbum?__biz=Mzg3OTA3NzU5MA%3D%3D&action=getalbum&album_id=4830155326333239297&scene=305#wechat_redirect'

interface UpdateCheckInfo {
  current_version?: string
  latest_version?: string | null
  has_update?: boolean
  can_auto_upgrade?: boolean
  desktop_mode?: boolean
  platform?: string
  source?: string | null
  source_label?: string | null
  published_at?: string | null
  notes?: string
  release_url?: string | null
  fallback_url?: string | null
  asset_name?: string | null
  asset_size?: number | null
  asset_sha256?: string | null
  checked_at?: string | null
  error?: string | null
}

interface UpdateInstallStatus {
  state: 'idle' | 'downloading' | 'verifying' | 'installing' | 'ready_to_install' | 'error'
  version?: string | null
  asset_name?: string | null
  active_source?: string | null
  active_source_label?: string | null
  downloaded_bytes?: number
  total_bytes?: number
  percent?: number
  message?: string
  error?: string | null
}

const DEFAULT_RELEASES_URL = 'https://cnb.cool/ds_investpro/InvestPro/-/releases'
const appVersion = ref('1.0.9')
const desktopMode = ref(false)
const updateDialogVisible = ref(false)
const updateChecking = ref(false)
const updateError = ref('')
const updateInfo = ref<UpdateCheckInfo | null>(null)
const installStatus = ref<UpdateInstallStatus | null>(null)
const sawInstallingState = ref(false)
let installPollTimer: ReturnType<typeof setInterval> | null = null

const sanitizeHttpsUrl = (raw?: string | null): string => {
  if (!raw || typeof raw !== 'string') return DEFAULT_RELEASES_URL
  try {
    const parsed = new URL(raw)
    if (parsed.protocol === 'https:') {
      return parsed.toString()
    }
  } catch {
    // ignore invalid URL
  }
  return DEFAULT_RELEASES_URL
}

const safeReleaseUrl = computed(() =>
  sanitizeHttpsUrl(updateInfo.value?.release_url || updateInfo.value?.fallback_url)
)

const formattedPublishedAt = computed(() => {
  const raw = updateInfo.value?.published_at
  if (!raw) return ''
  return String(raw).slice(0, 10)
})

const upgradeButtonLabel = computed(() => {
  if (installStatus.value?.state === 'error') return '重试升级'
  return updateInfo.value?.platform === 'win64' ? '立即下载并升级' : '下载安装包 (.dmg)'
})

const isInstalling = computed(() => {
  const st = installStatus.value?.state
  return st === 'downloading' || st === 'verifying' || st === 'installing'
})

const showProgressArea = computed(() => {
  const st = installStatus.value?.state
  return st === 'downloading' || st === 'verifying' || st === 'installing' || st === 'ready_to_install'
})

const progressPercent = computed(() => {
  const p = Number(installStatus.value?.percent ?? 0)
  if (!Number.isFinite(p)) return 0
  return Math.max(0, Math.min(100, Math.round(p)))
})

const progressStatus = computed(() => {
  const st = installStatus.value?.state
  if (st === 'ready_to_install' || st === 'installing') return 'success'
  return undefined
})

const installStatusMessage = computed(() => {
  const st = installStatus.value?.state
  if (sawInstallingState.value || st === 'installing') {
    return '安装程序已启动，InvestPro 正在重启，完成后请刷新页面'
  }
  if (st === 'ready_to_install') {
    return installStatus.value?.message || '安装包已打开，请将 InvestPro.app 拖入「应用程序」文件夹后重新启动'
  }
  if (st === 'verifying') {
    return installStatus.value?.message || '正在校验安装包完整性 (SHA-256)...'
  }
  if (st === 'downloading') {
    const src = installStatus.value?.active_source_label
    const prefix = src ? `正在从 ${src} 下载` : '正在下载安装包'
    return `${prefix}（${progressPercent.value}%）`
  }
  return installStatus.value?.message || ''
})

const stopInstallPolling = () => {
  if (installPollTimer !== null) {
    clearInterval(installPollTimer)
    installPollTimer = null
  }
}

const pollInstallStatus = async () => {
  try {
    const res = await api.get('/api/system/update/status', { silentErrorToast: true } as any)
    const data = res?.data as UpdateInstallStatus | undefined
    if (!data || !data.state) return
    installStatus.value = data
    if (data.state === 'installing') {
      sawInstallingState.value = true
    } else if (data.state === 'ready_to_install' || data.state === 'error' || data.state === 'idle') {
      sawInstallingState.value = false
      stopInstallPolling()
    }
  } catch {
    if (sawInstallingState.value) {
      installStatus.value = {
        ...(installStatus.value || { state: 'installing' }),
        state: 'installing',
        percent: 100,
        message: '安装程序已启动，InvestPro 正在重启，完成后请刷新页面',
        error: null,
      }
      stopInstallPolling()
    } else {
      installStatus.value = {
        ...(installStatus.value || { state: 'error' }),
        state: 'error',
        error: '更新状态轮询连接中断，请检查本地服务后重试',
        message: '',
      }
      stopInstallPolling()
    }
  }
}

const startInstallPolling = () => {
  stopInstallPolling()
  installPollTimer = setInterval(() => {
    void pollInstallStatus()
  }, 500)
}

const checkUpdate = async (force = false) => {
  if (updateChecking.value && !force) return
  updateChecking.value = true
  updateError.value = ''
  try {
    const res = await api.get('/api/system/update/check', {
      params: { force },
      silentErrorToast: true,
    } as any)
    const data = res?.data as UpdateCheckInfo | undefined
    if (!data) {
      updateError.value = '检查更新失败，请稍后重试'
      return
    }
    updateInfo.value = data
    if (data.current_version) appVersion.value = data.current_version
    if (typeof data.desktop_mode === 'boolean') desktopMode.value = data.desktop_mode
    if (data.error) {
      updateError.value = data.error
    }
  } catch (err: any) {
    if (updateDialogVisible.value) {
      updateError.value = err?.response?.data?.detail || '无法连接更新服务器，请稍后重试'
    }
  } finally {
    updateChecking.value = false
  }
}

const syncUpdateDialogOnOpen = async () => {
  try {
    const res = await api.get('/api/system/update/status', { silentErrorToast: true } as any)
    const data = res?.data as UpdateInstallStatus | undefined
    if (data?.state) {
      installStatus.value = data
      sawInstallingState.value = data.state === 'installing'
      if (data.state === 'downloading' || data.state === 'verifying' || data.state === 'installing') {
        if (updateDialogVisible.value) {
          startInstallPolling()
        }
        return
      }
      stopInstallPolling()
    }
  } catch {
    if (sawInstallingState.value) {
      installStatus.value = {
        ...(installStatus.value || { state: 'installing' }),
        state: 'installing',
        percent: 100,
        message: '安装程序已启动，InvestPro 正在重启，完成后请刷新页面',
        error: null,
      }
      stopInstallPolling()
      return
    }
    if (installStatus.value?.state === 'downloading' || installStatus.value?.state === 'verifying') {
      installStatus.value = {
        state: 'error',
        error: '无法获取当前更新状态，请检查本地服务后重试',
        message: '',
      }
      stopInstallPolling()
    }
  }
  await checkUpdate(true)
}

const openUpdateDialog = () => {
  updateDialogVisible.value = true
  void syncUpdateDialogOnOpen()
}

const startAutoUpgrade = async () => {
  sawInstallingState.value = false
  try {
    const res = await api.post('/api/system/update/install', {}, { silentErrorToast: true } as any)
    const data = res?.data as UpdateInstallStatus | undefined
    if (data?.state) {
      installStatus.value = data
      if (data.state === 'installing') {
        sawInstallingState.value = true
        startInstallPolling()
      } else if (data.state === 'downloading' || data.state === 'verifying') {
        startInstallPolling()
      }
    } else {
      startInstallPolling()
    }
  } catch (err: any) {
    const msg = err?.response?.data?.detail || err?.message || '启动更新失败，请稍后重试'
    installStatus.value = {
      state: 'error',
      error: msg,
    }
  }
}

watch(updateDialogVisible, (visible) => {
  if (!visible) {
    stopInstallPolling()
  }
})

const openSponsorDialog = () => {
  wechatQrMissing.value = false
  sponsorDialogVisible.value = true
}

const openTutorialDialog = () => {
  tutorialQrMissing.value = false
  tutorialDialogVisible.value = true
}
let mediaQuery: MediaQueryList | null = null

const applyThemeDom = (mode: ThemeMode) => {
  const html = document.documentElement
  let resolved: 'light' | 'dark' = mode === 'system'
    ? (window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light')
    : mode
  html.setAttribute('data-theme', resolved)
  if (resolved === 'dark') html.classList.add('dark')
  else html.classList.remove('dark')
}

const handleSystemThemeChange = () => {
  if (currentTheme.value === 'system') {
    applyThemeDom('system')
  }
}

const setTheme = (mode: ThemeMode) => {
  currentTheme.value = mode
  localStorage.setItem('invest-theme', mode)
  applyThemeDom(mode)
  settingsService.update('theme', mode).catch(() => {})
}

const checkStatus = async () => {
    try {
        const res = await api.get('/api/system/status')
        if (res.data.data_date) dataDate.value = res.data.data_date
        if (res.data.db_date) dbDate.value = res.data.db_date
        if (res.data.app_version) appVersion.value = res.data.app_version
        if (typeof res.data.desktop_mode === 'boolean') desktopMode.value = res.data.desktop_mode
    } catch (e) {
        // ignore
    }
    void checkUpdate(false)
}

onMounted(() => {
    checkStatus()
    applyThemeDom(currentTheme.value)
    if (typeof window !== 'undefined' && window.matchMedia) {
      mediaQuery = window.matchMedia('(prefers-color-scheme: dark)')
      mediaQuery.addEventListener?.('change', handleSystemThemeChange)
    }
})

onUnmounted(() => {
    stopInstallPolling()
    mediaQuery?.removeEventListener?.('change', handleSystemThemeChange)
})
</script>

<style scoped>
.sidebar {
    height: 100%;
    display: flex;
    flex-direction: column;
    overflow-y: auto;
}

/* ── Brand ── */
.brand-area {
    display: flex;
    align-items: center;
    gap: 12px;
    padding: 20px 20px 12px;
}

/* Brand icon */
.brand-icon {
    width: 36px;
    height: 36px;
    border-radius: 9px;
    background: transparent;
    border: none;
    overflow: hidden;
    display: flex;
    align-items: center;
    justify-content: center;
    flex-shrink: 0;
}

.brand-icon-img {
    width: 100%;
    height: 100%;
    display: block;
    object-fit: cover;
}

.brand-text {
    display: flex;
    flex-direction: column;
}

.brand-name {
    font-size: 16px;
    font-weight: 600;
    letter-spacing: -0.02em;
    color: var(--text-color);
}

.brand-sub {
    font-size: 11px;
    color: var(--text-secondary);
    opacity: 0.7;
}

/* ── Menu ── */
.custom-menu {
    border-right: none;
    flex: 1;
    padding-top: 4px;
}

.menu-group-title {
    padding: 18px 24px 8px;
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 0.08em;
    color: var(--text-muted);
    text-transform: uppercase;
    display: flex;
    align-items: center;
    gap: 6px;
}

.group-dot {
    width: 5px;
    height: 5px;
    border-radius: 50%;
    display: inline-block;
}

/* Sidebar action area blends with sidebar surface */
.sidebar-action {
    padding: 12px 14px 16px;
    margin-top: auto;
    border-top: 1px solid var(--border-color);
    background: transparent;
}

.theme-switcher {
    display: flex;
    align-items: center;
    justify-content: flex-start;
    gap: 8px;
}
.theme-icon-btn {
    width: 34px;
    height: 34px;
    padding: 0;
    border: 0;
    border-radius: 10px;
    background: transparent;
    color: var(--text-secondary);
    display: inline-flex;
    align-items: center;
    justify-content: center;
    cursor: pointer;
    transition: background-color 0.2s ease, color 0.2s ease;
}
.theme-icon-btn:hover {
    background-color: var(--menu-hover-bg);
    color: var(--text-color);
}
.theme-icon-btn.active {
    background: var(--menu-active-bg);
    color: var(--menu-active-text);
}
.theme-icon-btn :deep(.el-icon) {
    font-size: 17px;
    margin-right: 0;
}

.status-container {
    margin-top: 10px;
    padding: 0 4px;
    display: flex;
    flex-direction: column;
    gap: 4px;
}

.status-text {
    font-size: 11px;
    color: var(--text-secondary);
    opacity: 0.7;
}

.etl-progress {
    color: var(--primary-color);
    opacity: 1;
    font-weight: 500;
}

/* ── Menu Items ── */
:deep(.el-menu-item) {
    height: 42px;
    line-height: 42px;
    margin: 2px 10px;
    border-radius: 10px;
    color: var(--text-secondary) !important;
    font-size: 14px;
    font-weight: 450;
    transition: all 0.2s ease;
    position: relative;
}

.menu-badge {
    margin-left: auto;
    min-width: 18px;
    height: 18px;
    padding: 0 6px;
    border-radius: 999px;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    background: #ef4444;
    color: #fff;
    font-size: 11px;
    font-weight: 700;
    line-height: 1;
    box-shadow: 0 4px 10px rgba(239, 68, 68, 0.28);
}

/* Active item: macOS Tahoe Liquid Glass — blue tinted pill, blue text, NO dark bg, NO left border */
:deep(.el-menu-item.is-active) {
    background: var(--menu-active-bg) !important;
    color: var(--menu-active-text) !important;
    font-weight: 600;
}

:deep(.el-menu-item.is-active .el-icon) {
    color: var(--menu-active-text) !important;
}

:deep(.el-menu-item:hover) {
    background-color: var(--menu-hover-bg) !important;
    color: var(--text-color) !important;
}

:deep(.el-icon) {
    font-size: 17px;
    margin-right: 10px;
}

:deep(.el-sub-menu__title) {
    height: 42px;
    line-height: 42px;
    margin: 2px 10px;
    border-radius: 10px;
    color: var(--text-secondary) !important;
    font-size: 14px;
    font-weight: 450;
    transition: all 0.2s ease;
}

:deep(.el-sub-menu__title:hover) {
    background-color: var(--menu-hover-bg) !important;
    color: var(--text-color) !important;
}

:deep(.el-sub-menu .el-menu-item) {
    padding-left: 40px !important;
    height: 38px;
    line-height: 38px;
}

:deep(.el-sub-menu.is-active > .el-sub-menu__title) {
    color: var(--menu-active-text) !important;
    font-weight: 600;
}

/* ── Redesigned Sub-menu Chevron (SF Symbols / Lucide style) ── */
:deep(.el-sub-menu__title .el-sub-menu__icon-arrow) {
    right: 12px;
    width: 14px;
    height: 14px;
    margin-top: -7px;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    color: var(--text-muted);
    opacity: 0.65;
    transform: rotate(0deg);
    transition: transform 0.22s cubic-bezier(0.2, 0.8, 0.2, 1), opacity 0.15s ease, color 0.15s ease;
}

:deep(.el-sub-menu__title .el-sub-menu__icon-arrow svg) {
    display: none;
}

:deep(.el-sub-menu__title .el-sub-menu__icon-arrow::before) {
    content: '';
    width: 13px;
    height: 13px;
    background-color: currentColor;
    -webkit-mask-image: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='black' stroke-width='2.1' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='m9 18 6-6-6-6'/%3E%3C/svg%3E");
    mask-image: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='black' stroke-width='2.1' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='m9 18 6-6-6-6'/%3E%3C/svg%3E");
    -webkit-mask-repeat: no-repeat;
    mask-repeat: no-repeat;
    -webkit-mask-position: center;
    mask-position: center;
    -webkit-mask-size: contain;
    mask-size: contain;
}

:deep(.el-sub-menu__title:hover .el-sub-menu__icon-arrow) {
    color: var(--text-color);
    opacity: 0.95;
}

:deep(.el-sub-menu.is-opened > .el-sub-menu__title .el-sub-menu__icon-arrow) {
    transform: rotate(90deg);
    color: var(--text-secondary);
    opacity: 0.9;
}

:deep(.el-sub-menu.is-active > .el-sub-menu__title .el-sub-menu__icon-arrow) {
    color: var(--menu-active-text);
    opacity: 0.95;
}

.sponsor-entry-btn {
    width: 100%;
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 6px;
    padding: 6px 10px;
    margin-bottom: 8px;
    border-radius: 8px;
    border: 1px solid var(--border-color);
    background: transparent;
    color: var(--text-secondary);
    font-size: 12.5px;
    cursor: pointer;
    transition: all 0.2s ease;
}

.sponsor-entry-btn:hover {
    color: var(--text-color);
    border-color: var(--primary-color);
    background: var(--primary-glow);
}

.sponsor-heart {
    color: #ef4444;
    font-size: 13px;
}

.tutorial-entry-btn {
    width: 100%;
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 6px;
    padding: 6px 10px;
    margin-bottom: 8px;
    border-radius: 8px;
    border: 1px solid var(--border-color);
    background: transparent;
    color: var(--text-secondary);
    font-size: 12.5px;
    cursor: pointer;
    transition: all 0.2s ease;
}

.tutorial-entry-btn:hover {
    color: var(--text-color);
    border-color: var(--primary-color);
    background: var(--primary-glow);
}

.tutorial-icon {
    font-size: 14px !important;
    margin-right: 0 !important;
    color: var(--primary-color);
}

.tutorial-intro {
    margin: 0 0 16px;
    font-size: 13px;
    line-height: 1.65;
    color: var(--text-secondary);
}

.tutorial-actions {
    display: flex;
    justify-content: center;
}

.tutorial-album-btn {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 6px;
    width: 100%;
    padding: 9px 14px;
    border-radius: 8px;
    background: var(--primary-color);
    color: #fff;
    font-size: 13px;
    font-weight: 500;
    text-decoration: none;
    transition: opacity 0.2s ease, transform 0.15s ease;
}

.tutorial-album-btn:hover {
    opacity: 0.92;
}

.sponsor-intro {
    margin: 0 0 16px;
    font-size: 13px;
    line-height: 1.65;
    color: var(--text-secondary);
}

.sponsor-single {
    display: flex;
    justify-content: center;
    margin-bottom: 16px;
}

.sponsor-card {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 10px;
    padding: 16px 24px;
    border-radius: 10px;
    border: 1px solid var(--border-color);
    background: rgba(128, 128, 128, 0.04);
}

.sponsor-card-title {
    font-size: 13px;
    font-weight: 600;
}

.sponsor-card-title.is-wechat {
    color: #16a34a;
}

.sponsor-card-caption {
    font-size: 13px;
    font-weight: 500;
    color: var(--text-color);
}

.sponsor-qr-img {
    width: 260px;
    height: 260px;
    object-fit: contain;
    border-radius: 10px;
    background: #fff;
}

.sponsor-qr-placeholder {
    width: 260px;
    height: 260px;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    text-align: center;
    border-radius: 8px;
    border: 1px dashed var(--border-color);
    font-size: 12px;
    line-height: 1.6;
    color: var(--text-secondary);
    padding: 12px;
}

.sponsor-disclaimer {
    padding: 10px 12px;
    border-radius: 8px;
    background: rgba(217, 119, 6, 0.08);
    border: 1px solid rgba(217, 119, 6, 0.25);
    font-size: 12px;
    line-height: 1.6;
    color: var(--text-secondary);
}

.version-entry-btn {
    width: 100%;
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 5px;
    padding: 4px 6px;
    white-space: nowrap;
    margin-bottom: 8px;
    border-radius: 8px;
    border: 1px solid transparent;
    background: transparent;
    color: var(--text-muted);
    font-size: 11.5px;
    cursor: pointer;
    transition: all 0.2s ease;
}

.version-entry-btn:hover {
    color: var(--text-color);
    border-color: var(--border-color);
    background: var(--menu-hover-bg);
}

.version-text {
    font-variant-numeric: tabular-nums;
}

.version-update-dot {
    width: 6px;
    height: 6px;
    border-radius: 50%;
    background: #ef4444;
    flex-shrink: 0;
}

.version-update-badge {
    padding: 1px 6px;
    border-radius: 999px;
    background: rgba(239, 68, 68, 0.14);
    color: #ef4444;
    font-size: 10.5px;
    font-weight: 600;
    line-height: 1.4;
    flex-shrink: 0;
}

.update-dialog-body {
    display: flex;
    flex-direction: column;
    gap: 14px;
}

.update-meta-grid {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 10px 14px;
    padding: 12px;
    border-radius: 10px;
    border: 1px solid var(--border-color);
    background: rgba(128, 128, 128, 0.04);
}

.update-meta-item {
    display: flex;
    flex-direction: column;
    gap: 2px;
}

.update-meta-label {
    font-size: 11.5px;
    color: var(--text-secondary);
}

.update-meta-value {
    font-size: 13.5px;
    font-weight: 600;
    color: var(--text-color);
    font-variant-numeric: tabular-nums;
}

.update-meta-value.is-highlight {
    color: var(--primary-color);
}

.update-source-badge {
    align-self: flex-start;
    padding: 2px 8px;
    border-radius: 999px;
    font-size: 11.5px;
    font-weight: 500;
    background: var(--primary-glow);
    color: var(--primary-color);
}

.update-notes-block {
    display: flex;
    flex-direction: column;
    gap: 6px;
}

.update-notes-title {
    font-size: 12.5px;
    font-weight: 600;
    color: var(--text-color);
}

.update-notes-content {
    margin: 0;
    padding: 10px 12px;
    max-height: 220px;
    overflow-y: auto;
    border-radius: 8px;
    border: 1px solid var(--border-color);
    background: rgba(128, 128, 128, 0.04);
    color: var(--text-secondary);
    font-family: inherit;
    font-size: 12.5px;
    line-height: 1.6;
    white-space: pre-wrap;
    word-break: break-word;
}

.update-state-box {
    padding: 12px;
    border-radius: 8px;
    border: 1px solid var(--border-color);
    font-size: 13px;
    color: var(--text-secondary);
    display: flex;
    flex-direction: column;
    gap: 10px;
}

.update-state-box.is-latest {
    color: #16a34a;
    border-color: rgba(22, 163, 74, 0.25);
    background: rgba(22, 163, 74, 0.06);
}

.update-state-box.is-error {
    border-color: rgba(239, 68, 68, 0.28);
    background: rgba(239, 68, 68, 0.05);
}

.update-error-text {
    font-size: 12.5px;
    color: #ef4444;
    line-height: 1.5;
}

.update-progress-box {
    display: flex;
    flex-direction: column;
    gap: 6px;
}

.update-progress-text {
    font-size: 12px;
    color: var(--text-secondary);
}

.update-actions {
    display: flex;
    align-items: center;
    gap: 12px;
    flex-wrap: wrap;
}

.update-link-btn {
    font-size: 12.5px;
    color: var(--primary-color);
    text-decoration: none;
}

.update-link-btn:hover {
    text-decoration: underline;
}
</style>
