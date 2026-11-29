import { reactive } from 'vue'

import { api } from './api'

/**
 * 外观状态。
 *
 * 只放"全局都要知道"的东西：当前背景图地址 + 当前配色。
 * 单独一个 reactive 对象而不是塞进 store.ts，是因为任务列表和外观
 * 互不相关，混在一起以后会越来越难拆。
 */
export const theme = reactive({
  background: '',
  color: 'default',
  loaded: false,
})

/* ---------------------------------------------------------------- 配色 */

export interface ColorTheme {
  id: string
  /** 中文名，和参考图一致 */
  name: string
  /** 英文名，小字显示 */
  en: string
  /** 参考色（截图里的淡色） */
  hex: string
}

/**
 * 13 种配色。hex 是从参考图里按像素采样出来的原始色值。
 *
 * 这些颜色都很浅（L≈80%），直接当主色用，在深色底上会发亮、
 * 按钮上的白字看不清。所以真正上界面的是由它推导出来的更深版本
 * （见 applyColorTheme），淡色本身留给色块和柔和填充。
 */
export const COLOR_THEMES: ColorTheme[] = [
  { id: 'default', name: '默认', en: 'Default', hex: '#3b8cff' },
  { id: 'periwinkle', name: '蓝紫', en: 'Periwinkle', hex: '#b1c2f2' },
  { id: 'iris', name: '鸢尾', en: 'Iris', hex: '#a8c9f2' },
  { id: 'sky', name: '天蓝', en: 'Sky', hex: '#a3d8f2' },
  { id: 'lagoon', name: '湖蓝', en: 'Lagoon', hex: '#a5e5e9' },
  { id: 'seafoam', name: '薄荷', en: 'Seafoam', hex: '#a8e7d4' },
  { id: 'mint', name: '青苹', en: 'Mint', hex: '#b7e6ba' },
  { id: 'matcha', name: '抹茶', en: 'Matcha', hex: '#d0e1a1' },
  { id: 'sand', name: '沙金', en: 'Sand', hex: '#f2d48b' },
  { id: 'apricot', name: '蜜杏', en: 'Apricot', hex: '#f2b781' },
  { id: 'coral', name: '珊瑚', en: 'Coral', hex: '#faaf9d' },
  { id: 'sakura', name: '樱粉', en: 'Sakura', hex: '#f5aebd' },
  { id: 'orchid', name: '藕荷', en: 'Orchid', hex: '#f2c0eb' },
  { id: 'lilac', name: '丁香', en: 'Lilac', hex: '#d0bdf2' },
]

/* ---------------------------------------------------------------- 颜色换算 */

function hexToRgb(hex: string): [number, number, number] {
  const text = hex.replace('#', '')
  const value = parseInt(
    text.length === 3 ? text.split('').map((c) => c + c).join('') : text,
    16,
  )
  return [(value >> 16) & 255, (value >> 8) & 255, value & 255]
}

function rgbToHsl(r: number, g: number, b: number): [number, number, number] {
  const rn = r / 255
  const gn = g / 255
  const bn = b / 255
  const max = Math.max(rn, gn, bn)
  const min = Math.min(rn, gn, bn)
  const l = (max + min) / 2

  if (max === min) return [0, 0, l]

  const d = max - min
  const s = l > 0.5 ? d / (2 - max - min) : d / (max + min)

  let h = 0
  if (max === rn) h = ((gn - bn) / d + (gn < bn ? 6 : 0)) / 6
  else if (max === gn) h = ((bn - rn) / d + 2) / 6
  else h = ((rn - gn) / d + 4) / 6

  return [h, s, l]
}

function hslToHex(h: number, s: number, l: number): string {
  const hue = ((h % 1) + 1) % 1
  const sat = Math.min(1, Math.max(0, s))
  const light = Math.min(1, Math.max(0, l))

  if (sat === 0) {
    const v = Math.round(light * 255)
    return '#' + [v, v, v].map((n) => n.toString(16).padStart(2, '0')).join('')
  }

  const q = light < 0.5 ? light * (1 + sat) : light + sat - light * sat
  const p = 2 * light - q

  const channel = (t: number) => {
    let value = t
    if (value < 0) value += 1
    if (value > 1) value -= 1
    if (value < 1 / 6) return p + (q - p) * 6 * value
    if (value < 1 / 2) return q
    if (value < 2 / 3) return p + (q - p) * (2 / 3 - value) * 6
    return p
  }

  return (
    '#' +
    [channel(hue + 1 / 3), channel(hue), channel(hue - 1 / 3)]
      .map((v) => Math.round(v * 255).toString(16).padStart(2, '0'))
      .join('')
  )
}

/** 相对亮度（WCAG），用来保证文字读得清 */
function luminance(hex: string): number {
  const [r, g, b] = hexToRgb(hex).map((v) => {
    const c = v / 255
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4
  })
  return 0.2126 * r + 0.7152 * g + 0.0722 * b
}

function contrast(a: string, b: string): number {
  const la = luminance(a)
  const lb = luminance(b)
  return (Math.max(la, lb) + 0.05) / (Math.min(la, lb) + 0.05)
}

/**
 * 从一个参考色推导整套色阶。
 *
 * 要做的是"整套换色"，不只是强调色。参考图的图例里本来就分三块：
 *   主题色 / 页面·卡片·内嵌 / 链接与图标
 * 所以这里除了主色，还要把**底色、边框、文字**都按同一个色相推出来。
 *
 * 推导规则：
 * - 主色：保留色相，饱和度拉高，亮度压到 58% 附近。
 *   淡色直接当主色会发白，按钮上的白字看不清。之后还会继续压暗，
 *   直到白字对比度过线（淡蓝色系会多压几档）。
 * - 搭配色：色相 +32°（同家族相邻色），比主色亮一点，用于次级强调。
 * - 底色：同一个色相、低饱和、低亮度。深色界面靠这个"染上"主题色，
 *   而不是把背景调亮 —— 亮背景配白字就没法看了。
 * - 文字：接近白，但带一点点色相，这样和底色是同一个家族，不显脏。
 */
function derive(hex: string) {
  const [r, g, b] = hexToRgb(hex)
  const [h, s, l] = rgbToHsl(r, g, b)

  // 本来就饱和的颜色（默认蓝 s≈0.7）不要再猛拉
  const primarySat = Math.min(0.92, Math.max(0.55, s * 1.45))
  let primaryLight = l > 0.7 ? 0.58 : Math.min(0.62, Math.max(0.46, l))

  let primary = hslToHex(h, primarySat, primaryLight)
  // 白字对比度不够就继续压暗（最多 15 步，避免死循环）
  for (let step = 0; step < 15 && contrast('#ffffff', primary) < 3; step += 1) {
    primaryLight = Math.max(0.28, primaryLight - 0.02)
    primary = hslToHex(h, primarySat, primaryLight)
  }

  const accent = hslToHex(h + 32 / 360, Math.min(0.9, primarySat * 0.92), primaryLight + 0.1)
  const soft = hslToHex(h, Math.min(1, primarySat * 0.6), 0.86)

  // 底色：色相跟着走，但饱和度和亮度都很低，保证还是"深色界面"
  const surfaceSat = Math.min(0.5, Math.max(0.16, s * 0.55))
  const surface = (light: number) => hslToHex(h, surfaceSat, light)

  // 边框：淡淡的同色相高光
  const borderRgb = hexToRgb(hslToHex(h, Math.min(0.55, surfaceSat + 0.1), 0.66)).join(', ')

  const [pr, pg, pb] = hexToRgb(primary)
  return {
    primary,
    accent,
    soft,
    rgb: `${pr}, ${pg}, ${pb}`,

    // 页面 / 卡片 / 内嵌 / 悬停
    bgSidebar: surface(0.075),
    bgPage: surface(0.1),
    bgPanel: surface(0.13),
    bgPanel2: surface(0.16),
    bgHover: surface(0.185),

    // 边框
    borderRgb,

    // 文字：同色相的近白 / 中灰 / 暗灰
    text: hslToHex(h, 0.35, 0.94),
    textDim: hslToHex(h, 0.25, 0.64),
    textFaint: hslToHex(h, 0.22, 0.47),
  }
}

/** 推导结果给测试和预览用 */
export function themeRamp(id: string) {
  const picked = COLOR_THEMES.find((item) => item.id === id) || COLOR_THEMES[0]
  return derive(picked.hex)
}

/** 把配色写到 :root 上。组件只认变量，换配色不用改任何页面代码。 */
export function applyColorTheme(id: string): void {
  const picked = COLOR_THEMES.find((item) => item.id === id) || COLOR_THEMES[0]
  const ramp = derive(picked.hex)

  const root = document.documentElement
  const set = (name: string, value: string) => root.style.setProperty(name, value)

  // 强调色（按钮、进度条、选中态、链接、图标）
  set('--primary', ramp.primary)
  set('--primary-rgb', ramp.rgb)
  set('--primary-soft', `rgba(${ramp.rgb}, 0.14)`)
  set('--accent', ramp.accent)

  // 页面 / 卡片 / 内嵌 / 悬停：整个界面的底色跟着色相走
  set('--bg-sidebar', ramp.bgSidebar)
  set('--bg-page', ramp.bgPage)
  set('--bg-panel', ramp.bgPanel)
  set('--bg-panel-2', ramp.bgPanel2)
  set('--bg-hover', ramp.bgHover)
  set('--bg-sidebar-rgb', hexToRgb(ramp.bgSidebar).join(', '))

  // 边框
  set('--border-rgb', ramp.borderRgb)
  set('--border', `rgba(${ramp.borderRgb}, 0.13)`)
  set('--border-strong', `rgba(${ramp.borderRgb}, 0.24)`)

  // 文字
  set('--text', ramp.text)
  set('--text-dim', ramp.textDim)
  set('--text-faint', ramp.textFaint)

  theme.color = picked.id
}

/* ---------------------------------------------------------------- 外观加载 */

export async function loadTheme(): Promise<void> {
  try {
    const settings = await api.getSettings()
    theme.background = settings.theme_background || ''
    theme.color = settings.theme_color || 'default'
    applyColorTheme(theme.color)
  } catch {
    // 未登录或后端不可用：保持默认配色，不影响页面渲染
  } finally {
    theme.loaded = true
  }
}

export function setBackground(url: string): void {
  theme.background = url || ''
}

export function setColor(id: string): void {
  applyColorTheme(id)
}

export function resetTheme(): void {
  theme.background = ''
  theme.color = 'default'
  theme.loaded = false
  applyColorTheme('default')
}
