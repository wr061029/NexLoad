import { describe, expect, it, vi, beforeEach } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import ElementPlus, { ElMessageBox } from 'element-plus'

const mocks = vi.hoisted(() => ({
  cloudProviders: vi.fn(),
  cloudAccounts: vi.fn(),
  bindCloudAccount: vi.fn(),
  recheckCloudAccount: vi.fn(),
  deleteCloudAccount: vi.fn(),
  cloudFiles: vi.fn(),
  createCloudTask: vi.fn(),
}))

vi.mock('../../api', () => ({
  ApiError: class extends Error {
    status = 0
  },
  api: {
    cloudProviders: mocks.cloudProviders,
    cloudAccounts: mocks.cloudAccounts,
    bindCloudAccount: mocks.bindCloudAccount,
    recheckCloudAccount: mocks.recheckCloudAccount,
    deleteCloudAccount: mocks.deleteCloudAccount,
    cloudFiles: mocks.cloudFiles,
    createCloudTask: mocks.createCloudTask,
  },
}))

import CloudView from '../CloudView.vue'

const PROVIDERS = [
  {
    provider: 'aliyun',
    label: '阿里云盘',
    fields: [
      { key: 'client_id', label: '应用 AppId', placeholder: '', required: true, secret: false },
      { key: 'client_secret', label: '应用 AppSecret', placeholder: '', required: true, secret: true },
      { key: 'refresh_token', label: 'refresh_token', placeholder: '', required: true, secret: true },
    ],
    notes: '',
  },
  {
    provider: 'baidu',
    label: '百度网盘',
    fields: [
      { key: 'app_key', label: 'AppKey', placeholder: '', required: true, secret: false },
      { key: 'secret_key', label: 'SecretKey', placeholder: '', required: true, secret: true },
      { key: 'refresh_token', label: 'refresh_token', placeholder: '', required: true, secret: true },
    ],
    notes: '',
  },
]

const ACCOUNT = {
  id: 1,
  provider: 'aliyun',
  provider_label: '阿里云盘',
  name: '我的阿里云盘',
  status: 'ok',
  checked_at: '',
  credential: { client_id: 'c', client_secret: '********', refresh_token: '********' },
}

const FILES = {
  provider: 'aliyun',
  path: 'root',
  next_marker: '',
  items: [
    { file_id: 'dir-1', name: '电影', is_dir: true, size: 0, updated_at: '', path: '电影' },
    { file_id: 'file-1', name: 'a.mkv', is_dir: false, size: 2048, updated_at: '', path: 'a.mkv' },
  ],
}

function mountView() {
  return mount(CloudView, { global: { plugins: [ElementPlus] } })
}

describe('CloudView', () => {
  beforeEach(() => {
    mocks.cloudProviders.mockResolvedValue({ items: PROVIDERS })
    mocks.cloudAccounts.mockResolvedValue({ items: [ACCOUNT] })
    mocks.cloudFiles.mockResolvedValue(FILES)
    mocks.createCloudTask.mockResolvedValue({ id: 7, threads: 2 })
    mocks.bindCloudAccount.mockResolvedValue(ACCOUNT)
    vi.spyOn(ElMessageBox, 'confirm').mockResolvedValue('confirm')
  })

  it('两家网盘都显示成卡片', async () => {
    const wrapper = mountView()
    await flushPromises()

    const cards = wrapper.findAll('.cloud-card')
    expect(cards).toHaveLength(2)
    expect(cards[0].text()).toContain('阿里云盘')
    expect(cards[1].text()).toContain('百度网盘')
  })

  it('已绑定的账号显示在对应卡片里', async () => {
    const wrapper = mountView()
    await flushPromises()

    expect(wrapper.findAll('.cloud-card')[0].text()).toContain('我的阿里云盘')
    expect(wrapper.findAll('.cloud-card')[0].text()).toContain('正常')
    expect(wrapper.findAll('.cloud-card')[1].text()).toContain('未绑定')
  })

  it('默认选中第一个账号并列出文件', async () => {
    const wrapper = mountView()
    await flushPromises()

    expect(mocks.cloudFiles).toHaveBeenCalledWith(1, 'root')
    const rows = wrapper.findAll('.cloud-row')
    expect(rows).toHaveLength(2)
    expect(rows[0].text()).toContain('电影')
    expect(rows[1].text()).toContain('2.0 KB')
  })

  it('绑定表单按服务商渲染字段', async () => {
    const wrapper = mountView()
    await flushPromises()

    const bindButton = wrapper.findAll('.cloud-card')[1].findAll('button')
      .find((b) => b.text().includes('绑定'))
    await bindButton!.trigger('click')
    await flushPromises()

    const labels = wrapper.findAll('.el-form-item__label').map((l) => l.text())
    expect(labels).toContain('AppKey')
    expect(labels).toContain('SecretKey')
    expect(labels).toContain('refresh_token')
  })

  it('点下载会创建网盘任务', async () => {
    const wrapper = mountView()
    await flushPromises()

    const rows = wrapper.findAll('.cloud-row')
    const button = rows[1].findAll('button').find((b) => b.text().includes('下载'))
    await button!.trigger('click')
    await flushPromises()

    expect(mocks.createCloudTask).toHaveBeenCalledWith(
      expect.objectContaining({
        account_id: 1,
        file_id: 'file-1',
        name: 'a.mkv',
        size: 2048,
      }),
    )
  })

  it('进入子目录会按 file_id 重新请求', async () => {
    const wrapper = mountView()
    await flushPromises()
    mocks.cloudFiles.mockClear()
    mocks.cloudFiles.mockResolvedValue({ ...FILES, path: 'dir-1', items: [] })

    const rows = wrapper.findAll('.cloud-row')
    const openButton = rows[0].findAll('button').find((b) => b.text().includes('打开'))
    await openButton!.trigger('click')
    await flushPromises()

    expect(mocks.cloudFiles).toHaveBeenCalledWith(1, 'dir-1')
  })

  it('没有账号时给出引导', async () => {
    mocks.cloudAccounts.mockResolvedValue({ items: [] })
    const wrapper = mountView()
    await flushPromises()

    expect(wrapper.text()).toContain('先在上面选一个网盘绑定账号')
    expect(mocks.cloudFiles).not.toHaveBeenCalled()
  })

  it('校验失败时状态显示为异常', async () => {
    mocks.cloudAccounts.mockResolvedValue({
      items: [{ ...ACCOUNT, status: 'refresh_token 无效' }],
    })
    const wrapper = mountView()
    await flushPromises()

    expect(wrapper.findAll('.cloud-card')[0].text()).toContain('异常')
  })
})
