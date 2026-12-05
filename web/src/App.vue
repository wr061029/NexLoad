<script setup lang="ts">
import { computed, onMounted, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { SwitchButton } from '@element-plus/icons-vue'

import { api } from './api'
import defaultWallpaper from './assets/wallpaper.jpg'
import appIcon from './assets/app-icon.png'
import NavIcon from './components/NavIcon.vue'
import { resetAuthCache } from './router'
import { state } from './store'
import { loadTheme, resetTheme, theme } from './theme'
import { connectProgress, disconnectProgress } from './ws'

const route = useRoute()
const router = useRouter()

const showChrome = computed(
  () => route.name !== 'login' && route.name !== 'bili-login',
)

// 顶栏左侧显示当前页面名。原来的全局搜索框只在任务页有用，
// 放在每页顶上纯占地方，已经挪到任务页的工具栏里。
const TITLES: Record<string, string> = {
  dashboard: '总览',
  tasks: '下载任务',
  bili: 'B 站视频下载',
  files: '文件管理',
  cloud: '网盘下载',
  settings: '设置',
}
const currentTitle = computed(() => TITLES[String(route.name)] || '')

// 用户设了自定义背景就用自己的，否则用内置壁纸
const backgroundUrl = computed(() => theme.background || defaultWallpaper)
const bgStyle = computed(() => ({ backgroundImage: `url("${backgroundUrl.value}")` }))

watch(
  () => route.name,
  (name) => {
    if (!name || name === 'login') return
    // 顶栏的连接状态要反映真实情况，所以连 WebSocket 是全局的事，
    // 不能只在任务页里做 —— 否则停在总览页时永远显示"连接中断"。
    connectProgress()
    if (!theme.loaded) loadTheme()
  },
)

onMounted(() => {
  if (route.name && route.name !== 'login') {
    connectProgress()
    loadTheme()
  }
})

async function logout() {
  try {
    await api.logout()
  } catch {
    /* 已经失效就算了 */
  }
  disconnectProgress()
  state.tasks = []
  resetTheme()
  resetAuthCache()
  router.push({ name: 'login' })
}
</script>

<template>
  <div class="shell" :class="{ bare: !showChrome, 'custom-bg': !!theme.background }">
    <div class="bg-layer" :style="bgStyle" />
    <div class="bg-glass" />

    <aside v-if="showChrome" class="sidebar">
      <div class="brand">
        <img class="brand-mark" :src="appIcon" alt="" aria-hidden="true" />
        <span>NexLoad</span>
      </div>

      <nav class="nav-list">
        <router-link to="/" class="nav-item">
          <NavIcon class="nav-icon-svg" name="overview" />
          <span class="nav-text">总览</span>
        </router-link>
        <router-link to="/tasks" class="nav-item">
          <NavIcon class="nav-icon-svg" name="tasks" />
          <span class="nav-text">下载任务</span>
        </router-link>
        <router-link to="/files" class="nav-item">
          <NavIcon class="nav-icon-svg" name="files" />
          <span class="nav-text">文件管理</span>
        </router-link>
        <router-link to="/remote" class="nav-item">
          <NavIcon class="nav-icon-svg" name="remote" />
          <span class="nav-text">FTP / SFTP</span>
        </router-link>
        <router-link to="/cloud" class="nav-item">
          <NavIcon class="nav-icon-svg" name="cloud" />
          <span class="nav-text">网盘下载</span>
        </router-link>
        <router-link to="/bili" class="nav-item">
          <NavIcon class="nav-icon-svg" name="bili" />
          <span class="nav-text">B 站视频下载</span>
        </router-link>
        <router-link to="/settings" class="nav-item">
          <NavIcon class="nav-icon-svg" name="settings" />
          <span class="nav-text">设置</span>
        </router-link>
      </nav>

      <div class="sidebar-footer">
        <div>NexLoad v0.1.0</div>
        <div>局域网下载管理器</div>
      </div>
    </aside>

    <div class="main-area">
      <header v-if="showChrome" class="topbar">
        <span class="topbar-title">{{ currentTitle }}</span>

        <div class="top-actions">
          <span class="conn" :class="{ on: state.connected }">
            {{ state.connected ? '实时连接' : '连接中断' }}
          </span>
          <el-button text :icon="SwitchButton" @click="logout">退出</el-button>
        </div>
      </header>

      <main class="main">
        <router-view v-slot="{ Component }">
          <transition name="page" mode="out-in">
            <component :is="Component" />
          </transition>
        </router-view>
      </main>
    </div>
  </div>
</template>
