import { describe, expect, it, vi, beforeEach } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'

const mocks = vi.hoisted(() => ({
  getOverview: vi.fn(),
  listTasks: vi.fn(),
}))

vi.mock('../../api', () => ({
  ApiError: class extends Error {
    status = 0
  },
  api: {
    getOverview: mocks.getOverview,
    listTasks: mocks.listTasks,
  },
}))

vi.mock('vue-router', () => ({
  useRouter: () => ({ push: vi.fn() }),
  useRoute: () => ({ name: 'dashboard' }),
}))

import DashboardView from '../DashboardView.vue'

function task(overrides: Record<string, unknown> = {}) {
  return {
    id: 1,
    name: 'ubuntu-24.04.iso',
    protocol: 'http',
    source_url: '',
    source_name: '',
    status: 'downloading',
    phase: 'downloading',
    priority: 50,
    save_path: '',
    total_size: 1000,
    downloaded: 400,
    speed: 2 * 1024 * 1024,
    threads: 8,
    retry_count: 0,
    max_retries: 3,
    error: '',
    created_at: null,
    ...overrides,
  }
}

function overview(overrides: Record<string, unknown> = {}) {
  return {
    counts: {
      total: 5,
      downloading: 2,
      queued: 1,
      paused: 0,
      verifying: 0,
      seeding: 0,
      completed: 3,
      failed: 0,
      cancelled: 0,
      active: 3,
    },
    speed: { download: 5 * 1024 * 1024, history_latest: 5 * 1024 * 1024 },
    history: {
      window: '1h',
      step: 10,
      points: [
        { t: 1_700_000_000, down: 1024 * 1024, up: 0 },
        { t: 1_700_000_010, down: 3 * 1024 * 1024, up: 0 },
        { t: 1_700_000_020, down: 5 * 1024 * 1024, up: 0 },
      ],
    },
    disk: {
      path: 'C:/downloads',
      total: 500 * 1024 ** 3,
      used: 340 * 1024 ** 3,
      free: 160 * 1024 ** 3,
      percent: 68,
    },
    system: {
      uptime_seconds: 3600 * 5,
      cpu_percent: 12.5,
      memory_percent: 52.1,
      memory_used: 4 * 1024 ** 3,
      memory_total: 8 * 1024 ** 3,
      cpu_count: 8,
      platform: 'Windows',
      python: '3.12.16',
    },
    bt: { port: 6881, torrents: 1, trackers: 20 },
    timestamp: 1_700_000_030,
    ...overrides,
  }
}

function mountView() {
  return mount(DashboardView, {
    global: { plugins: [ElementPlus] },
  })
}

describe('DashboardView', () => {
  beforeEach(() => {
    mocks.getOverview.mockResolvedValue(overview())
    mocks.listTasks.mockResolvedValue({ items: [] })
  })

  it('统计卡与进度卡用同一份实时数据', async () => {
    mocks.listTasks.mockResolvedValue({
      items: [
        task({ id: 1, status: 'downloading', speed: 1024 * 1024 }),
        task({ id: 2, status: 'downloading', speed: 1024 * 1024 }),
        task({ id: 3, status: 'queued', speed: 0 }),
        task({ id: 4, status: 'completed', speed: 0 }),
        task({ id: 5, status: 'completed', speed: 0 }),
      ],
    })

    const wrapper = mountView()
    await flushPromises()

    const cards = wrapper.findAll('.stat-card')
    expect(cards[0].text()).toContain('2') // 下载中
    expect(cards[1].text()).toContain('1') // 排队 / 校验
    expect(cards[2].text()).toContain('2') // 已完成
    expect(cards[3].text()).toContain('2.0 MB/s') // 两个下载中任务之和

    // 进度卡里是「进行中」的三个：2 个下载 + 1 个等待（排队也算在进行中）
    expect(wrapper.findAll('.progress-item')).toHaveLength(3)
  })

  it('实时列表为空时速度回退到接口值', async () => {
    mocks.listTasks.mockResolvedValue({ items: [] })

    const wrapper = mountView()
    await flushPromises()

    expect(wrapper.find('.stat-card:last-child').text()).toContain('5.0 MB/s')
  })

  it('磁盘与系统数据来自接口而不是写死', async () => {
    mocks.getOverview.mockResolvedValue(
      overview({
        disk: {
          path: 'D:/other',
          total: 1000 * 1024 ** 3,
          used: 250 * 1024 ** 3,
          free: 750 * 1024 ** 3,
          percent: 25,
        },
        system: {
          uptime_seconds: 60 * 90,
          cpu_percent: 1.5,
          memory_percent: 9.9,
          memory_used: 1024 ** 3,
          memory_total: 16 * 1024 ** 3,
          cpu_count: 4,
          platform: 'Linux',
          python: '3.12',
        },
      }),
    )

    const wrapper = mountView()
    await flushPromises()

    expect(wrapper.text()).toContain('25%')
    expect(wrapper.text()).toContain('1小时 30分钟')
    expect(wrapper.text()).toContain('1.5%')
    expect(wrapper.text()).toContain('9.9%')
  })

  it('没有速度历史时给出空状态而不是空白', async () => {
    mocks.getOverview.mockResolvedValue(
      overview({ history: { window: '1h', step: 10, points: [] } }),
    )

    const wrapper = mountView()
    await flushPromises()

    expect(wrapper.text()).toContain('还没有速度数据')
  })

  it('有数据时画出曲线路径', async () => {
    const wrapper = mountView()
    await flushPromises()

    const line = wrapper.find('.chart-line')
    expect(line.exists()).toBe(true)
    expect(line.attributes('d')).toContain('M')
  })

  it('切窗口会重新请求对应时间段', async () => {
    const wrapper = mountView()
    await flushPromises()

    const button = wrapper.findAll('.period-switch button').find((b) => b.text().includes('24'))
    await button!.trigger('click')
    await flushPromises()

    expect(mocks.getOverview).toHaveBeenLastCalledWith('24h')
  })

  /* ------------------------------ 下载进度卡 ------------------------------ */

  it('没有进行中任务时给出空状态', async () => {
    const wrapper = mountView()
    await flushPromises()

    expect(wrapper.text()).toContain('暂无进行中的任务')
    expect(wrapper.text()).toContain('当前没有进行中的任务')
  })

  it('进行中的任务显示进度条、百分比和速度', async () => {
    mocks.listTasks.mockResolvedValue({
      items: [
        task({ id: 1, name: 'ubuntu-24.04.iso', downloaded: 400, total_size: 1000 }),
        task({ id: 2, name: 'already-done.iso', status: 'completed' }),
      ],
    })

    const wrapper = mountView()
    await flushPromises()

    const item = wrapper.find('.progress-item')
    expect(item.exists()).toBe(true)
    expect(item.text()).toContain('ubuntu-24.04.iso')
    expect(item.text()).toContain('40.0%')
    expect(item.text()).toContain('2.0 MB/s')
    // 已完成的任务不进进度卡
    expect(wrapper.text()).not.toContain('already-done.iso')
  })

  it('进度条宽度跟随真实百分比', async () => {
    mocks.listTasks.mockResolvedValue({
      items: [task({ id: 1, downloaded: 250, total_size: 1000 })],
    })

    const wrapper = mountView()
    await flushPromises()

    const fill = wrapper.find('.progress-item .bar span')
    expect(fill.attributes('style')).toContain('width: 25%')
  })

  it('超过 5 个进行中任务时折叠提示', async () => {
    mocks.listTasks.mockResolvedValue({
      items: Array.from({ length: 7 }, (_, i) =>
        task({ id: i + 1, name: 'file-%d.iso' % i })),
    })

    const wrapper = mountView()
    await flushPromises()

    expect(wrapper.findAll('.progress-item')).toHaveLength(5)
    expect(wrapper.text()).toContain('还有 2 个任务在进行中')
  })

  it('BT 任务额外显示 peer / 种子数', async () => {
    mocks.listTasks.mockResolvedValue({
      items: [task({ id: 1, protocol: 'bt', peers: 6, seeds: 2 })],
    })

    const wrapper = mountView()
    await flushPromises()

    expect(wrapper.text()).toContain('P 6 / S 2')
  })
})
