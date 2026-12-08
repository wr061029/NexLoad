import type {
  BiliLoginState,
  BiliPreview,
  BiliUser,
  CloudAccount,
  CloudListing,
  CloudProvider,
  FileCache,
  FileListing,
  MirrorTestResult,
  Overview,
  RemoteListing,
  RemoteProtocol,
  RemoteServer,
  RemoteUploadJob,
  Settings,
  TaskItem,
  ThemeImage,
  UploadJob,
} from './types'

export class ApiError extends Error {
  status: number

  constructor(status: number, detail: string) {
    super(detail)
    this.status = status
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers: Record<string, string> = {}
  // 上传文件时必须让浏览器自己带 boundary，手写 Content-Type 会直接坏掉
  const isFormData = typeof FormData !== 'undefined' && init.body instanceof FormData
  if (init.body && !isFormData) headers['Content-Type'] = 'application/json'

  const res = await fetch(path, {
    credentials: 'include',
    // 状态类接口一律不碰 HTTP 缓存：扫码登录后设置页必须读到刚写进去的值，
    // 被浏览器缓存住的时候页面会一直停在「未登录」。
    cache: 'no-store',
    ...init,
    headers: { ...headers, ...((init.headers as Record<string, string>) || {}) },
  })

  const text = await res.text()
  let data: unknown = null
  if (text) {
    try {
      data = JSON.parse(text)
    } catch {
      data = text
    }
  }

  if (!res.ok) {
    // 会话过期/被踢掉：通知路由层把"已登录"缓存作废，下次导航重新问后端。
    // 用事件而不是 import router，避免 api ↔ router 循环依赖。
    if (res.status === 401 && typeof window !== 'undefined') {
      window.dispatchEvent(new CustomEvent('nexload:unauthorized'))
    }
    const detail =
      (data && typeof data === 'object' && 'detail' in data
        ? String((data as Record<string, unknown>).detail)
        : '') || res.statusText
    throw new ApiError(res.status, detail)
  }

  return data as T
}

export const api = {
  status: () =>
    request<{ authenticated: boolean; password_set: boolean }>('/api/auth/status'),

  login: (password: string) =>
    request<{ ok: boolean }>('/api/auth/login', {
      method: 'POST',
      body: JSON.stringify({ password }),
    }),

  logout: () => request<{ ok: boolean }>('/api/auth/logout', { method: 'POST' }),

  changePassword: (oldPw: string, newPw: string) =>
    request<{ ok: boolean }>('/api/auth/password', {
      method: 'POST',
      body: JSON.stringify({ old: oldPw, new: newPw }),
    }),

  listTasks: () => request<{ items: TaskItem[] }>('/api/tasks'),

  /** 只解析不下载：给「B 站视频下载」页做预览用 */
  biliProbe: (url: string, page = 1) =>
    request<BiliPreview>('/api/bili/probe', {
      method: 'POST',
      body: JSON.stringify({ url, page }),
    }),

  /** 合集批量建任务：一集一个任务，进度各算各的 */
  biliTasks: (items: Array<{ url: string; title?: string }>, priority = 50) =>
    request<{ created: number; skipped: number; ids: number[] }>('/api/bili/tasks', {
      method: 'POST',
      body: JSON.stringify({ items, priority }),
    }),

  /* ---- B 站扫码登录 ---- */

  /** 取二维码内容（URL + key）；图片由前端用 qrcode 库画 */
  biliLoginQr: () =>
    request<{ url: string; key: string }>('/api/bili/login/qr', { method: 'POST' }),

  /** 轮询扫码状态：pending / scanned / expired / success / error */
  biliLoginPoll: (key: string) =>
    request<{ status: string; message?: string; user?: BiliUser }>(
      '/api/bili/login/qr/' + encodeURIComponent(key),
    ),

  biliLoginState: () => request<BiliLoginState>('/api/bili/login/state'),

  biliLogout: () => request<{ ok: boolean }>('/api/bili/login/logout', { method: 'POST' }),

  getTask: (id: number) => request<TaskItem>(`/api/tasks/${id}`),

  createTask: (payload: {
    url: string
    threads?: number | null
    priority?: number
    insecure?: boolean
  }) =>
    request<TaskItem>('/api/tasks', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  createTorrentTask: (file: File, priority = 50) => {
    const body = new FormData()
    body.append('file', file)
    return request<TaskItem>(
      `/api/tasks/torrent?priority=${encodeURIComponent(String(priority))}`,
      { method: 'POST', body },
    )
  },

  taskAction: (id: number, action: 'pause' | 'resume' | 'cancel' | 'retry') =>
    request<TaskItem>(`/api/tasks/${id}/${action}`, { method: 'POST' }),

  deleteTask: (id: number, deleteFiles = false) =>
    request<{ ok: boolean }>(
      `/api/tasks/${id}?delete_files=${deleteFiles ? 'true' : 'false'}`,
      { method: 'DELETE' },
    ),

  getSettings: () => request<Settings>('/api/settings'),

  putSettings: (values: Partial<Settings>) =>
    request<Settings>('/api/settings', {
      method: 'PUT',
      body: JSON.stringify({ values }),
    }),

  /** 立刻发一封测试邮件，结果里带失败原因 */
  testMail: () =>
    request<{ ok: boolean; error?: string; to?: string }>('/api/settings/mail/test', {
      method: 'POST',
    }),

  testMirror: (prefix: string) =>
    request<MirrorTestResult>('/api/settings/mirrors/test', {
      method: 'POST',
      body: JSON.stringify({ prefix }),
    }),

  /** 首页仪表盘数据：计数 / 速度历史 / 磁盘 / 系统 */
  getOverview: (window: '1h' | '6h' | '24h' = '1h') =>
    request<Overview>(`/api/overview?window=${window}`),

  listThemeImages: () => request<{ items: ThemeImage[] }>('/api/theme/images'),
  uploadThemeImage: (file: File) => {
    const body = new FormData()
    body.append('file', file)
    return request<ThemeImage & { type: string }>('/api/theme/images', {
      method: 'POST',
      body,
    })
  },

  deleteThemeImage: (name: string) =>
    request<{ ok: boolean }>('/api/theme/images/' + name, { method: 'DELETE' }),

  /* ---------------- 文件管理 ---------------- */

  listFiles: (path = '') =>
    request<FileListing>('/api/files?path=' + encodeURIComponent(path)),

  deleteFile: (path: string, recursive = false) =>
    request<{ ok: boolean; path: string; cache: FileCache }>(
      '/api/files?path=' +
        encodeURIComponent(path) +
        (recursive ? '&recursive=true' : ''),
      { method: 'DELETE' },
    ),

  cleanCache: () =>
    request<{ ok: boolean; removed: FileCache; kept: number; forced: boolean }>(
      '/api/files/cache/clean',
      { method: 'POST' },
    ),

  /** 下载到本机：直接让浏览器去拿，不用 JS 中转（大文件才不会被内存吃掉） */
  fileRawUrl: (path: string) => '/api/files/raw?path=' + encodeURIComponent(path),

  /** 批量打包下载：多个 path 参数，后端打成一个 ZIP */
  archiveUrl: (paths: string[]) =>
    '/api/files/archive?' +
    paths.map((p) => 'path=' + encodeURIComponent(p)).join('&'),

  /**
   * 上传一个文件到服务器。
   *
   * 用 XMLHttpRequest 而不是 fetch：只有它能拿到上传进度。
   * 一次传一个文件，失败只重传那一个；文件夹上传靠 relative 保留目录结构。
   */
  uploadFile: (
    path: string,
    relative: string,
    file: File,
    onProgress?: (ratio: number) => void,
  ) =>
    new Promise<{ ok: boolean; name: string; path: string; size: number }>(
      (resolve, reject) => {
        const form = new FormData()
        form.append('file', file)

        const query =
          '?path=' +
          encodeURIComponent(path) +
          '&relative=' +
          encodeURIComponent(relative)

        const xhr = new XMLHttpRequest()
        xhr.open('POST', '/api/files/upload' + query)

        xhr.upload.onprogress = (event) => {
          if (event.lengthComputable && onProgress) {
            onProgress(event.loaded / event.total)
          }
        }

        xhr.onload = () => {
          let data: unknown = null
          try {
            data = JSON.parse(xhr.responseText)
          } catch {
            data = null
          }
          if (xhr.status >= 200 && xhr.status < 300) {
            resolve(data as { ok: boolean; name: string; path: string; size: number })
            return
          }
          const detail =
            (data && typeof data === 'object' && 'detail' in data
              ? String((data as Record<string, unknown>).detail)
              : '') || `HTTP ${xhr.status}`
          reject(new ApiError(xhr.status, detail))
        }

        xhr.onerror = () => reject(new Error('网络错误，上传失败'))
        xhr.send(form)
      },
    ),

  makeDir: (path: string, name: string) =>
    request<{ ok: boolean; name: string; path: string }>(
      '/api/files/mkdir?path=' +
        encodeURIComponent(path) +
        '&name=' +
        encodeURIComponent(name),
      { method: 'POST' },
    ),

  /** 在下载目录内部移动文件/文件夹（目标目录已存在同名项目时后端会 409） */
  moveFile: (path: string, to: string) =>
    request<{ ok: boolean; name: string; path: string }>(
      '/api/files/move?path=' +
        encodeURIComponent(path) +
        '&to=' +
        encodeURIComponent(to),
      { method: 'POST' },
    ),

  /* ---------------- 网盘 ---------------- */

  cloudProviders: () =>
    request<{ items: CloudProvider[] }>('/api/cloud/providers'),

  cloudAccounts: () =>
    request<{ items: CloudAccount[] }>('/api/cloud/accounts'),

  bindCloudAccount: (provider: string, name: string, credential: Record<string, string>) =>
    request<CloudAccount>('/api/cloud/accounts', {
      method: 'POST',
      body: JSON.stringify({ provider, name, credential }),
    }),

  recheckCloudAccount: (id: number) =>
    request<{ ok: boolean; error?: string; account: CloudAccount }>(
      `/api/cloud/accounts/${id}/check`,
      { method: 'POST' },
    ),

  deleteCloudAccount: (id: number) =>
    request<{ ok: boolean }>(`/api/cloud/accounts/${id}`, { method: 'DELETE' }),

  cloudFiles: (accountId: number, path = 'root') =>
    request<CloudListing>(
      `/api/cloud/accounts/${accountId}/files?path=${encodeURIComponent(path)}`,
    ),

  /** 百度：生成授权链接（oob 模式，不需要公网回调地址） */
  baiduAuthorize: (appKey: string) =>
    request<{ url: string }>('/api/cloud/baidu/authorize', {
      method: 'POST',
      body: JSON.stringify({ app_key: appKey }),
    }),

  /** 百度：用授权码换 refresh_token */
  baiduExchange: (appKey: string, secretKey: string, code: string) =>
    request<{ refresh_token: string; access_token: string; expires_in: number }>(
      '/api/cloud/baidu/exchange',
      {
        method: 'POST',
        body: JSON.stringify({ app_key: appKey, secret_key: secretKey, code }),
      },
    ),

  /* ---------------- 上传 ---------------- */

  startUpload: (accountId: number, path: string, remoteDir = '/') =>
    request<UploadJob>('/api/cloud/upload', {
      method: 'POST',
      body: JSON.stringify({ account_id: accountId, path, remote_dir: remoteDir }),
    }),

  getUpload: (jobId: string) => request<UploadJob>(`/api/cloud/upload/${jobId}`),

  listUploads: () => request<{ items: UploadJob[] }>('/api/cloud/uploads'),

  cancelUpload: (jobId: string) =>
    request<{ ok: boolean }>(`/api/cloud/upload/${jobId}/cancel`, { method: 'POST' }),

  createCloudTask: (payload: {
    account_id: number
    file_id: string
    name: string
    path: string
    size: number
  }) =>
    request<{ id: number; threads: number }>('/api/cloud/tasks', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  /* ---------------- FTP / SFTP ---------------- */

  remoteProtocols: () => request<{ items: RemoteProtocol[] }>('/api/remote/protocols'),

  listRemoteServers: () => request<{ items: RemoteServer[] }>('/api/remote/servers'),

  createRemoteServer: (payload: Partial<RemoteServer> & { credential?: Record<string, string> }) =>
    request<RemoteServer>('/api/remote/servers', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  updateRemoteServer: (
    id: number,
    payload: Partial<RemoteServer> & { credential?: Record<string, string> },
  ) =>
    request<RemoteServer>('/api/remote/servers/' + id, {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),

  deleteRemoteServer: (id: number) =>
    request<{ ok: boolean }>('/api/remote/servers/' + id, { method: 'DELETE' }),

  checkRemoteServer: (id: number) =>
    request<{ ok: boolean; error?: string; server: RemoteServer }>(
      '/api/remote/servers/' + id + '/check',
      { method: 'POST' },
    ),

  remoteFiles: (id: number, path: string) =>
    request<RemoteListing>(
      '/api/remote/servers/' + id + '/files?path=' + encodeURIComponent(path),
    ),

  downloadRemoteFile: (id: number, payload: { path: string; name?: string; size?: number }) =>
    request<{ id: number; name: string; protocol: string; remote_path: string }>(
      '/api/remote/servers/' + id + '/download',
      { method: 'POST', body: JSON.stringify(payload) },
    ),

  uploadToRemote: (id: number, payload: { path: string; remote_dir: string }) =>
    request<RemoteUploadJob>('/api/remote/servers/' + id + '/uploads', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  remoteUpload: (jobId: string) =>
    request<RemoteUploadJob>('/api/remote/uploads/' + jobId),
}