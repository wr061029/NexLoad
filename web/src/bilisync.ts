/**
 * B 站登录态的跨页面同步。
 *
 * 扫码登录的结果只有「打开二维码的那个页面」知道：登录成功后它 router.replace
 * 回设置页，自己会重新拉一次。但别的标签页 / 窗口里开着的设置页不会自己重新问
 * 后端 —— 用户看到的就是「手机上登录成功了，这边还写着未登录」，得硬刷新才好。
 * 后端其实早就写好了，纯粹是页面状态没跟着走。
 *
 * 用 BroadcastChannel 通知同源的所有页面；老 Safari 没有这个 API 就退回
 * localStorage 事件（写一个时间戳 key，别的页面会收到 storage 事件）。
 */

const CHANNEL = 'nexload:bili-login'
const STORAGE_KEY = 'nexload:bili-login-at'

type Listener = () => void

let channel: BroadcastChannel | null = null
const listeners = new Set<Listener>()

function emit() {
  for (const fn of listeners) {
    try {
      fn()
    } catch {
      // 一个监听器抛错不该连累其它监听器
    }
  }
}

if (typeof window !== 'undefined') {
  if (typeof BroadcastChannel !== 'undefined') {
    channel = new BroadcastChannel(CHANNEL)
    channel.onmessage = emit
  }
  window.addEventListener('storage', (event) => {
    if (event.key === STORAGE_KEY) emit()
  })
}

/**
 * 扫码登录成功、或退出登录之后调用。
 *
 * 只通知「别的」页面；调用方自己的状态由它自己更新，不要再重复拉一次接口。
 */
export function notifyBiliLoginChanged() {
  if (channel) {
    channel.postMessage('changed')
  }
  try {
    localStorage.setItem(STORAGE_KEY, String(Date.now()))
  } catch {
    // 隐私模式 / 禁用 localStorage：BroadcastChannel 那条路还通着
  }
}

/** 订阅登录态变化。返回取消订阅函数，组件卸载时必须调用。 */
export function onBiliLoginChanged(fn: Listener) {
  listeners.add(fn)
  return () => {
    listeners.delete(fn)
  }
}