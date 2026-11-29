import { reactive } from 'vue'
import type { TaskItem } from './types'

/**
 * 极简全局状态。
 * 没有上 Pinia —— 这个应用只有「任务列表 + 连接状态」两样东西要共享，
 * 一个 reactive 对象足够，省下一层概念。
 */
export const state = reactive({
  tasks: [] as TaskItem[],
  connected: false,
  loaded: false,
  /** 顶栏搜索框，任务页直接用它过滤 */
  search: '',
})

export function replaceTasks(items: TaskItem[]) {
  state.tasks = items
  state.loaded = true
}

/** WebSocket 只推「进度摘要」，用它覆盖同 id 的字段，保留详情里的其他信息 */
export function applyProgress(
  items: Array<{
    id: number
    name?: string
    status: string
    phase?: string
    downloaded: number
    total_size: number
    speed: number
    error: string
  }>,
) {
  const byId = new Map(state.tasks.map((t) => [t.id, t]))

  for (const item of items) {
    const existing = byId.get(item.id)
    if (existing) {
      existing.status = item.status
      existing.phase = item.phase ?? item.status
      existing.downloaded = item.downloaded
      existing.total_size = item.total_size
      existing.speed = item.speed
      existing.error = item.error
      if (item.name) existing.name = item.name
    } else {
      // WS 里出现了本地还没有的任务（比如另一个标签页新增的），补一个最小记录
      const minimal = {
        id: item.id,
        name: item.name || '',
        protocol: 'http',
        source_url: '',
        source_name: '',
        status: item.status,
        phase: item.phase ?? item.status,
        priority: 50,
        save_path: '',
        total_size: item.total_size,
        downloaded: item.downloaded,
        speed: item.speed,
        threads: 0,
        retry_count: 0,
        max_retries: 0,
        error: item.error,
        created_at: null,
        updated_at: null,
        completed_at: null,
      } as TaskItem
      state.tasks.push(minimal)
      byId.set(item.id, minimal)
    }
  }
}

export function removeTask(id: number) {
  state.tasks = state.tasks.filter((t) => t.id !== id)
}
