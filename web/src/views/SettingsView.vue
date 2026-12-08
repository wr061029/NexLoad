<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'

import { api, ApiError } from '../api'
import { notifyBiliLoginChanged, onBiliLoginChanged } from '../bilisync'
import NavIcon from '../components/NavIcon.vue'
import { COLOR_THEMES, setBackground, setColor } from '../theme'
import type { BiliUser, MirrorTestResult, Settings, ThemeImage } from '../types'

const router = useRouter()

const loading = ref(true)
const saving = ref(false)
const form = ref<Settings | null>(null)
const newMirror = ref('')
const testing = ref<Record<string, boolean>>({})
const testResults = ref<Record<string, MirrorTestResult>>({})

const themeImages = ref<ThemeImage[]>([])
const uploading = ref(false)
const fileInput = ref<HTMLInputElement | null>(null)

// B 站登录态：cookie 不回前端，只给"是否登录 + 昵称/头像"
const bili = ref<{ loggedIn: boolean; user: BiliUser | null }>({ loggedIn: false, user: null })

const oldPassword = ref('')
const newPassword = ref('')
const confirmPassword = ref('')
const changingPassword = ref(false)

// 登录态是"外面在变"的东西：扫码是在手机上确认的，别的标签页也可能刚登录/退出。
// 所以除了进页面拉一次，页面重新可见、窗口重新聚焦、别的页面广播时都要补拉一次，
// 否则这边会一直停在「未登录」，非得硬刷新才更新。
let offBiliSync: (() => void) | null = null

onMounted(() => {
  load()
  loadImages()
  loadBili()

  window.addEventListener('focus', loadBili)
  document.addEventListener('visibilitychange', onBecomeVisible)
  offBiliSync = onBiliLoginChanged(loadBili)
})

onBeforeUnmount(() => {
  window.removeEventListener('focus', loadBili)
  document.removeEventListener('visibilitychange', onBecomeVisible)
  offBiliSync?.()
  offBiliSync = null
})

/** 从别的标签页切回来时不一定有 focus 事件，visibilitychange 更可靠。 */
function onBecomeVisible() {
  if (document.visibilityState === 'visible') loadBili()
}

async function loadBili() {
  try {
    const data = await api.biliLoginState()
    bili.value = { loggedIn: data.logged_in, user: data.user || null }
  } catch {
    // 读不到就当未登录，不影响其它设置
  }
}

function goBiliLogin() {
  router.push({ name: 'bili-login' })
}

async function logoutBili() {
  try {
    await api.biliLogout()
    bili.value = { loggedIn: false, user: null }
    // 别的标签页也要立刻变回「未登录」，不然它们还显示着账号卡片
    notifyBiliLoginChanged()
    ElMessage.success('已退出 B 站登录')
  } catch (e) {
    ElMessage.error(e instanceof ApiError ? e.message : '退出失败')
  }
}

async function saveBiliQn() {
  if (!form.value) return
  try {
    form.value = await api.putSettings({ bili_qn: form.value.bili_qn })
    ElMessage.success('画质设置已保存')
  } catch (e) {
    ElMessage.error(e instanceof ApiError ? e.message : '保存失败')
  }
}

const UPLOAD_ACCEPT = 'image/png,image/jpeg,image/webp'
const MAX_UPLOAD_BYTES = 5 * 1024 * 1024

async function loadImages() {
  try {
    themeImages.value = (await api.listThemeImages()).items
  } catch {
    // 未登录或接口异常时保持空列表，不影响其它设置项
  }
}

async function load() {
  loading.value = true
  try {
    form.value = await api.getSettings()
  } catch (e) {
    ElMessage.error(e instanceof ApiError ? e.message : '读取配置失败')
  } finally {
    loading.value = false
  }
}

const accessMode = computed({
  get: () => form.value?.access_mode ?? 'private',
  set: (value: Settings['access_mode']) => {
    if (form.value) form.value.access_mode = value
  },
})

async function save() {
  if (!form.value) return
  saving.value = true
  try {
    form.value = await api.putSettings({
      access_mode: form.value.access_mode,
      access_cidrs: form.value.access_cidrs,
      mirrors: form.value.mirrors,
      threads: form.value.threads,
      block_mb: form.value.block_mb,
      max_tasks_http: form.value.max_tasks_http,
      max_tasks_bt: form.value.max_tasks_bt,
      max_tasks_cloud: form.value.max_tasks_cloud,
      cloud_threads: form.value.cloud_threads,
      retries: form.value.retries,
      download_dir: form.value.download_dir,
      trust_proxy: form.value.trust_proxy,
      theme_background: form.value.theme_background,
      theme_color: form.value.theme_color,
      bt_port: form.value.bt_port,
      bt_dht: form.value.bt_dht,
      bt_dht_nodes: form.value.bt_dht_nodes,
      bt_upload_limit_kb: form.value.bt_upload_limit_kb,
      bt_connections_limit: form.value.bt_connections_limit,
      bt_seed_after_finish: form.value.bt_seed_after_finish,
      bt_trackers: form.value.bt_trackers,
      bt_metadata_timeout: form.value.bt_metadata_timeout,
      mail_enabled: form.value.mail_enabled,
      mail_host: form.value.mail_host,
      mail_port: form.value.mail_port,
      mail_security: form.value.mail_security,
      mail_username: form.value.mail_username,
      mail_password: form.value.mail_password,
      mail_from: form.value.mail_from,
      mail_to: form.value.mail_to,
      mail_on_complete: form.value.mail_on_complete,
      mail_on_fail: form.value.mail_on_fail,
      mail_batch_window: form.value.mail_batch_window,
    })
    setBackground(form.value.theme_background || '')
    ElMessage.success('已保存')
  } catch (e) {
    ElMessage.error(e instanceof ApiError ? e.message : '保存失败')
  } finally {
    saving.value = false
  }
}

const mailTesting = ref(false)

async function testMail() {
  if (!form.value) return

  // 先把当前填的配置存下来再测，否则测的是数据库里的旧值
  mailTesting.value = true
  try {
    await save()
    const result = await api.testMail()
    if (result.ok) {
      ElMessage.success(`测试邮件已发出，检查 ${result.to || '收件箱'}`)
    } else {
      ElMessage.error(result.error || '发送失败')
    }
    form.value = await api.getSettings()
  } catch (e) {
    ElMessage.error(e instanceof ApiError ? e.message : '发送失败')
  } finally {
    mailTesting.value = false
  }
}

async function pickColor(id: string) {
  if (!form.value) return
  if (form.value.theme_color === id) return

  // 先应用，让用户马上看到效果；再保存
  const previous = form.value.theme_color
  form.value.theme_color = id
  setColor(id)

  try {
    const saved = await api.putSettings({ theme_color: id })
    form.value = saved
    const picked = COLOR_THEMES.find((c) => c.id === id)
    ElMessage.success(`已切换为${picked?.name || id}`)
  } catch (e) {
    // 保存失败就退回原来的配色，别让界面和数据库对不上
    form.value.theme_color = previous
    setColor(previous)
    ElMessage.error(e instanceof ApiError ? e.message : '保存配色失败')
  }
}

function addMirror() {

  const value = newMirror.value.trim()
  if (!value) return
  if (!value.startsWith('http')) {
    ElMessage.warning('镜像地址必须以 http:// 或 https:// 开头')
    return
  }
  if (!form.value) return

  const normalized = value.endsWith('/') ? value : `${value}/`
  if (form.value.mirrors.includes(normalized)) {
    ElMessage.warning('这个镜像已经在列表里了')
    return
  }

  form.value.mirrors.push(normalized)
  newMirror.value = ''
}

function removeMirror(index: number) {
  form.value?.mirrors.splice(index, 1)
}

async function testMirror(prefix: string) {
  testing.value = { ...testing.value, [prefix]: true }
  try {
    testResults.value = { ...testResults.value, [prefix]: await api.testMirror(prefix) }
  } catch (e) {
    testResults.value = {
      ...testResults.value,
      [prefix]: {
        prefix,
        ok: false,
        status: null,
        range: null,
        total: null,
        elapsed_ms: 0,
        error: e instanceof Error ? e.message : '测试失败',
      },
    }
  } finally {
    testing.value = { ...testing.value, [prefix]: false }
  }
}

function resultText(result?: MirrorTestResult): string {
  if (!result) return ''
  if (!result.ok) return result.error || `HTTP ${result.status}`
  const range = result.range ? '支持分块' : '不支持分块'
  return `${result.elapsed_ms}ms · ${range}`
}

function resultType(result?: MirrorTestResult): 'success' | 'danger' | 'warning' {
  if (!result) return 'warning'
  if (!result.ok) return 'danger'
  return result.range ? 'success' : 'warning'
}

function formatSize(bytes: number): string {
  if (!bytes) return '0 B'
  const units = ['B', 'KB', 'MB']
  let value = bytes
  let i = 0
  while (value >= 1024 && i < units.length - 1) {
    value /= 1024
    i += 1
  }
  return i === 0 ? `${value} B` : `${value.toFixed(1)} ${units[i]}`
}

async function onPickFile(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return

  if (file.size > MAX_UPLOAD_BYTES) {
    ElMessage.warning('图片不能超过 5MB')
    input.value = ''
    return
  }

  uploading.value = true
  try {
    const image = await api.uploadThemeImage(file)
    await loadImages()
    // 上传就是为了用它：直接设为背景，少一步点击。
    // 之前只提示"点「设为背景」应用"，很多人传完以为已经生效，
    // 结果页面上什么都没变 —— 这就是"设了背景图却没突显出来"的一半原因。
    try {
      await applyBackground(image.url)
      ElMessage.success('已上传并设为背景')
    } catch {
      ElMessage.warning('已上传，但设为背景失败，点图片上的「设为背景」再试一次')
    }
  } catch (e) {
    ElMessage.error(e instanceof ApiError ? e.message : '上传失败')
  } finally {
    uploading.value = false
    input.value = ''      // 允许再次选择同一个文件
  }
}

async function applyBackground(url: string) {
  const saved = await api.putSettings({ theme_background: url })
  form.value = saved
  setBackground(url)
}

async function useAsBackground(url: string) {
  try {
    await applyBackground(url)
    ElMessage.success('背景已应用')
  } catch (e) {
    ElMessage.error(e instanceof ApiError ? e.message : '设置失败')
  }
}

async function clearBackground() {
  try {
    const saved = await api.putSettings({ theme_background: '' })
    form.value = saved
    setBackground('')
    ElMessage.success('已恢复默认背景')
  } catch (e) {
    ElMessage.error(e instanceof ApiError ? e.message : '设置失败')
  }
}

async function removeImage(image: ThemeImage) {
  try {
    await api.deleteThemeImage(image.name)

    // 删掉的可能正是当前背景，这时必须一起清掉，
    // 否则面板会去请求一个已经不存在的图片。
    if (form.value?.theme_background === image.url) {
      const saved = await api.putSettings({ theme_background: '' })
      form.value = saved
      setBackground('')
    }

    await loadImages()
    ElMessage.success('已删除')
  } catch (e) {
    ElMessage.error(e instanceof ApiError ? e.message : '删除失败')
  }
}

async function changePassword() {
  if (!newPassword.value) {
    ElMessage.warning('请输入新密码')
    return
  }
  if (newPassword.value !== confirmPassword.value) {
    ElMessage.warning('两次输入的新密码不一致')
    return
  }

  changingPassword.value = true
  try {
    await api.changePassword(oldPassword.value, newPassword.value)
    ElMessage.success('密码已修改，所有设备需要重新登录')
    oldPassword.value = ''
    newPassword.value = ''
    confirmPassword.value = ''
    // 改密码会让所有会话失效，直接回登录页
    window.location.href = '/login'
  } catch (e) {
    ElMessage.error(e instanceof ApiError ? e.message : '修改失败')
  } finally {
    changingPassword.value = false
  }
}
</script>

<template>
  <div>
    <div class="page-title">
      <NavIcon class="title-icon" name="settings" :size="20" />
      设置
      <span class="spacer" />
      <el-button :loading="loading" @click="load">重新读取</el-button>
      <el-button type="primary" :loading="saving" :disabled="!form" @click="save">
        保存
      </el-button>
    </div>

    <el-skeleton v-if="loading || !form" :rows="6" animated />

    <template v-else>
      <section class="setting-block">
        <h3>访问控制</h3>

        <div class="setting-row">
          <div class="setting-label">允许访问的范围</div>
          <div class="setting-control">
            <el-radio-group v-model="accessMode">
              <el-radio value="private">仅局域网</el-radio>
              <el-radio value="any">允许所有来源</el-radio>
              <el-radio value="custom">自定义网段</el-radio>
            </el-radio-group>
            <div class="setting-hint">
              仅局域网 = 127.0.0.1 和 10/172.16/192.168 三个私有网段。
              要对公网开放请选「自定义网段」并填清楚范围。
            </div>
          </div>
        </div>

        <div v-if="form.access_mode === 'custom'" class="setting-row">
          <div class="setting-label">允许的网段</div>
          <div class="setting-control">
            <el-input
              v-model="form.access_cidrs"
              placeholder="例如 192.168.1.0/24, 203.0.113.7"
            />
            <div class="setting-hint">
              逗号分隔，支持单个 IP 或 CIDR。填错会把自己锁在外面 ——
              真锁了就用 NEXLOAD_ACCESS_MODE=any 环境变量重启救回来。
            </div>
          </div>
        </div>

        <div class="setting-row">
          <div class="setting-label">信任 X-Forwarded-For</div>
          <div class="setting-control">
            <el-switch v-model="form.trust_proxy" />
            <div class="setting-hint">
              只有前面挂了 Nginx 反向代理时才打开。直接对外时必须关闭，
              否则任何人都能伪造来源 IP 绕过上面的限制。
            </div>
          </div>
        </div>
      </section>

      <section class="setting-block">
        <h3>GitHub 镜像池</h3>

        <div v-for="(mirror, index) in form.mirrors" :key="mirror" class="mirror-item">
          <span class="mirror-url">{{ mirror }}</span>

          <el-tag
            v-if="testResults[mirror]"
            size="small"
            :type="resultType(testResults[mirror])"
            class="mirror-result"
          >
            {{ resultText(testResults[mirror]) }}
          </el-tag>

          <el-button
            size="small"
            :loading="testing[mirror]"
            @click="testMirror(mirror)"
          >
            测试
          </el-button>
          <el-button size="small" type="danger" text @click="removeMirror(index)">
            删除
          </el-button>
        </div>

        <div class="mirror-item">
          <el-input
            v-model="newMirror"
            placeholder="https://gh-proxy.com/"
            @keyup.enter="addMirror"
          />
          <el-button @click="addMirror">添加</el-button>
        </div>

        <div class="setting-hint">
          加速站是前缀式：最终地址 = 镜像地址 + 原始 GitHub 地址。
          只有 github.com 的链接会走这里，其它站点一律直连。
        </div>
      </section>

      <section class="setting-block">
        <h3>下载</h3>

        <div class="setting-row">
          <div class="setting-label">每任务线程数</div>
          <div class="setting-control">
            <el-input-number v-model="form.threads" :min="1" :max="32" />
          </div>
        </div>

        <div class="setting-row">
          <div class="setting-label">分块大小上限 (MB)</div>
          <div class="setting-control">
            <el-input-number v-model="form.block_mb" :min="1" :max="64" />
          </div>
        </div>

        <div class="setting-row">
          <div class="setting-label">并发下载数</div>
          <div class="setting-control">
            <div style="display: flex; gap: 24px; flex-wrap: wrap">
              <span>
                HTTP：<el-input-number v-model="form.max_tasks_http" :min="1" :max="16" />
              </span>
              <span>
                BT：<el-input-number v-model="form.max_tasks_bt" :min="1" :max="16" />
              </span>
              <span>
                网盘：<el-input-number v-model="form.max_tasks_cloud" :min="1" :max="8" />
              </span>
            </div>
            <div class="setting-hint">
              三边分开算。BT 任务动辄跑几小时，和 HTTP 共用槽会把小任务饿死；
              网盘并发拉满是风控高危动作，默认给 2 个槽。
              超出的任务排队；暂停的任务立刻释放槽位。
            </div>
          </div>
        </div>

        <div class="setting-row">
          <div class="setting-label">网盘任务线程数</div>
          <div class="setting-control">
            <el-input-number v-model="form.cloud_threads" :min="1" :max="4" />
            <div class="setting-hint">
              上限 4。网盘直链多连接容易被判定异常，默认 2 就够。
            </div>
          </div>
        </div>

        <div class="setting-row">
          <div class="setting-label">单块重试次数</div>
          <div class="setting-control">
            <el-input-number v-model="form.retries" :min="1" :max="10" />
          </div>
        </div>

        <div class="setting-row">
          <div class="setting-label">下载目录</div>
          <div class="setting-control">
            <el-input v-model="form.download_dir" />
            <div class="setting-hint">任务只能存在这个目录之内。</div>
          </div>
        </div>
      </section>

      <section class="setting-block">
        <h3>BT</h3>

        <div class="setting-row">
          <div class="setting-label">监听端口</div>
          <div class="setting-control">
            <el-input-number v-model="form.bt_port" :min="1" :max="65535" />
            <div class="setting-hint">
              局域网里如果没有做端口映射，只能主动连出去，peer 会少一些。
              本程序不做 UPnP 打洞。
            </div>
          </div>
        </div>

        <div class="setting-row">
          <div class="setting-label">DHT / PEX</div>
          <div class="setting-control">
            <el-switch v-model="form.bt_dht" />
            <div class="setting-hint">
              不开 DHT 就只能靠 tracker 找 peer，tracker 挂了的种子会完全没速度。
              私有种子会被 libtorrent 自动排除在 DHT 之外，这里不用额外设置。
            </div>
          </div>
        </div>

        <div class="setting-row">
          <div class="setting-label">DHT 引导节点</div>
          <div class="setting-control">
            <el-input
              v-model="form.bt_dht_nodes"
              placeholder="留空用内置（国外节点）；可填 host:port，逗号分隔"
            />
            <div class="setting-hint">
              DHT 网络没有中心服务器，新客户端要靠几个「引路节点」才能进入。
              内置节点都在国外，国内网络常连不上，那时 DHT 会一直空转。
            </div>
          </div>
        </div>

        <div class="setting-row">
          <div class="setting-label">上传限速 (KB/s)</div>
          <div class="setting-control">
            <el-input-number v-model="form.bt_upload_limit_kb" :min="0" :max="102400" />
            <div class="setting-hint">
              BT 协议必须上传才换得到下载，即使设成不做种，下载过程中也在上传。
              不给上限可能把上行打满，局域网里其它设备会卡。
            </div>
          </div>
        </div>

        <div class="setting-row">
          <div class="setting-label">连接数上限</div>
          <div class="setting-control">
            <el-input-number v-model="form.bt_connections_limit" :min="10" :max="2000" />
          </div>
        </div>

        <div class="setting-row">
          <div class="setting-label">完成后继续做种</div>
          <div class="setting-control">
            <el-switch v-model="form.bt_seed_after_finish" />
            <div class="setting-hint">
              关闭（默认）时，下载完就把种子从引擎里摘掉，停止继续上传。
            </div>
          </div>
        </div>

        <div class="setting-row">
          <div class="setting-label">默认 tracker</div>
          <div class="setting-control">
            <el-input
              v-model="form.bt_trackers"
              type="textarea"
              :rows="3"
              placeholder="udp://tracker.example.org:1337/announce，逗号分隔"
            />
            <div class="setting-hint">
              磁力链接里常有「没有 tracker」的裸链（只有 xt/dn/xl），
              这时只能靠 DHT 找 peer。这里补一批公共 tracker 能明显提高成功率。
              种子自带 tracker 时不会被覆盖。
            </div>
          </div>
        </div>

        <div class="setting-row">
          <div class="setting-label">元数据超时 (秒)</div>
          <div class="setting-control">
            <el-input-number v-model="form.bt_metadata_timeout" :min="60" :max="86400" />
            <div class="setting-hint">
              磁力链接只给了 info_hash，要连上 peer 才能拿到种子内容。
              冷门种子做种的人可能很久才上线，等太短会误判成失败。
            </div>
          </div>
        </div>
      </section>

      <section class="setting-block">
        <h3>邮件提醒</h3>

        <div class="setting-row">
          <div class="setting-label">启用</div>
          <div class="setting-control">
            <el-switch v-model="form.mail_enabled" />
            <div class="setting-hint">
              任务完成或失败时给你发一封邮件。下载速度不受影响 —— 发信在后台线程做。
            </div>
          </div>
        </div>

        <template v-if="form.mail_enabled">
          <div class="setting-row">
            <div class="setting-label">SMTP 服务器</div>
            <div class="setting-control">
              <div class="mail-inline">
                <el-input v-model="form.mail_host" placeholder="smtp.qq.com" style="flex: 1" />
                <el-input-number v-model="form.mail_port" :min="1" :max="65535"
                                 :controls="false" style="width: 96px" />
                <el-select v-model="form.mail_security" style="width: 132px">
                  <el-option label="SSL（465）" value="ssl" />
                  <el-option label="STARTTLS（587）" value="starttls" />
                  <el-option label="不加密（内网）" value="none" />
                </el-select>
              </div>
              <div class="setting-hint">
                QQ 邮箱 smtp.qq.com:465、163 邮箱 smtp.163.com:465、
                Gmail smtp.gmail.com:587（STARTTLS）。
              </div>
            </div>
          </div>

          <div class="setting-row">
            <div class="setting-label">发件账号</div>
            <div class="setting-control">
              <el-input v-model="form.mail_username" placeholder="you@qq.com" />
              <div class="setting-hint">登录 SMTP 用的邮箱地址。</div>
            </div>
          </div>

          <div class="setting-row">
            <div class="setting-label">授权码</div>
            <div class="setting-control">
              <el-input
                v-model="form.mail_password"
                type="password"
                show-password
                :placeholder="form.mail_password_set ? '已设置（留空或保持 ******** 表示不修改）' : '邮箱的 SMTP 授权码，不是登录密码'"
              />
              <div class="setting-hint">
                QQ/163 都要先在邮箱设置里开启 SMTP 服务，然后生成「授权码」填这里。
              </div>
            </div>
          </div>

          <div class="setting-row">
            <div class="setting-label">发件人显示</div>
            <div class="setting-control">
              <el-input v-model="form.mail_from" placeholder="留空则用发件账号" />
            </div>
          </div>

          <div class="setting-row">
            <div class="setting-label">收件人</div>
            <div class="setting-control">
              <el-input v-model="form.mail_to" placeholder="me@example.com，多个用逗号分隔" />
              <div class="setting-hint">可以填多个，用逗号隔开。</div>
            </div>
          </div>

          <div class="setting-row">
            <div class="setting-label">什么时候发</div>
            <div class="setting-control">
              <el-checkbox v-model="form.mail_on_complete">任务完成</el-checkbox>
              <el-checkbox v-model="form.mail_on_fail">任务失败（重试用尽）</el-checkbox>
            </div>
          </div>

          <div class="setting-row">
            <div class="setting-label">合并窗口</div>
            <div class="setting-control">
              <el-input-number v-model="form.mail_batch_window" :min="1" :max="3600"
                               :controls="false" style="width: 96px" />
              <span class="setting-hint" style="margin-left: 8px">秒</span>
              <div class="setting-hint">
                这么多秒内结束的任务会合并成一封邮件，避免批量下载刷屏。
              </div>
            </div>
          </div>

          <div class="setting-row">
            <div class="setting-label">测试</div>
            <div class="setting-control">
              <el-button :loading="mailTesting" @click="testMail">发送测试邮件</el-button>
              <div v-if="form.mail_last_result?.at" class="setting-hint">
                <template v-if="form.mail_last_result.ok">
                  ✓ {{ form.mail_last_result.at }} 发送成功（发给
                  {{ form.mail_last_result.to }}）
                </template>
                <template v-else>
                  ✗ {{ form.mail_last_result.at }} 发送失败：
                  {{ form.mail_last_result.error }}
                </template>
              </div>
            </div>
          </div>
        </template>
      </section>

      <section class="setting-block">
        <h3>外观</h3>

        <div class="setting-row">
          <div class="setting-label">配色</div>
          <div class="setting-control">
            <div class="color-grid">
              <button
                v-for="item in COLOR_THEMES"
                :key="item.id"
                class="color-swatch"
                :class="{ active: form.theme_color === item.id }"
                :title="`${item.name} ${item.hex}`"
                @click="pickColor(item.id)"
              >
                <span class="color-block" :style="{ background: item.hex }">
                  <span v-if="item.id === 'default'" class="color-default">默认</span>
                </span>
                <span class="color-name">{{ item.name }}</span>
                <span class="color-en">{{ item.en }}</span>
              </button>
            </div>
            <div class="setting-hint">
              只换配色，布局不动。点一下就生效并保存。
            </div>
          </div>
        </div>

        <div class="setting-row">
          <div class="setting-label">面板背景图</div>
          <div class="setting-control">
            <div v-if="form.theme_background" class="bg-current">
              <img :src="form.theme_background" alt="当前背景" class="bg-thumb" />
              <span>正在使用这张图片</span>
              <el-button size="small" @click="clearBackground">恢复默认</el-button>
            </div>
            <div v-else class="setting-hint">
              当前使用内置壁纸。上传自己的图片可以替换它。
            </div>

            <div class="bg-upload-row">
              <el-button type="primary" :loading="uploading" @click="fileInput?.click()">
                上传图片
              </el-button>
              <span class="setting-hint" style="margin: 0">
                PNG / JPEG / WebP，单张不超过 5MB
              </span>
              <input
                ref="fileInput"
                type="file"
                :accept="UPLOAD_ACCEPT"
                style="display: none"
                @change="onPickFile"
              />
            </div>

            <div v-if="themeImages.length" class="theme-grid">
              <div
                v-for="image in themeImages"
                :key="image.name"
                class="theme-item"
                :class="{ active: form.theme_background === image.url }"
              >
                <img :src="image.url" :alt="image.name" />
                <div class="theme-item-bar">
                  <el-button size="small" text @click="useAsBackground(image.url)">
                    设为背景
                  </el-button>
                  <el-button size="small" text type="danger" @click="removeImage(image)">
                    删除
                  </el-button>
                </div>
                <span class="theme-item-size">{{ formatSize(image.size) }}</span>
              </div>
            </div>
            <div v-else class="setting-hint">还没有上传过图片。</div>
          </div>
        </div>
      </section>

      <section class="setting-block">
        <h3>B 站下载</h3>

        <div class="setting-row">
          <div class="setting-label">账号</div>
          <div class="setting-control">
            <div v-if="bili.loggedIn" class="bili-account">
              <img
                v-if="bili.user?.face"
                class="bili-avatar"
                :src="bili.user.face"
                referrerpolicy="no-referrer"
                alt=""
              />
              <div class="bili-account-info">
                <div class="bili-account-name">
                  {{ bili.user?.name || '已登录' }}
                  <span v-if="bili.user?.vip" class="bili-vip">大会员</span>
                </div>
                <div class="setting-hint">登录后能拿到更高画质；Cookie 只存在本机数据库里。</div>
              </div>
              <span class="spacer" />
              <el-button size="small" @click="logoutBili">退出登录</el-button>
            </div>

            <div v-else class="bili-account">
              <div class="bili-account-info">
                <div class="bili-account-name">未登录</div>
                <div class="setting-hint">
                  未登录最高 480P。扫码登录后在手机上确认即可，不需要密码。
                </div>
              </div>
              <span class="spacer" />
              <el-button type="primary" @click="goBiliLogin">扫码登录</el-button>
            </div>
          </div>
        </div>

        <div class="setting-row">
          <div class="setting-label">默认画质</div>
          <div class="setting-control">
            <el-select v-model="form.bili_qn" style="width: 220px" @change="saveBiliQn">
              <el-option label="自动（登录后最高档）" :value="0" />
              <el-option label="480P" :value="32" />
              <el-option label="720P" :value="64" />
              <el-option label="1080P" :value="80" />
              <el-option label="1080P+" :value="112" />
              <el-option label="1080P 60帧" :value="116" />
              <el-option label="4K" :value="120" />
              <el-option label="8K" :value="127" />
            </el-select>
            <div class="setting-hint">
              没有对应权限的档位选了也拿不到，服务端会降到你有权限的最高档。
            </div>
          </div>
        </div>
      </section>

      <section class="setting-block">
        <h3>账号</h3>

        <div class="setting-row">
          <div class="setting-label">修改密码</div>
          <div class="setting-control">
            <el-input
              v-model="oldPassword"
              type="password"
              show-password
              placeholder="当前密码"
              style="margin-bottom: 8px"
            />
            <el-input
              v-model="newPassword"
              type="password"
              show-password
              placeholder="新密码（至少 8 位）"
              style="margin-bottom: 8px"
            />
            <el-input
              v-model="confirmPassword"
              type="password"
              show-password
              placeholder="再输一次新密码"
              style="margin-bottom: 8px"
            />
            <el-button :loading="changingPassword" @click="changePassword">
              修改密码
            </el-button>
            <div class="setting-hint">改完所有设备都会退登录。</div>
          </div>
        </div>
      </section>
    </template>
  </div>
</template>
