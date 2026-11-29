<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'

import { api, ApiError } from '../api'
import { state } from '../store'
import {
  ACTIVE_STATUSES,
  barClass,
  formatBytes,
  formatSpeed,
  percent,
  statusDot,
  statusText,
} from '../taskui'
import type { Overview, SpeedPoint } from '../types'

const router = useRouter()

const loading = ref(true)
const data = ref<Overview | null>(null)
// 注意别叫 window：那会盖住全局 window，setInterval 就调不到了
const period = ref<'1h' | '6h' | '24h'>('1h')

let pollTimer: number | null = null
let taskTimer: number | null = null

onMounted(async () => {
  await load()
  // 任务列表拉一次就够，之后靠 WebSocket 实时更新（App.vue 里全局连着）
  await loadTasks()
  // 仪表盘不需要 WebSocket 级实时；5 秒拉一次足够，还省一条长连接
  pollTimer = window.setInterval(load, 5000)
  // WebSocket 断了的时候兜底，别让进度卡住不动
  taskTimer = window.setInterval(loadTasks, 30000)
})

onBeforeUnmount(() => {
  if (pollTimer !== null) clearInterval(pollTimer)
  if (taskTimer !== null) clearInterval(taskTimer)
})

async function loadTasks() {
  try {
    const { items } = await api.listTasks()
    // 直接写回全局 store：任务页和总览页看到的是同一份数据
    state.tasks = items
  } catch {
    // 轮询失败静默，下一轮再试
  }
}

async function load() {
  try {
    data.value = await api.getOverview(period.value)
  } catch (e) {
    if (e instanceof ApiError && e.status === 401) {
      router.push({ name: 'login' })
      return
    }
    // 轮询失败不刷红条，避免网络抖一下就满屏报错
  } finally {
    loading.value = false
  }
}

async function switchWindow(value: '1h' | '6h' | '24h') {
  period.value = value
  await load()
}

/** 顶部「当前速度」要显式显示 0，不能像任务行那样用「—」 */
function formatRate(bytes: number): string {
  return `${formatBytes(bytes)}/s`
}

/** 纵轴刻度要短，否则窄栏里会折行 */
function formatAxis(bytes: number): string {
  if (!bytes) return '0'
  const units = ['B', 'K', 'M', 'G', 'T']
  let value = bytes
  let i = 0
  while (value >= 1024 && i < units.length - 1) {
    value /= 1024
    i += 1
  }
  const text = value >= 10 ? Math.round(value) : Math.round(value * 10) / 10
  return `${text}${units[i]}`
}

function formatUptime(seconds: number): string {
  if (seconds < 60) return `${seconds} 秒`
  const days = Math.floor(seconds / 86400)
  const hours = Math.floor((seconds % 86400) / 3600)
  const minutes = Math.floor((seconds % 3600) / 60)
  if (days) return `${days}天 ${hours}小时 ${minutes}分钟`
  if (hours) return `${hours}小时 ${minutes}分钟`
  return `${minutes}分钟`
}

function formatClock(epoch: number): string {
  const date = new Date(epoch * 1000)
  return `${String(date.getHours()).padStart(2, '0')}:${String(
    date.getMinutes(),
  ).padStart(2, '0')}`
}

/* ---------------------------------------------------------------- 图表 */

const points = computed<SpeedPoint[]>(() => data.value?.history.points ?? [])

// 纵轴上限：取实际峰值再留 25% 余量。
// 不留余量的话曲线会贴着顶端，加上面积填充就变成一整块色块。
const maxValue = computed(() => {
  const peak = Math.max(
    ...points.value.map((p) => p.down),
    ...points.value.map((p) => p.up),
    0,
  )
  if (peak <= 0) return 1024 * 1024
  const step = Math.pow(10, Math.floor(Math.log10(peak)))
  return Math.ceil((peak * 1.25) / step) * step
})

const yLabels = computed(() => {
  const top = maxValue.value
  return [1, 0.8, 0.6, 0.4, 0.2, 0].map((r) => formatAxis(Math.round(top * r)))
})

/** 把采样点映射成 SVG 路径。只有 1 个点时画平线，避免 path 画不出来。 */
function buildPath(key: 'down' | 'up'): string {
  const list = points.value
  if (list.length === 0) return ''
  const w = 1000
  const h = 160
  const top = maxValue.value || 1

  const stepX = list.length > 1 ? w / (list.length - 1) : w
  const coords = list.map((p, i) => {
    const x = list.length > 1 ? i * stepX : w / 2
    const y = h - Math.min(h, (p[key] / top) * h)
    return [x, y] as const
  })

  if (coords.length === 1) {
    return `M0 ${coords[0][1]} L${w} ${coords[0][1]}`
  }

  // 用折线而不是平滑曲线：曲线会把峰值抹平，看着好看但失真
  return coords.map(([x, y], i) => `${i === 0 ? 'M' : 'L'}${x.toFixed(1)} ${y.toFixed(1)}`).join(' ')
}

const areaPath = computed(() => {
  const line = buildPath('down')
  if (!line) return ''
  return `${line} L1000 160 L0 160 Z`
})

const xLabels = computed(() => {
  const list = points.value
  if (list.length === 0) return []
  const picks = [0, 0.25, 0.5, 0.75, 1].map((r) =>
    Math.min(list.length - 1, Math.round((list.length - 1) * r)),
  )
  // 去重：点数很少时 5 个位置会指向同一时刻，重复标签看着像 bug
  return [...new Set(picks.map((i) => formatClock(list[i].t)))]
})

const chartEmpty = computed(() => points.value.length === 0)

/* ---------------------------------------------------------------- 统计 */

/**
 * 统计卡的数字直接由 state.tasks 算出来，不用 overview 里的 counts。
 *
 * overview 是 5 秒轮询，WebSocket 是 300ms —— 用两个数据源会出现
 * "下载中 2" 但下面进度卡里只有 1 条这种自相矛盾的画面。
 * 慢变的（磁盘、系统、速度历史）走 overview，快变的走实时任务列表。
 */
const counts = computed(() => {
  const list = state.tasks
  const by = (status: string) => list.filter((t) => t.status === status).length
  return {
    total: list.length,
    downloading: by('downloading'),
    queued: by('queued'),
    paused: by('paused'),
    verifying: by('verifying'),
    seeding: by('seeding'),
    completed: by('completed'),
    failed: by('failed'),
    cancelled: by('cancelled'),
  }
})

// 当前速度同样取实时值：正在下载的任务速度之和
const currentSpeed = computed(() => {
  const live = state.tasks
    .filter((t) => t.status === 'downloading')
    .reduce((sum, t) => sum + (t.speed || 0), 0)
  return live || data.value?.speed.download || 0
})

/* ------------------------------------------------- 进行中的任务（进度卡） */

const ongoing = computed(() => {
  const list = state.tasks.filter((t) => ACTIVE_STATUSES.includes(t.status))
  // 正在跑的排前面，其次等待中，最后暂停/校验
  const rank: Record<string, number> = {
    downloading: 0,
    verifying: 1,
    seeding: 2,
    queued: 3,
    paused: 4,
  }
  return list.sort((a, b) => (rank[a.status] ?? 9) - (rank[b.status] ?? 9))
})

// 卡片里最多显示这么多条，再多就折叠成一句话，避免把首页撑长
const MAX_PROGRESS_ITEMS = 5
const shownTasks = computed(() => ongoing.value.slice(0, MAX_PROGRESS_ITEMS))
const hiddenCount = computed(() => Math.max(0, ongoing.value.length - MAX_PROGRESS_ITEMS))
</script>

<template>
  <div>
    <section class="welcome-row">
      <div>
        <div class="eyebrow">DOWNLOAD MANAGER</div>
        <h1 class="welcome-title">欢迎使用 <span>NexLoad</span></h1>
        <p class="welcome-sub">HTTP / HTTPS · BT / Magnet · 局域网多协议下载管理器</p>
      </div>
    </section>

    <section class="stats-grid">
      <article class="stat-card">
        <div class="stat-icon blue">↓</div>
        <div class="stat-copy">
          <strong>{{ counts.downloading }}</strong>
          <span>下载中 <i class="dot green" /></span>
        </div>
      </article>
      <article class="stat-card">
        <div class="stat-icon amber">◷</div>
        <div class="stat-copy">
          <strong>{{ counts.queued + counts.verifying }}</strong>
          <span>排队 / 校验 <i class="dot waiting" /></span>
        </div>
      </article>
      <article class="stat-card">
        <div class="stat-icon green">✓</div>
        <div class="stat-copy">
          <strong>{{ counts.completed }}</strong>
          <span>已完成 <i class="dot green" /></span>
        </div>
      </article>
      <article class="stat-card">
        <div class="stat-icon cyan">◉</div>
        <div class="stat-copy">
          <strong>{{ formatRate(currentSpeed) }}</strong>
          <span>当前速度</span>
        </div>
      </article>
    </section>

    <section class="panel" style="margin-bottom: 16px">
      <div class="panel-heading">
        <h2><span class="heading-icon">▥</span> 速度趋势</h2>
        <div class="period-switch">
          <button
            v-for="p in (['1h', '6h', '24h'] as const)"
            :key="p"
            :class="{ selected: period === p }"
            @click="switchWindow(p)"
          >
            {{ p === '1h' ? '1 小时' : p === '6h' ? '6 小时' : '24 小时' }}
          </button>
        </div>
      </div>

      <div v-if="chartEmpty" class="chart-empty">
        {{ loading ? '读取中…' : '还没有速度数据，开始下载后这里会画出曲线' }}
      </div>

      <div v-else class="chart-wrap">
        <div class="chart-y-labels">
          <span v-for="label in yLabels" :key="label">{{ label }}</span>
        </div>
        <div class="chart-body">
          <svg class="chart-svg" viewBox="0 0 1000 160" preserveAspectRatio="none">
            <defs>
              <linearGradient id="areaFill" x1="0" x2="0" y1="0" y2="1">
                <stop offset="0%" stop-color="var(--primary)" stop-opacity="0.32" />
                <stop offset="100%" stop-color="var(--primary)" stop-opacity="0.02" />
              </linearGradient>
            </defs>
            <g class="grid-lines">
              <path d="M0 0H1000 M0 32H1000 M0 64H1000 M0 96H1000 M0 128H1000 M0 160H1000" />
            </g>
            <path class="chart-area" :d="areaPath" />
            <path class="upload-line" :d="buildPath('up')" />
            <!-- key 绑在时间窗口上：切 1h/6h/24h 时重画一遍动画，
                 但每 5 秒的轮询不会重放（否则一直闪） -->
            <path class="chart-line" :key="'line-' + period" :d="buildPath('down')" />
          </svg>
          <div class="chart-x-labels">
            <span v-for="(label, i) in xLabels" :key="i">{{ label }}</span>
          </div>
        </div>
      </div>

      <div class="chart-legend">
        <span><i class="dot blue-dot" />下载速度</span>
        <span><i class="dot green" />上传速度</span>
      </div>
    </section>

    <section class="panel" style="margin-bottom: 16px">
      <div class="panel-heading">
        <h2><span class="heading-icon">☷</span> 下载进度</h2>
        <span class="panel-note">
          {{ ongoing.length ? ongoing.length + ' 个进行中' : '暂无进行中的任务' }}
        </span>
      </div>

      <div v-if="ongoing.length === 0" class="empty" style="padding: 26px">
        当前没有进行中的任务，去「下载任务」添加一个
      </div>

      <div v-else class="progress-list">
        <div v-for="task in shownTasks" :key="task.id" class="progress-item">
          <div class="pi-head">
            <span class="pi-name" :title="task.name">{{ task.name }}</span>
            <span class="pi-status">
              <i class="dot" :class="statusDot(task)" />{{ statusText(task) }}
            </span>
          </div>
          <div class="pi-body">
            <div class="bar">
              <span :class="barClass(task)" :style="{ width: percent(task) + '%' }" />
            </div>
            <span class="pi-pct">{{ percent(task).toFixed(1) }}%</span>
            <span class="pi-speed">
              {{ task.status === 'downloading' ? formatSpeed(task.speed) : '—' }}
            </span>
          </div>
          <div class="pi-sub">
            {{ formatBytes(task.downloaded) }} /
            {{ task.total_size ? formatBytes(task.total_size) : '未知大小' }}
            <template v-if="task.protocol === 'bt'">
              · P {{ task.peers ?? 0 }} / S {{ task.seeds ?? 0 }}
            </template>
          </div>
        </div>

        <div v-if="hiddenCount" class="pi-more">
          还有 {{ hiddenCount }} 个任务在进行中，去「下载任务」查看全部
        </div>
      </div>
    </section>

    <section class="content-grid">
      <article class="panel">
        <div class="panel-heading">
          <h2><span class="heading-icon">▰</span> 磁盘使用</h2>
          <span class="path-badge" :title="data?.disk?.path">{{ data?.disk?.path || '—' }}</span>
        </div>

        <div v-if="data?.disk" class="disk-content">
          <div class="donut" :style="{ '--value': data.disk.percent + '%' }">
            <strong>{{ data.disk.percent }}%</strong>
          </div>
          <div class="disk-legend">
            <div><i class="dot blue-dot" /><span>已用</span><b>{{ formatBytes(data.disk.used) }}</b></div>
            <div><i class="dot cyan-dot" /><span>可用</span><b>{{ formatBytes(data.disk.free) }}</b></div>
            <div><i class="dot muted-dot" /><span>总计</span><b>{{ formatBytes(data.disk.total) }}</b></div>
          </div>
        </div>
        <div v-else class="setting-hint">读不到磁盘信息</div>
      </article>

      <article class="panel">
        <div class="panel-heading">
          <h2><span class="heading-icon">⬡</span> 系统状态</h2>
          <span class="healthy">✓ 运行中</span>
        </div>

        <template v-if="data?.system">
          <div class="system-line">
            <span>运行时长</span><b>{{ formatUptime(data.system.uptime_seconds) }}</b>
          </div>
          <div class="system-line">
            <span>内存</span>
            <b>
              {{ data.system.memory_percent }}%（{{ formatBytes(data.system.memory_used) }} /
              {{ formatBytes(data.system.memory_total) }}）
            </b>
          </div>
          <div class="meter"><span class="memory-meter" :style="{ width: data.system.memory_percent + '%' }" /></div>
          <div class="system-line">
            <span>CPU（{{ data.system.cpu_count }} 核）</span><b>{{ data.system.cpu_percent }}%</b>
          </div>
          <div class="meter"><span class="cpu-meter" :style="{ width: Math.min(100, data.system.cpu_percent) + '%' }" /></div>
          <div class="system-line">
            <span>BT</span>
            <b v-if="data.bt">{{ data.bt.torrents }} 个种子 · 端口 {{ data.bt.port }}</b>
            <b v-else>未启用</b>
          </div>
        </template>
        <div v-else class="setting-hint">读取中…</div>
      </article>
    </section>
  </div>
</template>
