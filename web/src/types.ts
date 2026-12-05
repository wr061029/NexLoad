export interface TaskItem {
  id: number
  name: string
  protocol: string
  source_url: string
  source_name: string
  status: string
  /** 探测阶段也处在 downloading，但没有字节在动 */
  phase?: string
  priority: number
  save_path: string
  total_size: number
  downloaded: number
  speed: number
  threads: number
  retry_count: number
  max_retries: number
  error: string
  /** BT：种子文件数，0 表示还没拿到元数据 */
  file_count?: number
  peers?: number
  seeds?: number
  uploaded?: number
  info_hash?: string
  /** 网盘任务：来自哪个账号、哪个文件（直链不入库，会过期） */
  cloud_account_id?: number | null
  cloud_file_id?: string
  cloud_path?: string
  created_at: string | null
  updated_at: string | null
  completed_at: string | null
  allowed_events?: string[]
  events?: TaskEvent[]
}

export interface TaskEvent {
  ts: string | null
  level: string
  message: string
}

/* ---------------- B 站 ---------------- */

export interface BiliEpisode {
  bvid: string
  title: string
  duration: number
  duration_text: string
}

/** B 站「合集」：一个视频可能属于一个多集合集 */
export interface BiliCollection {
  id: number
  title: string
  count: number
  episodes: BiliEpisode[]
}

/** B 站账号（登录态） */
export interface BiliUser {
  mid: number
  name: string
  face: string
  vip: boolean
}

export interface BiliLoginState {
  logged_in: boolean
  user: BiliUser | null
}

export interface BiliPreview {
  bvid: string | null
  aid: number | null
  title: string
  author: string
  cover: string
  part_title: string
  page: number
  page_count: number
  /** 秒 */
  duration: number
  /** 3:32 / 1:02:03 */
  duration_text: string
  quality: number
  quality_name: string
  /** 未登录会被服务端降到 480P */
  quality_capped: boolean
  codec: string
  video_size: number
  audio_size: number
  total_size: number
  /** 没有 ffmpeg 就合不了音视频，下载按钮应该拦住 */
  ffmpeg_ready: boolean
  /** 散装视频是 null */
  collection?: BiliCollection | null
}

export interface Settings {
  access_mode: 'private' | 'any' | 'custom'
  access_cidrs: string
  mirrors: string[]
  threads: number
  block_mb: number
  max_tasks_http: number
  max_tasks_bt: number
  max_tasks_cloud: number
  cloud_threads: number
  retries: number
  reserve_ratio: number
  download_dir: string
  trust_proxy: boolean
  /** 空字符串表示不设背景 */
  theme_background: string
  /** 配色方案 id，见 theme.ts 的 COLOR_THEMES */
  theme_color: string
  /** B 站默认画质：0 = 自动 */
  bili_qn: number
  /* ---- BT ---- */
  bt_port: number
  bt_dht: boolean
  bt_dht_nodes: string
  bt_upload_limit_kb: number
  bt_connections_limit: number
  bt_seed_after_finish: boolean
  bt_trackers: string
  bt_metadata_timeout: number
  /* ---- 邮件提醒 ---- */
  mail_enabled: boolean
  mail_host: string
  mail_port: number
  mail_security: 'ssl' | 'starttls' | 'none'
  mail_username: string
  /** 接口只回 ********；原样提交表示"不修改" */
  mail_password: string
  mail_password_set?: boolean
  mail_from: string
  mail_to: string
  mail_on_complete: boolean
  mail_on_fail: boolean
  /** 一批任务在这个窗口内完成就合并成一封（秒） */
  mail_batch_window: number
  mail_last_result?: {
    ok: boolean | null
    at: string
    error: string
    to: string
  }
  password_set?: boolean
}

export interface ThemeImage {
  name: string
  url: string
  size: number
}

/* ---------------- 总览 ---------------- */

export interface OverviewCounts {
  total: number
  downloading: number
  queued: number
  paused: number
  verifying: number
  seeding: number
  completed: number
  failed: number
  cancelled: number
  active: number
}

export interface SpeedPoint {
  t: number
  down: number
  up: number
}

export interface DiskInfo {
  path: string
  total: number
  used: number
  free: number
  percent: number
}

export interface SystemInfo {
  uptime_seconds: number
  cpu_percent: number
  memory_percent: number
  memory_used: number
  memory_total: number
  cpu_count: number
  platform: string
  python: string
}

export interface Overview {
  counts: OverviewCounts
  speed: { download: number; history_latest: number }
  history: { window: string; step: number; points: SpeedPoint[] }
  disk: DiskInfo | null
  system: SystemInfo
  bt: { port: number; torrents: number; trackers: number } | null
  timestamp: number
}

export interface MirrorTestResult {
  prefix: string
  ok: boolean
  status: number | null
  range: boolean | null
  total: number | null
  elapsed_ms: number
  error: string
}

/* ---------------- 文件管理 ---------------- */

export interface FileItem {
  name: string
  path: string
  is_dir: boolean
  size: number
  mtime: number
}

export interface FileCache {
  size: number
  files: number
}

export interface FileListing {
  path: string
  root: string
  items: FileItem[]
  count: number
  size: number
  cache: FileCache
}

/* ---------------- 网盘 ---------------- */

export interface CloudField {
  key: string
  label: string
  placeholder: string
  required: boolean
  secret: boolean
}

export interface CloudProvider {
  provider: string
  label: string
  fields: CloudField[]
  notes: string
}

export interface CloudAccount {
  id: number
  provider: string
  provider_label: string
  name: string
  status: string
  checked_at: string
  credential: Record<string, string>
}

export interface CloudFile {
  file_id: string
  /** 进目录时用它（百度的 fs_id 和路径不是一回事，混用会进不去） */
  nav_id?: string
  name: string
  is_dir: boolean
  size: number
  updated_at: string
  path: string
}

export interface CloudListing {
  provider: string
  path: string
  items: CloudFile[]
  next_marker: string
}

/** 上传任务：把「文件管理」里已下好的文件传回网盘 */
export interface UploadJob {
  id: string
  path: string
  name: string
  size: number
  sent: number
  percent: number
  remote_dir: string
  account_id: number
  provider: string
  status: 'uploading' | 'done' | 'failed' | 'cancelled'
  error: string
  started_at: number
}
/* ---------------- FTP / SFTP ---------------- */

export interface RemoteProtocol {
  protocol: 'ftp' | 'sftp'
  label: string
  default_port: number
}

export interface RemoteServer {
  id: number
  protocol: 'ftp' | 'sftp'
  name: string
  host: string
  port: number
  username: string
  base_path: string
  /** FTPS 显式 TLS */
  tls: boolean
  passive: boolean
  status: 'unknown' | 'ok' | 'failed'
  last_error: string
  last_latency: number
  checked_at: string | null
  /** 密码/私钥只回掩码 */
  credential: Record<string, string>
  has_password: boolean
  has_private_key: boolean
}

export interface RemoteFile {
  name: string
  path: string
  is_dir: boolean
  size: number
  mtime: number
}

export interface RemoteListing {
  protocol: string
  path: string
  items: RemoteFile[]
}

export interface RemoteUploadJob {
  id: string
  /** 上传任务表是网盘和 FTP/SFTP 共用的，用 kind 区分来源 */
  kind?: 'cloud' | 'remote'
  label?: string
  server_id?: number
  protocol?: string
  account_id?: number
  provider?: string
  name: string
  path: string
  remote_dir: string
  size: number
  sent: number
  percent?: number
  /** 状态词全项目统一：uploading / done / failed / cancelled */
  status: 'uploading' | 'done' | 'failed' | 'cancelled'
  error: string
  started_at: number
  finished_at: number | null
}
