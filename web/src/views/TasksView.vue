<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Plus, Refresh, Search } from '@element-plus/icons-vue'

import { api, ApiError } from '../api'
import FileTypeIcon from '../components/FileTypeIcon.vue'
import { state } from '../store'
import { connectProgress } from '../ws'
import type { TaskItem } from '../types'

const router = useRouter()

const dialogVisible = ref(false)
const submitting = ref(false)
// 默认显示全部：如果默认只看「进行中」，任务一旦失败就从列表里消失，
// 用户会以为任务凭空不见了。
const filter = ref<'active' | 'all' | 'done' | 'failed'>('all')
const form = ref({
  url: '',
  threads: null as number | null,
  priority: 50,
  insecure: false,
})

// 链接（http / magnet）还是种子文件
const mode = ref<'link' | 'torrent'>('link')
const torrentFile = ref<File | null>(null)
const torrentInput = ref<HTMLInputElement | null>(null)

let pollTimer: number | null = null

const ACTIVE = ['queued', 'downloading', 'paused', 'verifying', 'seeding']

onMounted(async () => {
  await reload()
  connectProgress()
  // WebSocket 断了就退回轮询，保证不刷新页面也能看到进展
  pollTimer = window.setInterval(() => {
    if (!state.connected) reload()
  }, 3000)
})

onBeforeUnmount(() => {
  if (pollTimer !== null) clearInterval(pollTimer)
})

async function reload() {
  try {
    const { items } = await api.listTasks()
    state.tasks = items
  } catch (e) {
    handleError(e)
  }
}

function handleError(e: unknown) {
  if (e instanceof ApiError && e.status === 401) {
    router.push({ name: 'login' })
    return
  }
  ElMessage.error(e instanceof Error ? e.message : '请求失败')
}

const filtered = computed(() => {
  let tasks = state.tasks
  if (filter.value === 'active') tasks = tasks.filter((t) => ACTIVE.includes(t.status))
  else if (filter.value === 'done') tasks = tasks.filter((t) => t.status === 'completed')
  else if (filter.value === 'failed')
    tasks = tasks.filter((t) => t.status === 'failed' || t.status === 'cancelled')

  // 顶栏搜索同时生效
  const q = state.search.trim().toLowerCase()
  if (q) {
    tasks = tasks.filter(
      (t) =>
        t.name.toLowerCase().includes(q) || (t.source_url || '').toLowerCase().includes(q),
    )
  }
  return tasks
})

const stats = computed(() => {
  const tasks = state.tasks
  return {
    total: tasks.length,
    active: tasks.filter((t) => ACTIVE.includes(t.status)).length,
    done: tasks.filter((t) => t.status === 'completed').length,
    failed: tasks.filter((t) => t.status === 'failed').length,
  }
})

function percent(task: TaskItem): number {
  if (!task.total_size) return 0
  const value = (task.downloaded / task.total_size) * 100
  return Math.min(100, Math.round(value * 10) / 10)
}

function isProbing(task: TaskItem): boolean {
  // 只认后端给的 phase。之前这里还写了 `|| !task.total_size`，
  // 那会让「大小未知的单流下载」永远显示成"探测中"，即使字节已经在走。
  return task.status === 'downloading' && task.phase === 'probing'
}

/** B 站任务下完两条流后要 ffmpeg 合并，这段时间字节不动，必须单独显示 */
function isMerging(task: TaskItem): boolean {
  return task.status === 'downloading' && task.phase === 'merging'
}

function isBili(task: TaskItem): boolean {
  return task.protocol === 'bili'
}

function progressStatus(task: TaskItem): '' | 'success' | 'exception' | 'warning' {
  if (task.status === 'completed') return 'success'
  if (task.status === 'failed' || task.status === 'cancelled') return 'exception'
  if (task.status === 'paused') return 'warning'
  return ''
}

function barClass(task: TaskItem): string {
  if (task.status === 'completed') return 'done'
  if (task.status === 'failed' || task.status === 'cancelled') return 'bad'
  return ''
}

function formatBytes(bytes: number): string {
  if (!bytes) return '0 B'
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  let value = bytes
  let i = 0
  while (value >= 1024 && i < units.length - 1) {
    value /= 1024
    i += 1
  }
  return i === 0 ? `${value} B` : `${value.toFixed(1)} ${units[i]}`
}

function isBt(task: TaskItem): boolean {
  return task.protocol === 'bt'
}

function formatSpeed(bytes: number): string {
  if (!bytes) return '—'
  return `${formatBytes(bytes)}/s`
}

const CLOUD_LABELS: Record<string, string> = {
  baidu: '百度网盘',
}

/** 网盘任务：和普通 HTTP 一样在同一个列表里，只是名字下面标明来源 */
function cloudLabel(task: TaskItem): string {
  return CLOUD_LABELS[task.protocol] || ''
}

/** 名字下方的次要信息：BT 显示 peer/文件数，网盘显示来源，HTTP 显示镜像 */
function subtitle(task: TaskItem): string {
  const parts: string[] = []
  if (isBt(task)) {
    parts.push(`P ${task.peers ?? 0} / S ${task.seeds ?? 0}`)
    if (!task.file_count && ['downloading', 'verifying'].includes(task.status)) {
      parts.push(`获取元数据中（已连 ${task.peers ?? 0} 个 peer）`)
    }
    if (task.file_count) parts.push(`共 ${task.file_count} 个文件`)
    if (task.uploaded) parts.push(`已上传 ${formatBytes(task.uploaded)}`)
  } else if (cloudLabel(task)) {
    parts.push(`来自 ${cloudLabel(task)}`)
    if (task.cloud_path) parts.push(task.cloud_path)
  } else if (isBili(task)) {
    parts.push('来自 B 站')
  } else if (task.source_name && task.source_name !== 'direct') {
    parts.push(task.source_name)
  }
  parts.push(
    `${formatBytes(task.downloaded)} / ${task.total_size ? formatBytes(task.total_size) : '未知大小'}`,
  )
  if (task.retry_count > 0) parts.push(`已重试 ${task.retry_count} 次`)
  return parts.join(' · ')
}

const STATUS_TEXT: Record<string, string> = {
  queued: '等待中',
  downloading: '下载中',
  paused: '已暂停',
  verifying: '校验中',
  seeding: '做种中',
  completed: '已完成',
  failed: '失败',
  cancelled: '已取消',
}

const STATUS_TAG: Record<string, string> = {
  queued: 'info',
  downloading: 'primary',
  paused: 'warning',
  verifying: 'primary',
  seeding: 'success',
  completed: 'success',
  failed: 'danger',
  cancelled: 'info',
}

const STATUS_DOT: Record<string, string> = {
  queued: 'waiting',
  downloading: 'running',
  verifying: 'running',
  seeding: 'done',
  paused: 'paused',
  completed: 'done',
  failed: 'bad',
  cancelled: 'bad',
}

function statusText(task: TaskItem): string {
  if (isProbing(task)) return '探测中'
  if (isMerging(task)) return '合并中'
  return STATUS_TEXT[task.status] || task.status
}

function statusTag(task: TaskItem): string {
  if (isProbing(task)) return 'info'
  if (isMerging(task)) return 'primary'
  return STATUS_TAG[task.status] || 'info'
}

function statusDot(task: TaskItem): string {
  if (isProbing(task)) return 'waiting'
  if (isMerging(task)) return 'running'
  return STATUS_DOT[task.status] || 'paused'
}

interface Action {
  key: 'pause' | 'resume' | 'cancel' | 'retry'
  label: string
  type: 'primary' | 'warning' | 'danger' | 'success'
}

function actionsFor(task: TaskItem): Action[] {
  switch (task.status) {
    case 'queued':
      return [
        { key: 'pause', label: '暂停', type: 'warning' },
        { key: 'cancel', label: '取消', type: 'danger' },
      ]
    case 'downloading':
      return [
        { key: 'pause', label: '暂停', type: 'warning' },
        { key: 'cancel', label: '取消', type: 'danger' },
      ]
    case 'paused':
      return [
        { key: 'resume', label: '继续', type: 'primary' },
        { key: 'cancel', label: '取消', type: 'danger' },
      ]
    case 'failed':
      return [
        { key: 'retry', label: '重试', type: 'success' },
        { key: 'cancel', label: '取消', type: 'danger' },
      ]
    default:
      return []
  }
}

async function runAction(task: TaskItem, action: Action) {
  try {
    const updated = await api.taskAction(task.id, action.key)
    Object.assign(task, updated)
  } catch (e) {
    handleError(e)
  }
}

async function removeTask(task: TaskItem) {
  try {
    await ElMessageBox.confirm(
      `确定删除「${task.name}」？${task.status === 'completed'
        ? '已下载的文件会保留。'
        : '这个任务取消时已经清掉临时文件了，删除只是移除记录。'}`,
      '删除任务',
      { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' },
    )
  } catch {
    return
  }

  try {
    await api.deleteTask(task.id)
    state.tasks = state.tasks.filter((t) => t.id !== task.id)
    ElMessage.success('已删除')
  } catch (e) {
    handleError(e)
  }
}

function resetForm() {
  form.value = { url: '', threads: null, priority: 50, insecure: false }
  mode.value = 'link'
  torrentFile.value = null
  if (torrentInput.value) torrentInput.value.value = ''
}

function onPickTorrent(event: Event) {
  const input = event.target as HTMLInputElement
  torrentFile.value = input.files?.[0] ?? null
}

async function submit() {
  if (mode.value === 'torrent') {
    if (!torrentFile.value) {
      ElMessage.warning('请选择 .torrent 文件')
      return
    }
    submitting.value = true
    try {
      await api.createTorrentTask(torrentFile.value, form.value.priority)
      dialogVisible.value = false
      resetForm()
      await reload()
      ElMessage.success('BT 任务已添加')
    } catch (e) {
      handleError(e)
    } finally {
      submitting.value = false
    }
    return
  }

  const url = form.value.url.trim()
  if (!url) {
    ElMessage.warning('请填写下载地址或磁力链接')
    return
  }

  submitting.value = true
  try {
    await api.createTask({
      url,
      threads: form.value.threads,
      priority: form.value.priority,
      insecure: form.value.insecure,
    })
    dialogVisible.value = false
    resetForm()
    await reload()
    ElMessage.success('任务已添加')
  } catch (e) {
    handleError(e)
  } finally {
    submitting.value = false
  }
}
</script>

<template>
  <div>
    <div class="page-title">
      下载任务
      <span class="spacer" />
      <el-button :icon="Refresh" @click="reload">刷新</el-button>
      <el-button type="primary" :icon="Plus" @click="dialogVisible = true">
        添加任务
      </el-button>
    </div>

    <div class="toolbar">
      <el-radio-group v-model="filter" size="small">
        <el-radio-button value="active">进行中</el-radio-button>
        <el-radio-button value="all">全部</el-radio-button>
        <el-radio-button value="done">已完成</el-radio-button>
        <el-radio-button value="failed">失败</el-radio-button>
      </el-radio-group>

      <span class="setting-hint" style="margin: 0">
        共 {{ stats.total }} 个 · 进行中 {{ stats.active }} · 完成 {{ stats.done }} ·
        失败 {{ stats.failed }}
      </span>

      <span class="spacer" />

      <label class="search-box toolbar-search">
        <el-icon><Search /></el-icon>
        <input v-model="state.search" placeholder="搜索任务名称或地址…" />
      </label>
    </div>

    <section class="panel">
      <div v-if="filtered.length === 0" class="empty">
        {{ filter === 'active' ? '没有正在进行的任务，点「添加任务」开始' : '暂无任务' }}
      </div>

      <div v-else class="table">
        <div class="table-head">
          <span>文件名称</span>
          <span>进度</span>
          <span>速度</span>
          <span>状态</span>
          <span style="text-align: right">操作</span>
        </div>

        <div v-for="task in filtered" :key="task.id" class="task-row">
          <div class="cell-name">
            <FileTypeIcon :name="task.name" :size="20" />
            <div class="name-body">
              <span class="name-text" :title="task.source_url || task.name">{{ task.name }}</span>
              <span class="name-sub" :title="subtitle(task)">{{ subtitle(task) }}</span>
            </div>
          </div>

          <div class="cell-progress">
            <div class="bar">
              <span :class="barClass(task)" :style="{ width: percent(task) + '%' }" />
            </div>
            <span class="pct">{{ percent(task).toFixed(1) }}%</span>
          </div>

          <span class="cell-speed">
            {{ task.status === 'downloading' ? formatSpeed(task.speed) : '—' }}
          </span>

          <span class="cell-status">
            <i class="dot" :class="statusDot(task)" />
            {{ statusText(task) }}
          </span>

          <div class="cell-actions">
            <el-button
              v-for="action in actionsFor(task)"
              :key="action.key"
              size="small"
              :type="action.type"
              @click="runAction(task, action)"
            >
              {{ action.label }}
            </el-button>
            <el-button
              v-if="['completed', 'cancelled'].includes(task.status)"
              size="small"
              @click="removeTask(task)"
            >
              删除
            </el-button>
          </div>

          <div v-if="task.error" class="task-error">{{ task.error }}</div>
        </div>
      </div>
    </section>

    <el-dialog v-model="dialogVisible" title="添加下载任务" width="min(520px, 92vw)">
      <el-form label-width="88px">
        <el-form-item label="来源">
          <el-radio-group v-model="mode">
            <el-radio-button value="link">链接 / 磁力</el-radio-button>
            <el-radio-button value="torrent">种子文件</el-radio-button>
          </el-radio-group>
        </el-form-item>

        <el-form-item v-if="mode === 'link'" label="下载地址" required>
          <el-input
            v-model="form.url"
            type="textarea"
            :rows="3"
            placeholder="https://…、magnet:?xt=urn:btih:… 或 B 站视频链接&#10;HTTP 支持 HTTP/HTTPS，GitHub 地址会自动走镜像；magnet 走 BT；B 站支持 BV 号 / av 号 / 视频链接"
          />
        </el-form-item>

        <el-form-item v-else label="种子文件" required>
          <div style="width: 100%">
            <el-button @click="torrentInput?.click()">选择 .torrent 文件</el-button>
            <span style="margin-left: 10px; font-size: 12px; color: var(--text-faint)">
              {{ torrentFile ? torrentFile.name : '未选择文件' }}
            </span>
            <input
              ref="torrentInput"
              type="file"
              accept=".torrent,application/x-bittorrent"
              style="display: none"
              @change="onPickTorrent"
            />
          </div>
        </el-form-item>

        <el-form-item v-if="mode === 'link'" label="线程数">
          <el-input-number v-model="form.threads" :min="1" :max="32" placeholder="跟随全局设置" />
          <span style="margin-left: 8px; font-size: 12px; color: var(--text-faint)">
            仅 HTTP / B 站下载有效
          </span>
        </el-form-item>
        <el-form-item label="优先级">
          <el-input-number v-model="form.priority" :min="0" :max="100" />
          <span style="margin-left: 8px; font-size: 12px; color: var(--text-faint)">
            数字越大越先下
          </span>
        </el-form-item>
        <el-form-item v-if="mode === 'link'" label="跳过证书">
          <el-switch v-model="form.insecure" />
          <span style="margin-left: 8px; font-size: 12px; color: var(--text-faint)">
            仅在对方用自签证书时打开
          </span>
        </el-form-item>
      </el-form>

      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="submitting" @click="submit">开始下载</el-button>
      </template>
    </el-dialog>
  </div>
</template>
