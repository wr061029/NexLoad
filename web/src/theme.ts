import { reactive } from 'vue'

import { api } from './api'

/**
 * 外观状态。
 *
 * 只放"全局都要知道"的东西：当前背景图地址。
 * 单独一个 reactive 对象而不是塞进 store.ts，是因为任务列表和外观
 * 互不相关，混在一起以后会越来越难拆。
 */
export const theme = reactive({
  background: '',
  loaded: false,
})

export async function loadTheme(): Promise<void> {
  try {
    const settings = await api.getSettings()
    theme.background = settings.theme_background || ''
  } catch {
    // 未登录或后端不可用：保持无背景，不影响页面渲染
  } finally {
    theme.loaded = true
  }
}

export function setBackground(url: string): void {
  theme.background = url || ''
}

export function resetTheme(): void {
  theme.background = ''
  theme.loaded = false
}
