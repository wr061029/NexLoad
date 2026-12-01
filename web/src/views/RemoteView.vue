<script setup lang="ts">
/**
 * FTP / SFTP 服务器管理。
 *
 * 交互按需求做的：
 * - 没有服务器时整页是空状态，只有一个"添加服务器"
 * - 有服务器时是卡片，卡片上能看到在线状态、延迟、上次检查时间
 * - 卡片右侧的小箭头点开，文件列表像抽屉一样从卡片下面拉出来
 * - 双击文件 → 建下载任务（进「下载任务」列表，有进度和续传）
 */
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'

import { api, ApiError } from '../api'
import type { RemoteFile, RemoteProtocol, RemoteServer } from '../types'

const servers = ref<RemoteServer[]>([])
const protocols = ref<RemoteProtocol[]>([])
const loading = ref(false)

/** 当前展开的服务器 id */
const openId = ref<number | null>(null)
const files = ref<RemoteFile[]>([])
const currentPath = ref('/')
const browsing = ref(false)

const dialog = reactive({
  visible: false,
  busy: false,
  editing: null as RemoteServer | null,
})

const form = reactive({
  protocol: 'ftp' as 'ftp' | 'sftp',
  name: '',
  host: '',
  port: 21,
  username: '',
  password: '',
  private_key: '',
  key_passphrase: '',
  base_path: '/',
  tls: false,
  passive: true,
})

const isSftp = computed(() => form.protocol === 'sftp')
const hasPrivateKey = computed(() => form.private_key.trim().length > 0)

function resetForm() {
  form.protocol = 'ftp'
  form.name = ''
  form.host = ''
  form.port = 21
  form.username = ''
  form.password = ''
  form.private_key = ''
  form.key_passphrase = ''
  form.base_path = '/'
  form.tls = false
  form.passive = true
}

function protocolLabel(protocol: string) {
  return protocol === 'sftp' ? 'SFTP' : 'FTP'
}

/** 圆形图标里的标记，和主页统计卡一个风格 */
function protocolMark(protocol: string) {
  return protocol === 'sftp' ? '⇅' : '⇄'
}

function statusText(server: RemoteServer) {
  if (server.status === 'ok') return `在线 · ${server.last_latency}ms`
  if (server.status === 'failed') return '连接失败'
  return '未检查'
}

async function load() {
  loading.value = true
  try {
    servers.value = (await api.listRemoteServers()).items
  } catch (e) {
    ElMessage.error(e instanceof ApiError ? e.message : '加载服务器失败')
  } finally {
    loading.value = false
  }
}

async function loadProtocols() {
  try {
    protocols.value = (await api.remoteProtocols()).items
  } catch {
    // 拿不到协议列表时用内置的兜底，页面还能用
    protocols.value = [
      { protocol: 'ftp', label: 'FTP', default_port: 21 },
      { protocol: 'sftp', label: 'SFTP', default_port: 22 },
    ]
  }
}

onMounted(async () => {
  await loadProtocols()
  await load()
})

/* ---------------------------------------------------------------- 添加 / 编辑 */

function openCreate() {
  resetForm()
  dialog.editing = null
  dialog.visible = true
}

function openEdit(server: RemoteServer) {
  dialog.editing = server
  form.protocol = server.protocol
  form.name = server.name
  form.host = server.host
  form.port = server.port
  form.username = server.username
  form.base_path = server.base_path
  form.tls = server.tls
  form.passive = server.passive
  // 密码/私钥留空表示"不修改"，后端会把掩码当没变
  form.password = ''
  form.private_key = ''
  form.key_passphrase = ''
  dialog.visible = true
}

function onProtocolChange() {
  form.port = form.protocol === 'sftp' ? 22 : 21
  if (form.protocol === 'sftp') form.tls = false
}

async function submit() {
  if (!form.host.trim()) {
    ElMessage.warning('请填写主机地址')
    return
  }

  const credential: Record<string, string> = {}
  if (form.password) credential.password = form.password
  if (form.private_key) credential.private_key = form.private_key
  if (form.key_passphrase) credential.key_passphrase = form.key_passphrase

  if (!dialog.editing) {
    if (!credential.password && !credential.private_key) {
      ElMessage.warning(form.protocol === 'sftp' ? '请填密码或私钥' : '请填密码')
      return
    }
  }

  dialog.busy = true
  try {
    const payload = {
      protocol: form.protocol,
      name: form.name,
      host: form.host.trim(),
      port: form.port,
      username: form.username,
      base_path: form.base_path || '/',
      tls: form.tls,
      passive: form.passive,
      credential,
    }

    if (dialog.editing) {
      // 不填新密码就把掩码原样传回去，后端会保留旧值
      if (!credential.password) payload.credential = { ...credential, password: '********' }
      const updated = await api.updateRemoteServer(dialog.editing.id, payload)
      if (updated.status === 'failed') {
        ElMessage.warning(`已保存，但连不上：${updated.last_error}`)
      } else {
        ElMessage.success('已保存')
      }
    } else {
      const created = await api.createRemoteServer(payload)
      if (created.status === 'failed') {
        ElMessage.warning(`已添加，但连不上：${created.last_error}`)
      } else {
        ElMessage.success('已添加并连接成功')
      }
    }

    dialog.visible = false
    await load()
  } catch (e) {
    ElMessage.error(e instanceof ApiError ? e.message : '保存失败')
  } finally {
    dialog.busy = false
  }
}

/* ---------------------------------------------------------------- 卡片动作 */

async function check(server: RemoteServer) {
  try {
    const result = await api.checkRemoteServer(server.id)
    if (result.ok) ElMessage.success(`连接正常（${result.server.last_latency}ms）`)
    else ElMessage.error(result.error || '连接失败')
    await load()
  } catch (e) {
    ElMessage.error(e instanceof ApiError ? e.message : '检查失败')
  }
}

async function remove(server: RemoteServer) {
  try {
    await ElMessageBox.confirm(
      `确定删除「${server.name}」吗？只删配置，服务器上的文件不受影响。`,
      '删除服务器',
      { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' },
    )
  } catch {
    return
  }

  try {
    await api.deleteRemoteServer(server.id)
    if (openId.value === server.id) closeDrawer()
    await load()
    ElMessage.success('已删除')
  } catch (e) {
    ElMessage.error(e instanceof ApiError ? e.message : '删除失败')
  }
}

/* ---------------------------------------------------------------- 抽屉：浏览 */

const openServer = computed(() => servers.value.find((s) => s.id === openId.value) || null)

async function toggle(server: RemoteServer) {
  if (openId.value === server.id) {
    closeDrawer()
    return
  }

  openId.value = server.id
  currentPath.value = server.base_path || '/'
  files.value = []
  await browse(currentPath.value)
}

function closeDrawer() {
  openId.value = null
  files.value = []
  currentPath.value = '/'
}

async function browse(path: string) {
  if (openId.value === null) return

  browsing.value = true
  try {
    const data = await api.remoteFiles(openId.value, path)
    files.value = data.items
    currentPath.value = data.path
  } catch (e) {
    ElMessage.error(e instanceof ApiError ? e.message : '读取目录失败')
    files.value = []
  } finally {
    browsing.value = false
  }
}

function enter(folder: RemoteFile) {
  browse(folder.path)
}

function goUp() {
  if (currentPath.value === '/' || !currentPath.value) return
  const parent = currentPath.value.replace(/\/[^/]+\/?$/, '')
  browse(parent || '/')
}

function formatSize(size: number) {
  if (!size) return '-'
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  let value = size
  let index = 0
  while (value >= 1024 && index < units.length - 1) {
    value /= 1024
    index += 1
  }
  return `${value.toFixed(index === 0 ? 0 : 1)} ${units[index]}`
}

function formatTime(seconds: number) {
  if (!seconds) return ''
  return new Date(seconds * 1000).toLocaleString('zh-CN', { hour12: false })
}

/* ---------------------------------------------------------------- 双击下载 */

const downloading = ref<string | null>(null)

async function download(file: RemoteFile) {
  if (file.is_dir || openId.value === null) return
  if (downloading.value === file.path) return

  downloading.value = file.path
  try {
    const task = await api.downloadRemoteFile(openId.value, {
      path: file.path,
      name: file.name,
      size: file.size,
    })
    ElMessage.success(`已加入下载队列：${task.name}`)
  } catch (e) {
    ElMessage.error(e instanceof ApiError ? e.message : '创建下载任务失败')
  } finally {
    downloading.value = null
  }
}

function onRowDblclick(file: RemoteFile) {
  if (file.is_dir) enter(file)
  else download(file)
}

/* ---------------------------------------------------------------- 上传 */

const uploadVisible = ref(false)
const uploadDir = ref('/')
const localFiles = ref<{ path: string; name: string; size: number }[]>([])
const uploading = ref(false)

async function openUpload(server: RemoteServer) {
  openId.value = server.id
  uploadDir.value = server.base_path || '/'
  uploadVisible.value = true

  try {
    const data = await api.listFiles('')
    localFiles.value = (data.items || [])
      .filter((item: { is_dir: boolean }) => !item.is_dir)
      .map((item: { path: string; name: string; size: number }) => ({
        path: item.path,
        name: item.name,
        size: item.size,
      }))
  } catch {
    localFiles.value = []
  }
}

async function submitUpload() {
  if (openId.value === null) return
  if (!selectedFile.value) {
    ElMessage.warning('请选择要上传的本地文件')
    return
  }

  uploading.value = true
  try {
    const job = await api.uploadToRemote(openId.value, {
      path: selectedFile.value,
      remote_dir: uploadDir.value || '/',
    })
    ElMessage.success(`开始上传 ${job.name}`)
    uploadVisible.value = false
    // 简单轮询到结束，给出最终结果
    const timer = window.setInterval(async () => {
      try {
        const latest = await api.remoteUpload(job.id)
        if (latest.status !== 'uploading') {
          window.clearInterval(timer)
          if (latest.status === 'done') ElMessage.success(`上传完成：${latest.name}`)
          else ElMessage.error(`上传失败：${latest.error}`)
          if (openId.value !== null) await browse(currentPath.value)
        }
      } catch {
        window.clearInterval(timer)
      }
    }, 800)
  } catch (e) {
    ElMessage.error(e instanceof ApiError ? e.message : '上传失败')
  } finally {
    uploading.value = false
  }
}

const selectedFile = ref('')
</script>

<template>
  <div class="remote-view">
    <div class="page-title">
      FTP / SFTP 下载
      <span class="spacer" />
      <el-button @click="load">刷新</el-button>
      <el-button type="primary" @click="openCreate">添加服务器</el-button>
    </div>

    <!-- 空状态 -->
    <div v-if="!loading && servers.length === 0" class="remote-empty">
      <div class="remote-empty-icon">⇅</div>
      <h3>还没有添加服务器</h3>
      <p>添加一台 FTP 或 SFTP 服务器，就能在这里浏览它的文件并下载。</p>
      <el-button type="primary" @click="openCreate">添加服务器</el-button>
    </div>

    <!-- 卡片 -->
    <div v-else class="remote-grid" v-loading="loading">
      <div
        v-for="server in servers"
        :key="server.id"
        class="remote-card"
        :class="{ open: openId === server.id }"
      >
        <div class="remote-card-main">
          <div class="remote-card-head">
            <span class="server-icon" :class="server.protocol">
              {{ protocolMark(server.protocol) }}
            </span>
            <div class="server-titles">
              <div class="remote-name">{{ server.name }}</div>
              <div class="remote-addr">{{ server.host }}:{{ server.port }}</div>
            </div>
          </div>

          <div class="server-state">
            <span class="status-pill" :class="server.status">
              <span class="status-dot" :class="server.status" />
              {{ statusText(server) }}
            </span>
            <span class="proto-tag">{{ protocolLabel(server.protocol) }}</span>
            <span v-if="server.tls" class="proto-tag">FTPS</span>
            <span class="state-extra">{{ server.username }}</span>
          </div>

          <div v-if="server.status === 'failed' && server.last_error" class="remote-error">
            {{ server.last_error }}
          </div>
          <div v-else class="remote-ok-hint">
            {{ openId === server.id ? '文件列表已展开' : '点右侧箭头浏览文件' }}
          </div>

          <div class="remote-actions">
            <el-button size="small" @click="check(server)">检查</el-button>
            <el-button size="small" @click="openUpload(server)">上传</el-button>
            <el-button size="small" @click="openEdit(server)">编辑</el-button>
            <el-button size="small" @click="remove(server)">删除</el-button>
          </div>
        </div>

        <!-- 右侧小箭头：点开抽屉 -->
        <button
          class="drawer-toggle"
          :aria-expanded="openId === server.id"
          :title="openId === server.id ? '收起文件' : '展开文件'"
          @click="toggle(server)"
        >
          <span class="chevron" :class="{ open: openId === server.id }">›</span>
          <span class="drawer-label">{{ openId === server.id ? '收起' : '文件' }}</span>
        </button>
      </div>

      <!-- 抽屉：从卡片下面拉出来的文件列表 -->
      <div v-if="openServer" class="remote-drawer">
        <div class="drawer-head">
          <nav class="crumbs">
            <button class="crumb" @click="browse('/')">/</button>
            <template v-for="(part, index) in currentPath.split('/').filter(Boolean)" :key="part + index">
              <span class="crumb-sep">/</span>
              <span class="crumb">{{ part }}</span>
            </template>
          </nav>
          <span class="spacer" />
          <el-button size="small" :disabled="currentPath === '/'" @click="goUp">上一级</el-button>
          <el-button size="small" @click="browse(currentPath)">刷新</el-button>
        </div>

        <div v-loading="browsing" class="drawer-body">
          <div v-if="!browsing && files.length === 0" class="drawer-empty">
            这个目录是空的
          </div>

          <div
            v-for="file in files"
            :key="file.path"
            class="file-row"
            :title="file.is_dir ? '单击进入' : '双击下载'"
            @dblclick="onRowDblclick(file)"
          >
            <span class="file-icon">{{ file.is_dir ? '📁' : '📄' }}</span>
            <span class="file-name">{{ file.name }}</span>
            <span class="file-size">{{ file.is_dir ? '' : formatSize(file.size) }}</span>
            <span class="file-time">{{ formatTime(file.mtime) }}</span>
            <span class="file-action">
              <el-button
                v-if="file.is_dir"
                size="small"
                text
                @click="enter(file)"
              >进入</el-button>
              <el-button
                v-else
                size="small"
                text
                :loading="downloading === file.path"
                @click="download(file)"
              >下载</el-button>
            </span>
          </div>
        </div>

        <div class="drawer-hint">
          双击文件即可加入下载队列；目录单击进入。
        </div>
      </div>
    </div>

    <!-- 添加 / 编辑 -->
    <el-dialog
      v-model="dialog.visible"
      :title="dialog.editing ? '编辑服务器' : '添加服务器'"
      width="560px"
    >
      <el-form label-width="96px">
        <el-form-item label="协议">
          <el-radio-group v-model="form.protocol" :disabled="!!dialog.editing" @change="onProtocolChange">
            <el-radio-button
              v-for="item in protocols"
              :key="item.protocol"
              :value="item.protocol"
            >{{ item.label }}</el-radio-button>
          </el-radio-group>
        </el-form-item>

        <el-form-item label="名称">
          <el-input v-model="form.name" placeholder="例如：家里 NAS" />
        </el-form-item>

        <el-form-item label="地址">
          <div class="inline-row">
            <el-input v-model="form.host" placeholder="192.168.1.10 或 example.com" />
            <el-input-number v-model="form.port" :min="1" :max="65535" :controls="false" style="width: 96px" />
          </div>
        </el-form-item>

        <el-form-item label="用户名">
          <el-input v-model="form.username" placeholder="匿名 FTP 可以留空" />
        </el-form-item>

        <el-form-item label="密码">
          <el-input
            v-model="form.password"
            type="password"
            show-password
            :placeholder="dialog.editing ? '留空表示不修改' : ''"
          />
        </el-form-item>

        <template v-if="isSftp">
          <el-form-item label="私钥">
            <el-input
              v-model="form.private_key"
              type="textarea"
              :rows="4"
              :placeholder="dialog.editing ? '留空表示不修改；也可以只用密码登录' : '可选，填了就用私钥登录（OpenSSH / PEM 都行）'"
            />
          </el-form-item>
          <el-form-item v-if="hasPrivateKey" label="私钥口令">
            <el-input v-model="form.key_passphrase" type="password" placeholder="私钥没设口令就留空" />
          </el-form-item>
        </template>

        <el-form-item label="起始目录">
          <el-input v-model="form.base_path" placeholder="/" />
        </el-form-item>

        <el-form-item v-if="!isSftp" label="选项">
          <div class="inline-row">
            <el-checkbox v-model="form.tls">FTPS（显式 TLS）</el-checkbox>
            <el-checkbox v-model="form.passive">被动模式</el-checkbox>
          </div>
        </el-form-item>
      </el-form>

      <template #footer>
        <el-button @click="dialog.visible = false">取消</el-button>
        <el-button type="primary" :loading="dialog.busy" @click="submit">
          {{ dialog.editing ? '保存' : '添加并连接' }}
        </el-button>
      </template>
    </el-dialog>

    <!-- 上传 -->
    <el-dialog v-model="uploadVisible" title="上传到服务器" width="480px">
      <el-form label-width="96px">
        <el-form-item label="本地文件">
          <el-select v-model="selectedFile" filterable placeholder="从下载目录里选" style="width: 100%">
            <el-option
              v-for="item in localFiles"
              :key="item.path"
              :label="`${item.name}（${formatSize(item.size)}）`"
              :value="item.path"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="远程目录">
          <el-input v-model="uploadDir" placeholder="/" />
        </el-form-item>
      </el-form>
      <div class="setting-hint" style="margin: 0">
        只能上传「下载目录」里已有的文件。
      </div>
      <template #footer>
        <el-button @click="uploadVisible = false">取消</el-button>
        <el-button type="primary" :loading="uploading" @click="submitUpload">开始上传</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.remote-view {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.remote-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
  padding: 64px 20px;
  border: 1px dashed var(--border);
  border-radius: 14px;
  color: var(--text-dim);
}

.remote-empty-icon {
  font-size: 40px;
  opacity: 0.5;
}

.remote-empty h3 {
  margin: 0;
  color: var(--text);
  font-size: 16px;
}

.remote-empty p {
  margin: 0;
  font-size: 13px;
}

.remote-grid {
  display: grid;
  /* 卡片给足宽度：一排两三个，信息不用挤成一列 */
  grid-template-columns: repeat(auto-fill, minmax(360px, 1fr));
  gap: 16px;
  /* stretch：同一排卡片等高，配合按钮的 margin-top:auto 让按钮横向对齐 */
  align-items: stretch;
}

/* 外观对齐主页的统计卡：面板底色 + 圆角 + 阴影 */
.remote-card {
  position: relative;
  display: flex;
  min-height: 176px;
  background: var(--bg-panel);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  box-shadow: var(--shadow);
  overflow: hidden;
  transition: border-color 0.15s, box-shadow 0.15s, transform 0.15s;
}

.remote-card:hover {
  border-color: rgba(var(--primary-rgb), 0.45);
  transform: translateY(-1px);
}

.remote-card.open {
  border-color: var(--primary);
  box-shadow: 0 0 0 1px var(--primary), var(--shadow);
}

.remote-card-main {
  flex: 1;
  min-width: 0;
  padding: 18px 20px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.remote-card-head {
  display: flex;
  align-items: center;
  gap: 12px;
  min-width: 0;
}

/* 44px 圆形图标，和主页统计卡一样的规格 */
.server-icon {
  flex: 0 0 44px;
  height: 44px;
  display: grid;
  place-items: center;
  border-radius: 50%;
  font-size: 20px;
  background: rgba(var(--primary-rgb), 0.16);
  color: var(--primary);
}

.server-icon.sftp {
  background: rgba(140, 90, 255, 0.16);
  color: #b79cff;
}

.server-titles {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.remote-name {
  font-size: 16px;
  font-weight: 600;
  line-height: 1.2;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.remote-addr {
  font-size: 12.5px;
  color: var(--text-dim);
  font-family: ui-monospace, monospace;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.server-state {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  font-size: 12px;
}

.status-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 3px 9px;
  border-radius: 999px;
  background: rgba(107, 114, 128, 0.18);
  color: var(--text-dim);
  font-size: 12px;
  font-weight: 500;
}

.status-pill.ok {
  background: rgba(47, 211, 155, 0.14);
  color: var(--green);
}

.status-pill.failed {
  background: rgba(255, 107, 107, 0.14);
  color: #ff8f8f;
}

.status-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: #6b7280;
}

.status-dot.ok {
  background: var(--green);
  box-shadow: 0 0 6px rgba(47, 211, 155, 0.8);
}

.status-dot.failed {
  background: #ff6b6b;
}

.proto-tag {
  padding: 2px 7px;
  border-radius: 5px;
  border: 1px solid var(--border);
  color: var(--text-dim);
  font-size: 11px;
  letter-spacing: 0.03em;
}

.state-extra {
  color: var(--text-dim);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 40%;
}

.remote-error {
  font-size: 12px;
  color: #ff8f8f;
  line-height: 1.5;
  overflow: hidden;
  text-overflow: ellipsis;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
}

.remote-ok-hint {
  font-size: 12px;
  color: var(--text-dim);
  opacity: 0.75;
}

/* 四个按钮等宽平铺：永远一行，左边对齐 */
.remote-actions {
  margin-top: auto;
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 8px;
}

.remote-actions :deep(.el-button) {
  width: 100%;
  margin: 0;
}

.drawer-toggle {
  flex: 0 0 54px;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 4px;
  border: none;
  border-left: 1px solid var(--border);
  background: transparent;
  color: var(--text-dim);
  cursor: pointer;
  transition: background 0.15s, color 0.15s;
}

.drawer-toggle:hover {
  background: rgba(var(--primary-rgb), 0.1);
  color: var(--text);
}

.drawer-label {
  font-size: 10px;
  letter-spacing: 0.08em;
}

.chevron {
  display: inline-block;
  font-size: 22px;
  line-height: 1;
  transition: transform 0.25s ease;
}

.chevron.open {
  transform: rotate(90deg);
}

/* 抽屉：整行展开 */
.remote-drawer {
  grid-column: 1 / -1;
  border: 1px solid var(--primary);
  border-radius: 14px;
  background: var(--bg-panel);
  padding: 12px 16px 14px;
  animation: drawer-in 0.22s ease;
}

@keyframes drawer-in {
  from {
    opacity: 0;
    transform: translateY(-6px);
  }
  to {
    opacity: 1;
    transform: translateY(0);
  }
}

.drawer-head {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 10px;
}

.crumbs {
  display: flex;
  align-items: center;
  gap: 2px;
  font-size: 12px;
  color: var(--text-dim);
  overflow: hidden;
}

.crumb {
  background: none;
  border: none;
  color: inherit;
  font: inherit;
  cursor: default;
  padding: 2px 4px;
}

button.crumb {
  cursor: pointer;
}

button.crumb:hover {
  color: var(--primary);
}

.drawer-body {
  max-height: 360px;
  overflow: auto;
}

.drawer-empty {
  padding: 24px;
  text-align: center;
  color: var(--text-dim);
  font-size: 13px;
}

.file-row {
  display: grid;
  grid-template-columns: 24px 1fr 92px 150px 84px;
  align-items: center;
  gap: 8px;
  padding: 6px 8px;
  border-radius: 8px;
  font-size: 13px;
  cursor: default;
  user-select: none;
}

.file-row:hover {
  background: rgba(255, 255, 255, 0.05);
}

.file-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.file-size,
.file-time {
  font-size: 12px;
  color: var(--text-dim);
  text-align: right;
}

.file-action {
  text-align: right;
}

.drawer-hint {
  margin-top: 8px;
  font-size: 12px;
  color: var(--text-dim);
}

.inline-row {
  display: flex;
  gap: 8px;
  align-items: center;
  width: 100%;
}

.inline-row > :first-child {
  flex: 1;
}
</style>
