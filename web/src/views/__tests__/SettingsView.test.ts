import { mount, flushPromises } from '@vue/test-utils'
import ElementPlus from 'element-plus'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('vue-router', () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  useRoute: () => ({ query: {}, name: 'settings', fullPath: '/settings' }),
  RouterLink: { template: '<a><slot /></a>' },
}))

vi.mock('../../api', () => ({
  ApiError: class extends Error {
    status = 0
  },
  api: {
    getSettings: vi.fn(),
    putSettings: vi.fn(),
    testMirror: vi.fn(),
    changePassword: vi.fn(),
    listThemeImages: vi.fn(),
    uploadThemeImage: vi.fn(),
    deleteThemeImage: vi.fn(),
    testMail: vi.fn(),
    biliLoginState: vi.fn(),
    biliLogout: vi.fn(),
  },
}))

vi.mock('../../theme', () => ({
  setBackground: vi.fn(),
  setColor: vi.fn(),
  theme: { background: '', color: 'default', loaded: true },
  loadTheme: vi.fn(),
  resetTheme: vi.fn(),
  COLOR_THEMES: [
    { id: 'default', name: '默认', en: 'Default', hex: '#3b8cff' },
    { id: 'sakura', name: '樱粉', en: 'Sakura', hex: '#f5aebd' },
  ],
}))

import { api } from '../../api'
import { setBackground } from '../../theme'
import SettingsView from '../SettingsView.vue'

const mocked = api as unknown as Record<string, ReturnType<typeof vi.fn>>
const mockedSetBackground = setBackground as unknown as ReturnType<typeof vi.fn>

const THEME_IMAGE = {
  name: 'a'.repeat(32) + '.png',
  url: '/uploads/' + 'a'.repeat(32) + '.png',
  size: 2048,
}

const SETTINGS = {
  access_mode: 'private',
  access_cidrs: '',
  mirrors: ['https://gh-proxy.com/', 'https://ghfast.top/'],
  threads: 8,
  block_mb: 8,
  max_tasks_http: 2,
  max_tasks_bt: 2,
  retries: 3,
  reserve_ratio: 0.1,
  download_dir: 'C:/downloads',
  trust_proxy: false,
  theme_background: '',
  theme_color: 'default',
  bt_port: 6881,
  bt_dht: true,
  bt_dht_nodes: '',
  bt_upload_limit_kb: 512,
  bt_connections_limit: 200,
  bt_seed_after_finish: false,
  bt_trackers: 'udp://tracker.opentrackr.org:1337/announce',
  bt_metadata_timeout: 600,
  password_set: true,
}

function mountView() {
  return mount(SettingsView, { global: { plugins: [ElementPlus] } })
}

describe('SettingsView', () => {
  beforeEach(() => {
    mockedSetBackground.mockClear()
    // 必须每次深拷贝：浅拷贝会让 mirrors 数组在测试之间共享，
    // 上一个测试 push 进去的镜像会漏到下一个测试里。
    mocked.getSettings.mockImplementation(async () => structuredClone(SETTINGS))
    mocked.putSettings.mockImplementation(async (values: unknown) => ({
      ...structuredClone(SETTINGS),
      ...(values as object),
    }))
    mocked.biliLoginState.mockResolvedValue({ logged_in: false, user: null })
    mocked.listThemeImages.mockResolvedValue({ items: [] })
    mocked.testMirror.mockResolvedValue({
      prefix: 'https://gh-proxy.com/',
      ok: true,
      status: 206,
      range: true,
      total: 15785124,
      elapsed_ms: 320,
      error: '',
    })
  })

  it('加载并显示当前配置', async () => {
    const wrapper = mountView()
    await flushPromises()

    expect(wrapper.text()).toContain('访问控制')
    expect(wrapper.text()).toContain('GitHub 镜像池')
    expect(wrapper.text()).toContain('https://gh-proxy.com/')
    expect(wrapper.text()).toContain('https://ghfast.top/')
    expect(wrapper.text()).toContain('下载目录')
  })

  it('只局域网模式下不显示网段输入框', async () => {
    const wrapper = mountView()
    await flushPromises()

    expect(wrapper.find('input[placeholder*="192.168.1.0"]').exists()).toBe(false)
  })

  it('切到自定义网段后出现网段输入框', async () => {
    const wrapper = mountView()
    await flushPromises()

    const radio = wrapper.findAll('input[type="radio"]')[2]
    await radio.setValue(true)
    await flushPromises()

    expect(wrapper.find('input[placeholder*="192.168.1.0"]').exists()).toBe(true)
  })

  it('添加镜像后出现在列表里', async () => {
    const wrapper = mountView()
    await flushPromises()

    const input = wrapper.find('input[placeholder="https://gh-proxy.com/"]')
    await input.setValue('https://mirror.example')

    const addButton = wrapper.findAll('button').find((b) => b.text() === '添加')
    await addButton!.trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('https://mirror.example/')
  })

  it('不以 http 开头的镜像不会被加进去', async () => {
    const wrapper = mountView()
    await flushPromises()

    const input = wrapper.find('input[placeholder="https://gh-proxy.com/"]')
    await input.setValue('mirror.example')

    const addButton = wrapper.findAll('button').find((b) => b.text() === '添加')
    await addButton!.trigger('click')
    await flushPromises()

    expect(wrapper.text()).not.toContain('mirror.example/')
  })

  it('保存时把全部配置发给后端', async () => {
    const wrapper = mountView()
    await flushPromises()

    const saveButton = wrapper.findAll('button').find((b) => b.text().includes('保存'))
    await saveButton!.trigger('click')
    await flushPromises()

    expect(mocked.putSettings).toHaveBeenCalledTimes(1)
    const payload = mocked.putSettings.mock.calls[0][0] as Record<string, unknown>
    for (const key of [
      'access_mode', 'access_cidrs', 'mirrors', 'threads',
      'block_mb', 'max_tasks_http', 'max_tasks_bt', 'retries',
      'download_dir', 'trust_proxy',
    ]) {
      expect(payload).toHaveProperty(key)
    }
  })

  it('点测试显示镜像测速结果', async () => {
    const wrapper = mountView()
    await flushPromises()

    const testButton = wrapper.findAll('button').find((b) => b.text() === '测试')
    await testButton!.trigger('click')
    await flushPromises()

    expect(mocked.testMirror).toHaveBeenCalledWith('https://gh-proxy.com/')
    expect(wrapper.text()).toContain('320ms')
    expect(wrapper.text()).toContain('支持分块')
  })

  it('镜像测速失败时显示错误', async () => {
    mocked.testMirror.mockResolvedValue({
      prefix: 'https://gh-proxy.com/',
      ok: false,
      status: 503,
      range: null,
      total: null,
      elapsed_ms: 900,
      error: 'HTTP 503',
    })

    const wrapper = mountView()
    await flushPromises()

    const testButton = wrapper.findAll('button').find((b) => b.text() === '测试')
    await testButton!.trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('HTTP 503')
  })

  // ---------------- 外观 / 背景图 ----------------

  it('外观区块有上传入口', async () => {
    const wrapper = mountView()
    await flushPromises()

    expect(wrapper.text()).toContain('外观')
    expect(wrapper.text()).toContain('面板背景图')
    expect(wrapper.findAll('button').some((b) => b.text().includes('上传图片'))).toBe(true)
    expect(wrapper.find('input[type="file"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('还没有上传过图片')
  })

  it('标题带齿轮图标', async () => {
    const wrapper = mountView()
    await flushPromises()

    // 图标已经是矢量了（跟着配色变色）：断言是个画了 path 的 svg
    const icon = wrapper.find('svg.title-icon')
    expect(icon.exists()).toBe(true)
    expect(icon.findAll('path').length).toBeGreaterThan(0)
  })

  it('已上传的图片出现在网格里', async () => {
    mocked.listThemeImages.mockResolvedValue({ items: [THEME_IMAGE] })

    const wrapper = mountView()
    await flushPromises()

    expect(wrapper.find(`img[src="${THEME_IMAGE.url}"]`).exists()).toBe(true)
    expect(wrapper.text()).toContain('设为背景')
    expect(wrapper.text()).toContain('2.0 KB')
  })

  it('点设为背景会保存并立刻应用', async () => {
    mocked.listThemeImages.mockResolvedValue({ items: [THEME_IMAGE] })

    const wrapper = mountView()
    await flushPromises()

    const useButton = wrapper.findAll('button').find((b) => b.text() === '设为背景')
    await useButton!.trigger('click')
    await flushPromises()

    expect(mocked.putSettings).toHaveBeenCalledWith({
      theme_background: THEME_IMAGE.url,
    })
    expect(mockedSetBackground).toHaveBeenCalledWith(THEME_IMAGE.url)
  })

  it('恢复默认会把背景清空', async () => {
    mocked.getSettings.mockImplementation(async () => ({
      ...structuredClone(SETTINGS),
      theme_background: THEME_IMAGE.url,
    }))

    const wrapper = mountView()
    await flushPromises()

    const resetButton = wrapper.findAll('button').find((b) => b.text() === '恢复默认')
    await resetButton!.trigger('click')
    await flushPromises()

    expect(mocked.putSettings).toHaveBeenCalledWith({ theme_background: '' })
    expect(mockedSetBackground).toHaveBeenCalledWith('')
  })

  it('删除图片会调删除接口；删的正好是当前背景时一并清空', async () => {
    mocked.getSettings.mockImplementation(async () => ({
      ...structuredClone(SETTINGS),
      theme_background: THEME_IMAGE.url,
    }))
    mocked.listThemeImages.mockResolvedValue({ items: [THEME_IMAGE] })
    mocked.deleteThemeImage.mockResolvedValue({ ok: true })

    const wrapper = mountView()
    await flushPromises()

    // 镜像池那一块也有「删除」按钮，必须限定在图片网格里找
    const themeItem = wrapper.find('.theme-item')
    expect(themeItem.exists()).toBe(true)
    const deleteButton = themeItem.findAll('button').find((b) => b.text() === '删除')
    await deleteButton!.trigger('click')
    await flushPromises()

    expect(mocked.deleteThemeImage).toHaveBeenCalledWith(THEME_IMAGE.name)
    expect(mocked.putSettings).toHaveBeenCalledWith({ theme_background: '' })
    expect(mockedSetBackground).toHaveBeenCalledWith('')
  })

  it('保存时会把背景图一起提交', async () => {
    mocked.getSettings.mockImplementation(async () => ({
      ...structuredClone(SETTINGS),
      theme_background: THEME_IMAGE.url,
    }))

    const wrapper = mountView()
    await flushPromises()

    const saveButton = wrapper.findAll('button').find((b) => b.text().includes('保存'))
    await saveButton!.trigger('click')
    await flushPromises()

    const payload = mocked.putSettings.mock.calls[0][0] as Record<string, unknown>
    expect(payload.theme_background).toBe(THEME_IMAGE.url)
  })

  // ---------------- BT ----------------

  it('BT 区块渲染关键配置', async () => {
    const wrapper = mountView()
    await flushPromises()

    expect(wrapper.text()).toContain('监听端口')
    expect(wrapper.text()).toContain('DHT 引导节点')
    expect(wrapper.text()).toContain('上传限速')
    expect(wrapper.text()).toContain('完成后继续做种')
    expect(wrapper.text()).toContain('并发下载数')
  })

  it('保存时提交全部 BT 字段和分开的并发槽', async () => {
    const wrapper = mountView()
    await flushPromises()

    const saveButton = wrapper.findAll('button').find((b) => b.text().includes('保存'))
    await saveButton!.trigger('click')
    await flushPromises()

    const payload = mocked.putSettings.mock.calls[0][0] as Record<string, unknown>
    for (const key of [
      'bt_port', 'bt_dht', 'bt_dht_nodes', 'bt_upload_limit_kb',
      'bt_connections_limit', 'bt_seed_after_finish',
      'max_tasks_http', 'max_tasks_bt',
    ]) {
      expect(payload).toHaveProperty(key)
    }
    // 旧的单一 max_tasks 不应该再出现，否则后端会当成未知字段
    expect(payload).not.toHaveProperty('max_tasks')
  })


  it('点配色块会立刻应用并保存', async () => {
    mocked.putSettings.mockResolvedValue({ ...SETTINGS, theme_color: 'sakura' })

    const wrapper = mountView()
    await flushPromises()

    const swatches = wrapper.findAll('.color-swatch')
    expect(swatches.length).toBeGreaterThan(1)

    await swatches[1].trigger('click')
    await flushPromises()

    expect(mocked.putSettings).toHaveBeenCalledWith({ theme_color: 'sakura' })
  })

  it('保存失败时退回原来的配色', async () => {
    mocked.putSettings.mockRejectedValue(new Error('boom'))

    const wrapper = mountView()
    await flushPromises()

    await wrapper.findAll('.color-swatch')[1].trigger('click')
    await flushPromises()

    // 失败后仍停留在默认配色
    expect(wrapper.find('.color-swatch.active').text()).toContain('默认')
  })

  /* ------------------------------ 邮件提醒 ------------------------------ */

  it('邮件区块默认收起，打开开关后出现字段', async () => {
    // 默认关闭：只有开关，没有 SMTP 字段
    const off = mountView()
    await flushPromises()
    expect(off.findAll('h3').map((h) => h.text())).toContain('邮件提醒')
    expect(off.text()).not.toContain('SMTP 服务器')

    // 打开后：字段出现
    mocked.getSettings.mockImplementation(async () => ({
      ...structuredClone(SETTINGS),
      mail_enabled: true,
    }))
    const on = mountView()
    await flushPromises()

    expect(on.text()).toContain('SMTP 服务器')
    expect(on.text()).toContain('授权码')
    expect(on.text()).toContain('收件人')
  })

  it('保存时带上邮件相关字段', async () => {
    const wrapper = mountView()
    await flushPromises()

    const button = wrapper.findAll('button').find((b) => b.text().includes('保存'))
    await button!.trigger('click')
    await flushPromises()

    const payload = mocked.putSettings.mock.calls[0][0] as Record<string, unknown>
    for (const key of ['mail_enabled', 'mail_host', 'mail_security',
                       'mail_to', 'mail_batch_window']) {
      expect(payload).toHaveProperty(key)
    }
  })

  // B 站扫码是在手机上确认的：确认完回到设置页，这边必须自己重新问一次后端。
  // 以前只有重新挂载（硬刷新）才会拉，页面就停在「未登录」上。
  it('窗口重新聚焦时重新拉 B 站登录态，不用硬刷新', async () => {
    const wrapper = mountView()
    await flushPromises()

    expect(wrapper.text()).toContain('未登录')

    // 模拟另一处刚扫码成功：后端此刻已经变成已登录
    mocked.biliLoginState.mockResolvedValue({
      logged_in: true,
      user: { mid: 1, name: '药房间里', face: '', vip: false },
    })
    const callsBefore = mocked.biliLoginState.mock.calls.length
    window.dispatchEvent(new Event('focus'))
    await flushPromises()

    expect(mocked.biliLoginState.mock.calls.length).toBeGreaterThan(callsBefore)
    expect(wrapper.text()).toContain('药房间里')

    wrapper.unmount()
  })
})
