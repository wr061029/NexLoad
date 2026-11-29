import { mount, flushPromises } from '@vue/test-utils'
import ElementPlus from 'element-plus'
import { beforeEach, describe, expect, it, vi } from 'vitest'

// vi.mock 的工厂会被提升到文件顶部，所以共享变量必须用 vi.hoisted 先建好，
// 否则会报 "Cannot access before initialization"。
const { push, replace } = vi.hoisted(() => ({
  push: vi.fn(),
  replace: vi.fn(),
}))

vi.mock('vue-router', () => ({
  useRouter: () => ({ push, replace }),
  useRoute: () => ({ query: {}, name: 'login', fullPath: '/login' }),
  RouterLink: { template: '<a><slot /></a>' },
}))

vi.mock('../../ws', () => ({
  connectProgress: vi.fn(),
  disconnectProgress: vi.fn(),
}))

vi.mock('../../api', () => {
  class MockApiError extends Error {
    status: number
    constructor(status: number, message: string) {
      super(message)
      this.status = status
    }
  }

  return {
    ApiError: MockApiError,
    api: {
      status: vi.fn(),
      login: vi.fn(),
      listTasks: vi.fn(),
    },
  }
})

import { api, ApiError } from '../../api'
import LoginView from '../LoginView.vue'

const mocked = api as unknown as {
  status: ReturnType<typeof vi.fn>
  login: ReturnType<typeof vi.fn>
  listTasks: ReturnType<typeof vi.fn>
}

const ApiErrorClass = ApiError as unknown as new (status: number, message: string) => Error

function mountView() {
  return mount(LoginView, { global: { plugins: [ElementPlus] } })
}

describe('LoginView', () => {
  beforeEach(() => {
    replace.mockClear()
    push.mockClear()
    mocked.status.mockResolvedValue({ authenticated: false, password_set: true })
    mocked.login.mockResolvedValue({ ok: true })
    mocked.listTasks.mockResolvedValue({ items: [] })
  })

  it('渲染密码输入框和进入按钮', async () => {
    const wrapper = mountView()
    await flushPromises()

    expect(wrapper.text()).toContain('NexLoad')
    expect(wrapper.text()).toContain('输入访问密码')
    expect(wrapper.find('input').exists()).toBe(true)
    expect(wrapper.find('button').text()).toContain('进入')
  })

  it('提交密码后调用登录接口并跳转任务页', async () => {
    const wrapper = mountView()
    await flushPromises()

    await wrapper.find('input').setValue('password123')
    await wrapper.find('button').trigger('click')
    await flushPromises()

    expect(mocked.login).toHaveBeenCalledWith('password123')
    expect(mocked.listTasks).toHaveBeenCalled()
    expect(replace).toHaveBeenCalledWith('/tasks')
  })

  it('密码错误时显示后端给的原因', async () => {
    mocked.login.mockRejectedValue(new ApiErrorClass(401, '密码错误'))

    const wrapper = mountView()
    await flushPromises()

    await wrapper.find('input').setValue('wrong')
    await wrapper.find('button').trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('密码错误')
    expect(replace).not.toHaveBeenCalled()
  })

  it('空密码不发请求', async () => {
    const wrapper = mountView()
    await flushPromises()

    await wrapper.find('button').trigger('click')
    await flushPromises()

    expect(mocked.login).not.toHaveBeenCalled()
  })

  it('后端还没设密码时给出提示', async () => {
    mocked.status.mockResolvedValue({ authenticated: false, password_set: false })

    const wrapper = mountView()
    await flushPromises()

    expect(wrapper.text()).toContain('服务端还没有设置密码')
  })
})
