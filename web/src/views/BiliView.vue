<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { Download, Refresh } from '@element-plus/icons-vue'

import { api, ApiError } from '../api'
import { state } from '../store'
import { ACTIVE_STATUSES, formatBytes, percent, statusText } from '../taskui'
import type { BiliPreview } from '../types'

const router = useRouter()

const input = ref('')
const parsing = ref(false)
const starting = ref(false)
const preview = ref<BiliPreview | null>(null)
const error = ref('')

// 合集：勾选要下载哪几集
const collectionOpen = ref(false)
const selected = ref<string[]>([])
const batchStarting = ref(false)

const episodes = computed(() => preview.value?.collection?.episodes ?? [])
const allSelected = computed(
  () => episodes.value.length > 0 && selected.value.length === episodes.value.length,
)
const someSelected = computed(
  () => selected.value.length > 0 && selected.value.length < episodes.value.length,
)

const biliTasks = computed(() =>
  state.tasks.filter((t) => t.protocol === 'bili' && ACTIVE_STATUSES.includes(t.status)),
)

const canStart = computed(
  () => preview.value !== null && preview.value.ffmpeg_ready && !starting.value,
)

onMounted(() => {
  loadTasks()
})

async function loadTasks() {
  try {
    const { items } = await api.listTasks()
    state.tasks = items
  } catch {
    /* 列表拉不到不影响解析；任务页会再拉一次 */
  }
}

/** 粘贴即解析：用户要的就是"复制一条链接就自动认出视频码" */
function onPaste() {
  window.setTimeout(() => {
    if (input.value.trim()) parse()
  }, 50)
}

async function parse() {
  const text = input.value.trim()
  if (!text) {
    ElMessage.warning('先粘贴视频链接、BV 号或整段分享文案')
    return
  }

  parsing.value = true
  error.value = ''
  try {
    preview.value = await api.biliProbe(text)
    // 换了视频就重置合集勾选
    selected.value = []
    collectionOpen.value = false
  } catch (e) {
    preview.value = null
    error.value = e instanceof Error ? e.message : '解析失败'
    if (e instanceof ApiError && e.status === 401) router.push({ name: 'login' })
  } finally {
    parsing.value = false
  }
}

/** 打开合集抽屉：默认全选（用户点"下载整个合集"就是要全部） */
function openCollection() {
  selected.value = episodes.value.map((ep) => ep.bvid)
  collectionOpen.value = true
}

function toggleAll(value: unknown) {
  selected.value = value ? episodes.value.map((ep) => ep.bvid) : []
}

function toggleOne(bvid: string) {
  selected.value = selected.value.includes(bvid)
    ? selected.value.filter((item) => item !== bvid)
    : [...selected.value, bvid]
}

async function startCollection() {
  const picked = episodes.value.filter((ep) => selected.value.includes(ep.bvid))
  if (!picked.length) return

  batchStarting.value = true
  try {
    const result = await api.biliTasks(
      picked.map((ep) => ({ url: ep.bvid, title: ep.title })),
    )
    const skipped = result.skipped ? `，跳过 ${result.skipped} 个已在队列的` : ''
    ElMessage.success(`已添加 ${result.created} 个任务${skipped}`)
    collectionOpen.value = false
    await loadTasks()
  } catch (e) {
    if (e instanceof ApiError && e.status === 401) {
      router.push({ name: 'login' })
      return
    }
    ElMessage.error(e instanceof Error ? e.message : '添加合集任务失败')
  } finally {
    batchStarting.value = false
  }
}

async function start() {
  if (!preview.value) return
  starting.value = true
  try {
    await api.createTask({ url: input.value.trim() })
    ElMessage.success('已加入下载队列，进度会显示在「下载任务」和「总览」')
    await loadTasks()
  } catch (e) {
    if (e instanceof ApiError && e.status === 401) {
      router.push({ name: 'login' })
      return
    }
    ElMessage.error(e instanceof Error ? e.message : '添加任务失败')
  } finally {
    starting.value = false
  }
}
</script>

<template>
  <div>
    <div class="page-title">
      B 站视频下载
      <span class="spacer" />
      <el-button :icon="Refresh" :loading="parsing" @click="parse">重新解析</el-button>
      <el-button @click="router.push({ name: 'tasks' })">下载任务</el-button>
    </div>

    <section class="panel">
      <div class="bili-input">
        <el-input
          v-model="input"
          type="textarea"
          :rows="2"
          resize="none"
          placeholder="粘贴视频链接 / b23.tv 短链 / BV 号，也可以直接粘贴 App 里整段分享文案"
          @paste="onPaste"
        />
        <el-button type="primary" :loading="parsing" @click="parse">解析</el-button>
      </div>
      <div class="panel-note">
        链接里的视频码会自动识别（BV / av / b23 短链 / 整段分享文案）。下载开始后它就是一个普通任务：
        在「下载任务」里能暂停、取消、重试，在「总览」的进度卡片里也能看到。
      </div>

      <div v-if="error" class="bili-error">{{ error }}</div>
    </section>

    <section v-if="preview" class="panel bili-card">
      <img
        v-if="preview.cover"
        class="bili-cover"
        :src="preview.cover"
        referrerpolicy="no-referrer"
        alt=""
      />
      <div class="bili-meta">
        <div class="bili-title" :title="preview.title">{{ preview.title }}</div>

        <div class="bili-sub">
          <span v-if="preview.author">{{ preview.author }}</span>
          <span v-if="preview.duration_text">{{ preview.duration_text }}</span>
          <span>{{ preview.quality_name }} · {{ preview.codec }}</span>
          <span v-if="preview.page_count > 1">{{ preview.part_title }}（P{{ preview.page }}/{{ preview.page_count }}）</span>
        </div>

        <div class="bili-sizes">
          视频 {{ formatBytes(preview.video_size) }} + 音频 {{ formatBytes(preview.audio_size) }}
          = 合计 {{ formatBytes(preview.total_size) }}
        </div>

        <div v-if="preview.collection" class="bili-collection">
          <span class="bili-collection-text">
            属于合集《{{ preview.collection.title }}》，共 {{ preview.collection.count }} 个视频
          </span>
          <el-button size="small" @click="openCollection">查看合集 / 批量下载</el-button>
        </div>

        <div v-if="preview.quality_capped" class="bili-warn">
          未登录最高 480P：接口里写着更高的档位也没用，服务端只发 480P。
        </div>
        <div v-if="!preview.ffmpeg_ready" class="bili-warn bili-warn-bad">
          没找到 ffmpeg，音视频无法合并。Docker 镜像已内置；本机请放进 PATH 或项目的 .tools/ 目录。
        </div>

        <div class="bili-actions">
          <el-button type="primary" :icon="Download" :disabled="!canStart" :loading="starting" @click="start">
            开始下载
          </el-button>
          <span class="bili-hint">下载后可在「下载任务」里管理</span>
        </div>
      </div>
    </section>

    <section class="panel bili-ongoing">
      <div class="panel-heading">
        <h2>正在下载（B 站）</h2>
      </div>
      <div v-if="!biliTasks.length" class="empty">还没有正在跑的 B 站任务</div>
      <div v-else>
        <div v-for="task in biliTasks" :key="task.id" class="bili-row">
          <span class="bili-row-name" :title="task.name">{{ task.name }}</span>
          <span class="bili-row-status">{{ statusText(task) }}</span>
          <div class="bar bili-row-bar"><span :style="{ width: percent(task) + '%' }" /></div>
          <span class="bili-row-pct">{{ percent(task).toFixed(1) }}%</span>
        </div>
      </div>
    </section>

    <el-dialog
      v-model="collectionOpen"
      :title="preview?.collection ? `合集：${preview.collection.title}` : '合集'"
      width="min(680px, 94vw)"
    >
      <div class="collection-toolbar">
        <el-checkbox :model-value="allSelected" :indeterminate="someSelected" @change="toggleAll">
          全选
        </el-checkbox>
        <span class="setting-hint">共 {{ episodes.length }} 集，已选 {{ selected.length }} 集</span>
      </div>

      <div class="collection-list">
        <div v-for="ep in episodes" :key="ep.bvid" class="collection-row">
          <el-checkbox
            :model-value="selected.includes(ep.bvid)"
            @change="toggleOne(ep.bvid)"
          />
          <span class="collection-title" :title="ep.title">{{ ep.title }}</span>
          <span class="collection-duration">{{ ep.duration_text }}</span>
        </div>
      </div>

      <template #footer>
        <el-button @click="collectionOpen = false">取消</el-button>
        <el-button
          type="primary"
          :loading="batchStarting"
          :disabled="!selected.length"
          @click="startCollection"
        >
          下载选中的 {{ selected.length }} 集
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.bili-input {
  display: flex;
  gap: 12px;
  align-items: flex-start;
}

.bili-input .el-textarea {
  flex: 1;
}

.bili-error {
  margin-top: 12px;
  padding: 10px 12px;
  border-radius: 8px;
  background: rgba(220, 60, 60, 0.12);
  color: #ff8a8a;
  font-size: 13px;
  line-height: 1.6;
  word-break: break-all;
}

.bili-card {
  display: flex;
  gap: 18px;
  margin-top: 16px;
}

.bili-cover {
  width: 196px;
  height: 122px;
  object-fit: cover;
  border-radius: 10px;
  flex: 0 0 auto;
  background: rgba(255, 255, 255, 0.06);
}

.bili-meta {
  min-width: 0;
  flex: 1;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.bili-title {
  font-size: 17px;
  font-weight: 600;
  color: var(--text);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.bili-sub {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 14px;
  font-size: 12.5px;
  color: var(--text-faint);
}

.bili-sizes {
  font-size: 13px;
  color: var(--text-dim);
}

.bili-warn {
  font-size: 12.5px;
  line-height: 1.6;
  padding: 8px 10px;
  border-radius: 8px;
  background: rgba(230, 162, 60, 0.12);
  color: #e6a23c;
}

.bili-warn-bad {
  background: rgba(220, 60, 60, 0.12);
  color: #ff8a8a;
}

.bili-actions {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-top: 4px;
}

.bili-hint {
  font-size: 12px;
  color: var(--text-faint);
}

.bili-ongoing {
  margin-top: 16px;
}

.bili-row {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 9px 2px;
  border-top: 1px solid rgba(255, 255, 255, 0.05);
  font-size: 13px;
}

.bili-row:first-child {
  border-top: none;
}

.bili-row-name {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--text);
}

.bili-row-status {
  flex: 0 0 auto;
  color: var(--text-faint);
}

.bili-row-bar {
  flex: 0 0 180px;
  height: 6px;
}

.bili-row-pct {
  flex: 0 0 56px;
  text-align: right;
  color: var(--text-faint);
}

.bili-collection {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px 14px;
  padding: 8px 10px;
  border-radius: 8px;
  background: rgba(255, 255, 255, 0.05);
  font-size: 13px;
  color: var(--text-dim);
}

.collection-toolbar {
  display: flex;
  align-items: center;
  gap: 14px;
  margin-bottom: 8px;
}

.collection-list {
  max-height: 52vh;
  overflow-y: auto;
  border-top: 1px solid rgba(255, 255, 255, 0.06);
}

.collection-row {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 7px 2px;
  border-bottom: 1px solid rgba(255, 255, 255, 0.05);
  font-size: 13px;
}

.collection-title {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--text);
}

.collection-duration {
  flex: 0 0 auto;
  font-size: 12px;
  color: var(--text-faint);
}

@media (max-width: 720px) {
  .bili-card {
    flex-direction: column;
  }

  .bili-cover {
    width: 100%;
    height: auto;
  }
}
</style>