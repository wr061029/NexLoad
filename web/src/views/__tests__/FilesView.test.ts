import { describe, expect, it, vi, beforeEach } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import ElementPlus, { ElMessageBox } from 'element-plus'

const mocks = vi.hoisted(() => ({
  listFiles: vi.fn(),
  deleteFile: vi.fn(),
  moveFile: vi.fn(),
  cleanCache: vi.fn(),
  fileRawUrl: vi.fn((path: string) => '/api/files/raw?path=' + encodeURIComponent(path)),
  archiveUrl: vi.fn(
    (paths: string[]) => '/api/files/archive?' + paths.map((p) => 'path=' + encodeURIComponent(p)).join('&'),
  ),
  makeDir: vi.fn(),
  uploadFile: vi.fn(),
  // 上传到网盘那条路（含目标目录选择器）
  cloudAccounts: vi.fn(),
  cloudFiles: vi.fn(),
  startUpload: vi.fn(),
  getUpload: vi.fn(),
}))

vi.mock('../../api', () => ({
  ApiError: class extends Error {
    status = 0
  },
  api: {
    listFiles: mocks.listFiles,
    deleteFile: mocks.deleteFile,
    moveFile: mocks.moveFile,
    cleanCache: mocks.cleanCache,
    fileRawUrl: mocks.fileRawUrl,
    archiveUrl: mocks.archiveUrl,
    makeDir: mocks.makeDir,
    uploadFile: mocks.uploadFile,
    cloudAccounts: mocks.cloudAccounts,
    cloudFiles: mocks.cloudFiles,
    startUpload: mocks.startUpload,
    getUpload: mocks.getUpload,
  },
}))

vi.mock('vue-router', () => ({
  useRouter: () => ({ push: vi.fn() }),
}))

import FilesView from '../FilesView.vue'

function listing(overrides: Record<string, unknown> = {}) {
  return {
    path: '',
    root: 'D:/NexLoad/downloads',
    count: 2,
    size: 2048,
    cache: { size: 0, files: 0 },
    items: [
      { name: 'movie', path: 'movie', is_dir: true, size: 0, mtime: 1_700_000_000 },
      { name: 'a.iso', path: 'a.iso', is_dir: false, size: 2048, mtime: 1_700_000_000 },
    ],
    ...overrides,
  }
}

function mountView() {
  return mount(FilesView, { global: { plugins: [ElementPlus] } })
}

describe('FilesView', () => {
  beforeEach(() => {
    mocks.listFiles.mockResolvedValue(listing())
    mocks.deleteFile.mockResolvedValue({ ok: true, path: 'a.iso', cache: { size: 0, files: 0 } })
    mocks.cleanCache.mockResolvedValue({
      ok: true,
      removed: { size: 4096, files: 3 },
      kept: 1,
      forced: false,
    })
    vi.spyOn(ElMessageBox, 'confirm').mockResolvedValue('confirm')
  })

  it('列出文件与目录，目录在前', async () => {
    const wrapper = mountView()
    await flushPromises()

    const rows = wrapper.findAll('.file-row')
    expect(rows).toHaveLength(2)
    expect(rows[0].text()).toContain('movie')
    expect(rows[1].text()).toContain('a.iso')
    expect(rows[1].text()).toContain('2.0 KB')
  })

  it('空目录给出提示', async () => {
    mocks.listFiles.mockResolvedValue(listing({ items: [], count: 0, size: 0 }))
    const wrapper = mountView()
    await flushPromises()

    expect(wrapper.text()).toContain('这个目录是空的')
  })

  it('右键弹出菜单，含下载、移动与删除', async () => {
    const wrapper = mountView()
    await flushPromises()

    await wrapper.findAll('.file-row')[1].trigger('contextmenu')
    const menu = wrapper.find('.context-menu')
    expect(menu.exists()).toBe(true)
    expect(menu.text()).toContain('下载到本机')
    expect(menu.text()).toContain('移动到')
    expect(menu.text()).toContain('删除')
  })

  it('删除走右键菜单，调用接口并刷新', async () => {
    const wrapper = mountView()
    await flushPromises()
    mocks.listFiles.mockClear()

    await wrapper.findAll('.file-row')[1].trigger('contextmenu')
    const deleteButton = wrapper.findAll('.context-item').find((b) => b.text().includes('删除'))
    await deleteButton!.trigger('click')
    await flushPromises()

    expect(mocks.deleteFile).toHaveBeenCalledWith('a.iso', false)
    expect(mocks.listFiles).toHaveBeenCalled()
  })

  it('双击文件夹进入子目录', async () => {
    const wrapper = mountView()
    await flushPromises()
    mocks.listFiles.mockClear()
    mocks.listFiles.mockResolvedValue(listing({ path: 'movie', items: [], count: 0 }))

    await wrapper.findAll('.file-row')[0].trigger('dblclick')
    await flushPromises()

    expect(mocks.listFiles).toHaveBeenCalledWith('movie')
  })

  it('有缓存时显示提示条并能清理', async () => {
    mocks.listFiles.mockResolvedValue(listing({ cache: { size: 4096, files: 3 } }))
    const wrapper = mountView()
    await flushPromises()

    expect(wrapper.text()).toContain('分片缓存')
    expect(wrapper.text()).toContain('4.0 KB')

    const cleanButton = wrapper.findAll('button').find((b) => b.text().includes('清理缓存'))
    await cleanButton!.trigger('click')
    await flushPromises()

    expect(mocks.cleanCache).toHaveBeenCalled()
  })

  it('下载到本机用的是后端直链，不经过 JS 中转', async () => {
    const wrapper = mountView()
    await flushPromises()

    await wrapper.findAll('.file-row')[1].trigger('contextmenu')
    const downloadItem = wrapper.findAll('.context-item').find((b) => b.text().includes('下载到本机'))
    await downloadItem!.trigger('click')

    expect(mocks.fileRawUrl).toHaveBeenCalledWith('a.iso')
  })

  /* ------------------------------ 批量操作 ------------------------------ */

  it('勾选后出现批量操作条并统计数量与大小', async () => {
    const wrapper = mountView()
    await flushPromises()

    expect(wrapper.find('.batch-bar').exists()).toBe(false)

    await wrapper.findAll('.file-row')[1].find('input[type="checkbox"]').setValue(true)
    await flushPromises()

    const bar = wrapper.find('.batch-bar')
    expect(bar.exists()).toBe(true)
    expect(bar.text()).toContain('已选 1 项')
    expect(bar.text()).toContain('2.0 KB')
  })

  it('打包下载会请求 archive 接口并带上所有选中路径', async () => {
    const wrapper = mountView()
    await flushPromises()

    // 选中目录和文件各一个
    await wrapper.findAll('.file-row')[0].find('input[type="checkbox"]').setValue(true)
    await wrapper.findAll('.file-row')[1].find('input[type="checkbox"]').setValue(true)
    await flushPromises()

    const button = wrapper.findAll('button').find((b) => b.text().includes('打包下载'))
    await button!.trigger('click')

    expect(mocks.archiveUrl).toHaveBeenCalledWith(['movie', 'a.iso'])
  })

  it('全选与取消选择', async () => {
    const wrapper = mountView()
    await flushPromises()

    const headerCheckbox = wrapper.find('.table-head input[type="checkbox"]')
    await headerCheckbox.setValue(true)
    await flushPromises()
    expect(wrapper.find('.batch-bar').text()).toContain('已选 2 项')

    const clear = wrapper.findAll('button').find((b) => b.text().includes('取消选择'))
    await clear!.trigger('click')
    await flushPromises()
    expect(wrapper.find('.batch-bar').exists()).toBe(false)
  })

  it('批量删除会对每个选中项调用删除接口', async () => {
    const wrapper = mountView()
    await flushPromises()

    await wrapper.findAll('.file-row')[0].find('input[type="checkbox"]').setValue(true)
    await wrapper.findAll('.file-row')[1].find('input[type="checkbox"]').setValue(true)
    await flushPromises()

    const button = wrapper.findAll('button').find((b) => b.text().includes('批量删除'))
    await button!.trigger('click')
    await flushPromises()

    expect(mocks.deleteFile).toHaveBeenCalledWith('movie', true)
    expect(mocks.deleteFile).toHaveBeenCalledWith('a.iso', false)
  })

  it('全选后换目录会清空选择，避免误删', async () => {
    const wrapper = mountView()
    await flushPromises()

    await wrapper.find('.table-head input[type="checkbox"]').setValue(true)
    await flushPromises()
    expect(wrapper.find('.batch-bar').exists()).toBe(true)

    mocks.listFiles.mockResolvedValue(listing({ path: 'movie', items: [], count: 0 }))
    await wrapper.findAll('.file-row')[0].trigger('dblclick')
    await flushPromises()

    expect(wrapper.find('.batch-bar').exists()).toBe(false)
  })

  /* ------------------------------ 搜索与排序 ------------------------------ */

  function threeFiles() {
    return listing({
      items: [
        { name: 'movie', path: 'movie', is_dir: true, size: 0, mtime: 1_700_000_000 },
        { name: 'big.iso', path: 'big.iso', is_dir: false, size: 3000, mtime: 1_700_000_100 },
        { name: 'small.iso', path: 'small.iso', is_dir: false, size: 100, mtime: 1_700_000_050 },
      ],
    })
  }

  async function toggleSort(wrapper: ReturnType<typeof mountView>, label: string) {
    const button = wrapper.findAll('.th-sort').find((b) => b.text().includes(label))
    await button!.trigger('click')
    await flushPromises()
  }

  it('搜索只保留匹配项', async () => {
    mocks.listFiles.mockResolvedValue(threeFiles())
    const wrapper = mountView()
    await flushPromises()

    await wrapper.find('.toolbar-search input').setValue('iso')
    await flushPromises()

    const names = wrapper.findAll('.file-row').map((r) => r.text())
    expect(names).toHaveLength(2)
    expect(names.join()).toContain('big.iso')
    expect(names.join()).not.toContain('movie')
    expect(wrapper.text()).toContain('筛选出 2 / 3')
  })

  it('搜索无结果时给出提示并能清除', async () => {
    mocks.listFiles.mockResolvedValue(threeFiles())
    const wrapper = mountView()
    await flushPromises()

    await wrapper.find('.toolbar-search input').setValue('zzz')
    await flushPromises()

    expect(wrapper.find('.file-row').exists()).toBe(false)
    expect(wrapper.text()).toContain('没有匹配')

    await wrapper.find('.link-button').trigger('click')
    await flushPromises()
    expect(wrapper.findAll('.file-row')).toHaveLength(3)
  })

  it('按大小排序：默认降序，再点一次升序', async () => {
    mocks.listFiles.mockResolvedValue(threeFiles())
    const wrapper = mountView()
    await flushPromises()

    await toggleSort(wrapper, '大小')
    let names = wrapper.findAll('.file-row').map((r) => r.text())
    // 目录恒在前；文件按大小从大到小
    expect(names[0]).toContain('movie')
    expect(names[1]).toContain('big.iso')
    expect(names[2]).toContain('small.iso')

    await toggleSort(wrapper, '大小')
    names = wrapper.findAll('.file-row').map((r) => r.text())
    expect(names[1]).toContain('small.iso')
    expect(names[2]).toContain('big.iso')
  })

  it('按修改时间排序', async () => {
    mocks.listFiles.mockResolvedValue(threeFiles())
    const wrapper = mountView()
    await flushPromises()

    await toggleSort(wrapper, '修改时间')
    const names = wrapper.findAll('.file-row').map((r) => r.text())
    // 默认降序：最新的在前
    expect(names[1]).toContain('big.iso')
    expect(names[2]).toContain('small.iso')
  })

  it('搜索状态下全选只选可见项，不会误删看不见的文件', async () => {
    mocks.listFiles.mockResolvedValue(threeFiles())
    const wrapper = mountView()
    await flushPromises()

    await wrapper.find('.toolbar-search input').setValue('iso')
    await flushPromises()

    await wrapper.find('.table-head input[type="checkbox"]').setValue(true)
    await flushPromises()

    expect(wrapper.find('.batch-bar').text()).toContain('已选 2 项')

    const button = wrapper.findAll('button').find((b) => b.text().includes('批量删除'))
    await button!.trigger('click')
    await flushPromises()

    expect(mocks.deleteFile).toHaveBeenCalledTimes(2)
    expect(mocks.deleteFile).not.toHaveBeenCalledWith('movie', true)
  })

  it('换目录会清掉搜索词', async () => {
    mocks.listFiles.mockResolvedValue(threeFiles())
    const wrapper = mountView()
    await flushPromises()

    // 搜 movie，此时列表里只剩那个目录，才能双击进去
    await wrapper.find('.toolbar-search input').setValue('movie')
    await flushPromises()

    mocks.listFiles.mockResolvedValue(listing({ path: 'movie', items: [], count: 0 }))
    await wrapper.findAll('.file-row')[0].trigger('dblclick')
    await flushPromises()

    const input = wrapper.find('.toolbar-search input').element as HTMLInputElement
    expect(input.value).toBe('')
  })

  /* ------------------------------ 上传 / 新建文件夹 ------------------------------ */

it('每行按扩展名显示不同图标', async () => {
    const wrapper = mountView()
    await flushPromises()

    const icons = wrapper.findAll('img.filetype-icon')
    expect(icons.length).toBe(2)

    // 目录 → folder；a.iso → archive（镜像归到压缩包/镜像那一类）
    expect(icons[0].attributes('data-kind')).toBe('folder')
    expect(icons[1].attributes('data-kind')).toBe('archive')
    expect(icons[1].attributes('src')).toBeTruthy()
  })
  it('工具栏不再有上传 / 新建文件夹按钮，改到右键空白处', async () => {
    const wrapper = mountView()
    await flushPromises()

    const toolbarText = wrapper.findAll('.page-title button').map((b) => b.text()).join(' ')
    expect(toolbarText).not.toContain('上传文件')
    expect(toolbarText).not.toContain('上传文件夹')
    expect(toolbarText).not.toContain('新建文件夹')

    await wrapper.find('section.panel').trigger('contextmenu')
    const menu = wrapper.find('.context-menu')
    expect(menu.text()).toContain('上传文件')
    expect(menu.text()).toContain('上传文件夹')
    expect(menu.text()).toContain('新建文件夹')
  })

  it('两个 file input：一个普通、一个选文件夹', async () => {
    const wrapper = mountView()
    await flushPromises()

    const inputs = wrapper.findAll('input[type="file"]')
    expect(inputs.length).toBe(2)
    expect(inputs.some((i) => i.attributes('webkitdirectory') !== undefined)).toBe(true)
  })

  it('右键空白处新建文件夹会调用接口并刷新', async () => {
    mocks.makeDir.mockResolvedValue({ ok: true, name: '新目录', path: '新目录' })

    const wrapper = mountView()
    await flushPromises()
    mocks.listFiles.mockClear()

    await wrapper.find('section.panel').trigger('contextmenu')
    const entry = wrapper.findAll('.context-item').find((b) => b.text().includes('新建文件夹'))
    await entry!.trigger('click')
    await flushPromises()

    const input = wrapper.find('.el-dialog input')
    await input.setValue('新目录')

    const create = wrapper.findAll('button').find((b) => b.text().trim() === '创建')
    await create!.trigger('click')
    await flushPromises()

    expect(mocks.makeDir).toHaveBeenCalledWith('', '新目录')
    expect(mocks.listFiles).toHaveBeenCalled()
  })

  it('右键「移动到…」选目标目录后会调用 moveFile', async () => {
    mocks.listFiles.mockImplementation(async (path: string) =>
      path === 'movie' ? listing({ path: 'movie', items: [], count: 0 }) : listing(),
    )
    mocks.moveFile.mockResolvedValue({ ok: true, name: 'a.iso', path: 'movie/a.iso' })

    const wrapper = mountView()
    await flushPromises()

    await wrapper.findAll('.file-row')[1].trigger('contextmenu')
    const entry = wrapper.findAll('.context-item').find((b) => b.text().includes('移动到'))
    await entry!.trigger('click')
    await flushPromises()

    // 对话框里进入目标目录 movie
    const dirRow = wrapper.findAll('.picker-row').find((r) => r.text().includes('movie'))
    await dirRow!.trigger('click')
    await flushPromises()

    const confirm = wrapper.findAll('button').find((b) => b.text().includes('移到这里'))
    await confirm!.trigger('click')
    await flushPromises()

    expect(mocks.moveFile).toHaveBeenCalledWith('a.iso', 'movie')
  })

  /* ------------------------------ 上传到网盘：目标目录选择器 ------------------------------ */

  const ACCOUNT = {
    id: 1,
    provider: 'baidu',
    provider_label: '百度网盘',
    name: '我的百度',
    status: 'ok',
    credential: {},
    checked_at: null,
  }

  function dirsAt(path: string) {
    if (path === '/' || path === 'root') {
      return {
        provider: 'baidu',
        path: 'root',
        items: [
          { file_id: '11', nav_id: '/apps', name: 'apps', is_dir: true, size: 0, updated_at: '', path: '/apps' },
          { file_id: '22', nav_id: '/我的资源', name: '我的资源', is_dir: true, size: 0, updated_at: '', path: '/我的资源' },
          { file_id: '33', name: 'a.txt', is_dir: false, size: 10, updated_at: '', path: '/a.txt' },
        ],
        next_marker: '',
      }
    }
    return {
      provider: 'baidu',
      path,
      items: [
        { file_id: '44', nav_id: path + '/NexLoad', name: 'NexLoad', is_dir: true, size: 0, updated_at: '', path: path + '/NexLoad' },
      ],
      next_marker: '',
    }
  }

  async function openUploadDialog(wrapper: any) {
    const row = wrapper.findAll('.file-row').find((r: any) => r.text().includes('a.iso'))!
    await row.trigger('contextmenu')
    const entry = wrapper.findAll('.context-item').find((b: any) => b.text().includes('上传到网盘'))!
    await entry.trigger('click')
    await flushPromises()
  }

  it('选择目录会列出网盘里的文件夹（只列目录，不列文件）', async () => {
    mocks.cloudAccounts.mockResolvedValue({ items: [ACCOUNT] })
    mocks.cloudFiles.mockImplementation(async (_id: number, path: string) => dirsAt(path))

    const wrapper = mountView()
    await flushPromises()
    await openUploadDialog(wrapper)

    const pick = wrapper.findAll('button').find((b) => b.text().trim() === '选择')!
    await pick.trigger('click')
    await flushPromises()

    expect(mocks.cloudFiles).toHaveBeenCalledWith(1, '/')
    const rows = wrapper.findAll('.picker-row')
    expect(rows.length).toBe(2)                       // apps / 我的资源
    expect(rows.map((r) => r.text()).join(' ')).not.toContain('a.txt')
  })

  it('点文件夹进入下一层，确认后回填目标目录并用于上传', async () => {
    mocks.cloudAccounts.mockResolvedValue({ items: [ACCOUNT] })
    mocks.cloudFiles.mockImplementation(async (_id: number, path: string) => dirsAt(path))
    mocks.startUpload.mockResolvedValue({
      id: 'job1', path: 'a.iso', name: 'a.iso', size: 100, sent: 0,
      percent: 0, remote_dir: '', account_id: 1, provider: 'baidu',
      status: 'uploading', error: '', started_at: 0,
    })
    mocks.getUpload.mockResolvedValue({
      id: 'job1', path: 'a.iso', name: 'a.iso', size: 100, sent: 100,
      percent: 100, remote_dir: '', account_id: 1, provider: 'baidu',
      status: 'done', error: '', started_at: 0,
    })

    const wrapper = mountView()
    await flushPromises()
    await openUploadDialog(wrapper)

    await wrapper.findAll('button').find((b) => b.text().trim() === '选择')!.trigger('click')
    await flushPromises()

    // 进入 apps → 出现 NexLoad
    await wrapper.findAll('.picker-row')[0].trigger('click')
    await flushPromises()
    expect(mocks.cloudFiles).toHaveBeenLastCalledWith(1, '/apps')

    await wrapper.findAll('.picker-row')[0].trigger('click')
    await flushPromises()
    expect(mocks.cloudFiles).toHaveBeenLastCalledWith(1, '/apps/NexLoad')

    // 在这里上传 → 回填
    await wrapper.findAll('button').find((b) => b.text().includes('在这里上传'))!.trigger('click')
    await flushPromises()

    const dirInput = wrapper
      .findAll('.el-dialog input')
      .find((i) => (i.element as HTMLInputElement).value === '/apps/NexLoad')
    expect(dirInput).toBeTruthy()

    // 开始上传时带上选好的目录
    await wrapper.findAll('button').find((b) => b.text().includes('开始上传'))!.trigger('click')
    await flushPromises()

    expect(mocks.startUpload).toHaveBeenCalledWith(1, 'a.iso', '/apps/NexLoad')
  })

  it('没有网盘账号时「选择」按钮不可用', async () => {
    mocks.cloudAccounts.mockResolvedValue({ items: [] })

    const wrapper = mountView()
    await flushPromises()
    await openUploadDialog(wrapper)

    const pick = wrapper.findAll('button').find((b) => b.text().trim() === '选择')!
    expect(pick.attributes('disabled')).toBeDefined()
  })
})
