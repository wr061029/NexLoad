# NexLoad

多协议离线下载管理器（自托管）。

- **多协议**：HTTP / HTTPS、BT / Magnet、B 站（含合集与扫码登录）、百度网盘、FTP / SFTP
- **任务系统**：SQLite 持久化 + 队列调度 + 断点续传 + 实时进度（WebSocket）
- **Web 面板**：总览仪表盘、下载任务、文件管理（右键操作 / 移动）、网盘、FTP、设置
- **部署**：单密码 + 局域网白名单，Docker 单容器（nginx + uvicorn），一个端口 8653
- **v0.2 新增**：B 站视频下载与扫码登录、文件移动、半透明背景

> **需要 Python 3.12**（libtorrent 没有 3.13+ 的 wheel）。项目 `venv` 已经是 3.12.16。

## 界面预览

> 截图使用演示数据，不是真实下载记录。

<table>
  <tr>
    <td align="center"><img src="docs/screenshots/01-login.png" width="400"><br><sub>登录页：单密码 + 自定义背景</sub></td>
    <td align="center"><img src="docs/screenshots/02-dashboard.png" width="400"><br><sub>总览：速度趋势 / 任务进度 / 磁盘与系统状态</sub></td>
  </tr>
  <tr>
    <td align="center"><img src="docs/screenshots/03-tasks.png" width="400"><br><sub>下载任务：进度、状态、暂停 / 重试 / 取消</sub></td>
    <td align="center"><img src="docs/screenshots/11-add-task.png" width="400"><br><sub>添加任务：HTTP / 磁力 / B 站链接都走这里</sub></td>
  </tr>
  <tr>
    <td align="center"><img src="docs/screenshots/04-bili-preview.png" width="400"><br><sub>B 站：先解析预览，再决定下不下</sub></td>
    <td align="center"><img src="docs/screenshots/09-bili-collection.png" width="400"><br><sub>合集：一集一个任务，可勾选批量下载</sub></td>
  </tr>
  <tr>
    <td align="center"><img src="docs/screenshots/05-bili-login.png" width="400"><br><sub>B 站扫码登录：扫过之后二维码立即消失</sub></td>
    <td align="center"><img src="docs/screenshots/07-settings-bili.png" width="400"><br><sub>设置：B 站账号与默认画质</sub></td>
  </tr>
  <tr>
    <td align="center"><img src="docs/screenshots/06-files.png" width="400"><br><sub>文件管理：下载目录浏览</sub></td>
    <td align="center"><img src="docs/screenshots/10-files-menu.png" width="400"><br><sub>文件管理：下载 / 打包 / 移动 / 删除都在右键菜单</sub></td>
  </tr>
</table>

## 支持的协议

| 协议 | 状态 | 说明 |
|---|---|---|
| HTTP / HTTPS | ✅ | 分块多线程、续传、GitHub 镜像加速 |
| BT / Magnet | ✅ | libtorrent，支持 `.torrent` 上传与磁力链接 |
| B 站视频 | ✅ | BV / av / 视频链接、b23.tv 短链；需要 ffmpeg 合并音视频 |
| FTP / SFTP | ✅ | 单连接顺序下载、续传、FTPS |

## BT 下载

添加方式两种：粘贴 `magnet:` 链接，或在「添加任务」里上传 `.torrent` 文件。

设计要点：

- **一个进程一个 libtorrent session**，200ms 的 alert 泵把状态推给任务系统。
  端口、DHT 路由表、连接数都是进程级资源，多 session 只会互相打架。
- **默认不做种**：下载完成后把种子从引擎里摘掉，停止继续上传（文件保留）。
  想要做种在设置里打开。
- **上传限速默认 512 KB/s**：BT 协议必须上传才换得到下载，不给上限会打满上行。
- **并发槽按协议分开**（默认 HTTP 2 / BT 2）：BT 动辄跑几小时，
  共用槽会把小文件任务饿死。
- **元数据 10 分钟超时**：magnet 一直拿不到元数据就判失败并说明原因，
  **不自动重试**（10 分钟都没 peer，立刻重试也不会变好，让用户确认后手动重试）。
- **文件路径安全校验**：种子里的路径不可信，绝对路径、盘符、任何一层 `..`
  一律拒绝。这条不是可选项 —— 恶意种子能借此写到下载目录外面。
- **DHT 引导节点可配置**：内置节点都在国外，国内常连不上，那时 DHT 完全空转。
- **裸磁力自动补 tracker**：很多站点给的磁力只有 `xt/dn/xl`、不带 `tr=`，
  这时只能靠 DHT 找 peer。添加时会自动补上设置里的默认 tracker 列表
  （种子自带 tracker 时不会覆盖）。默认列表是逐条实测过的，见下表。

默认 tracker 列表（2026-11 用 `scripts/probe_trackers.py` 在本机逐条
announce 验证，**20 个里 19 个当场可用**，死不抄网上的清单）：

| 类型 | 数量 | 说明 |
|---|---|---|
| UDP | 12 | 量大、开销小，优先 |
| HTTP/HTTPS | 8 | UDP 被运营商掐掉时的备胎，也能穿只放 443 的网络 |

想自己重测/扩充：

```powershell
# 把候选列表写进 trackers_candidates.txt（一行一个），然后
.\venv\Scripts\python.exe scripts\probe_trackers.py [info_hash]
```

脚本自己实现 UDP / HTTP announce 协议，不依赖 libtorrent 的调度，
会打印每个 tracker 的**做种数 / 下载者数**或失败原因。

BT 相关设置项：

| 键 | 默认 | 说明 |
|---|---|---|
| `bt_port` | 6881 | 监听端口（不做 UPnP 打洞） |
| `bt_dht` | true | DHT / PEX / LSD；私有种子会被 libtorrent 自动排除 |
| `bt_dht_nodes` | 空 | 留空用内置，可填 `host:port` 逗号分隔 |
| `bt_upload_limit_kb` | 512 | 上传限速，0 = 不限 |
| `bt_connections_limit` | 200 | 全局连接数上限 |
| `bt_seed_after_finish` | false | 完成后是否继续做种 |
| `max_tasks_http` / `max_tasks_bt` | 2 / 2 | 分开的并发槽 |

## B 站视频下载

左侧导航有单独的「B 站视频下载」页：粘贴任意一条链接（或 App 里整段分享文案）就自动
识别出视频码，先显示标题、UP 主、时长、画质和"视频 + 音频"的大小，确认后再下。

- **下载后就是普通任务**：进同一个队列、同一张任务表，在「下载任务」里能暂停/取消/重试，
  在「总览」的进度卡片里也能看到，不另建一套系统。
- **合集**：视频属于某个合集会显示《合集名》和总集数，点开可以勾选要下的集，
  一集一个任务批量入队；已经在队列 / 正在跑的会自动跳过，连点两次不会翻倍。
  （只认 B 站的「合集」，不处理「系列」和番剧。）
- **音视频是两条流**：B 站的 DASH 把画面和声音分开，两条都下完再用
  `ffmpeg -c copy` 换容器（不转码，画质零损失）。所以**必须有 ffmpeg**：
  Docker 镜像已内置；本机开发把它放进 PATH 或项目的 `.tools/` 目录
  （`find_ffmpeg()` 会按这个顺序找）。
- **没装 ffmpeg 时不会白下**：预览页直接禁用「开始下载」并说明原因；
  就算绕过去，任务也会在下第一条流之前失败。
- **未登录最高 480P**：接口里的 `accept_quality` 是"有哪些档"，不是"给你哪档"，
  写 4K 也没用。实际拿到的画质看返回的流 id，预览页会直接标出来。
- **扫码登录**：设置页「B 站下载」里有扫码登录入口，点「扫码登录」会打开一个独立页面，
  二维码在页面中间；**手机扫过之后二维码立即撤掉**，等手机确认登录后自动回到设置页。
  登录后按账号权限给画质（默认「自动」= 有登录要最高档、没登录 480P），
  也可以在同一个板块里把默认画质固定成 480P / 1080P / 4K 等。
  Cookie 只存在本机数据库（`settings.bili_cookie`），接口不会回明文；画面请求
  （CDN）不带 Cookie，登录态只用于解析。
- **进度是累计曲线**：视频 + 音频的字节数加在一起算，合并阶段显示「合并中」，
  不是卡在 100%。
- **临时文件**在下载目录的 `.bili/<标题>/` 下，合并成功自动删；任务取消/删除时
  也会清掉。文件管理里不显示这个目录。
- 不支持：番剧 / 课程（PGC 接口）、4K / 8K / 杜比 / Hi-Res、弹幕与字幕，
  以及老视频的 FLV / MP4 分段格式。

## 邮件提醒

任务完成或失败时发一封邮件。设置页「邮件提醒」里开启，填 SMTP 服务器、
授权码和收件人即可。

- **发信在后台线程**：SMTP 握手有时要几秒，卡在任务线程里会让下载完成后
  迟迟不落库，看起来像卡死。
- **一批任务合并成一封**：30 秒（可调）内结束的任务合成一封邮件，
  批量下载不会刷几十封。
- **失败绝不影响下载**：SMTP 挂了只记一条日志，任务状态该怎样还怎样。
- **只认授权码**：QQ/163 这类邮箱要用「授权码」而不是登录密码，
  并且先在邮箱设置里开启 SMTP 服务；登录被拒时会直接提示这一点。
- **防头注入**：收件人和主题里的换行会被拒绝 —— 一个 `\r\n` 就能往
  邮件里塞额外的 `Bcc:` 头。
- 授权码存库但接口只回 `********`；前端原样提交掩码时不会覆盖真值。

## FTP / SFTP 下载

左侧导航「FTP / SFTP」里添加服务器，卡片上能看到在线状态和连接延迟；
点卡片右侧的小箭头，文件列表会像抽屉一样展开，**双击文件**即加入下载队列。

- **一个连接顺序下载**，不做分块多线程：FTP/SFTP 每开一次数据连接都有成本，
  并行反而更慢，而且容易触发服务器限制。
- **续传靠 `.part` 文件**：断了再点一次，按已有大小接着下（FTP 用 `REST`，
  SFTP 直接 `seek`）。服务器不支持 `REST` 时自动从头来，不会拼出坏文件。
- **SIZE 要先 `TYPE I`**：FTP 默认 ASCII 模式下很多服务器拒绝 `SIZE`，
  必须切二进制。这是实测踩到的坑。
- **MLSD 优先于 LIST**：`LIST` 的输出格式各服务器都不一样，解析容易翻车；
  不支持 `MLSD` 才退回 `LIST`。
- **FTPS 是显式 TLS**：`AUTH TLS` 升级后还要 `PROT P`，否则数据通道仍是明文。
- **SFTP 私钥**：OpenSSH 与 PEM 两种封装都支持（RSA/Ed25519/ECDSA），
  带口令的私钥也行。
- **远程文件名不可信**：`../`、盘符、非法字符全部在落盘前剥掉，
  恶意服务器写不到下载目录外面。
- 密码/私钥不回明文，接口只回 `********`；原样提交掩码时不会覆盖真值。

上传：把「下载目录」里已有的文件推到服务器上的指定目录。
## 文件管理

下载目录的浏览器，**操作全在右键菜单里**：

- **双击**：文件夹进入；文件直接下载到本机。
- **右键文件 / 文件夹**：下载到本机、打包下载、**移动到…**、上传到网盘（仅文件）、删除。
- **右键空白处**：上传文件 / 上传文件夹 / 新建文件夹 / 刷新。
- **移动到…**：在下载目录里选一个目标文件夹。目标已有同名项目时**拒绝而不是覆盖**
  （覆盖是不可逆的数据丢失），文件夹也不能移进它自己或它的子目录。
  移动只发生在下载根目录内部，越界一律 400。
- 勾选多项后顶部会出现批量条：打包成 ZIP、批量删除。

## 外观（背景图片）

默认壁纸是内置的深蓝→紫渐变，整页（侧边栏、顶栏、内容区）共用一层约 0.5 的磨砂，
导航是半透明的，背景能透出来。设置页「外观」可以换成自己的图片，登录页同样生效。

- 只接受 PNG / JPEG / WebP，按**文件头**判断而不是扩展名，**不接受 SVG**
  （SVG 里能写 `<script>`，按图片下发就是存储型 XSS）
- 上传后重命名为随机 UUID，杜绝路径穿越和覆盖站点文件
- 单张上限 5MB
- 上传完**自动设为背景**（不想用可以在设置里「恢复默认」，回到内置渐变）
- 自定义背景和内置背景用同一层磨砂（约 0.5 透明度、8px 模糊），
  侧边栏 / 顶栏保持半透明，不会出现"上下分层"
- `theme_background` 只接受 `/uploads/<32位十六进制>.(png|jpg|webp)`，
  传外部 URL 一律 400

## 快速开始

```powershell
python -m venv venv
.\venv\Scripts\activate
pip install -e ".[dev]"

# 设初始密码（不设也可以，会随机生成并打印在启动日志里）
$env:NEXLOAD_PASSWORD = "你的密码至少8位"

# 启动（首次会自动构建前端）
scripts\run.cmd
```

浏览器打开 <http://127.0.0.1:8388>，输密码即可。

- 局域网访问：`$env:NEXLOAD_BIND = "0.0.0.0"` 后重新启动。
- 为什么用 `.cmd` 而不是 `.ps1`：Windows 默认执行策略禁止运行 ps1，
  且 PowerShell 5.1 会用 ANSI 码页读 UTF-8 无 BOM 的脚本，中文会乱码。
  `.cmd` 两个问题都没有。

`--workers 1` **不是建议，是硬性要求**：任务状态在内存里、SQLite 单写、WebSocket
在一进程内广播。多 worker 会让进度推送连到错误的进程。

## 前端

技术栈：Vue 3 + TypeScript + Vite + Element Plus + vue-router。没有 Pinia ——
只有「任务列表 + 连接状态」两样全局状态，一个 reactive 对象足够。

### 开发模式（热更新）

前端需要一个 Node（>= 20）。本项目用的是装在 `.tools/node` 的便携版，
不污染系统环境，也不进版本库：

```powershell
$env:PATH = "$PWD\.tools\node;$env:PATH"   # 每个新终端执行一次
node --version
```

```powershell
# 终端 1：后端
$env:NEXLOAD_PASSWORD = "testpass123"
python -m uvicorn app.main:app --port 8388 --workers 1

# 终端 2：前端
cd web
npm run dev        # http://127.0.0.1:5173
```

Vite 把 `/api` 和 `/ws` 转发到 8388，所以浏览器里访问 **5173**。
生产环境不走 Vite —— 阶段 4 由 nginx 发静态文件。

> 如果 `npm` 提示无法加载脚本，用 `npm.cmd`；`web/.npmrc` 已经把源指向
> npmmirror 并把缓存放在项目内（系统的 `%TEMP%` 和 `%LOCALAPPDATA%` 可能不可写）。

### 构建

```powershell
cd web
npm run build      # 产物在 web/dist，含 TS 类型检查
```

构建产物有两种消费方式：

- **当前（阶段 3）**：FastAPI 的 `app/web/routes.py` 直接托管 `web/dist`，
  带 SPA fallback（刷新 `/settings` 不会 404）。没构建时页面会提示怎么构建。
- **阶段 4**：nginx 直接发静态文件，`/api` 与 `/ws` 反代到 uvicorn。

### 页面

| 路由 | 内容 |
|---|---|
| `/login` | 单密码登录 |
| `/bili` | B 站视频下载：粘贴链接/分享文案自动识别视频码，先预览标题、画质、大小再下载 |
| `/bili/login` | 扫码登录 B 站（独立页面，扫码成功后二维码立即移除） |
| `/tasks` | 任务列表：进度条、速度、来源标签、暂停/继续/取消/重试/删除、添加任务弹窗 |
| `/settings` | 访问控制、镜像池（可单个测速）、下载参数、修改密码 |

进度通过 WebSocket 推送（300ms 一次，有变化才发），断线自动重连（1s→2s→4s→8s），
断线期间退回 3 秒轮询，用户不用刷新页面。

### 前端测试

```powershell
cd web
npm run test      # 116 个测试（11 个文件），跑在 jsdom 里
```

用 vitest + @vue/test-utils 把三个页面真的挂载起来，覆盖：模板渲染、按钮点击调用了
哪个接口、错误提示是否出现、探测阶段是否显示"探测中"、镜像增删与测速结果。
`vite build` 查不出的问题（漏组件、错 prop、模板语法错误）在这里会直接炸出来。

`vitest.config.ts` 会把临时目录指到 `web/.tmp` —— 这台机器的系统 `%TEMP%` 不可写。

## Docker 部署

单容器，nginx 与 uvicorn 由 supervisord 管，tini 作 PID 1。
对外只有一个端口 **8653**（容器内 nginx），静态资源和图片由 nginx 直接发，
`/api` 和 `/ws` 反代给只监听 127.0.0.1:8388 的 uvicorn。

```powershell
# 用导出的镜像包（推荐，不用联网构建）
docker load -i nexload-v0.2.tar

docker run -d --name nexload `
  -p 8653:8653 `
  -v D:\Downloads:/downloads `
  -v D:\NexLoad-data:/data `
  nexload:0.2.0
```

或者用 compose：

```powershell
docker compose up -d
```

打开 <http://127.0.0.1:8653>。

| 挂载 | 说明 |
|---|---|
| `/downloads` | **下载目录**，指向宿主机真实的下载文件夹，下载的文件落在这里 |
| `/data` | 数据库 + 上传的主题图片，必须持久化 |

首次启动会随机生成密码并打印在日志里：

```powershell
docker compose logs nexload | Select-String "初始密码"
```

也可以自己指定：取消 `docker-compose.yml` 里 `NEXLOAD_PASSWORD` 的注释。

### 国内网络：换基础镜像和 pip 源

Docker Hub / PyPI 拉不动时，构建阶段会直接失败。两者都可以换源：

```powershell
docker build -f docker/Dockerfile -t nexload:0.2.0 `
  --build-arg BASE_IMAGE=docker.m.daocloud.io/library/python:3.12-slim `
  --build-arg APT_MIRROR=mirrors.aliyun.com `
  --build-arg PIP_INDEX=https://pypi.tuna.tsinghua.edu.cn/simple .
```

实测可用：`docker.m.daocloud.io`、`docker.1ms.run`、`hub.rat.dev`。

> 镜像里**不装 Debian 的 ffmpeg**（连依赖 500MB+），改用 pip 的
> `imageio-ffmpeg`（静态二进制，约 37MB）。B 站合并由它提供，镜像因此小很多。
`docker.nju.edu.cn` 返回 403，不可用。

### 容器里发生了什么

```
tini (PID 1)
└── supervisord (root，要能写 /dev/stdout)
    ├── nginx   root master → www-data worker，监听 8653
    └── uvicorn nexload 用户，只监听 127.0.0.1:8388
```

| 角色 | 谁负责 |
|---|---|
| Vue 构建产物 | nginx 直接发（`/var/www/nexload`），带 30 天长缓存 |
| `/uploads/*` | nginx 直接发（`alias /data/uploads/`），只认 png/jpg/webp，其余 `octet-stream` + `nosniff` |
| `/api/*` | nginx 反代到 uvicorn |
| `/ws` | nginx 反代并升级 WebSocket，超时 3600s（默认 60s 会掐断空闲连接） |
| `/uploads/*` | nginx 直接读 `/data/uploads` 卷，只认 png/jpg/webp，其余按二进制下发 |
| ffmpeg | 镜像内置，B 站任务合并音视频用 |

挂载：

| 宿主机 | 容器 | 内容 |
|---|---|---|
| `./data` | `/data` | SQLite 数据库 + 上传的主题图片 |
| `./downloads` | `/downloads` | 下载的文件 |

### 运维命令

```powershell
docker compose logs -f nexload                       # 日志
docker exec nexload supervisorctl -c /etc/supervisor/conf.d/nexload.conf status
docker exec nexload python -m alembic upgrade head   # 手动迁移（一般不需要）
docker compose restart nexload                       # 重启，任务会自动恢复
```

**被网段设置锁在外面**：在 `docker-compose.yml` 里加一行 `NEXLOAD_ACCESS_MODE: "any"`，
`docker compose up -d` 重启即可进来，改回设置后再删掉这行。

### 镜像与架构

镜像基于 `python:3.12-slim-bookworm` + `debian:bookworm` 的 apt 包，**只构建了 amd64**。
ARM64（群晖等）需要在目标机器或 buildx 上重新构建：

```powershell
docker buildx build --platform linux/arm64 -f docker/Dockerfile -t nexload:0.2.0 .
```

ARM64 的可行性是够的（依赖都是纯 Python 或 Debian 官方包），但我没有 ARM 设备，
**没有实测过**，不要当成已支持。

## 命令行下载（不需要起服务）

```powershell
python -m app.engines.http <url> -o downloads -t 8
python -m app.engines.http <url> --json --quiet
```

| 参数 | 说明 |
|---|---|
| `-o, --out` | 保存目录，默认 `./downloads` |
| `-t, --threads` | 分块线程数，默认 8 |
| `-b, --block-mb` | 分块大小上限（MB） |
| `--force` | 目标已存在时覆盖 |
| `--no-resume` | 丢弃已完成的块 |
| `--insecure` | 跳过 HTTPS 证书校验 |
| `--quiet` / `--json` | 静默 / 输出 JSON |

## HTTP API

除 `/api/health`、`/api/auth/login`、`/api/auth/status` 外，全部需要登录。
认证方式是 cookie（`nexload_session`），也支持 `X-API-Token` 头。

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/health` | 健康检查（免认证，只回状态词） |
| POST | `/api/auth/login` | `{"password": "..."}` |
| POST | `/api/auth/logout` | 注销当前会话 |
| POST | `/api/auth/password` | `{"old","new"}`，改完所有会话失效 |
| GET | `/api/auth/status` | 是否已登录 |
| GET | `/api/tasks` | 任务列表 |
| POST | `/api/tasks` | `{"url","threads","priority","insecure"}` |
| POST | `/api/bili/probe` | `{"url","page"}` 只解析：标题 / 画质 / 两条流大小 / 合集 / ffmpeg 是否就绪 |
| POST | `/api/bili/tasks` | `{"items":[{"url","title"}],"priority"}` 批量建 B 站任务（合集），一集一个任务 |
| POST | `/api/bili/login/qr` | 生成扫码登录二维码（返回内容地址 + key，图片由前端画） |
| GET | `/api/bili/login/qr/{key}` | 轮询扫码状态：`pending` / `scanned` / `success` / `expired` |
| GET | `/api/bili/login/state` | 当前 B 站登录态（不含 Cookie 明文） |
| POST | `/api/bili/login/logout` | 退出 B 站登录，清掉本地 Cookie |
| GET | `/api/tasks/{id}` | 详情 + 事件日志 |
| POST | `/api/tasks/{id}/{action}` | `pause` / `resume` / `cancel` / `retry` |
| DELETE | `/api/tasks/{id}` | `?delete_files=true` 同时删文件 |
| GET | `/api/settings` | 读配置（不含密码哈希） |
| PUT | `/api/settings` | `{"values": {...}}` |
| POST | `/api/settings/mirrors/test` | `{"prefix": "https://..."}` 测镜像 |
| WS | `/ws` | 每 300ms 推一次任务进度 |

## 任务状态机

```
queued --start--> downloading --finish--> completed
  |                  |   |
  | pause            |   +--fail--> failed --resume--> queued
  v                  |
paused --resume--> queued

任意非终态 --cancel--> cancelled
```

`verifying` / `seeding` 是 BT 专用，建在枚举里但阶段 2 不走。
改状态只能通过 `TaskManager.transition()`，它在 `core/states.py` 的转移表里查，
非法转移直接抛异常 —— 不会出现"状态莫名其妙变了"。

## 配置项

存在数据库 `settings` 表，Web 设置页改的就是这些。

| 键 | 默认 | 说明 |
|---|---|---|
| `access_mode` | `private` | `private` 仅局域网 / `any` 所有来源 / `custom` 自定义网段 |
| `access_cidrs` | 空 | `access_mode=custom` 时生效，逗号分隔 CIDR |
| `mirrors` | 3 个预置 | GitHub 镜像前缀列表 |
| `threads` | 8 | 每任务分块线程数 |
| `block_mb` | 8 | 分块大小上限 |
| `max_tasks` | 3 | 同时下载的任务数 |
| `retries` | 3 | 单块重试次数 |
| `download_dir` | `./downloads` | 下载目录 |
| `reserve_ratio` | 0.1 | 磁盘预留比例 |
| `trust_proxy` | false | 是否信任 `X-Forwarded-For`（Docker + Nginx 下打开） |
| `bili_qn` | 0 | B 站默认画质：0=自动（登录要最高档）/ 32=480P / 80=1080P / 120=4K … |

## 环境变量

| 变量 | 说明 |
|---|---|
| `NEXLOAD_PASSWORD` | 首次启动的初始密码（至少 8 位） |
| `NEXLOAD_DATA_DIR` | 数据目录（数据库），默认 `./data` |
| `NEXLOAD_DOWNLOAD_DIR` | 下载目录 |
| `NEXLOAD_PORT` | `python -m app.main` 时的监听端口 |
| `NEXLOAD_THREADS` / `NEXLOAD_BLOCK_MB` / `NEXLOAD_RETRIES` | 下载参数默认值 |
| `NEXLOAD_MIRRORS` | 镜像前缀，逗号分隔 |
| `NEXLOAD_LOG_LEVEL` | 日志级别 |

**忘记密码**：设好 `NEXLOAD_PASSWORD`，删除 `data/nexload.db` 里 `settings` 表的
`password_hash` 那一行，重启即可重新初始化。

## 目录

```
app/
  main.py                应用装配：中间件、路由、启动恢复
  config.py              环境变量配置
  common/paths.py        文件名清洗、磁盘空间
  common/logging.py      日志
  db/models.py           5 张业务表 + settings + sessions
  db/session.py          连接、WAL、全局写锁
  db/repository.py       唯一的 SQL 出口
  core/states.py         状态机（8 状态 + 转移表）
  core/task_manager.py   状态变更唯一入口 + 下载线程生命周期
  core/scheduler.py      并发槽、优先级、只补空位
  core/registry.py       线程 -> async 的进度桥
  core/settings_store.py 配置读写 + 缓存
  engines/source.py      镜像源池（按 源+域名 记健康状态）
  engines/http.py        探测 / 分块 / 续传 / 合并 / 校验
  engines/bili.py        B 站解析（WBI 签名）/ 两流下载 / ffmpeg 合并
  security/password.py   argon2
  security/sessions.py   会话（库里只存 token 的 sha256）
  api/                   deps / auth / tasks / settings / health / ws
  web/routes.py          托管 web/dist + SPA fallback
web/                     Vue 3 前端工程
  src/api.ts             接口封装（含 401 处理）
  src/ws.ts              WebSocket 进度 + 自动重连
  src/store.ts           极简全局状态
  src/views/             登录 / 任务 / 设置
tests/                   401 个测试，全部走本地假服务器
scripts/smoke.py         端到端冒烟测试
scripts/check_contract.py 前后端字段契约检查
```

## 测试

```powershell
python -m pytest -v
```

不联网。假服务器可模拟：正常 Range、忽略 Range、404、短响应、慢速、ETag 变化。

端到端（要起服务）：

```powershell
$env:NEXLOAD_PASSWORD = "testpass123"
python -m uvicorn app.main:app --port 8388 --workers 1
python scripts/smoke.py
```

## 已知限制

- 单流下载（服务器不支持 Range）不支持续传，中断只能重下。
- 块数上限 64：4.4GB 文件的请求约 71MB 一块。这是为了压住请求数
  —— 实测 `mirrors.163.com` 在密集请求下会返回 503。
  续传粒度不受影响，因为块内部也支持从已写字节处接着下。
- 不做下载限速、代理；HTTP 任务没有 Cookie 登录态（B 站登录是单独一套）。
- 数据库结构由 Alembic 管理，启动时自动迁移；不用手工改库。
- 前端打包体积约 1MB（Element Plus 全量引入），局域网内无感。真要减小可以改按需引入。
- 前端有 116 个测试，但**没有视觉回归测试**：布局错位、配色、间距这类问题
  机器测不出来，需要人眼看一遍。
