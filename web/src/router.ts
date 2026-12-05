import { createRouter, createWebHistory } from 'vue-router'
import { api } from './api'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    {
      path: '/login',
      name: 'login',
      component: () => import('./views/LoginView.vue'),
      meta: { public: true },
    },
    {
      path: '/',
      name: 'dashboard',
      component: () => import('./views/DashboardView.vue'),
    },
    { path: '/tasks', name: 'tasks', component: () => import('./views/TasksView.vue') },
    { path: '/bili', name: 'bili', component: () => import('./views/BiliView.vue') },
    {
      path: '/bili/login',
      name: 'bili-login',
      component: () => import('./views/BiliLoginView.vue'),
    },
    { path: '/files', name: 'files', component: () => import('./views/FilesView.vue') },
    { path: '/cloud', name: 'cloud', component: () => import('./views/CloudView.vue') },
    { path: '/remote', name: 'remote', component: () => import('./views/RemoteView.vue') },
    { path: '/settings', name: 'settings', component: () => import('./views/SettingsView.vue') },
    { path: '/:pathMatch(.*)*', redirect: '/' },
  ],
})

/**
 * 路由守卫：除登录页外，先确认「我登录了吗」。
 *
 * 以前每次点导航都要往后端问一次，实测本机就要 90~120ms，点一下页面先卡
 * 一百多毫秒才轮到加载数据 —— 这是"点一下要等几秒"里最冤枉的一段。
 *
 * 现在把结果缓存 60 秒：登录态在后端，60 秒的误差换来每次切页零等待。
 * 真过期了也不怕 —— 任何接口返回 401 时都会调 resetAuthCache() 并跳回登录页。
 *
 * 必须有超时：这个请求一旦挂住（网络半死、代理吞包……），首屏导航就永远
 * 不完成，用户看到的是"卡在启动屏"，而且控制台一条错误都没有。
 */
const STATUS_TIMEOUT = 4000
const AUTH_TTL = 60_000

let authCache: { ok: boolean; at: number } | null = null

/** 登出、或任一接口报 401 时调用，让下一次导航重新问后端。 */
export function resetAuthCache() {
  authCache = null
}

function withTimeout<T>(promise: Promise<T>, ms: number): Promise<T> {
  return Promise.race([
    promise,
    new Promise<T>((_, reject) => {
      setTimeout(() => reject(new Error('timeout')), ms)
    }),
  ])
}

async function ensureAuthenticated(): Promise<boolean> {
  if (authCache && Date.now() - authCache.at < AUTH_TTL) {
    return authCache.ok
  }
  const status = await withTimeout(api.status(), STATUS_TIMEOUT)
  authCache = { ok: status.authenticated, at: Date.now() }
  return status.authenticated
}

// 任何接口报 401 都把缓存作废：这样"会话被踢掉"能立刻在下次导航被发现，
// 又不用每次切页都往后端问一次。
if (typeof window !== 'undefined') {
  window.addEventListener('nexload:unauthorized', resetAuthCache)
}

router.beforeEach(async (to) => {
  if (to.meta.public === true) return true

  try {
    if (!(await ensureAuthenticated())) {
      return { name: 'login', query: { next: to.fullPath } }
    }
  } catch {
    return { name: 'login' }
  }

  return true
})

export { router }
