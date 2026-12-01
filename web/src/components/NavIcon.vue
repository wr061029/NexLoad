<script setup lang="ts">
/**
 * 一个矢量导航图标。
 *
 * 颜色交给 CSS（stroke="currentColor"）：外面用 .nav-svg 设 color，
 * 于是换配色 / hover / 选中三种状态都靠继承，组件本身不认识颜色。
 */
import { computed } from 'vue'

import { NAV_ICONS } from '../icons'

const props = withDefaults(
  defineProps<{
    name: keyof typeof NAV_ICONS | string
    size?: number
  }>(),
  { size: 0 },
)

const spec = computed(() => NAV_ICONS[props.name] || { paths: [] })
const pixelSize = computed(() => (props.size ? `${props.size}px` : undefined))
</script>

<template>
  <svg
    class="nav-svg"
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    stroke-width="1.8"
    stroke-linecap="round"
    stroke-linejoin="round"
    :style="pixelSize ? { width: pixelSize, height: pixelSize } : undefined"
    aria-hidden="true"
  >
    <path v-for="(d, index) in spec.paths" :key="index" :d="d" />
  </svg>
</template>

<style scoped>
.nav-svg {
  /* 尺寸由外面的类决定（侧边栏用 18px，设置页标题用 20px） */
  width: 18px;
  height: 18px;
  display: block;
  flex: 0 0 auto;
}
</style>