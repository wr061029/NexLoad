// jsdom 缺少几个浏览器 API，Element Plus 会用到。
// 不补的话组件一挂载就抛 ResizeObserver is not defined。

class ResizeObserverStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}

// @ts-expect-error 故意覆盖 jsdom 里不存在的全局
globalThis.ResizeObserver = ResizeObserverStub

if (!window.matchMedia) {
  // @ts-expect-error 同上
  window.matchMedia = (query: string) => ({
    matches: false,
    media: query,
    onchange: null,
    addListener() {},
    removeListener() {},
    addEventListener() {},
    removeEventListener() {},
    dispatchEvent() {
      return false
    },
  })
}

if (!window.scrollTo) {
  // @ts-expect-error 同上
  window.scrollTo = () => {}
}
