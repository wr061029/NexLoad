<script setup lang="ts">
/**
 * 文件类型图标。
 *
 * 位图是有意为之：这八个是用户设计的彩色方块，颜色本身就是"类型"的一部分
 * （蓝色文档、红色 PDF、橙色压缩包……），不像导航图标那样需要跟着配色变。
 */
import { computed } from 'vue'

import { fileTypeSrc, fileTypeOf } from '../filetype'

const props = withDefaults(
  defineProps<{
    name: string
    isDir?: boolean
    size?: number
  }>(),
  { isDir: false, size: 20 },
)

const src = computed(() => fileTypeSrc(props.name, props.isDir))
const kind = computed(() => fileTypeOf(props.name, props.isDir))
</script>

<template>
  <img
    class="filetype-icon"
    :src="src"
    :data-kind="kind"
    :style="{ width: `${size}px`, height: `${size}px` }"
    alt=""
    aria-hidden="true"
  />
</template>

<style scoped>
.filetype-icon {
  flex: 0 0 auto;
  display: block;
  /* 图本身已带圆角，这里再加一点点防止劣化时露出直角 */
  border-radius: 5px;
}
</style>