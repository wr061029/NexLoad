import { fileURLToPath } from 'node:url'
import fs from 'node:fs'
import path from 'node:path'

import { defineConfig } from 'vitest/config'
import vue from '@vitejs/plugin-vue'

// 这台机器上系统的 %TEMP% / %LOCALAPPDATA% 不可写（沙箱限制），
// vitest 建临时目录会直接 EPERM。这里在配置加载时把临时目录指到项目内，
// worker 进程会继承 process.env，所以 `npm run test` 不用额外设环境变量。
const here = path.dirname(fileURLToPath(import.meta.url))
const tmpDir = path.join(here, '.tmp')
fs.mkdirSync(tmpDir, { recursive: true })
process.env.TEMP = tmpDir
process.env.TMP = tmpDir

// 组件测试跑在 jsdom 里，不需要真浏览器。
// 目的不是截图比对，而是把模板真的挂载一遍：漏组件、错 prop、模板语法错误
// 都会在这里直接炸出来，而 `vite build` 是发现不了的。
export default defineConfig({
  plugins: [vue()],
  test: {
    environment: 'jsdom',
    include: ['src/**/*.test.ts'],
    globals: false,
    restoreMocks: true,
    setupFiles: ['./vitest.setup.ts'],
  },
})
