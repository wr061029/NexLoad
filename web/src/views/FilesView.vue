<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Back, Delete, Download, FolderOpened, Refresh } from '@element-plus/icons-vue'

import { api, ApiError } from '../api'
import { formatBytes } from '../taskui'
import type { FileItem, FileListing } from '../types'

const router = useRouter()

const loading = ref(true)
const data = ref<FileListing | null>(null)
const currentPath = ref('')
const selected = ref<Set<string>>(new Set())

// 右键菜单
const menu = reactive({ visible: false, x: 0, y: 0, item: null as FileItem | null })

const items = computed(() => data.value?.items ?? [])
const cache = computed(() => data.value?.cache ?? { size: 0, files: 0 })

const selectedItems = computed(() => items.value.filter((i) => selected.value.has(i.path)))
const selectedSize = computed(() => selectedItems.value.reduce((sum, i) => sum + i.size, 0))
const allSelected = computed(
  () => items.value.length > 0 && selected.value.size === items.value.length,
)
const someSelected = computed(
  () => selected.value.size > 0 && selected.value.size < items.value.length,
)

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
  window.addEventListener('click', hideMenu)
  window.addEventListener('scroll', hideMenu, true)
})

onBeforeUnmount(() => {
  window.removeEventListener('click', hideMenu)
  window.removeEventListener('scroll', hideMenu, true)
})

async function load(path: string) {
  loading.value = true
  try {
    data.value = await api.listFiles(path)
    currentPath.value = data.value.path
    // 换目录后旧的选中项已经不在了，清掉免得误删
    selected.value = new Set()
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

function hideMenu() {
  menu.visible = false
}

function openMenu(event: MouseEvent, item: FileItem) {
  event.preventDefault()
  event.stopPropagation()
  const width = 168
  const height = 96
  menu.x = Math.min(event.clientX, window.innerWidth - width - 8)
  menu.y = Math.min(event.clientY, window.innerHeight - height - 8)
  menu.item = item
  menu.visible = true
}

/* ---------------------------------------------------------------- 选择 */

function toggleOne(item: FileItem) {
  const next = new Set(selected.value)
  if (next.has(item.path)) next.delete(item.path)
  else next.add(item.path)
  selected.value = next
}

function toggleAll() {
  selected.value = allSelected.value ? new Set() : new Set(items.value.map((i) => i.path))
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

  try {
    await ElMessageBox.confirm(
      `确定删除选中的 ${list.length} 项（共 ${formatBytes(selectedSize.value)}）？` +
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
      `清理 ${formatBytes(cache.value.size)} 的分片缓存？未完成的任务会从头开始下。`,
      '清理缓存',
      { type: 'warning', confirmButtonText: '清理', cancelButtonText: '取消' },
    )
  } catch {
    return
  }

  try {
    const result = await api.cleanCache()
    await load(currentPath.value)
    ElMessage.success(`已清理 ${formatBytes(result.removed.size)}`)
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
        当前目录 {{ items.length }} 项 · {{ formatBytes(data?.size ?? 0) }}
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

    <section class="panel">
      <div v-if="loading && !items.length" class="empty">读取中…</div>
      <div v-else-if="!items.length" class="empty">
        这个目录是空的。去「下载任务」添加一个任务，下完的文件会出现在这里。
      </div>

      <div v-else class="table file-table">
        <div class="table-head">
          <el-checkbox
            :model-value="allSelected"
            :indeterminate="someSelected"
            @change="toggleAll"
          />
          <span>名称</span>
          <span>大小</span>
          <span>修改时间</span>
          <span style="text-align: right">操作</span>
        </div>

        <div
          v-for="item in items"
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
            <span class="file-badge" :class="{ bt: item.is_dir }">
              {{ item.is_dir ? '▣' : '▤' }}
            </span>
            <span class="name-text" :title="item.path">{{ item.name }}</span>
          </span>

          <span class="cell-speed">{{ item.is_dir ? '—' : formatBytes(item.size) }}</span>
          <span class="cell-speed">{{ formatTime(item.mtime) }}</span>

          <span class="cell-actions">
            <el-button v-if="!item.is_dir" size="small" :icon="Download" @click.stop="download(item)">
              下载
            </el-button>
            <el-button v-else size="small" :icon="FolderOpened" @click.stop="load(item.path)">
              打开
            </el-button>
            <el-button size="small" type="danger" :icon="Delete" @click.stop="remove(item)">
              删除
            </el-button>
          </span>
        </div>
      </div>

      <div class="setting-hint" style="margin-top: 12px">
        双击文件下载到本机；勾选多项后可打包成 ZIP。服务器目录：{{ data?.root || '—' }}
      </div>
    </section>

    <!-- 右键菜单 -->
    <div
      v-if="menu.visible && menu.item"
      class="context-menu"
      :style="{ left: menu.x + 'px', top: menu.y + 'px' }"
      @click.stop
    >
      <button class="context-item" @click="download(menu.item!); hideMenu()">
        <span>⤓</span> 下载到本机
      </button>
      <button class="context-item" v-if="menu.item.is_dir" @click="load(menu.item!.path); hideMenu()">
        <span>▣</span> 打开文件夹
      </button>
      <button class="context-item" @click="downloadArchive([menu.item!]); hideMenu()">
        <span>⧉</span> 打包下载
      </button>
      <button class="context-item danger" @click="remove(menu.item!); hideMenu()">
        <span>✕</span> 删除
      </button>
    </div>
  </div>
</template>
