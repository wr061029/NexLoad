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
    { path: '/files', name: 'files', component: () => import('./views/FilesView.vue') },
    { path: '/settings', name: 'settings', component: () => import('./views/SettingsView.vue') },
    { path: '/:pathMatch(.*)*', redirect: '/' },
  ],
})

/**
 * 路由守卫：除登录页外，先问一次后端「我登录了吗」。
 * 不做本地 token 缓存 —— 会话在后端，前端存一份只会两边不一致。
 *
 * 必须有超时：这个请求一旦挂住（网络半死、代理吞包……），
 * 首屏导航就永远不完成，用户看到的是"卡在启动屏"，而且控制台一条错误都没有。
 * 挂住就当失败处理，退回登录页，总比白屏强。
 */
const STATUS_TIMEOUT = 4000

function withTimeout<T>(promise: Promise<T>, ms: number): Promise<T> {
  return Promise.race([
    promise,
    new Promise<T>((_, reject) => {
      setTimeout(() => reject(new Error('timeout')), ms)
    }),
  ])
}

router.beforeEach(async (to) => {
  if (to.meta.public === true) return true

  try {
    const status = await withTimeout(api.status(), STATUS_TIMEOUT)
    if (!status.authenticated) {
      return { name: 'login', query: { next: to.fullPath } }
    }
  } catch {
    return { name: 'login' }
  }

  return true
})

export { router }
