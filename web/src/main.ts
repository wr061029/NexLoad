import { createApp } from 'vue'
import ElementPlus from 'element-plus'
import zhCn from 'element-plus/es/locale/lang/zh-cn'
import 'element-plus/dist/index.css'
import 'element-plus/theme-chalk/dark/css-vars.css'

import App from './App.vue'
import { router } from './router'
import './style.css'

// 全局固定深色：这个产品只有一套深色仪表盘主题，不做明暗切换
document.documentElement.classList.add('dark')

const app = createApp(App).use(router).use(ElementPlus, { locale: zhCn })

/**
 * 等路由就绪再挂载（否则会先闪一下"有侧边栏没内容"的空壳）。
 *
 * 但不能无限等：守卫里的鉴权请求如果挂住，isReady 永远不完成，
 * 用户就卡在启动屏上。这里再加一道兜底 —— 最迟 5 秒强行挂载。
 */
let mounted = false

function mount() {
  if (mounted) return
  mounted = true
  const boot = document.getElementById('boot')
  if (boot) boot.remove()
  app.mount('#app')
}

router.isReady().then(mount).catch(mount)
setTimeout(mount, 5000)
