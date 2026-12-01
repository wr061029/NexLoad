<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, ApiError } from '../api'
import { state } from '../store'
import { connectProgress } from '../ws'
import appIcon from '../assets/app-icon.png'

const route = useRoute()
const router = useRouter()

const password = ref('')
const loading = ref(false)
const error = ref('')
const passwordSet = ref(true)

onMounted(async () => {
  try {
    const status = await api.status()
    passwordSet.value = status.password_set
    if (status.authenticated) {
      await enter()
    }
  } catch {
    /* 拿不到状态就先停在登录页 */
  }
})

function nextTarget(): string {
  const next = route.query.next
  return typeof next === 'string' && next.startsWith('/') ? next : '/tasks'
}

async function enter() {
  const { items } = await api.listTasks()
  state.tasks = items
  connectProgress()
  router.replace(nextTarget())
}

async function submit() {
  if (!password.value || loading.value) return
  loading.value = true
  error.value = ''
  try {
    await api.login(password.value)
    await enter()
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : '登录失败'
    password.value = ''
  } finally {
    loading.value = false
  }
}
</script>

<template>
  <div class="login-wrap">
    <div class="login-card">
      <div class="login-brand">
        <img class="brand-mark" :src="appIcon" alt="" aria-hidden="true" />
        <div>
          <h1>NexLoad</h1>
          <p>输入访问密码</p>
        </div>
      </div>

      <el-alert
        v-if="!passwordSet"
        type="warning"
        :closable="false"
        show-icon
        title="服务端还没有设置密码"
        description="请查看服务启动日志里的初始密码，或设置 NEXLOAD_PASSWORD 环境变量后重启。"
        style="margin-bottom: 16px"
      />

      <el-input
        v-model="password"
        type="password"
        size="large"
        placeholder="密码"
        show-password
        :disabled="loading"
        @keyup.enter="submit"
      />

      <el-alert
        v-if="error"
        type="error"
        :closable="false"
        :title="error"
        style="margin-top: 12px"
      />

      <el-button
        type="primary"
        size="large"
        style="width: 100%; margin-top: 16px"
        :loading="loading"
        @click="submit"
      >
        进入
      </el-button>
    </div>
  </div>
</template>
