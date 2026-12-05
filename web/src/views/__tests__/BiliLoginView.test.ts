import { flushPromises, mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const { replace } = vi.hoisted(() => ({ replace: vi.fn() }))

vi.mock('vue-router', () => ({
  useRouter: () => ({ replace, push: vi.fn() }),
  useRoute: () => ({ query: {}, name: 'bili-login', fullPath: '/bili/login' }),
}))

vi.mock('qrcode', () => ({
  default: {
    toDataURL: vi.fn(async () => 'data:image/png;base64,AAAA'),
  },
}))

vi.mock('../../api', () => ({
  ApiError: class extends Error {
    status = 0
  },
  api: {
    biliLoginQr: vi.fn(),
    biliLoginPoll: vi.fn(),
  },
}))

import { api } from '../../api'
import BiliLoginView from '../BiliLoginView.vue'

const mocked = api as unknown as Record<string, ReturnType<typeof vi.fn>>

function mountView() {
  return mount(BiliLoginView, { global: { plugins: [ElementPlus] } })
}

describe('BiliLoginView', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    replace.mockClear()
    mocked.biliLoginQr.mockResolvedValue({ url: 'https://qr.example/abc', key: 'k1' })
    mocked.biliLoginPoll.mockResolvedValue({ status: 'pending' })
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  it('生成二维码并显示等待扫码', async () => {
    const wrapper = mountView()
    await flushPromises()

    expect(mocked.biliLoginQr).toHaveBeenCalled()
    expect(wrapper.find('img').exists()).toBe(true)
    expect(wrapper.text()).toContain('请用 B 站手机客户端扫码')
  })

  it('扫码后二维码立即撤掉，提示去手机确认', async () => {
    mocked.biliLoginPoll.mockResolvedValue({ status: 'scanned' })
    const wrapper = mountView()
    await flushPromises()

    expect(wrapper.find('img').exists()).toBe(true)

    await vi.advanceTimersByTimeAsync(1500)
    await flushPromises()

    expect(wrapper.find('img').exists()).toBe(false)
    expect(wrapper.text()).toContain('已扫码')
    expect(wrapper.text()).toContain('确认登录')
  })

  it('登录成功后二维码消失并返回设置页', async () => {
    mocked.biliLoginPoll.mockResolvedValue({
      status: 'success',
      user: { mid: 1, name: '测试账号', face: '', vip: false },
    })
    const wrapper = mountView()
    await flushPromises()

    await vi.advanceTimersByTimeAsync(1500)
    await flushPromises()

    expect(wrapper.find('img').exists()).toBe(false)
    expect(wrapper.text()).toContain('登录成功')
    expect(wrapper.text()).toContain('测试账号')

    await vi.advanceTimersByTimeAsync(1600)
    expect(replace).toHaveBeenCalledWith({ name: 'settings' })
  })

  it('二维码过期后可以刷新', async () => {
    mocked.biliLoginPoll.mockResolvedValue({ status: 'expired' })
    const wrapper = mountView()
    await flushPromises()

    await vi.advanceTimersByTimeAsync(1500)
    await flushPromises()

    expect(wrapper.text()).toContain('二维码已过期')

    const refresh = wrapper.findAll('button').find((b) => b.text().includes('刷新二维码'))
    expect(refresh).toBeTruthy()
    await refresh!.trigger('click')
    await flushPromises()

    expect(mocked.biliLoginQr).toHaveBeenCalledTimes(2)
  })
})