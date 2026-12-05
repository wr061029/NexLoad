<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Back, Delete, Download, Refresh, Search } from '@element-plus/icons-vue'

import { api, ApiError } from '../api'
import FileTypeIcon from '../components/FileTypeIcon.vue'
import { formatBytes } from '../taskui'
import type { CloudAccount, CloudFile, FileItem, FileListing, UploadJob } from '../types'

const router = useRouter()

const loading = ref(true)
const data = ref<FileListing | null>(null)
const currentPath = ref('')
const selected = ref<Set<string>>(new Set())

// 搜索与排序只作用于当前目录（数据已经全在内存里，不需要问后端）
const query = ref('')
type SortKey = 'name' | 'size' | 'mtime'
const sortKey = ref<SortKey>('name')
const sortDir = ref<'asc' | 'desc'>('asc')

// 右键菜单（文件行）与右键菜单（空白处）。两个菜单同一时刻只开一个。
const menu = reactive({ visible: false, x: 0, y: 0, item: null as FileItem | null })
const areaMenu = reactive({ visible: false, x: 0, y: 0 })

const items = computed(() => data.value?.items ?? [])
const cache = computed(() => data.value?.cache ?? { files: 0, size: 0 })

/** 过滤 + 排序后的行。目录永远排在文件前面，组内再按所选字段排。 */
const visibleItems = computed(() => {
  const keyword = query.value.trim().toLowerCase()
  const filtered = keyword
    ? items.value.filter((i) => i.name.toLowerCase().includes(keyword))
    : items.value

  const factor = sortDir.value === 'asc' ? 1 : -1
  return [...filtered].sort((a, b) => {
    if (a.is_dir !== b.is_dir) return a.is_dir ? -1 : 1
    if (sortKey.value === 'name') {
      return a.name.localeCompare(b.name, 'zh-Hans-CN') * factor
    }
    if (sortKey.value === 'size') return (a.size - b.size) * factor
    return (a.mtime - b.mtime) * factor
  })
})

const selectedItems = computed(() => items.value.filter((i) => selected.value.has(i.path)))
const selectedSize = computed(() => selectedItems.value.reduce((sum, i) => sum + i.size, 0))

// 选中但被搜索过滤掉的数量：批量操作前要让用户知道，否则会"删得比看到的多"
const hiddenSelected = computed(() => {
  const visible = new Set(visibleItems.value.map((i) => i.path))
  return selectedItems.value.filter((i) => !visible.has(i.path)).length
})

// 全选只针对当前可见的行
const allSelected = computed(
  () => visibleItems.value.length > 0 && visibleItems.value.every((i) => selected.value.has(i.path)),
)
const someSelected = computed(
  () => visibleItems.value.some((i) => selected.value.has(i.path)) && !allSelected.value,
)

function toggleSort(key: SortKey) {
  if (sortKey.value === key) {
    sortDir.value = sortDir.value === 'asc' ? 'desc' : 'asc'
    return
  }
  sortKey.value = key
  // 名称默认升序，大小/时间默认降序（先看最大、最新的）
  sortDir.value = key === 'name' ? 'asc' : 'desc'
}

function sortArrow(key: SortKey): string {
  if (sortKey.value !== key) return ''
  return sortDir.value === 'asc' ? '↑' : '↓'
}

/** 面包屑："" → 根，其余按 / 拆开 */
const crumbs = computed(() => {
  const parts = currentPath.value ? currentPath.value.split('/') : []
  const list = [{ label: '下载目录', path: '' }]
  let acc = ''
  for (const part of parts) {
    acc = acc ? `${acc}/${part}` : part
    list.push({ label: part, path: acc })
  }
  return list
})

onMounted(() => {
  load('')
  window.addEventListener('click', hideMenus)
  window.addEventListener('scroll', hideMenus, true)
})

onBeforeUnmount(() => {
  window.removeEventListener('click', hideMenus)
  window.removeEventListener('scroll', hideMenus, true)
})

async function load(path: string) {
  loading.value = true
  try {
    data.value = await api.listFiles(path)
    currentPath.value = data.value.path
    // 换目录后旧的选中项已经不在了，清掉免得误删
    selected.value = new Set()
    // 搜索词也不该跨目录带着走，否则换个目录就"什么都没有"
    query.value = ''
  } catch (e) {
    if (e instanceof ApiError && e.status === 401) {
      router.push({ name: 'login' })
      return
    }
    ElMessage.error(e instanceof Error ? e.message : '读取失败')
  } finally {
    loading.value = false
  }
}

function open(item: FileItem) {
  if (item.is_dir) {
    load(item.path)
    return
  }
  download(item)
}

function up() {
  const parts = currentPath.value.split('/').filter(Boolean)
  parts.pop()
  load(parts.join('/'))
}

function hideMenus() {
  menu.visible = false
  areaMenu.visible = false
}

function openMenu(event: MouseEvent, item: FileItem) {
  event.preventDefault()
  event.stopPropagation()
  hideMenus()
  const width = 180
  const height = 260
  menu.x = Math.min(event.clientX, window.innerWidth - width - 8)
  menu.y = Math.min(event.clientY, window.innerHeight - height - 8)
  menu.item = item
  menu.visible = true
}

/** 右键"卡片"（列表空白处）：上传 / 新建文件夹这类"作用于当前目录"的操作 */
function openAreaMenu(event: MouseEvent) {
  event.preventDefault()
  hideMenus()
  const width = 180
  const height = 170
  areaMenu.x = Math.min(event.clientX, window.innerWidth - width - 8)
  areaMenu.y = Math.min(event.clientY, window.innerHeight - height - 8)
  areaMenu.visible = true
}

/* ---------------------------------------------------------------- 选择 */

function toggleOne(item: FileItem) {
  const next = new Set(selected.value)
  if (next.has(item.path)) next.delete(item.path)
  else next.add(item.path)
  selected.value = next
}

function toggleAll() {
  // 只对当前可见的行生效：搜索状态下"全选"如果连看不见的也选上，
  // 后面的批量删除就会删掉用户没看到的东西。
  const next = new Set(selected.value)
  if (allSelected.value) {
    for (const item of visibleItems.value) next.delete(item.path)
  } else {
    for (const item of visibleItems.value) next.add(item.path)
  }
  selected.value = next
}

function clearSelection() {
  selected.value = new Set()
}

/* ---------------------------------------------------------------- 下载 */

function triggerDownload(url: string) {
  const link = document.createElement('a')
  link.href = url
  document.body.appendChild(link)
  link.click()
  link.remove()
}

function download(item: FileItem) {
  if (item.is_dir) {
    ElMessage.info('单个文件夹请用「打包下载」，或选中后打包')
    return
  }
  triggerDownload(api.fileRawUrl(item.path))
}

function downloadArchive(list: FileItem[]) {
  if (!list.length) return
  triggerDownload(api.archiveUrl(list.map((i) => i.path)))
}

function downloadSelected() {
  if (!selectedItems.value.length) return
  downloadArchive(selectedItems.value)
  ElMessage.success(`正在打包 ${selectedItems.value.length} 项，浏览器会开始下载`)
}

/* ---------------------------------------------------------------- 上传到服务器 / 新建文件夹 */

const fileInput = ref<HTMLInputElement | null>(null)
const folderInput = ref<HTMLInputElement | null>(null)

const uploader = reactive({
  running: false,
  total: 0,
  done: 0,
  current: '',
  percent: 0,
  failed: [] as string[],
})

const mkdir = reactive({ visible: false, name: '', busy: false })

// 「移动到…」：在下载目录里选一个目标文件夹
const move = reactive({
  visible: false,
  item: null as FileItem | null,
  path: '',
  dirs: [] as FileItem[],
  loading: false,
  busy: false,
})

const moveSourceParent = computed(() => {
  const path = move.item?.path || ''
  const cut = path.lastIndexOf('/')
  return cut === -1 ? '' : path.slice(0, cut)
})

// 目标就是它现在所在目录时没必要发请求（后端也会拒）
const moveBlocked = computed(() => !move.item || move.path === moveSourceParent.value)

function moveIntoItself(dir: FileItem): boolean {
  const source = move.item
  if (!source?.is_dir) return false
  return dir.path === source.path || dir.path.startsWith(source.path + '/')
}

function pickFiles() {
  fileInput.value?.click()
}

function pickFolder() {
  folderInput.value?.click()
}

async function uploadPicked(event: Event) {
  const input = event.target as HTMLInputElement
  const list = Array.from(input.files || [])
  input.value = ''
  if (!list.length) return

  uploader.running = true
  uploader.total = list.length
  uploader.done = 0
  uploader.current = ''
  uploader.percent = 0
  uploader.failed = []

  for (const file of list) {
    // 文件夹上传时 webkitRelativePath 是 "文件夹/子目录/文件"，目录部分要保留
    const full = (file as File & { webkitRelativePath?: string }).webkitRelativePath || file.name
    const parts = full.split('/')
    parts.pop()
    const relative = parts.join('/')

    uploader.current = full
    uploader.percent = 0

    try {
      await api.uploadFile(currentPath.value, relative, file, (ratio) => {
        uploader.percent = Math.round(ratio * 100)
      })
    } catch (e) {
      uploader.failed.push(`${file.name}: ${e instanceof Error ? e.message : '失败'}`)
    }
    uploader.done += 1
  }

  uploader.running = false
  await load(currentPath.value)

  if (uploader.failed.length) {
    ElMessage.error(
      uploader.total === uploader.failed.length
        ? `上传失败：${uploader.failed[0]}`
        : `成功 ${uploader.total - uploader.failed.length} 个，失败 ${uploader.failed.length} 个：${uploader.failed[0]}`,
    )
  } else {
    ElMessage.success(`已上传 ${uploader.total} 个文件`)
  }
}

async function submitMkdir() {
  const name = mkdir.name.trim()
  if (!name) {
    ElMessage.warning('文件夹名不能为空')
    return
  }

  mkdir.busy = true
  try {
    await api.makeDir(currentPath.value, name)
    mkdir.visible = false
    mkdir.name = ''
    await load(currentPath.value)
    ElMessage.success('已创建')
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '创建失败')
  } finally {
    mkdir.busy = false
  }
}

/* ---------------------------------------------------------------- 移动 */

async function openMove(item: FileItem) {
  move.item = item
  move.visible = true
  move.path = currentPath.value
  await loadMoveDirs(currentPath.value)
}

async function loadMoveDirs(path: string) {
  move.loading = true
  try {
    const data = await api.listFiles(path)
    // 只列目录：文件不能当移动的目标
    move.dirs = data.items.filter((item) => item.is_dir)
    move.path = data.path
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '读取目录失败')
    move.dirs = []
  } finally {
    move.loading = false
  }
}

function moveEnter(dir: FileItem) {
  if (moveIntoItself(dir)) return
  loadMoveDirs(dir.path)
}

function moveUp() {
  const parts = move.path.split('/').filter(Boolean)
  parts.pop()
  loadMoveDirs(parts.join('/'))
}

async function submitMove() {
  if (!move.item || moveBlocked.value) return

  move.busy = true
  try {
    await api.moveFile(move.item.path, move.path)
    const where = move.path || '下载目录'
    move.visible = false
    await load(currentPath.value)
    ElMessage.success(`已移动到「${where}」`)
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '移动失败')
  } finally {
    move.busy = false
  }
}

/* ---------------------------------------------------------------- 上传到网盘 */

const upload = reactive({
  visible: false,
  item: null as FileItem | null,
  accounts: [] as CloudAccount[],
  accountId: 0,
  remoteDir: '/',
  job: null as UploadJob | null,
  busy: false,
})
let uploadTimer: number | null = null

/* 目标目录选择器：浏览网盘目录，选一个作为上传目标 */
const picker = reactive({
  visible: false,
  path: '/',
  dirs: [] as CloudFile[],
  loading: false,
})

async function loadPicker(path: string) {
  picker.loading = true
  try {
    const data = await api.cloudFiles(upload.accountId, path || '/')
    picker.dirs = (data.items || []).filter((item) => item.is_dir)
    // 后端对根目录回的是 "root"，界面上要显示成 "/"
    picker.path = data.path === 'root' || !data.path ? '/' : data.path
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '读取网盘目录失败')
    picker.dirs = []
  } finally {
    picker.loading = false
  }
}

function openPicker() {
  if (!upload.accountId) {
    ElMessage.warning('先选一个网盘账号')
    return
  }
  picker.visible = true
  loadPicker(upload.remoteDir || '/')
}

function pickerEnter(dir: CloudFile) {
  // 进目录用 nav_id：百度是绝对路径，和 file_id（fs_id）不是一回事
  loadPicker(dir.nav_id || dir.path || dir.file_id)
}

function pickerUp() {
  if (picker.path === '/' || !picker.path) return
  const parent = picker.path.replace(/\/[^/]+\/?$/, '')
  loadPicker(parent || '/')
}

function pickerConfirm() {
  upload.remoteDir = picker.path === '/' ? '/' : picker.path
  picker.visible = false
}

function pickerCrumbLabel(path: string) {
  return path === '/' ? '根目录' : path
}

async function openUpload(item: FileItem) {
  if (item.is_dir) {
    ElMessage.info('文件夹暂不支持上传，请先进入目录逐个上传')
    return
  }

  upload.item = item
  upload.job = null
  upload.remoteDir = '/'
  upload.visible = true
  upload.busy = false

  try {
    const data = await api.cloudAccounts()
    upload.accounts = data.items
    upload.accountId = upload.accounts[0]?.id ?? 0
    if (!upload.accounts.length) {
      ElMessage.warning('还没有绑定网盘账号，先去「网盘下载」页绑定')
    }
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '读取网盘账号失败')
  }
}

async function submitUpload() {
  if (!upload.item || !upload.accountId) {
    ElMessage.warning('先选一个网盘账号')
    return
  }

  upload.busy = true
  try {
    upload.job = await api.startUpload(upload.accountId, upload.item.path, upload.remoteDir)
    watchUpload(upload.job.id)
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '上传失败')
  } finally {
    upload.busy = false
  }
}

function watchUpload(jobId: string) {
  if (uploadTimer !== null) window.clearInterval(uploadTimer)
  uploadTimer = window.setInterval(async () => {
    try {
      const job = await api.getUpload(jobId)
      upload.job = job
      if (job.status !== 'uploading') {
        if (uploadTimer !== null) window.clearInterval(uploadTimer)
        uploadTimer = null
        if (job.status === 'done') ElMessage.success(`已上传：${job.name}`)
        else if (job.status === 'failed') ElMessage.error(job.error || '上传失败')
      }
    } catch {
      if (uploadTimer !== null) window.clearInterval(uploadTimer)
      uploadTimer = null
    }
  }, 700)
}

onBeforeUnmount(() => {
  if (uploadTimer !== null) window.clearInterval(uploadTimer)
})

/* ---------------------------------------------------------------- 删除 */

async function remove(item: FileItem) {
  const what = item.is_dir ? `文件夹「${item.name}」及里面所有文件` : `文件「${item.name}」`
  try {
    await ElMessageBox.confirm(`确定删除${what}？服务器上的数据会直接消失，无法恢复。`, '删除', {
      type: 'warning',
      confirmButtonText: '删除',
      cancelButtonText: '取消',
    })
  } catch {
    return
  }
  await deleteMany([item], false)
}

async function removeSelected() {
  const list = selectedItems.value
  if (!list.length) return

  const hiddenNote = hiddenSelected.value
    ? `（其中 ${hiddenSelected.value} 项被搜索过滤掉了，不在当前列表里）`
    : ''

  try {
    await ElMessageBox.confirm(
      `确定删除选中的 ${list.length} 项（共 ${formatBytes(selectedSize.value)}）${hiddenNote}？` +
        '服务器上的数据会直接消失，无法恢复。',
      '批量删除',
      { type: 'warning', confirmButtonText: '全部删除', cancelButtonText: '取消' },
    )
  } catch {
    return
  }
  await deleteMany(list, true)
}

async function deleteMany(list: FileItem[], silent: boolean) {
  let ok = 0
  const failed: string[] = []

  for (const item of list) {
    try {
      await api.deleteFile(item.path, item.is_dir)
      ok += 1
    } catch (e) {
      failed.push(`${item.name}: ${e instanceof Error ? e.message : '失败'}`)
    }
  }

  await load(currentPath.value)

  if (failed.length) {
    ElMessage.error(
      ok ? `成功 ${ok} 项，失败 ${failed.length} 项：${failed[0]}` : failed[0],
    )
  } else if (!silent) {
    ElMessage.success('已删除')
  } else {
    ElMessage.success(`已删除 ${ok} 项`)
  }
}

/* ---------------------------------------------------------------- 缓存 */

async function cleanCache() {
  try {
    await ElMessageBox.confirm(
      `清理 ${formatBytes(cache.value.size)} 的分片缓存？` +
        '只清理已经没有任务在用的残留分片，正在下载和已暂停的任务不受影响。',
      '清理缓存',
      { type: 'warning', confirmButtonText: '清理', cancelButtonText: '取消' },
    )
  } catch {
    return
  }

  try {
    const result = await api.cleanCache()
    await load(currentPath.value)
    const kept = result.kept ? `，保留了 ${result.kept} 个任务的分片` : ''
    ElMessage.success(`已清理 ${formatBytes(result.removed.size)}${kept}`)
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '清理失败')
  }
}

function formatTime(epoch: number): string {
  const date = new Date(epoch * 1000)
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(
    date.getHours(),
  )}:${pad(date.getMinutes())}`
}
</script>

<template>
  <div>
    <div class="page-title">
      文件管理
      <span class="spacer" />
      <el-button :icon="Refresh" :loading="loading" @click="load(currentPath)">刷新</el-button>
    </div>

    <!-- 真正的 file input，藏在页面上；webkitdirectory 让它变成选文件夹 -->
    <input ref="fileInput" type="file" multiple hidden @change="uploadPicked" />
    <input ref="folderInput" type="file" webkitdirectory multiple hidden
           @change="uploadPicked" />

    <div v-if="uploader.running || uploader.failed.length" class="upload-bar">
      <span class="upload-name">
        上传中 {{ uploader.done }}/{{ uploader.total }} · {{ uploader.current }}
      </span>
      <span class="spacer" />
      <el-progress
        :percentage="uploader.percent"
        :stroke-width="6"
        style="width: 220px"
      />
    </div>

    <div class="toolbar">
      <el-button :icon="Back" :disabled="!currentPath" @click="up">上一级</el-button>
      <nav class="crumbs">
        <template v-for="(crumb, index) in crumbs" :key="crumb.path">
          <button class="crumb" :class="{ current: index === crumbs.length - 1 }" @click="load(crumb.path)">
            {{ crumb.label }}
          </button>
          <span v-if="index < crumbs.length - 1" class="crumb-sep">/</span>
        </template>
      </nav>
      <span class="spacer" />
      <span class="setting-hint" style="margin: 0">
        <template v-if="query.trim()">
          筛选出 {{ visibleItems.length }} / {{ items.length }} 项 · {{ formatBytes(data?.size ?? 0) }}
        </template>
        <template v-else>
          当前目录 {{ items.length }} 项 · {{ formatBytes(data?.size ?? 0) }}
        </template>
      </span>
    </div>

    <div class="toolbar">
      <label class="search-box toolbar-search">
        <el-icon><Search /></el-icon>
        <input v-model="query" placeholder="搜索当前目录的文件名…" />
      </label>
      <el-button v-if="query" text @click="query = ''">清除</el-button>
      <span class="spacer" />
      <span v-if="hiddenSelected" class="setting-hint" style="margin: 0; color: var(--amber)">
        选中项里有 {{ hiddenSelected }} 项被搜索过滤掉了
      </span>
    </div>

    <!-- 批量操作条 -->
    <div v-if="selected.size" class="batch-bar">
      <span class="batch-count">已选 {{ selected.size }} 项 · {{ formatBytes(selectedSize) }}</span>
      <span class="spacer" />
      <el-button size="small" type="primary" :icon="Download" @click="downloadSelected">
        打包下载 ZIP
      </el-button>
      <el-button size="small" type="danger" :icon="Delete" @click="removeSelected">
        批量删除
      </el-button>
      <el-button size="small" text @click="clearSelection">取消选择</el-button>
    </div>

    <div v-if="cache.files" class="cache-bar">
      <span class="cache-icon">◔</span>
      <span>分片缓存 {{ formatBytes(cache.size) }}（{{ cache.files }} 个文件，未完成下载的临时数据）</span>
      <span class="spacer" />
      <el-button size="small" @click="cleanCache">清理缓存</el-button>
    </div>

    <section class="panel" @contextmenu="openAreaMenu">
      <div v-if="loading && !items.length" class="empty">读取中…</div>
      <div v-else-if="!items.length" class="empty">
        这个目录是空的。在这里点右键可以上传文件或新建文件夹。
      </div>
      <div v-else-if="!visibleItems.length" class="empty">
        没有匹配「{{ query }}」的文件。<button class="link-button" @click="query = ''">清除搜索</button>
      </div>

      <div v-else class="table file-table">
        <div class="table-head">
          <el-checkbox
            :model-value="allSelected"
            :indeterminate="someSelected"
            @change="toggleAll"
          />
          <button class="th-sort" @click="toggleSort('name')">
            名称 <span class="sort-arrow">{{ sortArrow('name') }}</span>
          </button>
          <button class="th-sort" @click="toggleSort('size')">
            大小 <span class="sort-arrow">{{ sortArrow('size') }}</span>
          </button>
          <button class="th-sort" @click="toggleSort('mtime')">
            修改时间 <span class="sort-arrow">{{ sortArrow('mtime') }}</span>
          </button>
        </div>

        <div
          v-for="item in visibleItems"
          :key="item.path"
          class="task-row file-row"
          :class="{ picked: selected.has(item.path) }"
          @dblclick="open(item)"
          @contextmenu="openMenu($event, item)"
        >
          <el-checkbox
            :model-value="selected.has(item.path)"
            @change="toggleOne(item)"
            @click.stop
          />

          <span class="cell-name">
            <FileTypeIcon :name="item.name" :is-dir="item.is_dir" :size="20" />
            <span class="name-text" :title="item.path">{{ item.name }}</span>
          </span>

          <span class="cell-speed">{{ item.is_dir ? '—' : formatBytes(item.size) }}</span>
          <span class="cell-speed">{{ formatTime(item.mtime) }}</span>
        </div>
      </div>

      <div class="setting-hint" style="margin-top: 12px">
        双击文件下载到本机；右键文件可下载 / 移动 / 打包 / 删除，右键空白处可上传或新建文件夹。
        服务器目录：{{ data?.root || '—' }}
      </div>
    </section>

    <!-- 右键菜单：文件 / 文件夹 -->
    <div
      v-if="menu.visible && menu.item"
      class="context-menu"
      :style="{ left: menu.x + 'px', top: menu.y + 'px' }"
      @click.stop
      @contextmenu.prevent
    >
      <button v-if="menu.item.is_dir" class="context-item" @click="load(menu.item!.path); hideMenus()">
        <span>▣</span> 打开文件夹
      </button>
      <button v-else class="context-item" @click="download(menu.item!); hideMenus()">
        <span>⤓</span> 下载到本机
      </button>
      <button class="context-item" @click="downloadArchive([menu.item!]); hideMenus()">
        <span>⧉</span> 打包下载
      </button>
      <button class="context-item" @click="openMove(menu.item!); hideMenus()">
        <span>⇄</span> 移动到…
      </button>
      <button v-if="!menu.item.is_dir" class="context-item"
              @click="openUpload(menu.item!); hideMenus()">
        <span>↑</span> 上传到网盘
      </button>
      <button class="context-item danger" @click="remove(menu.item!); hideMenus()">
        <span>✕</span> 删除
      </button>
    </div>

    <!-- 右键菜单：空白处（作用于当前目录） -->
    <div
      v-if="areaMenu.visible"
      class="context-menu"
      :style="{ left: areaMenu.x + 'px', top: areaMenu.y + 'px' }"
      @click.stop
      @contextmenu.prevent
    >
      <button class="context-item" @click="pickFiles(); hideMenus()">
        <span>↑</span> 上传文件
      </button>
      <button class="context-item" @click="pickFolder(); hideMenus()">
        <span>⇪</span> 上传文件夹
      </button>
      <button class="context-item" @click="mkdir.visible = true; hideMenus()">
        <span>＋</span> 新建文件夹
      </button>
      <button class="context-item" @click="load(currentPath); hideMenus()">
        <span>⟳</span> 刷新
      </button>
    </div>

    <!-- 上传到网盘 -->
    <el-dialog v-model="upload.visible" title="上传到网盘" width="480px">
      <div v-if="upload.item" class="dialog-hint">
        把「{{ upload.item.name }}」（{{ formatBytes(upload.item.size) }}）传回网盘。
      </div>

      <el-form label-width="96px">
        <el-form-item label="网盘账号">
          <el-select v-model="upload.accountId" placeholder="选择账号" style="width: 100%">
            <el-option
              v-for="account in upload.accounts"
              :key="account.id"
              :label="`${account.provider_label} · ${account.name}`"
              :value="account.id"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="目标目录">
          <div class="dir-picker-row">
            <el-input v-model="upload.remoteDir" placeholder="/（根目录）" />
            <el-button :disabled="!upload.accountId" @click="openPicker">选择</el-button>
          </div>
          <div class="setting-hint">
            点「选择」浏览网盘目录；也可以直接填路径，例如 /apps/NexLoad。
          </div>
        </el-form-item>
      </el-form>

      <div v-if="upload.job" class="upload-progress">
        <el-progress
          :percentage="upload.job.percent"
          :status="upload.job.status === 'failed' ? 'exception'
                   : upload.job.status === 'done' ? 'success' : ''"
        />
        <div class="setting-hint" style="margin: 6px 0 0">
          {{ formatBytes(upload.job.sent) }} / {{ formatBytes(upload.job.size) }}
          <span v-if="upload.job.status === 'failed'"> · {{ upload.job.error }}</span>
        </div>
      </div>

      <template #footer>
        <el-button @click="upload.visible = false">关闭</el-button>
        <el-button type="primary" :loading="upload.busy" @click="submitUpload">
          开始上传
        </el-button>
      </template>
    </el-dialog>

    <!-- 选择上传目录 -->
    <el-dialog v-model="picker.visible" title="选择上传目录" width="560px">
      <div class="picker-bar">
        <span class="picker-current">{{ pickerCrumbLabel(picker.path) }}</span>
        <span class="spacer" />
        <el-button size="small" :disabled="picker.path === '/'" @click="pickerUp">上一级</el-button>
      </div>

      <div v-loading="picker.loading" class="picker-list">
        <div
          v-for="dir in picker.dirs"
          :key="dir.file_id"
          class="picker-row"
          @click="pickerEnter(dir)"
        >
          <span class="picker-icon">📁</span>
          <span class="picker-name">{{ dir.name }}</span>
          <span class="picker-go">›</span>
        </div>
        <div v-if="!picker.loading && picker.dirs.length === 0" class="picker-empty">
          这个目录下没有子文件夹，可以直接在这里上传
        </div>
      </div>

      <template #footer>
        <el-button @click="picker.visible = false">取消</el-button>
        <el-button type="primary" @click="pickerConfirm">
          在这里上传
        </el-button>
      </template>
    </el-dialog>

    <!-- 移动到… -->
    <el-dialog v-model="move.visible" title="移动到…" width="560px">
      <div class="dialog-hint">
        {{ move.item?.is_dir ? '文件夹' : '文件' }}「{{ move.item?.name }}」→
        <b>{{ move.path || '下载目录' }}</b>
      </div>

      <div class="picker-bar">
        <span class="picker-current">{{ move.path || '下载目录' }}</span>
        <span class="spacer" />
        <el-button size="small" :disabled="!move.path" @click="moveUp">上一级</el-button>
      </div>

      <div v-loading="move.loading" class="picker-list">
        <div
          v-for="dir in move.dirs"
          :key="dir.path"
          class="picker-row"
          :class="{ disabled: moveIntoItself(dir) }"
          @click="moveEnter(dir)"
        >
          <span class="picker-icon">📁</span>
          <span class="picker-name">{{ dir.name }}</span>
          <span class="picker-go">›</span>
        </div>
        <div v-if="!move.loading && !move.dirs.length" class="picker-empty">
          这里没有子文件夹，可以直接移到这里
        </div>
      </div>

      <template #footer>
        <el-button @click="move.visible = false">取消</el-button>
        <el-button type="primary" :disabled="moveBlocked" :loading="move.busy" @click="submitMove">
          移到这里
        </el-button>
      </template>
    </el-dialog>

    <!-- 新建文件夹 -->
    <el-dialog v-model="mkdir.visible" title="新建文件夹" width="420px">
      <el-form label-width="80px">
        <el-form-item label="名称">
          <el-input v-model="mkdir.name" placeholder="文件夹名" @keyup.enter="submitMkdir" />
        </el-form-item>
      </el-form>
      <div class="setting-hint" style="margin: 0">
        会在当前目录（{{ currentPath || '下载目录' }}）下创建。
      </div>
      <template #footer>
        <el-button @click="mkdir.visible = false">取消</el-button>
        <el-button type="primary" :loading="mkdir.busy" @click="submitMkdir">创建</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
/* 不能作为移动目标的目录（本身就包含它自己） */
.picker-row.disabled {
  opacity: 0.45;
  cursor: not-allowed;
}
</style>
