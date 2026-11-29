<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Delete, Download, FolderOpened, Refresh } from '@element-plus/icons-vue'

import { api } from '../api'
import { formatBytes } from '../taskui'
import type { CloudAccount, CloudFile, CloudProvider } from '../types'

const loading = ref(true)
const providers = ref<CloudProvider[]>([])
const accounts = ref<CloudAccount[]>([])

// 当前选中的账号与它的目录
const activeAccount = ref<CloudAccount | null>(null)
const files = ref<CloudFile[]>([])
const pathStack = ref<{ id: string; name: string }[]>([{ id: 'root', name: '全部文件' }])
const filesLoading = ref(false)

// 绑定表单
const form = reactive({
  visible: false,
  provider: '' as string,
  name: '',
  values: {} as Record<string, string>,
})

const currentProvider = computed(
  () => providers.value.find((p) => p.provider === form.provider) || null,
)

const currentPath = computed(() => pathStack.value[pathStack.value.length - 1])

onMounted(load)

async function load() {
  loading.value = true
  try {
    const [providerData, accountData] = await Promise.all([
      api.cloudProviders(),
      api.cloudAccounts(),
    ])
    providers.value = providerData.items
    accounts.value = accountData.items
    if (!activeAccount.value && accounts.value.length) {
      await selectAccount(accounts.value[0])
    }
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '读取网盘信息失败')
  } finally {
    loading.value = false
  }
}

function accountsOf(provider: string) {
  return accounts.value.filter((a) => a.provider === provider)
}

/** 卡片左上角的标记。115 用数字，百度用云朵，避免两家看起来一样。 */
function providerMark(provider: string): string {
  return provider === 'p115' ? '115' : '☁'
}

function openForm(provider: CloudProvider) {
  form.visible = true
  form.provider = provider.provider
  form.name = ''
  form.values = {}
  for (const field of provider.fields) form.values[field.key] = ''
}

async function submitForm() {
  if (!form.provider) return
  try {
    const account = await api.bindCloudAccount(form.provider, form.name, form.values)
    form.visible = false
    await load()
    await selectAccount(account)
    ElMessage.success('绑定成功，已校验通过')
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '绑定失败')
  }
}

async function selectAccount(account: CloudAccount) {
  activeAccount.value = account
  pathStack.value = [{ id: 'root', name: '全部文件' }]
  await loadFiles()
}

async function loadFiles() {
  if (!activeAccount.value) return
  filesLoading.value = true
  try {
    const data = await api.cloudFiles(activeAccount.value.id, currentPath.value.id)
    files.value = data.items
  } catch (e) {
    files.value = []
    ElMessage.error(e instanceof Error ? e.message : '列目录失败')
  } finally {
    filesLoading.value = false
  }
}

function enter(folder: CloudFile) {
  // 进目录用 nav_id（百度是绝对路径、115 是 cid），
  // file_id 是给下载用的（百度是 fs_id、115 是 pickcode），不能混
  const target = folder.nav_id || folder.file_id
  pathStack.value = [...pathStack.value, { id: target, name: folder.name }]
  loadFiles()
}

function goTo(index: number) {
  pathStack.value = pathStack.value.slice(0, index + 1)
  loadFiles()
}

async function download(file: CloudFile) {
  if (!activeAccount.value) return
  try {
    const result = await api.createCloudTask({
      account_id: activeAccount.value.id,
      file_id: file.file_id,
      name: file.name,
      path: [...pathStack.value.slice(1).map((p) => p.name), file.name].join('/'),
      size: file.size,
    })
    ElMessage.success(`已加入下载队列（${result.threads} 线程），去「下载任务」看进度`)
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '创建任务失败')
  }
}

async function recheck(account: CloudAccount) {
  const result = await api.recheckCloudAccount(account.id)
  await load()
  if (result.ok) ElMessage.success('连接正常')
  else ElMessage.error(result.error || '校验失败')
}

async function removeAccount(account: CloudAccount) {
  try {
    await ElMessageBox.confirm(
      `解绑「${account.name}」？凭据会从服务器删除。正在用它下载的任务需要先删掉。`,
      '解绑账号',
      { type: 'warning', confirmButtonText: '解绑', cancelButtonText: '取消' },
    )
  } catch {
    return
  }

  try {
    await api.deleteCloudAccount(account.id)
    if (activeAccount.value?.id === account.id) {
      activeAccount.value = null
      files.value = []
    }
    await load()
    ElMessage.success('已解绑')
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '解绑失败')
  }
}

function statusText(account: CloudAccount): string {
  if (!account.status) return '未校验'
  return account.status === 'ok' ? '正常' : '异常：' + account.status
}

/* ---------------- 百度：授权码换 refresh_token ----------------
 *
 * 百度开放平台要求用 AppKey/SecretKey 换 refresh_token，但完整 OAuth 需要
 * 浏览器跳转。用 redirect_uri=oob 时百度会把 code 直接显示在页面上，
 * 复制回来就行 —— 自建服务不该为了这一步去开公网回调。
 */

const oauth = reactive({
  visible: false,
  code: '',
  busy: false,
})

async function openBaiduAuthorize() {
  const appKey = form.values.app_key || ''
  if (!appKey || !form.values.secret_key) {
    ElMessage.warning('先把 AppKey 和 SecretKey 填上')
    return
  }

  try {
    const { url } = await api.baiduAuthorize(appKey)
    window.open(url, '_blank', 'noopener')
    oauth.visible = true
    oauth.code = ''
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '生成授权链接失败')
  }
}

async function exchangeBaiduCode() {
  if (!oauth.code.trim()) {
    ElMessage.warning('把授权页上显示的 code 粘进来')
    return
  }

  oauth.busy = true
  try {
    const result = await api.baiduExchange(
      form.values.app_key || '',
      form.values.secret_key || '',
      oauth.code.trim(),
    )
    form.values.refresh_token = result.refresh_token
    oauth.visible = false
    ElMessage.success('拿到 refresh_token 了，现在点「校验并绑定」')
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '换取失败')
  } finally {
    oauth.busy = false
  }
}
</script>

<template>
  <div>
    <div class="page-title">
      网盘下载
      <span class="spacer" />
      <el-button :icon="Refresh" :loading="loading" @click="load">刷新</el-button>
    </div>

    <div class="setting-hint" style="margin-bottom: 14px">
      绑定网盘账号后，可以直接把网盘里的文件拉到这台机器上慢慢下。
      任务会出现在「下载任务」里，和普通下载一样能暂停、取消。
    </div>

    <!-- 服务商卡片 -->
    <div class="cloud-grid">
      <div
        v-for="provider in providers"
        :key="provider.provider"
        class="panel cloud-card"
        :class="{ active: activeAccount?.provider === provider.provider }"
      >
        <div class="cloud-card-head">
          <span class="cloud-mark">{{ providerMark(provider.provider) }}</span>
          <div class="cloud-title">
            <strong>{{ provider.label }}</strong>
            <span class="cloud-count">
              {{ accountsOf(provider.provider).length
                ? `已绑定 ${accountsOf(provider.provider).length} 个账号`
                : '未绑定' }}
            </span>
          </div>
          <el-button size="small" @click="openForm(provider)">绑定</el-button>
        </div>

        <div class="cloud-accounts">
          <div
            v-for="account in accountsOf(provider.provider)"
            :key="account.id"
            class="cloud-account"
            :class="{ picked: activeAccount?.id === account.id }"
            @click="selectAccount(account)"
          >
            <span class="cloud-account-name">{{ account.name }}</span>
            <span class="cloud-status" :class="account.status === 'ok' ? 'ok' : 'bad'">
              {{ statusText(account) }}
            </span>
            <span class="cloud-actions">
              <el-button size="small" text @click.stop="recheck(account)">重校验</el-button>
              <el-button size="small" text type="danger" @click.stop="removeAccount(account)">
                解绑
              </el-button>
            </span>
          </div>
          <div v-if="!accountsOf(provider.provider).length" class="cloud-empty">
            还没有绑定账号
          </div>
        </div>
      </div>
    </div>

    <!-- 当前账号的文件 -->
    <section class="panel" style="margin-top: 16px">
      <div v-if="!activeAccount" class="empty">
        先在上面选一个网盘绑定账号，然后就能浏览文件了。
      </div>

      <template v-else>
        <div class="cloud-crumbs">
          <template v-for="(node, index) in pathStack" :key="node.id">
            <button class="crumb" :class="{ current: index === pathStack.length - 1 }"
                    @click="goTo(index)">
              {{ node.name }}
            </button>
            <span v-if="index < pathStack.length - 1" class="crumb-sep">/</span>
          </template>
          <span class="spacer" />
          <span class="setting-hint" style="margin: 0">
            {{ activeAccount.provider_label }} · {{ activeAccount.name }}
          </span>
        </div>

        <div v-if="filesLoading" class="empty">读取中…</div>
        <div v-else-if="!files.length" class="empty">这个目录是空的</div>

        <div v-else class="table cloud-table">
          <div class="table-head">
            <span>名称</span>
            <span>大小</span>
            <span style="text-align: right">操作</span>
          </div>

          <div v-for="file in files" :key="file.file_id" class="task-row cloud-row">
            <span class="cell-name">
              <span class="file-badge" :class="{ bt: file.is_dir }">
                {{ file.is_dir ? '▣' : '▤' }}
              </span>
              <span class="name-text" :title="file.name">{{ file.name }}</span>
            </span>
            <span class="cell-speed">{{ file.is_dir ? '—' : formatBytes(file.size) }}</span>
            <span class="cell-actions">
              <el-button v-if="file.is_dir" size="small" :icon="FolderOpened"
                         @click="enter(file)">
                打开
              </el-button>
              <el-button v-else size="small" type="primary" :icon="Download"
                         @click="download(file)">
                下载
              </el-button>
            </span>
          </div>
        </div>
      </template>
    </section>

    <!-- 绑定表单 -->
    <el-dialog v-model="form.visible" title="绑定网盘账号" width="520px">
      <template v-if="currentProvider">
        <div class="dialog-hint">
          {{ currentProvider.label }} 需要开放平台应用凭据，不是网页版账号密码。
          凭据只存在这台服务器上，不会回传到浏览器（列表里一律打码）。
        </div>

        <el-form label-width="110px">
          <el-form-item label="备注名">
            <el-input v-model="form.name" placeholder="例如：我的 115 网盘" />
          </el-form-item>

          <el-form-item
            v-for="field in currentProvider.fields"
            :key="field.key"
            :label="field.label"
            :required="field.required"
          >
            <el-input
              v-model="form.values[field.key]"
              :type="field.secret ? 'password' : 'text'"
              :show-password="field.secret"
              :placeholder="field.placeholder"
            />
          </el-form-item>

          <!-- 百度：refresh_token 不是随手能拿到的，这里给个一步到位的入口 -->
          <el-form-item v-if="form.provider === 'baidu'" label=" " >
            <div class="oauth-box">
              <div class="oauth-title">还没有 refresh_token？</div>
              <div class="oauth-steps">
                1. 先填好上面的 AppKey / SecretKey
                <br />
                2. 点下面按钮打开百度授权页，同意后用页面显示的 code 换 token
              </div>
              <el-button size="small" type="primary" @click="openBaiduAuthorize">
                打开百度授权页
              </el-button>

              <div v-if="oauth.visible" class="oauth-code">
                <el-input
                  v-model="oauth.code"
                  placeholder="把授权页上显示的 code 粘到这里"
                />
                <el-button
                  size="small"
                  type="success"
                  :loading="oauth.busy"
                  @click="exchangeBaiduCode"
                >
                  换取 refresh_token
                </el-button>
              </div>
            </div>
          </el-form-item>
        </el-form>
      </template>

      <template #footer>
        <el-button @click="form.visible = false">取消</el-button>
        <el-button type="primary" @click="submitForm">校验并绑定</el-button>
      </template>
    </el-dialog>
  </div>
</template>
