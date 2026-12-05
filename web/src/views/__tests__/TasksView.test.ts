import { mount, flushPromises } from '@vue/test-utils'
import ElementPlus from 'element-plus'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const { push } = vi.hoisted(() => ({ push: vi.fn() }))

vi.mock('vue-router', () => ({
  useRouter: () => ({ push, replace: vi.fn() }),
  useRoute: () => ({ query: {}, name: 'tasks', fullPath: '/tasks' }),
  RouterLink: { template: '<a><slot /></a>' },
}))

vi.mock('../../ws', () => ({
  connectProgress: vi.fn(),
  disconnectProgress: vi.fn(),
}))

vi.mock('../../api', () => ({
  ApiError: class extends Error {
    status = 0
  },
  api: {
    listTasks: vi.fn(),
    createTask: vi.fn(),
    taskAction: vi.fn(),
    deleteTask: vi.fn(),
  },
}))

import { api } from '../../api'
import { state } from '../../store'
import TasksView from '../TasksView.vue'

const mocked = api as unknown as Record<string, ReturnType<typeof vi.fn>>

function task(overrides: Record<string, unknown>) {
  return {
    id: 1,
    name: 'ubuntu.iso',
    protocol: 'http',
    source_url: 'https://example.com/ubuntu.iso',
    source_name: 'direct',
    status: 'downloading',
    phase: 'downloading',
    priority: 50,
    save_path: '',
    total_size: 1000,
    downloaded: 400,
    speed: 1024,
    threads: 8,
    retry_count: 0,
    max_retries: 3,
    error: '',
    created_at: null,
    updated_at: null,
    completed_at: null,
    ...overrides,
  }
}

function mountView() {
  return mount(TasksView, { global: { plugins: [ElementPlus] } })
}

function findButton(wrapper: ReturnType<typeof mountView>, label: string) {
  return wrapper.findAll('button').find((b) => b.text().includes(label))
}

describe('TasksView', () => {
  beforeEach(() => {
    push.mockClear()
    state.tasks = []
    state.connected = false
    mocked.listTasks.mockResolvedValue({ items: [] })
    mocked.taskAction.mockResolvedValue(task({}))
  })

  it('没有任务时显示空状态', async () => {
    const wrapper = mountView()
    await flushPromises()

    expect(wrapper.text()).toContain('暂无任务')
  })

  it('渲染任务名、状态和进度', async () => {
    mocked.listTasks.mockResolvedValue({
      items: [task({ status: 'downloading', downloaded: 400, total_size: 1000 })],
    })

    const wrapper = mountView()
    await flushPromises()

    expect(wrapper.text()).toContain('ubuntu.iso')
    expect(wrapper.text()).toContain('下载中')
    expect(wrapper.text()).toContain('40.0%')
    expect(wrapper.text()).toContain('400 B')
  })

  it('探测阶段显示"探测中"而不是下载中', async () => {
    mocked.listTasks.mockResolvedValue({
      items: [task({ status: 'downloading', phase: 'probing', total_size: 0, downloaded: 0 })],
    })

    const wrapper = mountView()
    await flushPromises()

    expect(wrapper.text()).toContain('探测中')
  })

  it('大小未知但有字节在走时，不算探测中', async () => {
    // 这正是核验时修掉的那个 bug：旧写法只要 total_size 为 0 就显示探测中
    mocked.listTasks.mockResolvedValue({
      items: [task({ status: 'downloading', phase: 'downloading', total_size: 0, downloaded: 500 })],
    })

    const wrapper = mountView()
    await flushPromises()

    expect(wrapper.text()).toContain('下载中')
    expect(wrapper.text()).toContain('未知大小')
  })

  it('下载中显示暂停和取消两个按钮', async () => {
    mocked.listTasks.mockResolvedValue({ items: [task({ status: 'downloading' })] })

    const wrapper = mountView()
    await flushPromises()

    expect(findButton(wrapper, '暂停')).toBeTruthy()
    expect(findButton(wrapper, '取消')).toBeTruthy()
  })

  it('点暂停调用对应接口', async () => {
    mocked.listTasks.mockResolvedValue({ items: [task({ id: 7, status: 'downloading' })] })

    const wrapper = mountView()
    await flushPromises()

    await findButton(wrapper, '暂停')!.trigger('click')
    await flushPromises()

    expect(mocked.taskAction).toHaveBeenCalledWith(7, 'pause')
  })

  it('暂停状态显示继续按钮', async () => {
    mocked.listTasks.mockResolvedValue({ items: [task({ status: 'paused' })] })

    const wrapper = mountView()
    await flushPromises()

    expect(wrapper.text()).toContain('已暂停')
    expect(findButton(wrapper, '继续')).toBeTruthy()
  })

  it('失败任务显示重试按钮和错误原因', async () => {
    mocked.listTasks.mockResolvedValue({
      items: [task({ status: 'failed', error: '所有源都不可用' })],
    })

    const wrapper = mountView()
    await flushPromises()

    expect(wrapper.text()).toContain('失败')
    expect(wrapper.text()).toContain('所有源都不可用')
    expect(findButton(wrapper, '重试')).toBeTruthy()
  })

  it('走镜像的任务显示来源标签', async () => {
    mocked.listTasks.mockResolvedValue({
      items: [task({ source_name: 'gh-proxy.com' })],
    })

    const wrapper = mountView()
    await flushPromises()

    expect(wrapper.text()).toContain('gh-proxy.com')
  })

  it('已完成任务只能删除', async () => {
    mocked.listTasks.mockResolvedValue({ items: [task({ status: 'completed' })] })

    const wrapper = mountView()
    await flushPromises()

    expect(wrapper.text()).toContain('已完成')
    expect(findButton(wrapper, '删除')).toBeTruthy()
    expect(findButton(wrapper, '暂停')).toBeFalsy()
  })

  it('B 站合并阶段显示"合并中"而不是"下载中"', async () => {
    mocked.listTasks.mockResolvedValue({
      items: [
        task({ protocol: 'bili', status: 'downloading', phase: 'merging', downloaded: 1000, total_size: 1000 }),
      ],
    })

    const wrapper = mountView()
    await flushPromises()

    expect(wrapper.text()).toContain('合并中')
    expect(wrapper.text()).not.toContain('探测中')
  })

  it('B 站任务的名字下面标出来源', async () => {
    mocked.listTasks.mockResolvedValue({
      items: [task({ protocol: 'bili', name: '某个视频', source_url: 'BV1xx411c7mD' })],
    })

    const wrapper = mountView()
    await flushPromises()

    expect(wrapper.text()).toContain('来自 B 站')
  })
})
