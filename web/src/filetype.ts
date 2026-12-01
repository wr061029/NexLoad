/**
 * 文件类型 → 图标。
 *
 * 图标是用户提供的一套彩色方块（web/src/assets/filetypes/），八种：
 * folder / doc / image / video / audio / pdf / code / archive。
 *
 * 两个注意点：
 *
 * 1. **双扩展名要先认**。`xxx.tar.gz` 如果按最后一段 `.gz` 查不会错，
 *    但 `.tar.gz` 这种要单独处理，否则 `a.tar.bz2` 之类只要碰到不认识的
 *    后缀就会掉到兜底图标上。
 *
 * 2. **未知类型按用户要求兜底到 folder**。注意这会让"没有扩展名的文件"
 *    和"目录"长得一样 —— 列表里靠 is_dir 之外的线索区分（比如大小栏、
 *    操作按钮是"打开"还是"下载"）。如果哪天觉得容易混，把 FALLBACK
 *    改成 'doc' 就行，只改一处。
 */

import archive from './assets/filetypes/archive.png'
import audio from './assets/filetypes/audio.png'
import code from './assets/filetypes/code.png'
import doc from './assets/filetypes/doc.png'
import folder from './assets/filetypes/folder.png'
import image from './assets/filetypes/image.png'
import pdf from './assets/filetypes/pdf.png'
import video from './assets/filetypes/video.png'

export type FileType =
  | 'folder'
  | 'doc'
  | 'image'
  | 'video'
  | 'audio'
  | 'pdf'
  | 'code'
  | 'archive'

export const FILE_TYPE_SRC: Record<FileType, string> = {
  folder,
  doc,
  image,
  video,
  audio,
  pdf,
  code,
  archive,
}

/** 未知扩展名 / 没有扩展名时的兜底（用户指定用 folder） */
const FALLBACK: FileType = 'folder'

/** 单个后缀 → 类型 */
const BY_EXT: Record<string, FileType> = {
  // 图片
  png: 'image', jpg: 'image', jpeg: 'image', gif: 'image', webp: 'image',
  svg: 'image', bmp: 'image', ico: 'image', heic: 'image', avif: 'image',
  tif: 'image', tiff: 'image', raw: 'image', psd: 'image',

  // 视频
  mp4: 'video', mkv: 'video', avi: 'video', mov: 'video', wmv: 'video',
  flv: 'video', webm: 'video', m4v: 'video', mpg: 'video', mpeg: 'video',
  m2ts: 'video', rmvb: 'video', '3gp': 'video',
  // 注意：.ts 既是 TypeScript 也是 MPEG-TS，这里归"代码" ——
  // 在本项目里 .ts 几乎一定是源码；纯 TS 视频流一般叫 .m2ts。
  // （这个重复键在构建时被 TS1117 抓到，才想起来两者冲突。）

  // 音频
  mp3: 'audio', flac: 'audio', wav: 'audio', aac: 'audio', m4a: 'audio',
  ogg: 'audio', opus: 'audio', ape: 'audio', wma: 'audio', mid: 'audio',

  // 文档
  txt: 'doc', md: 'doc', log: 'doc', csv: 'doc', tsv: 'doc',
  doc: 'doc', docx: 'doc', rtf: 'doc', odt: 'doc',
  xls: 'doc', xlsx: 'doc', ods: 'doc', ppt: 'doc', pptx: 'doc',
  epub: 'doc', mobi: 'doc', srt: 'doc', ass: 'doc',

  // PDF 单独一类（用户给了专门的图标）
  pdf: 'pdf',

  // 代码 / 配置
  py: 'code', js: 'code', mjs: 'code', cjs: 'code', ts: 'code',
  jsx: 'code', tsx: 'code', vue: 'code', go: 'code', rs: 'code',
  java: 'code', c: 'code', h: 'code', cpp: 'code', hpp: 'code',
  cs: 'code', rb: 'code', php: 'code', sh: 'code', bash: 'code',
  zsh: 'code', ps1: 'code', lua: 'code', sql: 'code',
  json: 'code', yaml: 'code', yml: 'code', toml: 'code', ini: 'code',
  conf: 'code', env: 'code', xml: 'code', html: 'code', htm: 'code',
  css: 'code', scss: 'code', less: 'code', diff: 'code', patch: 'code',

  // 压缩包 / 镜像 / 安装包
  zip: 'archive', rar: 'archive', '7z': 'archive', tar: 'archive',
  gz: 'archive', bz2: 'archive', xz: 'archive', zst: 'archive',
  z: 'archive', tgz: 'archive', cab: 'archive', lz4: 'archive',
  iso: 'archive', img: 'archive', dmg: 'archive',
  exe: 'archive', msi: 'archive', apk: 'archive', deb: 'archive',
  rpm: 'archive', ipa: 'archive',
}

/** 双扩展名单独认（`.tar.gz` 这种最后一段说不清是什么） */
const BY_PAIR: Record<string, FileType> = {
  'tar.gz': 'archive',
  'tar.bz2': 'archive',
  'tar.xz': 'archive',
  'tar.zst': 'archive',
  'tar.z': 'archive',
  '7z.001': 'archive',
}

/**
 * 取一个文件该用哪个图标。
 *
 * @param name    文件名（大小写不敏感，允许 .tar.gz 这种双后缀）
 * @param isDir   目录一律用 folder
 */
export function fileTypeOf(name: string, isDir = false): FileType {
  if (isDir) return 'folder'

  const text = String(name || '').trim().toLowerCase()
  if (!text || !text.includes('.')) return FALLBACK

  // 先试双后缀（从右往左两段）
  const parts = text.split('.').filter(Boolean)
  if (parts.length >= 2) {
    const pair = parts.slice(-2).join('.')
    if (BY_PAIR[pair]) return BY_PAIR[pair]
  }

  const ext = parts[parts.length - 1]
  return BY_EXT[ext] || FALLBACK
}

/** 直接给 <img :src> 用的地址 */
export function fileTypeSrc(name: string, isDir = false): string {
  return FILE_TYPE_SRC[fileTypeOf(name, isDir)]
}