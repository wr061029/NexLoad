# NexLoad 使用指南

自托管的离线下载管理器：一个网页里管 **HTTP / BT / B 站 / 百度网盘 / FTP / SFTP**。
这份文档是「我已经把包拿到了，怎么用起来」的完整流程；架构和开发细节看 [README.md](README.md)。

- [1. 装起来](#1-装起来)
- [2. 第一次打开](#2-第一次打开)
- [3. 界面速览](#3-界面速览)
- [4. 下载任务](#4-下载任务)
- [5. B 站视频下载](#5-b-站视频下载)
- [6. 网盘（百度）](#6-网盘百度)
- [7. FTP / SFTP](#7-ftp--sftp)
- [8. 文件管理](#8-文件管理)
- [9. 设置项说明](#9-设置项说明)
- [10. 局域网与安全](#10-局域网与安全)
- [11. 数据、备份、升级](#11-数据备份升级)
- [12. 常见问题](#12-常见问题)
- [13. 环境变量速查](#13-环境变量速查)

---

## 1. 装起来

三种方式，按场景挑一种就行。

| 你的情况 | 用哪种 | 之后打开 |
|---|---|---|
| Windows，只想用 | [一键安装](#windows一键安装推荐) | `http://127.0.0.1:8388` |
| Linux 服务器 / VPS / 树莓派 | [install.sh](#linux两条命令tar-gz) | `http://<机器IP>:8388` |
| NAS / 软路由 / 想常驻、开机自动起 | [Docker](#docker推荐常驻) | `http://<机器IP>:8653` |
| 想改代码 | [源码](#源码开发用) | `http://127.0.0.1:8388` |

### Windows：一键安装（推荐）

1. 把 zip 解压到一个你找得到的目录（`下载\NexLoad-v0.2` 这种就行）。
2. 双击 **`一键安装.cmd`**。

   它会依次做：

   - 找一个 **3.11 ~ 3.13 的 64 位 Python**（先看 PATH，再看 `py` 启动器，最后看项目里的 `.python`）；
   - 一个都没有 → 问你一句，然后把 Python 3.12 装进本项目的 `.python\` 目录
     （用官方 NuGet 包解压，**不写注册表、不要管理员权限、不改系统 PATH**）；
   - 建 `venv\`，装 `requirements.txt` 里的依赖；PyPI 连不上会自动换清华 / 阿里云镜像；
   - 最后真的 `import` 一遍 `libtorrent` 和 `ffmpeg`，确认能用。

   > 为什么非要 3.11~3.13：`libtorrent`（BT 引擎）只发布到这个范围的预编译包。
   > 你的机器上如果装的是 3.14，`pip install` 会直接报
   > `No matching distribution found for libtorrent`，一个依赖都装不上。
   > 安装脚本会自动避开这个坑，不用自己处理。

3. 双击 **`启动.cmd`**，浏览器打开 <http://127.0.0.1:8388>。

   第一次启动会在窗口里打印一个**随机密码**，用它登录，然后去「设置 → 账号」改成自己的。

> 想让局域网里别的设备也能用：启动前在同一个窗口执行
> `set NEXLOAD_BIND=0.0.0.0`，再双击 `启动.cmd`。

### Linux：两条命令（tar.gz）

```bash
tar xzf NexLoad-v0.2-linux.tar.gz
cd NexLoad-v0.2
./install.sh          # 建 venv + 装依赖，不需要 root
./start.sh            # 默认 http://127.0.0.1:8388
```

`install.sh` 做的事和 Windows 版一样：找一个 **3.11 ~ 3.13 的 64 位 `python3`**
（依次试 `$PYTHON`、`python3.12`、`python3.13`、`python3.11`、`python3`），
在项目里建 `venv/`，装依赖，最后校验 `libtorrent` 和 `ffmpeg`。

两个 Linux 特有的细节：

- **不需要 sudo**。Debian / Ubuntu 的精简镜像常常没装 `python3-venv`，
  `python3 -m venv` 会直接失败（ensurepip 不存在）。安装脚本遇到这种情况会自动
  退到 `python3 -m venv --without-pip` + 官方 `get-pip.py`，照样能装完。
- **没有合适的 `python3` 时会直接告诉你怎么装**，例如 Ubuntu：

  ```bash
  sudo apt install -y python3.12 python3.12-venv
  ```

常用参数：

```bash
NEXLOAD_BIND=0.0.0.0 ./start.sh      # 局域网可访问
NEXLOAD_PORT=9000 ./start.sh         # 换端口
NEXLOAD_PASSWORD=你的密码 ./start.sh  # 设初始密码
./install.sh --mirror                # 直接走国内镜像
PYTHON=/usr/bin/python3.12 ./install.sh   # 指定解释器
```

> **Alpine / musl 用户**：libtorrent 只发 glibc 的 wheel，Alpine 上装不了 BT 引擎。
> 安装脚本会提示这一点；那种环境请直接用 Docker（镜像基于 Debian）。

**开机自启（systemd）**，把路径换成你解压的位置：

```ini
# /etc/systemd/system/nexload.service
[Unit]
Description=NexLoad
After=network-online.target

[Service]
Type=simple
User=yourname
WorkingDirectory=/opt/NexLoad-v0.2
ExecStart=/opt/NexLoad-v0.2/start.sh
Restart=on-failure
Environment=NEXLOAD_BIND=0.0.0.0
Environment=NEXLOAD_PORT=8388

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload && sudo systemctl enable --now nexload
```

### Docker（推荐常驻）

```bash
docker run -d --name nexload ^
  -p 8653:8653 ^
  -v D:\Downloads:/downloads ^
  -v D:\NexLoad-data:/data ^
  wwrcdcd/nexload:v0.2.0
```

或者用仓库里的 `docker-compose.yml`：改一下两个挂载路径，然后 `docker compose up -d`。

- 容器内 nginx 对外监听 **8653**，`/api` 和 `/ws` 反代给内部 uvicorn。
- `/downloads` → 宿主机真实下载目录；`/data` → 数据库 + 上传的背景图，**务必持久化**。
- 镜像里已经带 ffmpeg（随 pip 依赖打包），B 站下载不用额外配。

### 源码（开发用）

```powershell
python -m venv venv
.\venv\Scripts\python.exe -m pip install -r requirements.txt
.\venv\Scripts\python.exe -m pip install -e ".[dev]"   # 只有跑测试需要
$env:NEXLOAD_PASSWORD = "你的密码至少8位"
scripts\run.cmd
```

`--workers 1` 不是建议而是硬性要求：任务状态在进程内存里、SQLite 单写、
WebSocket 在同一进程内广播，多 worker 会让状态分裂。

---

## 2. 第一次打开

| 场景 | 地址 | 默认绑定 |
|---|---|---|
| zip / 源码 | `http://127.0.0.1:8388` | 仅本机（`NEXLOAD_BIND` 可改） |
| Docker | `http://<机器IP>:8653` | 所有网卡 |

**密码从哪来**，按优先级：

1. 启动时设了 `NEXLOAD_PASSWORD` 环境变量 → 就是它；
2. 没设 → 首次启动随机生成，**打印在启动日志里**（Docker 用 `docker logs nexload` 看）；
3. 已经登录过 → 用你改过的密码。

**改密码**：设置 → 账号 → 修改密码（要输旧密码，至少 8 位）。

**忘记密码**：停掉服务，在项目根目录执行

```powershell
venv\Scripts\python.exe scripts\reset_password.py
```

它只清空密码那一个键，任务、设置、B 站登录态都还在。重启后按上面的规则重新拿密码。

---

## 3. 界面速览

左侧导航七个页面：

| 页面 | 干什么 |
|---|---|
| **总览** | 实时速度曲线、正在跑的任务、磁盘余量、系统状态 |
| **下载任务** | 所有任务一张表：进度、状态、暂停 / 重试 / 取消 / 删除 |
| **文件管理** | 浏览下载目录，右键菜单做下载 / 打包 / 移动 / 删除 / 上传 |
| **FTP / SFTP** | 管服务器、浏览目录、拉回来或传上去 |
| **网盘下载** | 百度网盘：浏览、下载、上传 |
| **B 站视频下载** | 粘贴链接先预览，再决定下不下；合集可批量 |
| **设置** | 下载参数、BT、B 站账号与画质、邮件、外观、访问控制、改密码 |

顶部右上角有「实时连接」状态灯：断线会自动重连（1s → 2s → 4s → 8s 退避）。

---

## 4. 下载任务

### 添加

- **HTTP / HTTPS 链接**：下载任务页 →「添加任务」→ 粘链接。GitHub 链接会自动
  套用设置里的镜像加速。
- **磁力链接**：同样的入口，粘 `magnet:?xt=urn:btih:...`。
- **`.torrent` 文件**：同一个对话框里可以上传种子文件。

### 状态

| 状态 | 含义 |
|---|---|
| `queued` | 排队中（并发槽满了，或者在等调度） |
| `downloading` | 正在下 |
| `paused` | 手动暂停 |
| `verifying` / `seeding` | BT 校验 / 做种（默认下完不做种） |
| `completed` / `failed` / `cancelled` | 终态 |

### 操作

暂停、继续、重试、取消，以及删除（**可以勾选连文件一起删**）。

- 下载**支持续传**：HTTP 是分块多线程，断了重下只补缺的块；BT 天然续传；FTP / SFTP 也支持。
- **并发槽是按协议分开的**（默认 HTTP 2 / BT 2 / 网盘 2）：
  BT 动辄跑几小时，和小文件共用槽会把小任务饿死。所以任务卡在 `queued`
  通常不是坏了，是槽位满了。
- 优先级数字越小越先调度（默认 50）。

---

## 5. B 站视频下载

### 流程

1. 打开「B 站视频下载」页，粘**链接 / `b23.tv` 短链 / BV 号**，
   或者直接粘 App 里的**整段分享文案**（能自动认出视频码）。
2. 点「解析」，先看预览：标题、UP 主、时长、画质、**视频 + 音频各自多大、合计多大**。
3. 确认无误再点「开始下载」——之后它就是一条普通任务，在「下载任务」里管。

### 画质与登录

- **未登录最高 480P**。接口里的「可选画质」不代表能给你，一切都看账号权限。
- 设置 → B 站下载 →「扫码登录」：手机 B 站扫码并确认后，用户名和头像会出现在设置页。
  凭据只存在本机数据库，**接口不回明文，下 CDN 流也不带 Cookie**。
- 登录后默认画质是「自动」= 有登录就取账号能拿到的最高档；也可以在设置里固定成
  480P / 1080P / 4K 等。**登录后要重新解析一次**，画质才会按新权限给。

### 合集

视频属于某个「合集」时，预览卡片会显示《合集名》和总集数，点「查看合集 / 批量下载」
可以勾选要下的集，一集一个任务。已经在队列里的会自动跳过。

### ffmpeg

B 站的音视频是两条流，合并靠 `ffmpeg -c copy`（不转码）。

- zip / 源码：`imageio-ffmpeg` 随依赖装好，安装脚本会校验它；
- 也支持自己把 `ffmpeg.exe` 放进项目的 `.tools\` 目录或系统 PATH；
- 实在没有：预览页会**直接禁用「开始下载」**并说明原因，不会让你白下几百 MB。

临时文件在下载目录的 `.bili/<标题>/` 下，合并成功自动删，文件管理里不显示。

---

## 6. 网盘（百度）

百度网盘没有内置的第三方凭据，**必须自己注册一个应用**：

1. 去[百度网盘开放平台](https://pan.baidu.com/union)创建应用，拿 `AppKey` / `SecretKey`
   （SecretKey 只显示一次）；
2. NexLoad →「网盘下载 → 绑定账号」填这两个值；
3. 点「生成授权链接」，浏览器里登录百度账号并授权。这里用的是 `redirect_uri=oob`，
   授权完成后百度**直接在页面上显示一个 code**，不需要公网回调地址；
4. 把 code 粘回来换 `refresh_token`，绑定完成。

绑定时会真的调一次接口校验，不通过不会存库。之后掉登录态，在账号卡片上点
「重新校验」即可，不用重新绑。

能干什么：浏览网盘目录、双击文件加入下载队列；「文件管理」里右键文件可以传回网盘。
注意非会员的网页端下载有体积上限，上传也受账号策略限制。

---

## 7. FTP / SFTP

「FTP / SFTP」页 →「添加服务器」：协议、主机、端口、用户名，密码或**私钥 + 口令**，
可设根路径、FTPS、被动模式。

- 单连接顺序下载，别指望像 HTTP 那样多线程打满带宽——很多 FTP 服务端本来也会限连接数；
- 支持续传；
- 和 BT / HTTP 是分开的槽，不会互相挤。

---

## 8. 文件管理

浏览的是下载目录（Docker 里就是挂载进去的 `/downloads`）。

**所有操作都在右键菜单里**，点空白处也有：

| 操作 | 位置 |
|---|---|
| 下载到本地浏览器 | 文件右键 |
| 打包下载（多选） | 勾选后右键 → 打包 |
| 移动到… | 文件 / 文件夹右键 |
| 删除 | 右键（文件夹可选递归） |
| 上传文件、新建文件夹 | 空白处右键 |

列表里不会出现 `.bili/` 临时目录，以及 `.merging` / `.uploading` 这类半成品文件。

---

## 9. 设置项说明

### 下载

| 键 | 默认 | 说明 |
|---|---|---|
| `download_dir` | `./downloads` | 下载根目录（文件管理也看这里） |
| `threads` | 8 | 单个 HTTP 任务的并发连接数 |
| `block_mb` | 8 | 分块大小（MB），越大越省请求、越小越均匀 |
| `max_tasks_http` / `max_tasks_bt` / `max_tasks_cloud` | 2 / 2 / 2 | 分开的并发槽 |
| `cloud_threads` | 2 | 网盘并发，别调大（115 这类风控很严） |
| `retries` | 3 | 失败重试次数 |
| `reserve_ratio` | 0.1 | 磁盘预留比例，剩余空间低于此就拒新任务 |
| `mirrors` | 3 个 GitHub 镜像 | GitHub 链接自动套用，可在设置里测速 / 增删 |

### BT

| 键 | 默认 | 说明 |
|---|---|---|
| `bt_port` | 6881 | 监听端口（不做 UPnP 打洞，得自己在路由器放行） |
| `bt_dht` | true | DHT / PEX / LSD；私有种子会被自动排除 |
| `bt_dht_nodes` | 空 | 留空用内置，国内常连不上，可以填 `host:port` 逗号分隔 |
| `bt_upload_limit_kb` | 512 | 上传限速。BT 必须上传才换得到下载，但别不限 |
| `bt_connections_limit` | 200 | 全局连接数 |
| `bt_seed_after_finish` | false | 完成后继续做种？这是下载器不是做种机 |
| `bt_metadata_timeout` | 600 | 磁力拿不到元数据的容忍时长（秒），超时判失败且**不自动重试** |
| `bt_trackers` | 20 条公共 tracker | 裸磁力（不带 `tr=`）会自动补上；种子自带 tracker 时不覆盖 |

### B 站

| 键 | 说明 |
|---|---|
| `bili_qn` | 0 = 自动（登录了就取最高档）；也可固定 480P / 720P / 1080P / 4K… |

### 邮件提醒

填 SMTP 主机 / 端口 / 加密方式（ssl=465、starttls=587、none=明文）、用户名、**授权码**
（不是邮箱密码）、发件人、收件人（逗号分隔）。可以分别开关「完成通知」「失败通知」，
同一批任务在 `mail_batch_window`（默认 30 秒）内完成会**合并成一封**。
设置页有「发送测试邮件」，会同步等结果并直接告诉你哪里配错了。

### 外观

13 套配色 + 自定义背景图（PNG / JPEG / WebP，单张 ≤ 5 MB）。背景存在
`data/uploads/`，侧边栏和顶栏共用同一张图。

### 访问控制

见下一节。

---

## 10. 局域网与安全

三档模式：

| `access_mode` | 含义 |
|---|---|
| `private`（默认） | 只接受私有网段：127/8、10/8、172.16/12、192.168/16 |
| `custom` | 只接受 `access_cidrs` 里列的网段（逗号分隔，如 `192.168.1.0/24`） |
| `any` | 任何来源（**只在你清楚自己在做什么时用**） |

- 这台机器默认只监听 `127.0.0.1`；要局域网用，启动前 `set NEXLOAD_BIND=0.0.0.0`。
- **把自己锁在外面了**：设环境变量 `NEXLOAD_ACCESS_MODE=any` 重启一次就能进来，
  改完再从设置页改回去（环境变量优先于数据库）。
- `trust_proxy` 只在「前面有 nginx 之类的反代」时打开。直连对外时开着它，
  任何人都能伪造 `X-Forwarded-For` 绕过网段白名单。Docker 镜像里已经帮你设好。
- 登录失败会按 IP 限速（连续失败会指数退避封一段时间）。

---

## 11. 数据、备份、升级

```
data/                     ← 全部状态都在这里，备份就备它
  nexload.db              ← 设置、任务、B 站登录态、网盘凭据
  nexload.db-wal / -shm   ← SQLite WAL，一起拷
  uploads/                ← 自定义背景图
downloads/                ← 下载的文件（Docker 里映射到宿主机）
.python/                  ← 一键安装自动装的 Python（可以删，删了重装即可）
venv/                     ← 依赖环境（可以删，删了重装即可）
```

- **备份**：停掉服务，把 `data/` 整个拷走。热备份要么停服务，要么用
  `sqlite3 nexload.db ".backup backup.db"`。
- **升级**：换掉代码 / 拉新镜像，**保留 `data/` 和 `downloads/`**，重启。
  数据库结构由 alembic 自动迁移，不用手动改。
- Docker 升级：`docker pull wwrcdcd/nexload:v0.2.0 && docker compose up -d`，
  任务会在启动时自动恢复排队。

---

## 12. 常见问题

| 症状 | 原因 / 处理 |
|---|---|
| `pip install` 报 `No matching distribution found for libtorrent` | 你的 Python 是 3.14+。删掉 `venv\` 重跑「一键安装.cmd」，它会用 3.12（Linux 上 `rm -rf venv && ./install.sh`） |
| Linux：`./install.sh: Permission denied` | 权限位丢了（用别的工具解压/传文件时常见）：`chmod +x install.sh start.sh` |
| Linux：`python3 -m venv` 报 ensurepip is not available | Debian/Ubuntu 缺 `python3-venv`。不用手动装——`install.sh` 会自动用 `--without-pip` + `get-pip.py` 绕过，全程不需要 sudo |
| Alpine / musl 上装不上 libtorrent | musl 没有预编译 wheel，用 Docker 方式 |
| 双击 `一键安装.cmd` 一闪而过 | 在 cmd 里手动跑一遍看报错：`一键安装.cmd`（或在项目根目录 `powershell -ExecutionPolicy Bypass -File scripts\install.ps1`） |
| 双击 `启动.cmd` 说没装依赖 | 先跑 `一键安装.cmd` |
| 页面打不开 / 端口被占 | 换端口：`set NEXLOAD_PORT=9000` 再启动；Docker 改 `-p` 左侧 |
| 别的设备访问不了 | ① 启动时 `NEXLOAD_BIND=0.0.0.0`；② 检查「设置 → 访问控制」，`private` 只放私有网段；③ 防火墙 |
| 忘了密码 | `venv\Scripts\python.exe scripts\reset_password.py` 后重启 |
| 任务一直 `queued` | 并发槽满了（默认 HTTP 2 / BT 2 / 网盘 2），等前一个跑完，或去设置里调大 |
| BT 一点速度都没有 | ① 路由器放行 `bt_port`（默认 6881）；② 换一批 DHT 节点；③ 冷门种子可能真的没人做种；④ 运营商封 UDP 时 BT 会很难 |
| 磁力 10 分钟后失败 | 拿不到元数据（没 peer）。这是有意不自动重试的——立刻重试也不会变好 |
| B 站只有 480P | ① 没登录：设置里扫码登录；② **登录后要重新解析一次**；③ 视频本身最高就 480P |
| B 站提示找不到 ffmpeg | 重跑「一键安装.cmd」（会装 `imageio-ffmpeg`），或把 `ffmpeg.exe` 放进 `.tools\` |
| B 站 4K / 1080P60 拿不到 | 需要账号有对应的大会员权限；番剧 / 课程（PGC）不支持 |
| 百度网盘下载失败 | 非会员网页端有体积上限；也可能授权过期，到「网盘下载」点「重新校验」 |
| 上传 / FTP 很慢 | 网盘和 FTP 都是单连接顺序传输，属于设计如此 |
| 磁盘满了任务报错 | 看「设置 → 下载 → 预留比例」，它会主动拒掉会写爆磁盘的任务 |
| 设置页改完没生效 | 大部分立刻生效；B 站画质类要重新解析一次任务 |

---

## 13. 环境变量速查

| 变量 | 作用 |
|---|---|
| `NEXLOAD_PASSWORD` | 首次启动的登录密码（已初始化过就不再起作用） |
| `NEXLOAD_PORT` | 监听端口，默认 8388（Docker 里是 8653 由 nginx 对外） |
| `NEXLOAD_BIND` | 绑定地址，默认 127.0.0.1；局域网用 `0.0.0.0` |
| `NEXLOAD_DATA_DIR` | 数据目录，默认 `./data` |
| `NEXLOAD_DOWNLOAD_DIR` | 下载目录，默认 `./downloads` |
| `NEXLOAD_ACCESS_MODE` | 覆盖访问模式：`private` / `custom` / `any`（锁死自己时的逃生口） |
| `NEXLOAD_TRUST_PROXY` | 反代后面设 `1`，直连对外时**必须**关掉 |
| `NEXLOAD_MIRRORS` | 覆盖默认 GitHub 镜像列表（逗号分隔） |
| `NEXLOAD_LOG_LEVEL` | 日志级别，默认 `INFO` |
| `NEXLOAD_PYTHON` | 一键安装用哪个 python.exe（复用已有 3.12 时用） |

---

有问题先看 [README](README.md) 的对应章节，还不行就开 issue，把**启动日志**贴上来。