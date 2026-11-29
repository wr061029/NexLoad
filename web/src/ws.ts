import { applyProgress, state } from './store'

let socket: WebSocket | null = null
let timer: number | null = null
let retry = 0
let closedByUs = false

function url(): string {
  const proto = location.protocol === 'https:' ? 'wss:' : 'ws:'
  return `${proto}//${location.host}/ws`
}

/**
 * 连接进度推送。
 *
 * 断线自动重连，退避 1s → 2s → 4s → 8s（封顶）。后端重启、网络抖动都靠它恢复，
 * 用户不需要刷新页面。
 */
export function connectProgress() {
  closedByUs = false
  if (socket && (socket.readyState === WebSocket.OPEN || socket.readyState === WebSocket.CONNECTING)) {
    return
  }

  socket = new WebSocket(url())

  socket.onopen = () => {
    retry = 0
    state.connected = true
  }

  socket.onmessage = (event) => {
    try {
      const payload = JSON.parse(event.data)
      if (payload && payload.type === 'tasks' && Array.isArray(payload.items)) {
        applyProgress(payload.items)
      }
    } catch {
      /* 忽略坏消息 */
    }
  }

  socket.onclose = () => {
    state.connected = false
    socket = null
    if (closedByUs) return
    const delay = Math.min(8000, 1000 * 2 ** retry)
    retry += 1
    timer = window.setTimeout(connectProgress, delay)
  }

  socket.onerror = () => {
    socket?.close()
  }
}

export function disconnectProgress() {
  closedByUs = true
  if (timer !== null) {
    clearTimeout(timer)
    timer = null
  }
  socket?.close()
  socket = null
  state.connected = false
}
