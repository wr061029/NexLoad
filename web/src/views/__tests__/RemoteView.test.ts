import { describe, expect, it, vi, beforeEach } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'

const mocks = vi.hoisted(() => ({
  remoteProtocols: vi.fn(),
  listRemoteServers: vi.fn(),
  createRemoteServer: vi.fn(),
  updateRemoteServer: vi.fn(),
  deleteRemoteServer: vi.fn(),
  checkRemoteServer: vi.fn(),
  remoteFiles: vi.fn(),
  downloadRemoteFile: vi.fn(),
  uploadToRemote: vi.fn(),
  remoteUpload: vi.fn(),
  listFiles: vi.fn(),
}))

vi.mock('../../api', () => ({
  ApiError: class extends Error {
    status = 0
  },
  api: {
    remoteProtocols: mocks.remoteProtocols,
    listRemoteServers: mocks.listRemoteServers,
    createRemoteServer: mocks.createRemoteServer,
    updateRemoteServer: mocks.updateRemoteServer,
    deleteRemoteServer: mocks.deleteRemoteServer,
    checkRemoteServer: mocks.checkRemoteServer,
    remoteFiles: mocks.remoteFiles,
    downloadRemoteFile: mocks.downloadRemoteFile,
    uploadToRemote: mocks.uploadToRemote,
    remoteUpload: mocks.remoteUpload,
    listFiles: mocks.listFiles,
  },
}))

import RemoteView from '../RemoteView.vue'

const SERVER = {
  id: 1,
  protocol: 'ftp' as const,
  name: '家里 NAS',
  host: '192.168.1.10',
  port: 21,
  username: 'tester',
  base_path: '/',
  tls: false,
  passive: true,
  status: 'ok' as const,
  last_error: '',
  last_latency: 12,
  checked_at: null,
  credential: { password: '********' },
  has_password: true,
  has_private_key: false,
}

const LISTING = {
  protocol: 'ftp',
  path: '/',
  items: [
    { name: 'movies', path: '/movies', is_dir: true, size: 0, mtime: 0 },
    { name: 'hello.bin', path: '/hello.bin', is_dir: false, size: 2048, mtime: 0 },
  ],
}

function mountView() {
  return mount(RemoteView, { global: { plugins: [ElementPlus] } })
}

beforeEach(() => {
  vi.clearAllMocks()
  mocks.remoteProtocols.mockResolvedValue({
    items: [
      { protocol: 'ftp', label: 'FTP', default_port: 21 },
      { protocol: 'sftp', label: 'SFTP', default_port: 22 },
    ],
  })
  mocks.listRemoteServers.mockResolvedValue({ items: [] })
  mocks.remoteFiles.mockResolvedValue(LISTING)
  mocks.downloadRemoteFile.mockResolvedValue({
    id: 7, name: 'hello.bin', protocol: 'ftp', remote_path: '/hello.bin',
  })
  mocks.listFiles.mockResolvedValue({ items: [] })
})

describe('RemoteView', () => {
  it('没有服务器时显示空状态和添加入口', async () => {
    const wrapper = mountView()
    await flushPromises()

    expect(wrapper.text()).toContain('还没有添加服务器')
    const buttons = wrapper.findAll('button').map((b) => b.text())
    expect(buttons.some((t) => t.includes('添加服务器'))).toBe(true)
  })

  it('有服务器时显示卡片，含地址和在线状态', async () => {
    mocks.listRemoteServers.mockResolvedValue({ items: [SERVER] })

    const wrapper = mountView()
    await flushPromises()

    expect(wrapper.text()).toContain('家里 NAS')
    expect(wrapper.text()).toContain('192.168.1.10:21')
    expect(wrapper.text()).toContain('在线')
    expect(wrapper.text()).toContain('12ms')
    // 空状态不该再出现
    expect(wrapper.text()).not.toContain('还没有添加服务器')
  })

  it('点小箭头会拉出文件列表', async () => {
    mocks.listRemoteServers.mockResolvedValue({ items: [SERVER] })

    const wrapper = mountView()
    await flushPromises()

    expect(wrapper.find('.remote-drawer').exists()).toBe(false)

    await wrapper.find('.drawer-toggle').trigger('click')
    await flushPromises()

    expect(mocks.remoteFiles).toHaveBeenCalledWith(1, '/')
    expect(wrapper.find('.remote-drawer').exists()).toBe(true)
    expect(wrapper.text()).toContain('hello.bin')
    expect(wrapper.text()).toContain('movies')
  })

  it('再点一次会收起抽屉', async () => {
    mocks.listRemoteServers.mockResolvedValue({ items: [SERVER] })

    const wrapper = mountView()
    await flushPromises()

    await wrapper.find('.drawer-toggle').trigger('click')
    await flushPromises()
    await wrapper.find('.drawer-toggle').trigger('click')
    await flushPromises()

    expect(wrapper.find('.remote-drawer').exists()).toBe(false)
  })

  it('双击文件会建下载任务', async () => {
    mocks.listRemoteServers.mockResolvedValue({ items: [SERVER] })

    const wrapper = mountView()
    await flushPromises()
    await wrapper.find('.drawer-toggle').trigger('click')
    await flushPromises()

    const rows = wrapper.findAll('.file-row')
    const fileRow = rows.find((r) => r.text().includes('hello.bin'))!
    await fileRow.trigger('dblclick')
    await flushPromises()

    expect(mocks.downloadRemoteFile).toHaveBeenCalledWith(1, {
      path: '/hello.bin',
      name: 'hello.bin',
      size: 2048,
    })
  })

  it('双击目录是进入而不是下载', async () => {
    mocks.listRemoteServers.mockResolvedValue({ items: [SERVER] })

    const wrapper = mountView()
    await flushPromises()
    await wrapper.find('.drawer-toggle').trigger('click')
    await flushPromises()

    const dirRow = wrapper.findAll('.file-row').find((r) => r.text().includes('movies'))!
    await dirRow.trigger('dblclick')
    await flushPromises()

    expect(mocks.downloadRemoteFile).not.toHaveBeenCalled()
    expect(mocks.remoteFiles).toHaveBeenCalledWith(1, '/movies')
  })

  /** 按 placeholder 找输入框，比按下标靠谱 */
  function inputByPlaceholder(wrapper: any, placeholder: string) {
    return wrapper.findAll('.el-dialog input').find(
      (i: any) => (i.attributes('placeholder') || '').includes(placeholder),
    )
  }

  function radioByValue(wrapper: any, value: string) {
    return wrapper.findAll('.el-dialog input[type="radio"]').find(
      (i: any) => i.element.value === value,
    )
  }

  async function openDialog(wrapper: any) {
    const addButton = wrapper.findAll('button').find((b: any) => b.text().includes('添加服务器'))!
    await addButton.trigger('click')
    await flushPromises()
  }

  it('添加服务器会提交地址和密码', async () => {
    mocks.createRemoteServer.mockResolvedValue({ ...SERVER, status: 'ok' })

    const wrapper = mountView()
    await flushPromises()
    await openDialog(wrapper)

    await inputByPlaceholder(wrapper, '例如：家里 NAS').setValue('测试')
    await inputByPlaceholder(wrapper, '192.168.1.10').setValue('10.0.0.1')
    await inputByPlaceholder(wrapper, '匿名 FTP').setValue('u')

    // 密码框是唯一一个 type=password 的
    const password = wrapper.findAll('.el-dialog input[type="password"]')[0]
    await password.setValue('p')

    const submit = wrapper.findAll('button').find((b) => b.text().includes('添加并连接'))!
    await submit.trigger('click')
    await flushPromises()

    expect(mocks.createRemoteServer).toHaveBeenCalled()
    const payload = mocks.createRemoteServer.mock.calls[0][0]
    expect(payload.host).toBe('10.0.0.1')
    expect(payload.credential.password).toBe('p')
    expect(payload.protocol).toBe('ftp')
  })

  it('SFTP 协议下会出现私钥输入框，FTPS 选项消失', async () => {
    const wrapper = mountView()
    await flushPromises()
    await openDialog(wrapper)

    expect(wrapper.text()).toContain('FTPS（显式 TLS）')

    await radioByValue(wrapper, 'sftp').setValue()
    await flushPromises()

    expect(wrapper.text()).toContain('私钥')
    expect(wrapper.text()).not.toContain('FTPS（显式 TLS）')
  })
})
