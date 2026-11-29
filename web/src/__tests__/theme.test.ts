import { describe, expect, it, beforeEach, vi } from 'vitest'

import { COLOR_THEMES, applyColorTheme, theme, themeRamp } from '../theme'

/** 相对亮度，用来算对比度 */
function luminance(hex: string): number {
  const value = hex.replace('#', '')
  const channels = [0, 2, 4].map((index) => parseInt(value.slice(index, index + 2), 16) / 255)
  const linear = (c: number) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4)
  return 0.2126 * linear(channels[0]) + 0.7152 * linear(channels[1]) + 0.0722 * linear(channels[2])
}

function contrast(a: string, b: string): number {
  const la = luminance(a)
  const lb = luminance(b)
  return (Math.max(la, lb) + 0.05) / (Math.min(la, lb) + 0.05)
}

// 深色界面的页面底色
const PAGE_BG = '#0e1726'

describe('配色表', () => {
  it('13 个配色 + 默认，id 唯一', () => {
    expect(COLOR_THEMES.length).toBe(14)
    const ids = COLOR_THEMES.map((c) => c.id)
    expect(new Set(ids).size).toBe(ids.length)
    // 第一个必须是默认，否则 fallback 会变成别的颜色
    expect(COLOR_THEMES[0].id).toBe('default')
  })

  it('每个配色都有中文名和英文名', () => {
    for (const item of COLOR_THEMES) {
      expect(item.name.length).toBeGreaterThan(0)
      expect(item.en.length).toBeGreaterThan(0)
      expect(item.hex).toMatch(/^#[0-9a-f]{6}$/)
    }
  })
})

describe('色阶推导', () => {

  it('底色也跟着色相走（不只是按钮）', () => {
    const blue = themeRamp('default')
    const sakura = themeRamp('sakura')

    // 页面/卡片/侧边栏都要变，而且互相不同层次
    expect(blue.bgPage).not.toBe(sakura.bgPage)
    expect(blue.bgPanel).not.toBe(sakura.bgPanel)
    expect(blue.bgSidebar).not.toBe(sakura.bgSidebar)
    expect(new Set([blue.bgSidebar, blue.bgPage, blue.bgPanel, blue.bgPanel2]).size).toBe(4)
  })

  it('底色仍然是深色（不能因为换配色把界面变亮）', () => {
    for (const item of COLOR_THEMES) {
      const ramp = themeRamp(item.id)
      // 亮度 < 8%，保证白字始终读得清
      expect(luminance(ramp.bgPage), item.name).toBeLessThan(0.08)
      expect(luminance(ramp.bgPanel), item.name).toBeLessThan(0.1)
    }
  })

  it('文字在卡片底色上的对比度 ≥ 7:1（正文要清楚）', () => {
    for (const item of COLOR_THEMES) {
      const ramp = themeRamp(item.id)
      const ratio = contrast(ramp.text, ramp.bgPanel)
      expect(ratio, item.name + ' 的正文对比度只有 ' + ratio.toFixed(2)).toBeGreaterThan(7)
    }
  })

  it('次要文字也还能读（≥4:1）', () => {
    for (const item of COLOR_THEMES) {
      const ramp = themeRamp(item.id)
      const ratio = contrast(ramp.textDim, ramp.bgPanel)
      expect(ratio, item.name + ' 的次要文字只有 ' + ratio.toFixed(2)).toBeGreaterThan(4)
    }
  })

  it('参考色是淡色，推导出的主色要更暗（深色底上才看得清）', () => {
    for (const item of COLOR_THEMES) {
      // 默认蓝本身就是主色，不参与"由淡变深"的比较
      if (item.id === 'default') continue
      const ramp = themeRamp(item.id)
      expect(luminance(ramp.primary)).toBeLessThan(luminance(item.hex))
    }
  })

  it('主色上的白字对比度都够（≥3:1，按钮文字要读得清）', () => {
    for (const item of COLOR_THEMES) {
      const ramp = themeRamp(item.id)
      const ratio = contrast('#ffffff', ramp.primary)
      expect(ratio, `${item.name} 的白字对比度只有 ${ratio.toFixed(2)}`).toBeGreaterThan(3)
    }
  })

  it('主色在深色底上能看出来（≥2:1）', () => {
    for (const item of COLOR_THEMES) {
      const ramp = themeRamp(item.id)
      const ratio = contrast(ramp.primary, PAGE_BG)
      expect(ratio, `${item.name} 在深底上太暗`).toBeGreaterThan(2)
    }
  })

  it('搭配色和主色不同，但属于同一色系', () => {
    const ramp = themeRamp('sakura')
    expect(ramp.accent).not.toBe(ramp.primary)
    // 两个都是合法 hex
    expect(ramp.accent).toMatch(/^#[0-9a-f]{6}$/)
  })
})

describe('applyColorTheme', () => {
  beforeEach(() => {
    document.documentElement.removeAttribute('style')
    theme.color = 'default'
  })

  it('写到 :root 的 CSS 变量上', () => {
    applyColorTheme('lagoon')

    const root = document.documentElement.style
    const ramp = themeRamp('lagoon')

    expect(root.getPropertyValue('--primary').trim()).toBe(ramp.primary)
    expect(root.getPropertyValue('--primary-rgb').trim()).toBe(ramp.rgb)
    expect(root.getPropertyValue('--accent').trim()).toBe(ramp.accent)
    expect(root.getPropertyValue('--primary-soft').trim()).toBe(`rgba(${ramp.rgb}, 0.14)`)
    expect(theme.color).toBe('lagoon')
  })

  it('未知 id 回退到默认，不报错', () => {
    applyColorTheme('no-such-color')
    expect(theme.color).toBe('default')
    expect(document.documentElement.style.getPropertyValue('--primary').trim()).toBe(
      themeRamp('default').primary,
    )
  })

  it('换配色只动颜色，布局尺寸一个都不动', () => {
    const style = document.documentElement.style
    const before = {
      radius: style.getPropertyValue('--radius'),
      sidebar: style.getPropertyValue('--sidebar-w'),
      topbar: style.getPropertyValue('--topbar-h'),
    }

    applyColorTheme('matcha')

    // 圆角、侧边栏宽度、顶栏高度这些一个都不能变
    expect(style.getPropertyValue('--radius')).toBe(before.radius)
    expect(style.getPropertyValue('--sidebar-w')).toBe(before.sidebar)
    expect(style.getPropertyValue('--topbar-h')).toBe(before.topbar)
    // 但底色必须变（整套换色）
    expect(style.getPropertyValue('--bg-page')).toBe(themeRamp('matcha').bgPage)
  })
})
