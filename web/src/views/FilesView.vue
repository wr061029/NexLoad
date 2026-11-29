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

// 右键菜单
const menu = reactive({ visible: false, x: 0, y: 0, item: null as FileItem | null })

const items = computed(() => data.value?.items ?? [])
const cache = computed(() => data.value?.cache ?? { size: 0, files: 0 })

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
  // 双击文件 = 下载到本机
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
  // 菜单宽 168px、高约 96px，贴着浏览器边缘时往里收
  const width = 168
  const height = 96
  menu.x = Math.min(event.clientX, window.innerWidth - width - 8)
  menu.y = Math.min(event.clientY, window.innerHeight - height - 8)
  menu.item = item
  menu.visible = true
}

function download(item: FileItem) {
  if (item.is_dir) {
    ElMessage.info('文件夹暂不支持打包下载')
    return
  }
  // 直接让浏览器去请求，不经过 JS 中转：大文件不会把页面内存吃掉
  const link = document.createElement('a')
  link.href = api.fileRawUrl(item.path)
  link.download = item.name
  document.body.appendChild(link)
  link.click()
  link.remove()
}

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

  try {
    const result = await api.deleteFile(item.path, item.is_dir)
    data.value = data.value ? { ...data.value, cache: result.cache } : data.value
    await load(currentPath.value)
    ElMessage.success('已删除')
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '删除失败')
  }
}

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
          <span>名称</span>
          <span>大小</span>
          <span>修改时间</span>
          <span style="text-align: right">操作</span>
        </div>

        <div
          v-for="item in items"
          :key="item.path"
          class="task-row file-row"
          @dblclick="open(item)"
          @contextmenu="openMenu($event, item)"
        >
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
        双击文件可直接下载到本机；在文件上点右键也有菜单。服务器上的文件：{{ data?.root || '—' }}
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
      <button class="context-item" @click="load(menu.item!.path); hideMenu()" v-if="menu.item.is_dir">
        <span>▣</span> 打开文件夹
      </button>
      <button class="context-item danger" @click="remove(menu.item!); hideMenu()">
        <span>✕</span> 删除
      </button>
    </div>
  </div>
</template>
