import { flushPromises, mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const { push } = vi.hoisted(() => ({ push: vi.fn() }))

vi.mock('vue-router', () => ({
  useRouter: () => ({ push, replace: vi.fn() }),
  useRoute: () => ({ query: {}, name: 'bili', fullPath: '/bili' }),
  RouterLink: { template: '<a><slot /></a>' },
}))

vi.mock('../../api', () => ({
  ApiError: class extends Error {
    status = 0
  },
  api: {
    listTasks: vi.fn(),
    biliProbe: vi.fn(),
    biliTasks: vi.fn(),
    createTask: vi.fn(),
  },
}))

import { api } from '../../api'
import { state } from '../../store'
import BiliView from '../BiliView.vue'

const mocked = api as unknown as Record<string, ReturnType<typeof vi.fn>>

function preview(overrides: Record<string, unknown> = {}) {
  return {
    bvid: 'BV1xx411c7mD',
    aid: 1,
    title: '【测试】一个视频',
    author: '某个 UP',
    cover: '',
    part_title: '',
    page: 1,
    page_count: 1,
    duration: 212,
    duration_text: '3:32',
    quality: 80,
    quality_name: '1080P',
    codec: 'AVC/H.264',
    quality_capped: true,
    video_size: 19_900_000,
    audio_size: 5_200_000,
    total_size: 25_100_000,
    ffmpeg_ready: true,
    ...overrides,
  }
}

function collection() {
  return {
    id: 7634437,
    title: '某合集',
    count: 2,
    episodes: [
      { bvid: 'BV1xx411c7mD', title: '第一集', duration: 212, duration_text: '3:32' },
      { bvid: 'BV1yy411c7mE', title: '第二集', duration: 65, duration_text: '1:05' },
    ],
  }
}

function mountView() {
  // 把 teleport 打桩，对话框内容才会渲染在组件里，方便断言（jsdom 里
  // 直接找 body 上的节点会和 Element Plus 的过渡时序打架）
  return mount(BiliView, {
    global: { plugins: [ElementPlus], stubs: { teleport: true } },
  })
}

function findButton(wrapper: ReturnType<typeof mountView>, label: string) {
  return wrapper.findAll('button').find((btn) => btn.text().includes(label))
}

describe('BiliView', () => {
  beforeEach(() => {
    push.mockClear()
    state.tasks = []
    mocked.listTasks.mockResolvedValue({ items: [] })
    mocked.biliProbe.mockResolvedValue(preview())
    mocked.biliTasks.mockResolvedValue({ created: 2, skipped: 0, ids: [1, 2] })
    mocked.createTask.mockResolvedValue({ id: 1 })
  })

  // el-dialog 默认 teleport 到 body，不清掉会串到下一条用例里
  afterEach(() => {
    document.body.innerHTML = ''
  })

  it('解析后显示标题、画质和大小', async () => {
    const wrapper = mountView()
    await flushPromises()

    await wrapper.find('textarea').setValue('https://www.bilibili.com/video/BV1xx411c7mD')
    await findButton(wrapper, '解析')!.trigger('click')
    await flushPromises()

    expect(mocked.biliProbe).toHaveBeenCalledWith('https://www.bilibili.com/video/BV1xx411c7mD')
    expect(wrapper.text()).toContain('【测试】一个视频')
    expect(wrapper.text()).toContain('3:32')
    expect(wrapper.text()).toContain('某个 UP')
    expect(wrapper.text()).toContain('合计')
  })

  it('未登录会提示最高 480P', async () => {
    const wrapper = mountView()
    await flushPromises()

    await wrapper.find('textarea').setValue('BV1xx411c7mD')
    await findButton(wrapper, '解析')!.trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('480P')
  })

  it('没有 ffmpeg 时不能开始下载', async () => {
    mocked.biliProbe.mockResolvedValue(preview({ ffmpeg_ready: false }))
    const wrapper = mountView()
    await flushPromises()

    await wrapper.find('textarea').setValue('BV1xx411c7mD')
    await findButton(wrapper, '解析')!.trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('ffmpeg')
    expect(findButton(wrapper, '开始下载')!.attributes('disabled')).toBeDefined()
  })

  it('开始下载走的是普通任务接口', async () => {
    const wrapper = mountView()
    await flushPromises()

    await wrapper.find('textarea').setValue('BV1xx411c7mD')
    await findButton(wrapper, '解析')!.trigger('click')
    await flushPromises()

    await findButton(wrapper, '开始下载')!.trigger('click')
    await flushPromises()

    expect(mocked.createTask).toHaveBeenCalledWith({ url: 'BV1xx411c7mD' })
  })

  it('解析失败时显示引擎给的原因', async () => {
    mocked.biliProbe.mockRejectedValue(new Error('这是番剧链接。番剧走 PGC 接口，本引擎没实现。'))
    const wrapper = mountView()
    await flushPromises()

    await wrapper.find('textarea').setValue('https://www.bilibili.com/bangumi/play/ep1')
    await findButton(wrapper, '解析')!.trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('番剧')
  })

  it('属于合集的视频显示合集入口', async () => {
    mocked.biliProbe.mockResolvedValue(preview({ collection: collection() }))
    const wrapper = mountView()
    await flushPromises()

    await wrapper.find('textarea').setValue('BV1xx411c7mD')
    await findButton(wrapper, '解析')!.trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('某合集')
    expect(wrapper.text()).toContain('共 2 个视频')
    expect(findButton(wrapper, '查看合集 / 批量下载')).toBeTruthy()
  })

  it('合集弹窗默认全选，确认后批量建任务', async () => {
    mocked.biliProbe.mockResolvedValue(preview({ collection: collection() }))
    const wrapper = mountView()
    await flushPromises()

    await wrapper.find('textarea').setValue('BV1xx411c7mD')
    await findButton(wrapper, '解析')!.trigger('click')
    await flushPromises()

    await findButton(wrapper, '查看合集 / 批量下载')!.trigger('click')
    await flushPromises()

    // teleport 被打桩，对话框内容就在组件内
    const confirm = findButton(wrapper, '下载选中的')
    expect(confirm).toBeTruthy()
    await confirm!.trigger('click')
    await flushPromises()

    expect(mocked.biliTasks).toHaveBeenCalledWith([
      { url: 'BV1xx411c7mD', title: '第一集' },
      { url: 'BV1yy411c7mE', title: '第二集' },
    ])
  })
})