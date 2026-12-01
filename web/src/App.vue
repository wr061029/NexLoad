<script setup lang="ts">
import { computed, onMounted, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { SwitchButton } from '@element-plus/icons-vue'

import { api } from './api'
import defaultWallpaper from './assets/wallpaper.jpg'
import navCloud from './assets/icons/nav-cloud.png'
import navFiles from './assets/icons/nav-files.png'
import navOverview from './assets/icons/nav-overview.png'
import navRemote from './assets/icons/nav-remote.png'
import navSettings from './assets/icons/nav-settings.png'
import navTasks from './assets/icons/nav-tasks.png'
import { resetAuthCache } from './router'
import { state } from './store'
import { loadTheme, resetTheme, theme } from './theme'
import { connectProgress, disconnectProgress } from './ws'

// 导航图标：规范化过的 96x96 透明线稿（见 scripts/normalize_icons.py）
const navIcons = {
  overview: navOverview,
  tasks: navTasks,
  files: navFiles,
  remote: navRemote,
  cloud: navCloud,
  settings: navSettings,
}

const route = useRoute()
const router = useRouter()

const showChrome = computed(() => route.name !== 'login')

// 顶栏左侧显示当前页面名。原来的全局搜索框只在任务页有用，
// 放在每页顶上纯占地方，已经挪到任务页的工具栏里。
const TITLES: Record<string, string> = {
  dashboard: '总览',
  tasks: '下载任务',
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
  <div class="shell" :class="{ bare: !showChrome }">
    <div class="bg-layer" :style="bgStyle" />
    <div class="bg-glass" />

    <aside v-if="showChrome" class="sidebar">
      <div class="brand">
        <span class="brand-mark">ϟ</span>
        <span>NexLoad</span>
      </div>

      <nav class="nav-list">
        <router-link to="/" class="nav-item">
          <img class="nav-icon-img" :src="navIcons.overview" alt="" aria-hidden="true" />
          <span class="nav-text">总览</span>
        </router-link>
        <router-link to="/tasks" class="nav-item">
          <img class="nav-icon-img" :src="navIcons.tasks" alt="" aria-hidden="true" />
          <span class="nav-text">下载任务</span>
        </router-link>
        <router-link to="/files" class="nav-item">
          <img class="nav-icon-img" :src="navIcons.files" alt="" aria-hidden="true" />
          <span class="nav-text">文件管理</span>
        </router-link>
        <router-link to="/remote" class="nav-item">
          <img class="nav-icon-img" :src="navIcons.remote" alt="" aria-hidden="true" />
          <span class="nav-text">FTP / SFTP</span>
        </router-link>
        <router-link to="/cloud" class="nav-item">
          <img class="nav-icon-img" :src="navIcons.cloud" alt="" aria-hidden="true" />
          <span class="nav-text">网盘下载</span>
        </router-link>
        <router-link to="/settings" class="nav-item">
          <img class="nav-icon-img" :src="navIcons.settings" alt="" aria-hidden="true" />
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
