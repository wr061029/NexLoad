<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import QRCode from 'qrcode'

import { api } from '../api'
import { notifyBiliLoginChanged } from '../bilisync'
import type { BiliUser } from '../types'

const router = useRouter()

type Status = 'loading' | 'pending' | 'scanned' | 'success' | 'expired' | 'error'

const status = ref<Status>('loading')
const message = ref('')
const qrImage = ref('')
const user = ref<BiliUser | null>(null)

let timer: number | null = null
let redirectTimer: number | null = null

const POLL_INTERVAL = 1500

onMounted(start)
onBeforeUnmount(stopTimers)

function stopTimers() {
  if (timer !== null) {
    window.clearInterval(timer)
    timer = null
  }
  if (redirectTimer !== null) {
    window.clearTimeout(redirectTimer)
    redirectTimer = null
  }
}

async function start() {
  stopTimers()
  status.value = 'loading'
  message.value = ''
  qrImage.value = ''
  user.value = null

  try {
    const data = await api.biliLoginQr()
    qrImage.value = await QRCode.toDataURL(data.url, {
      width: 300,
      margin: 1,
      errorCorrectionLevel: 'M',
      color: { dark: '#0b1524', light: '#ffffff' },
    })
    status.value = 'pending'
    poll(data.key)
  } catch (e) {
    status.value = 'error'
    message.value = e instanceof Error ? e.message : '生成二维码失败'
  }
}

function poll(key: string) {
  timer = window.setInterval(async () => {
    try {
      const result = await api.biliLoginPoll(key)

      if (result.status === 'pending') return

      if (result.status === 'scanned') {
        // 扫过之后这张码就没用了：立刻撤掉，避免用户再扫一次
        status.value = 'scanned'
        qrImage.value = ''
        return
      }

      if (result.status === 'success') {
        status.value = 'success'
        qrImage.value = ''
        user.value = result.user || null
        // 别的标签页 / 窗口里的设置页不会自己去问后端，得主动通知一声
        notifyBiliLoginChanged()
        stopTimers()
        redirectTimer = window.setTimeout(() => {
          router.replace({ name: 'settings' })
        }, 1600)
        return
      }

      if (result.status === 'expired') {
        status.value = 'expired'
        qrImage.value = ''
        stopTimers()
        return
      }

      status.value = 'error'
      message.value = result.message || '登录失败，请重试'
      qrImage.value = ''
      stopTimers()
    } catch {
      // 网络抖一下就跳过这次，下一轮继续问；二维码本身有有效期，
      // 过期后后端会明确回 expired，不需要前端自己倒计时。
    }
  }, POLL_INTERVAL)
}

function back() {
  router.replace({ name: 'settings' })
}
</script>

<template>
  <div class="bili-login-page">
    <div class="bili-login-card">
      <div class="bili-login-head">
        <span class="bili-login-title">扫码登录 B 站</span>
        <el-button text @click="back">返回设置</el-button>
      </div>

      <div class="bili-qr-wrap">
        <img v-if="qrImage" class="bili-qr" :src="qrImage" alt="B 站登录二维码" />

        <div v-else-if="status === 'loading'" class="bili-qr-placeholder">正在生成二维码…</div>
        <div v-else-if="status === 'scanned'" class="bili-qr-placeholder bili-qr-good">
          <span class="bili-qr-tick">✓</span>
        </div>
        <div v-else-if="status === 'success'" class="bili-qr-placeholder bili-qr-good">
          <span class="bili-qr-tick">✓</span>
        </div>
        <div v-else class="bili-qr-placeholder">二维码已失效</div>
      </div>

      <div class="bili-login-status">
        <template v-if="status === 'pending'">请用 B 站手机客户端扫码</template>
        <template v-else-if="status === 'scanned'">已扫码，请在手机上确认登录</template>
        <template v-else-if="status === 'success'">
          登录成功{{ user?.name ? `：${user.name}` : '' }}，正在返回设置…
        </template>
        <template v-else-if="status === 'expired'">二维码已过期，请刷新</template>
        <template v-else-if="status === 'error'">{{ message || '登录失败，请重试' }}</template>
        <template v-else>正在生成二维码…</template>
      </div>

      <el-button
        v-if="status === 'expired' || status === 'error'"
        type="primary"
        @click="start"
      >
        刷新二维码
      </el-button>

      <div class="bili-login-hint">
        登录凭据（SESSDATA 等）只存本机数据库，用来提高下载画质，不会发给第三方。
      </div>
    </div>
  </div>
</template>

<style scoped>
.bili-login-page {
  min-height: 100vh;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 32px 16px;
}

.bili-login-card {
  width: min(420px, 92vw);
  padding: 22px 24px 20px;
  border-radius: 16px;
  background: rgba(16, 26, 42, 0.92);
  border: 1px solid rgba(120, 160, 220, 0.16);
  box-shadow: 0 24px 60px rgba(0, 0, 0, 0.45);
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 16px;
}

.bili-login-head {
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.bili-login-title {
  font-size: 17px;
  font-weight: 600;
  color: var(--text);
}

.bili-qr-wrap {
  width: 236px;
  height: 236px;
  border-radius: 12px;
  background: #fff;
  display: flex;
  align-items: center;
  justify-content: center;
  overflow: hidden;
}

.bili-qr {
  width: 100%;
  height: 100%;
  display: block;
}

.bili-qr-placeholder {
  color: #5f7391;
  font-size: 13px;
  text-align: center;
  padding: 0 16px;
  line-height: 1.6;
}

.bili-qr-good {
  background: rgba(16, 26, 42, 0.95);
}

.bili-qr-tick {
  font-size: 52px;
  color: #34c38f;
}

.bili-login-status {
  min-height: 22px;
  font-size: 14px;
  color: var(--text);
  text-align: center;
}

.bili-login-hint {
  font-size: 11.5px;
  line-height: 1.6;
  color: var(--text-faint);
  text-align: center;
}
</style>