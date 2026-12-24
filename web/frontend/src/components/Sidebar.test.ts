import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { defineComponent } from 'vue'
import Sidebar from './Sidebar.vue'

const mocks = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  updateSetting: vi.fn().mockResolvedValue({}),
}))

vi.mock('vue-router', () => ({
  useRoute: () => ({ path: '/market-overview' }),
}))

vi.mock('../api', () => ({
  default: {
    get: mocks.get,
    post: mocks.post,
  },
}))

vi.mock('../services/settings', () => ({
  settingsService: {
    update: mocks.updateSetting,
  },
}))

const ElDialogStub = defineComponent({
  name: 'ElDialog',
  props: {
    modelValue: Boolean,
    title: String,
  },
  emits: ['update:modelValue', 'close'],
  template: `
    <div v-if="modelValue" class="el-dialog-stub" :data-title="title">
      <slot />
    </div>
  `,
})

const ElProgressStub = defineComponent({
  name: 'ElProgress',
  props: {
    percentage: Number,
    status: String,
  },
  template: `<div class="el-progress-stub" :data-percentage="percentage" :data-status="status">{{ percentage }}%</div>`,
})

const ElButtonStub = defineComponent({
  name: 'ElButton',
  props: {
    loading: Boolean,
    disabled: Boolean,
    type: String,
    size: String,
  },
  emits: ['click'],
  template: `<button type="button" class="el-button-stub" :disabled="disabled" @click="$emit('click')"><slot /></button>`,
})

function mountSidebar() {
  return mount(Sidebar, {
    global: {
      stubs: {
        'el-menu': { template: '<div class="el-menu-stub"><slot /></div>' },
        'el-sub-menu': { template: '<div class="el-sub-menu-stub"><slot name="title" /><slot /></div>' },
        'el-menu-item': { template: '<div class="el-menu-item-stub"><slot /></div>' },
        'el-icon': { template: '<i class="el-icon-stub"><slot /></i>' },
        'el-dialog': ElDialogStub,
        'el-progress': ElProgressStub,
        'el-button': ElButtonStub,
      },
    },
  })
}

describe('Sidebar version entry & auto-updater dialog', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    vi.useFakeTimers()
    localStorage.clear()
  })

  afterEach(() => {
    vi.clearAllTimers()
    vi.useRealTimers()
  })

  it('renders clickable version button directly below sponsor button with 系统版本 v1.0.6', async () => {
    mocks.get.mockImplementation((url: string) => {
      if (url === '/api/system/status') {
        return Promise.resolve({
          data: { data_date: '2026-12-22', db_date: '2026-12-22', app_version: '1.0.6', desktop_mode: false },
        })
      }
      if (url === '/api/system/update/check') {
        return Promise.resolve({
          data: { current_version: '1.0.6', latest_version: '1.0.6', has_update: false, can_auto_upgrade: false },
        })
      }
      return Promise.resolve({ data: {} })
    })

    const wrapper = mountSidebar()
    await flushPromises()

    const sponsorBtn = wrapper.find('.sponsor-entry-btn')
    const versionBtn = wrapper.find('.version-entry-btn')
    expect(sponsorBtn.exists()).toBe(true)
    expect(versionBtn.exists()).toBe(true)
    expect(versionBtn.text()).toContain('系统版本 v1.0.6')
    expect(sponsorBtn.element.nextElementSibling).toBe(versionBtn.element)
    expect(wrapper.find('.version-update-dot').exists()).toBe(false)

    const tutorialBtn = wrapper.find('.tutorial-entry-btn')
    expect(tutorialBtn.exists()).toBe(true)
    expect(tutorialBtn.text()).toContain('系统教程')
    expect(versionBtn.element.nextElementSibling).toBe(tutorialBtn.element)
    wrapper.unmount()
  })

  it('opens tutorial dialog with WeChat official QR code and album link', async () => {
    mocks.get.mockImplementation((url: string) => {
      if (url === '/api/system/status') {
        return Promise.resolve({ data: { app_version: '1.0.6', desktop_mode: false } })
      }
      if (url === '/api/system/update/check') {
        return Promise.resolve({
          data: { current_version: '1.0.6', latest_version: '1.0.6', has_update: false, can_auto_upgrade: false },
        })
      }
      return Promise.resolve({ data: {} })
    })

    const wrapper = mountSidebar()
    await flushPromises()

    await wrapper.find('.tutorial-entry-btn').trigger('click')
    await flushPromises()

    const dialog = wrapper.find('.el-dialog-stub[data-title="系统教程"]')
    expect(dialog.exists()).toBe(true)
    expect(dialog.text()).toContain('小散翻倍之路')

    const qrImg = dialog.find('img.sponsor-qr-img')
    expect(qrImg.exists()).toBe(true)
    expect(qrImg.attributes('src')).toBe('/tutorial/wechat-official.jpg')

    const albumLink = dialog.find('a.tutorial-album-btn')
    expect(albumLink.exists()).toBe(true)
    expect(albumLink.attributes('href')).toBe(
      'https://mp.weixin.qq.com/mp/appmsgalbum?__biz=Mzg3OTA3NzU5MA%3D%3D&action=getalbum&album_id=4830155326333239297&scene=305#wechat_redirect',
    )
    expect(albumLink.attributes('target')).toBe('_blank')
    expect(albumLink.attributes('rel')).toBe('noopener noreferrer')
    wrapper.unmount()
  })

  it('shows update dot/pill, forces check on click, and escapes HTML in release notes', async () => {
    const xssPayload = 'Notes <script>window.__xss = 1</script><img src=x onerror="window.__xss=2">'
    mocks.get.mockImplementation((url: string) => {
      if (url === '/api/system/status') {
        return Promise.resolve({ data: { app_version: '1.0.4', desktop_mode: false } })
      }
      if (url === '/api/system/update/check') {
        return Promise.resolve({
          data: {
            current_version: '1.0.4',
            latest_version: '1.0.5',
            has_update: true,
            can_auto_upgrade: false,
            desktop_mode: false,
            platform: 'linux',
            source: 'cnb',
            source_label: 'CNB 国内高速',
            published_at: '2026-12-23T04:00:00Z',
            notes: xssPayload,
            release_url: 'javascript:alert(1)',
            fallback_url: 'https://cnb.cool/ds_investpro/InvestPro/-/releases',
          },
        })
      }
      return Promise.resolve({ data: {} })
    })

    const wrapper = mountSidebar()
    await flushPromises()

    expect(wrapper.find('.version-update-dot').exists()).toBe(true)
    expect(wrapper.find('.version-update-badge').text()).toBe('可升级')

    await wrapper.find('.version-entry-btn').trigger('click')
    await flushPromises()

    expect(mocks.get).toHaveBeenCalledWith(
      '/api/system/update/check',
      expect.objectContaining({ params: { force: true } }),
    )

    const dialog = wrapper.find('.el-dialog-stub[data-title="版本与更新"]')
    expect(dialog.exists()).toBe(true)
    expect(dialog.text()).toContain('CNB 国内高速')
    expect(dialog.find('.update-notes-content').text()).toContain('<script>window.__xss = 1</script>')
    expect(dialog.find('.update-notes-content script').exists()).toBe(false)
    expect(dialog.find('.update-notes-content img').exists()).toBe(false)

    // Non-desktop mode hides auto-upgrade button and sanitizes non-https release URL
    expect(dialog.text()).not.toContain('立即下载并升级')
    const link = dialog.find('a.update-link-btn')
    expect(link.attributes('href')).toBe('https://cnb.cool/ds_investpro/InvestPro/-/releases')
    expect(link.attributes('rel')).toBe('noopener noreferrer')
    wrapper.unmount()
  })

  it('starts auto-upgrade in desktop mode, polls progress, and handles disconnect after installing', async () => {
    let statusCalls = 0
    mocks.get.mockImplementation((url: string) => {
      if (url === '/api/system/status') {
        return Promise.resolve({ data: { app_version: '1.0.4', desktop_mode: true, platform: 'win64' } })
      }
      if (url === '/api/system/update/check') {
        return Promise.resolve({
          data: {
            current_version: '1.0.4',
            latest_version: '1.0.5',
            has_update: true,
            can_auto_upgrade: true,
            desktop_mode: true,
            platform: 'win64',
            source: 'cnb',
            source_label: 'CNB 国内高速',
            notes: 'Bug fixes',
            release_url: 'https://cnb.cool/ds_investpro/InvestPro/-/releases/tag/v1.0.5',
          },
        })
      }
      if (url === '/api/system/update/status') {
        statusCalls += 1
        // First status call is syncUpdateDialogOnOpen probe (idle)
        if (statusCalls === 1) {
          return Promise.resolve({ data: { state: 'idle' } })
        }
        if (statusCalls === 2) {
          return Promise.resolve({
            data: {
              state: 'downloading',
              percent: 52,
              active_source_label: 'CNB 国内高速',
            },
          })
        }
        if (statusCalls === 3) {
          return Promise.resolve({
            data: {
              state: 'installing',
              percent: 100,
            },
          })
        }
        return Promise.reject(new Error('Network Error'))
      }
      return Promise.resolve({ data: {} })
    })
    mocks.post.mockResolvedValue({
      data: {
        state: 'downloading',
        percent: 5,
        active_source_label: 'CNB 国内高速',
      },
    })

    const wrapper = mountSidebar()
    await flushPromises()
    await wrapper.find('.version-entry-btn').trigger('click')
    await flushPromises()

    const dialog = wrapper.find('.el-dialog-stub[data-title="版本与更新"]')
    const upgradeBtn = dialog.findAll('button').find((b) => b.text().includes('立即下载并升级'))
    expect(upgradeBtn).toBeTruthy()
    await upgradeBtn!.trigger('click')
    await flushPromises()

    expect(mocks.post).toHaveBeenCalledWith(
      '/api/system/update/install',
      {},
      expect.objectContaining({ silentErrorToast: true }),
    )

    // Poll 1: 52% downloading
    await vi.advanceTimersByTimeAsync(500)
    await flushPromises()
    expect(dialog.find('.el-progress-stub').attributes('data-percentage')).toBe('52')
    expect(dialog.text()).toContain('52%')

    // Poll 2: observes installing state
    await vi.advanceTimersByTimeAsync(500)
    await flushPromises()
    expect(dialog.text()).toContain('安装程序已启动，InvestPro 正在重启，完成后请刷新页面')

    // Poll 3: expected disconnect after observing installing -> preserves restart message and stops polling
    await vi.advanceTimersByTimeAsync(500)
    await flushPromises()
    expect(dialog.text()).toContain('安装程序已启动，InvestPro 正在重启，完成后请刷新页面')
    expect(vi.getTimerCount()).toBe(0)

    wrapper.unmount()
  })

  it('resumes polling on dialog reopen during active download without calling checkUpdate(true)', async () => {
    let statusCalls = 0
    mocks.get.mockImplementation((url: string) => {
      if (url === '/api/system/status') {
        return Promise.resolve({ data: { app_version: '1.0.4', desktop_mode: true, platform: 'win64' } })
      }
      if (url === '/api/system/update/check') {
        return Promise.resolve({
          data: {
            current_version: '1.0.4',
            latest_version: '1.0.5',
            has_update: true,
            can_auto_upgrade: true,
            platform: 'win64',
            source_label: 'CNB 国内高速',
            notes: 'Update',
            release_url: 'https://cnb.cool/ds_investpro/InvestPro/-/releases/tag/v1.0.5',
          },
        })
      }
      if (url === '/api/system/update/status') {
        statusCalls += 1
        if (statusCalls === 1) return Promise.resolve({ data: { state: 'idle' } })
        if (statusCalls === 2) return Promise.resolve({ data: { state: 'downloading', percent: 35, active_source_label: 'CNB 国内高速' } })
        return Promise.resolve({ data: { state: 'downloading', percent: 72, active_source_label: 'CNB 国内高速' } })
      }
      return Promise.resolve({ data: {} })
    })
    mocks.post.mockResolvedValue({ data: { state: 'downloading', percent: 5 } })

    const wrapper = mountSidebar()
    await flushPromises()
    await wrapper.find('.version-entry-btn').trigger('click')
    await flushPromises()

    const dialog = wrapper.find('.el-dialog-stub[data-title="版本与更新"]')
    const upgradeBtn = dialog.findAll('button').find((b) => b.text().includes('立即下载并升级'))
    await upgradeBtn!.trigger('click')
    await flushPromises()
    expect(vi.getTimerCount()).toBe(1)

    // Close dialog -> polling stops
    const updateDialogComp = wrapper.findAllComponents(ElDialogStub).find((c) => c.props('title') === '版本与更新')!
    await updateDialogComp.vm.$emit('close')
    expect(vi.getTimerCount()).toBe(0)

    const checkCallsBeforeReopen = mocks.get.mock.calls.filter((c) => c[0] === '/api/system/update/check').length

    // Reopen dialog -> fetches status, resumes polling, does NOT call checkUpdate(true)
    await wrapper.find('.version-entry-btn').trigger('click')
    await flushPromises()
    expect(mocks.get.mock.calls.filter((c) => c[0] === '/api/system/update/check').length).toBe(checkCallsBeforeReopen)
    expect(vi.getTimerCount()).toBe(1)
    expect(dialog.find('.el-progress-stub').attributes('data-percentage')).toBe('35')

    await vi.advanceTimersByTimeAsync(500)
    await flushPromises()
    expect(dialog.find('.el-progress-stub').attributes('data-percentage')).toBe('72')

    wrapper.unmount()
  })

  it('shows error and retry button on disconnect during downloading before installing', async () => {
    let statusCalls = 0
    mocks.get.mockImplementation((url: string) => {
      if (url === '/api/system/status') {
        return Promise.resolve({ data: { app_version: '1.0.4', desktop_mode: true, platform: 'win64' } })
      }
      if (url === '/api/system/update/check') {
        return Promise.resolve({
          data: {
            current_version: '1.0.4',
            latest_version: '1.0.5',
            has_update: true,
            can_auto_upgrade: true,
            platform: 'win64',
            source_label: 'CNB 国内高速',
            notes: 'Update',
            release_url: 'https://cnb.cool/ds_investpro/InvestPro/-/releases/tag/v1.0.5',
          },
        })
      }
      if (url === '/api/system/update/status') {
        statusCalls += 1
        if (statusCalls === 1) return Promise.resolve({ data: { state: 'idle' } })
        return Promise.reject(new Error('Network Error'))
      }
      return Promise.resolve({ data: {} })
    })
    mocks.post.mockResolvedValue({ data: { state: 'downloading', percent: 20 } })

    const wrapper = mountSidebar()
    await flushPromises()
    await wrapper.find('.version-entry-btn').trigger('click')
    await flushPromises()

    const dialog = wrapper.find('.el-dialog-stub[data-title="版本与更新"]')
    await dialog.findAll('button').find((b) => b.text().includes('立即下载并升级'))!.trigger('click')
    await flushPromises()

    // Disconnect while still downloading (installing never observed)
    await vi.advanceTimersByTimeAsync(500)
    await flushPromises()

    expect(dialog.text()).not.toContain('安装程序已启动，InvestPro 正在重启')
    expect(dialog.text()).toContain('更新状态轮询连接中断')
    expect(vi.getTimerCount()).toBe(0)

    const retryBtn = dialog.findAll('button').find((b) => b.text().includes('重试升级'))
    expect(retryBtn).toBeTruthy()
    expect(retryBtn!.attributes('disabled')).toBeUndefined()

    await retryBtn!.trigger('click')
    await flushPromises()
    expect(mocks.post).toHaveBeenCalledTimes(2)
    expect(vi.getTimerCount()).toBe(1)

    wrapper.unmount()
  })

  it('applies terminal error status on dialog reopen after closing during download', async () => {
    let backendStatus: any = { state: 'idle' }
    mocks.get.mockImplementation((url: string) => {
      if (url === '/api/system/status') {
        return Promise.resolve({ data: { app_version: '1.0.4', desktop_mode: true, platform: 'win64' } })
      }
      if (url === '/api/system/update/check') {
        return Promise.resolve({
          data: {
            current_version: '1.0.4',
            latest_version: '1.0.5',
            has_update: true,
            can_auto_upgrade: true,
            platform: 'win64',
            source_label: 'CNB 国内高速',
            notes: 'Update',
            release_url: 'https://cnb.cool/ds_investpro/InvestPro/-/releases/tag/v1.0.5',
          },
        })
      }
      if (url === '/api/system/update/status') {
        return Promise.resolve({ data: backendStatus })
      }
      return Promise.resolve({ data: {} })
    })
    mocks.post.mockImplementation(() => {
      backendStatus = { state: 'downloading', percent: 40, active_source_label: 'CNB 国内高速' }
      return Promise.resolve({ data: backendStatus })
    })

    const wrapper = mountSidebar()
    await flushPromises()
    await wrapper.find('.version-entry-btn').trigger('click')
    await flushPromises()

    const dialog = wrapper.find('.el-dialog-stub[data-title="版本与更新"]')
    await dialog.findAll('button').find((b) => b.text().includes('立即下载并升级'))!.trigger('click')
    await flushPromises()
    expect(dialog.find('.el-progress-stub').exists()).toBe(true)

    const updateDialogComp = wrapper.findAllComponents(ElDialogStub).find((c) => c.props('title') === '版本与更新')!
    await updateDialogComp.vm.$emit('close')
    expect(vi.getTimerCount()).toBe(0)

    // Backend transitions to terminal error while dialog is closed
    backendStatus = { state: 'error', error: '安装包校验失败' }
    const checkCallsBeforeReopen = mocks.get.mock.calls.filter((c) => c[0] === '/api/system/update/check').length

    await wrapper.find('.version-entry-btn').trigger('click')
    await flushPromises()

    expect(dialog.text()).toContain('安装包校验失败')
    expect(dialog.find('.el-progress-stub').exists()).toBe(false)
    expect(vi.getTimerCount()).toBe(0)
    expect(mocks.get.mock.calls.filter((c) => c[0] === '/api/system/update/check').length).toBe(checkCallsBeforeReopen + 1)

    const retryBtn = dialog.findAll('button').find((b) => b.text().includes('重试升级'))
    expect(retryBtn).toBeTruthy()
    expect(retryBtn!.attributes('disabled')).toBeUndefined()

    wrapper.unmount()
  })

  it('clears previous busy state on dialog reopen when backend returns idle', async () => {
    let backendStatus: any = { state: 'idle' }
    mocks.get.mockImplementation((url: string) => {
      if (url === '/api/system/status') {
        return Promise.resolve({ data: { app_version: '1.0.4', desktop_mode: true, platform: 'win64' } })
      }
      if (url === '/api/system/update/check') {
        return Promise.resolve({
          data: {
            current_version: '1.0.4',
            latest_version: '1.0.5',
            has_update: true,
            can_auto_upgrade: true,
            platform: 'win64',
            source_label: 'CNB 国内高速',
            notes: 'Update',
            release_url: 'https://cnb.cool/ds_investpro/InvestPro/-/releases/tag/v1.0.5',
          },
        })
      }
      if (url === '/api/system/update/status') {
        return Promise.resolve({ data: backendStatus })
      }
      return Promise.resolve({ data: {} })
    })
    mocks.post.mockImplementation(() => {
      backendStatus = { state: 'downloading', percent: 30, active_source_label: 'CNB 国内高速' }
      return Promise.resolve({ data: backendStatus })
    })

    const wrapper = mountSidebar()
    await flushPromises()
    await wrapper.find('.version-entry-btn').trigger('click')
    await flushPromises()

    const dialog = wrapper.find('.el-dialog-stub[data-title="版本与更新"]')
    await dialog.findAll('button').find((b) => b.text().includes('立即下载并升级'))!.trigger('click')
    await flushPromises()
    expect(dialog.find('.el-progress-stub').exists()).toBe(true)

    const updateDialogComp = wrapper.findAllComponents(ElDialogStub).find((c) => c.props('title') === '版本与更新')!
    await updateDialogComp.vm.$emit('close')

    // Backend returns idle on reopen (e.g. backend restarted cleanly)
    backendStatus = { state: 'idle' }
    const checkCallsBeforeReopen = mocks.get.mock.calls.filter((c) => c[0] === '/api/system/update/check').length

    await wrapper.find('.version-entry-btn').trigger('click')
    await flushPromises()

    expect(dialog.find('.el-progress-stub').exists()).toBe(false)
    expect(vi.getTimerCount()).toBe(0)
    expect(mocks.get.mock.calls.filter((c) => c[0] === '/api/system/update/check').length).toBe(checkCallsBeforeReopen + 1)

    const upgradeBtn = dialog.findAll('button').find((b) => b.text().includes('立即下载并升级'))
    expect(upgradeBtn).toBeTruthy()
    expect(upgradeBtn!.attributes('disabled')).toBeUndefined()

    wrapper.unmount()
  })

  it('cleans up polling timer on dialog close and unmount', async () => {
    let installed = false
    mocks.get.mockImplementation((url: string) => {
      if (url === '/api/system/status') {
        return Promise.resolve({ data: { app_version: '1.0.4', desktop_mode: true, platform: 'win64' } })
      }
      if (url === '/api/system/update/check') {
        return Promise.resolve({
          data: {
            current_version: '1.0.4',
            latest_version: '1.0.5',
            has_update: true,
            can_auto_upgrade: true,
            platform: 'win64',
            source_label: 'CNB 国内高速',
            notes: 'Update',
            release_url: 'https://cnb.cool/ds_investpro/InvestPro/-/releases/tag/v1.0.5',
          },
        })
      }
      if (url === '/api/system/update/status') {
        return Promise.resolve({ data: installed ? { state: 'downloading', percent: 10 } : { state: 'idle' } })
      }
      return Promise.resolve({ data: {} })
    })
    mocks.post.mockImplementation(() => {
      installed = true
      return Promise.resolve({ data: { state: 'downloading', percent: 1 } })
    })

    const wrapper = mountSidebar()
    await flushPromises()
    await wrapper.find('.version-entry-btn').trigger('click')
    await flushPromises()

    const upgradeBtn = wrapper.findAll('button').find((b) => b.text().includes('立即下载并升级'))
    await upgradeBtn!.trigger('click')
    await flushPromises()
    expect(vi.getTimerCount()).toBe(1)

    const updateDialog = wrapper.findAllComponents(ElDialogStub).find((c) => c.props('title') === '版本与更新')!
    await updateDialog.vm.$emit('close')
    expect(vi.getTimerCount()).toBe(0)
    wrapper.unmount()

    installed = false
    const wrapper2 = mountSidebar()
    await flushPromises()
    await wrapper2.find('.version-entry-btn').trigger('click')
    await flushPromises()
    const dialog2 = wrapper2.find('.el-dialog-stub[data-title="版本与更新"]')
    const upgradeBtn2 = dialog2.findAll('button').find((b) => b.text().includes('立即下载并升级'))
    await upgradeBtn2!.trigger('click')
    await flushPromises()
    expect(vi.getTimerCount()).toBe(1)
    wrapper2.unmount()
    expect(vi.getTimerCount()).toBe(0)
  })
})
