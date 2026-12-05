import type { TaskItem } from './types'

/**
 * 任务在界面上的呈现规则。
 *
 * 状态文案、进度百分比、状态点颜色这些规则必须只有一份 —— 之前
 * "探测中" 的判定在前后端各写了一次，结果 BT 任务一直显示成探测中。
 * 现在总览页和任务页共用这里（任务页还留着自己的一份，下一轮合并）。
 */

export const ACTIVE_STATUSES = [
  'queued',
  'downloading',
  'paused',
  'verifying',
  'seeding',
]

export const STATUS_TEXT: Record<string, string> = {
  queued: '等待中',
  downloading: '下载中',
  paused: '已暂停',
  verifying: '校验中',
  seeding: '做种中',
  completed: '已完成',
  failed: '失败',
  cancelled: '已取消',
}

export const STATUS_DOT: Record<string, string> = {
  queued: 'waiting',
  downloading: 'running',
  verifying: 'running',
  seeding: 'done',
  paused: 'paused',
  completed: 'done',
  failed: 'bad',
  cancelled: 'bad',
}

/** 只认后端给的 phase：大小未知的单流下载不该被当成"探测中" */
export function isProbing(task: TaskItem): boolean {
  return task.status === 'downloading' && task.phase === 'probing'
}

/** B 站任务下完两条流后 ffmpeg 在合并：字节不动，但不是卡住 */
export function isMerging(task: TaskItem): boolean {
  return task.status === 'downloading' && task.phase === 'merging'
}

export function statusText(task: TaskItem): string {
  if (isProbing(task)) return '探测中'
  if (isMerging(task)) return '合并中'
  return STATUS_TEXT[task.status] || task.status
}

export function statusDot(task: TaskItem): string {
  if (isProbing(task)) return 'waiting'
  if (isMerging(task)) return 'running'
  return STATUS_DOT[task.status] || 'paused'
}

export function percent(task: TaskItem): number {
  if (!task.total_size) return 0
  const value = (task.downloaded / task.total_size) * 100
  return Math.min(100, Math.round(value * 10) / 10)
}

export function barClass(task: TaskItem): string {
  if (task.status === 'completed') return 'done'
  if (task.status === 'failed' || task.status === 'cancelled') return 'bad'
  return ''
}

export function formatBytes(bytes: number): string {
  if (!bytes) return '0 B'
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  let value = bytes
  let i = 0
  while (value >= 1024 && i < units.length - 1) {
    value /= 1024
    i += 1
  }
  return i === 0 ? `${value} B` : `${value.toFixed(1)} ${units[i]}`
}

export function formatSpeed(bytes: number): string {
  if (!bytes) return '—'
  return `${formatBytes(bytes)}/s`
}

export function isBt(task: TaskItem): boolean {
  return task.protocol === 'bt'
}
