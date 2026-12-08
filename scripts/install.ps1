#Requires -Version 5.1
<#
  NexLoad 一键安装（Windows）

  ⚠ 本文件必须保存为 UTF-8 **带 BOM**。
  Windows PowerShell 5.1 读没有 BOM 的 UTF-8 会按 ANSI（GBK）解码：中文全乱，
  连语法都会被拆坏（报一堆"意外的标记"）。改完代码请确认文件头三个字节是 EF BB BF：

      $p = 'scripts\install.ps1'
      $t = [IO.File]::ReadAllText($p, [Text.UTF8Encoding]::new($false))
      [IO.File]::WriteAllText($p, $t, [Text.UTF8Encoding]::new($true))

  用法：双击 一键安装.cmd，或者
        powershell -ExecutionPolicy Bypass -File scripts\install.ps1

  做三件事：
    1. 找一个能用的 Python（3.11 / 3.12 / 3.13，64 位）；找不到就自动把
       3.12 装进本项目的 .python 目录，不动系统环境、不改 PATH；
    2. 建 venv、装 requirements.txt 里的依赖（PyPI 不通自动换国内镜像）；
    3. 校验 fastapi / libtorrent / ffmpeg 这些关键件能不能 import。

  为什么卡在 3.11~3.13：
    libtorrent 官方只发到 cp313 的 wheel。Python 3.14 上 pip 直接报
    "No matching distribution found for libtorrent"，整条 install 命令中断，
    一个依赖都装不上 —— 这是预编译包没覆盖 3.14，不是项目能绕过去的，
    所以宁可在项目里单独装一个 3.12。

  参数：
    -Yes         不询问，直接自动装 Python（无人值守 / 批处理用）
    -SkipDeps    只准备 Python 和 venv，不装依赖
    -PythonVersion  自动安装用哪个版本，默认 3.12.10（3.12 最后一个带安装包的版本）
#>
[CmdletBinding()]
param(
    [switch]$Yes,
    [switch]$SkipDeps,
    [string]$PythonVersion = '3.12.10'
)

# 故意用 Continue 而不是 Stop：PowerShell 5.1 在 Stop 下会把**任何**原生程序
# 写到 stderr 的内容（pip 的提示、python 的 traceback）当成终止性错误，
# 安装过程会被一条无害的警告直接打断。这里的错误判断统一走 $LASTEXITCODE + throw。
$ErrorActionPreference = 'Continue'
try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch { }

$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location $Root

$MinVer = [version]'3.11'
$MaxVer = [version]'3.14'          # 上界开区间：3.14 不可用
$VenvDir = Join-Path $Root 'venv'
$VenvPython = Join-Path $VenvDir 'Scripts\python.exe'
$Requirements = Join-Path $Root 'requirements.txt'

function Info($msg) { Write-Host $msg -ForegroundColor Cyan }
function Good($msg) { Write-Host $msg -ForegroundColor Green }
function Warn($msg) { Write-Host $msg -ForegroundColor Yellow }
function Bad($msg) { Write-Host $msg -ForegroundColor Red }

# ------------------------------------------------------------------ Python 探测

function Get-PythonInfo {
    param([string]$Exe)
    if (-not $Exe) { return $null }
    if (-not (Test-Path -LiteralPath $Exe -PathType Leaf)) { return $null }
    try {
        $out = & $Exe -c "import sys,struct;print('%d.%d.%d' % sys.version_info[:3]);print(struct.calcsize('P')*8)" 2>$null
    } catch {
        return $null
    }
    if ($LASTEXITCODE -ne 0 -or -not $out) { return $null }
    $lines = @($out)
    if ($lines.Count -lt 2) { return $null }
    $ver = $null
    try { $ver = [version]($lines[0].Trim()) } catch { return $null }
    $bits = 0
    try { $bits = [int]($lines[1].Trim()) } catch { return $null }
    return [pscustomobject]@{ Exe = $Exe; Version = $ver; Bits = $bits }
}

function Test-Usable($info) {
    if (-not $info) { return $false }
    return ($info.Bits -eq 64 -and $info.Version -ge $MinVer -and $info.Version -lt $MaxVer)
}

function Find-Python {
    $candidates = New-Object System.Collections.Generic.List[string]

    # 1) 用户显式指定
    if ($env:NEXLOAD_PYTHON) { $candidates.Add($env:NEXLOAD_PYTHON) }
    # 2) 上一次自动装的
    $candidates.Add((Join-Path $Root '.python\python.exe'))
    # 3) py 启动器（python.org 安装时自带），只问能用的三个版本
    if (Get-Command py -ErrorAction SilentlyContinue) {
        foreach ($v in @('3.12', '3.13', '3.11')) {
            try {
                $p = & py "-$v" -c "import sys;print(sys.executable)" 2>$null
                if ($LASTEXITCODE -eq 0 -and $p) {
                    $candidates.Add((@($p)[0]).Trim())
                }
            } catch { }
        }
    }
    # 4) PATH 里的 python
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd) { $candidates.Add($cmd.Source) }

    foreach ($c in $candidates) {
        $info = Get-PythonInfo $c
        if (-not $info) { continue }
        if (Test-Usable $info) { return $info }
        $script:Rejected += @($info)
    }
    return $null
}

# ------------------------------------------------------------------ 自动装 Python

function Install-Python {
    $target = Join-Path $Root '.python'
    $progress = $ProgressPreference
    $ProgressPreference = 'SilentlyContinue'   # 进度条一开，下载慢好几倍

    # 上次装到一半留下的目录会让解压/复制报"已存在"，先清掉
    if (Test-Path -LiteralPath $target) {
        Remove-Item -LiteralPath $target -Recurse -Force -ErrorAction SilentlyContinue
    }

    # 优先用 NuGet 包，不用官方 exe 安装器：
    #   · NuGet 包就是一个 zip，解压即用 —— 不写注册表、不要管理员权限、不碰 PATH；
    #   · 官方 exe 是 MSI 打包的，会不会真的安装取决于注册表里的"已安装"记录。
    #     机器上留一点残留（比如上次装到临时目录后手动删了文件夹）就会静默退出：
    #     退出码 0，但一个文件都没落地。实测踩到过，而且很难从日志看出来。
    #   · 顺带更小：14 MB vs 26 MB。
    $nupkg = Join-Path $env:TEMP "python-$PythonVersion.nupkg"
    $sources = @(
        "https://www.nuget.org/api/v2/package/python/$PythonVersion",
        "https://globalcdn.nuget.org/packages/python.$PythonVersion.nupkg"
    )
    $downloaded = $false
    if (Test-Path -LiteralPath $nupkg) {
        $downloaded = $true
    } else {
        foreach ($url in $sources) {
            try {
                Info "下载 Python $PythonVersion 运行时（约 14 MB）"
                Info "  $url"
                Invoke-WebRequest -Uri $url -OutFile $nupkg -UseBasicParsing -TimeoutSec 300
                $downloaded = $true
                break
            } catch {
                Warn "  这个源没下下来：$($_.Exception.Message)"
            }
        }
    }

    if ($downloaded) {
        try {
            Info "解压到 $target（只影响本项目，不改系统 PATH）"
            $staging = Join-Path $env:TEMP "python-$PythonVersion-unzip"
            if (Test-Path -LiteralPath $staging) { Remove-Item -LiteralPath $staging -Recurse -Force }
            Add-Type -AssemblyName System.IO.Compression.FileSystem
            [IO.Compression.ZipFile]::ExtractToDirectory($nupkg, $staging)
            $tools = Join-Path $staging 'tools'
            if (Test-Path -LiteralPath $tools) {
                New-Item -ItemType Directory -Force -Path $target | Out-Null
                Copy-Item -Path (Join-Path $tools '*') -Destination $target -Recurse -Force
            }
            Remove-Item -LiteralPath $staging -Recurse -Force -ErrorAction SilentlyContinue
        } catch {
            Warn "  解压失败：$($_.Exception.Message)"
        }
        $exe = Join-Path $target 'python.exe'
        if (Test-Path -LiteralPath $exe) {
            $ProgressPreference = $progress
            return (Get-PythonInfo $exe)
        }
        Warn '  NuGet 包解出来的东西不对，改用官方安装包兜底'
    }

    # 兜底：官方 exe 安装器（同版本有残留时可能静默退出，所以只当备份方案）
    $name = "python-$PythonVersion-amd64.exe"
    $installer = Join-Path $env:TEMP $name
    $exeSources = @(
        "https://www.python.org/ftp/python/$PythonVersion/$name",
        "https://mirrors.huaweicloud.com/python/$PythonVersion/$name"
    )
    if (-not (Test-Path -LiteralPath $installer)) {
        $got = $false
        foreach ($url in $exeSources) {
            try {
                Info "下载 $url"
                Invoke-WebRequest -Uri $url -OutFile $installer -UseBasicParsing -TimeoutSec 300
                $got = $true
                break
            } catch {
                Warn "  这个源没下下来：$($_.Exception.Message)"
            }
        }
        if (-not $got) {
            $ProgressPreference = $progress
            throw "Python 运行时下载失败。可以手动装一个 3.12（https://www.python.org/downloads/），再重新运行本脚本。"
        }
    }
    $ProgressPreference = $progress

    Info "安装到 $target"
    $argList = @(
        '/quiet',
        'InstallAllUsers=0',
        "TargetDir=$target",
        'PrependPath=0',
        'Include_launcher=0',
        'Shortcuts=0',
        'AssociateFiles=0',
        'Include_doc=0',
        'Include_test=0',
        'Include_pip=1'
    )
    $proc = Start-Process -FilePath $installer -ArgumentList $argList -Wait -PassThru
    $exe = Join-Path $target 'python.exe'
    if (-not (Test-Path -LiteralPath $exe)) {
        throw "Python 安装没成功（退出码 $($proc.ExitCode)）。可以手动装一个 3.12 再运行本脚本，或者设置 NEXLOAD_PYTHON 指向已有的 python.exe。"
    }
    return (Get-PythonInfo $exe)
}

# ------------------------------------------------------------------ venv

function Remove-Venv {
    if (Test-Path -LiteralPath $VenvDir) {
        Warn '现有的 venv 用不了，删掉重建'
        Remove-Item -LiteralPath $VenvDir -Recurse -Force
    }
}

function Test-Pip {
    try {
        & $VenvPython -m pip --version *> $null
        return ($LASTEXITCODE -eq 0)
    } catch {
        return $false
    }
}

# ------------------------------------------------------------------ 主流程

$script:Rejected = @()

# 任何 throw 都收敛成一行红字：PowerShell 的调用栈对普通用户毫无用处，
# 只会把真正的原因埋在中间。
trap {
    Bad ''
    Bad "[X] 安装失败：$($_.Exception.Message)"
    Bad '  （zip 里的 启动说明.txt 第七节有常见故障的处理办法）'
    exit 1
}

Info '=========================================='
Info ' NexLoad 安装程序'
Info '=========================================='
Info "项目目录：$Root"
Info ''

# 1. Python
$python = Find-Python
if (-not $python) {
    foreach ($r in ($script:Rejected | Sort-Object Version -Unique)) {
        Warn "跳过不可用的 Python $($r.Version)（$($r.Bits) 位）：$($r.Exe)"
    }
    Warn ''
    Warn "没找到可用的 Python。这个项目需要 3.11 ~ 3.13 的 64 位 Python："
    Warn '  · libtorrent（BT 下载引擎）只提供到 Python 3.13 的预编译包；'
    Warn '  · 在 3.14 上装依赖会直接失败，一个包都装不上。'
    Warn ''
    if (-not $Yes) {
        $answer = Read-Host "现在自动下载并安装 Python $PythonVersion 吗？（装进本项目 .python 目录，约 26 MB）[Y/n]"
        if ($answer -match '^\s*[nN]') {
            throw "已取消。装好 Python 3.12 后重新运行本脚本，或设置 NEXLOAD_PYTHON 指向 python.exe。"
        }
    }
    $python = Install-Python
    if (-not (Test-Usable $python)) {
        throw "自动安装的 Python 不可用，请手动装一个 3.12 再试。"
    }
}
Good "Python $($python.Version)（64 位）：$($python.Exe)"
Info ''

# 2. venv
if (Test-Path -LiteralPath $VenvPython) {
    $venvInfo = Get-PythonInfo $VenvPython
    if ((Test-Usable $venvInfo) -and (Test-Pip)) {
        Good "venv 已就绪：Python $($venvInfo.Version)"
    } else {
        if ($venvInfo -and -not (Test-Usable $venvInfo)) {
            Warn "venv 里的 Python 是 $($venvInfo.Version)，不在 3.11~3.13 范围内"
        } else {
            Warn 'venv 里没有 pip'
        }
        Remove-Venv
    }
}

if (-not (Test-Path -LiteralPath $VenvPython)) {
    # 精简版 / 便携版 Python 可能整个没有 venv 模块，让它报 "No module named venv"
    # 用户看不懂，这里提前说清楚。
    & $python.Exe -c "import venv" *> $null
    if ($LASTEXITCODE -ne 0) {
        throw "这个 Python 没有 venv 模块（多半是精简版或绿色版）：$($python.Exe)。请装一个官方安装包（python.org），或者删掉 .python 目录让脚本重新装一个。"
    }
    Info '创建虚拟环境 venv\ ...'
    & $python.Exe -m venv $VenvDir
    if (-not (Test-Path -LiteralPath $VenvPython)) {
        throw "创建 venv 失败：$VenvPython 不存在"
    }
    # venv 自带的 pip 版本往往很旧，先升一下（失败不致命，后面装依赖还会用到它）
    try { & $VenvPython -m pip install --upgrade pip --disable-pip-version-check --quiet } catch { }
}

if (-not (Test-Pip)) {
    Info 'venv 里缺 pip，尝试补装...'
    try { & $VenvPython -m ensurepip --upgrade *> $null } catch { }
    if (-not (Test-Pip)) {
        Remove-Venv
        Info '重建虚拟环境 venv\ ...'
        & $python.Exe -m venv $VenvDir
        try { & $VenvPython -m ensurepip --upgrade *> $null } catch { }
    }
    if (-not (Test-Pip)) {
        throw 'venv 里始终装不上 pip，请删掉 venv 目录后重试。'
    }
}

# 3. 依赖
if ($SkipDeps) {
    Warn '（-SkipDeps）跳过依赖安装'
} else {
    Info ''
    Info '安装依赖（首次约 150 MB，国内网络可能要几分钟）...'
    $pipArgs = @('install', '--disable-pip-version-check', '-r', $Requirements)
    $installed = $false
    $indexes = @(
        [pscustomobject]@{ Url = ''; Label = '官方 PyPI' },
        [pscustomobject]@{ Url = 'https://pypi.tuna.tsinghua.edu.cn/simple'; Label = '清华镜像' },
        [pscustomobject]@{ Url = 'https://mirrors.aliyun.com/pypi/simple'; Label = '阿里云镜像' }
    )
    foreach ($idx in $indexes) {
        $pipCall = $pipArgs
        if ($idx.Url) {
            $pipCall = $pipArgs + @('-i', $idx.Url)
            Warn "官方源不通，改用$($idx.Label)重试..."
        }
        & $VenvPython -m pip @pipCall
        if ($LASTEXITCODE -eq 0) { $installed = $true; break }
    }
    if (-not $installed) {
        throw "依赖没装上。可以自己执行：`n  venv\Scripts\python.exe -m pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple"
    }
}

# 4. 校验（-SkipDeps 时没装依赖，没什么可校验的）
if (-not $SkipDeps) {
    Info ''
    Info '校验安装结果...'
    $probe = & $VenvPython -c "import fastapi,uvicorn,sqlalchemy,alembic,argon2,paramiko,psutil,libtorrent,imageio_ffmpeg;print('deps-ok')" 2>&1
    if (($probe -join "`n") -notmatch 'deps-ok') {
        Bad ($probe -join "`n")
        throw '依赖装完了但有模块 import 不了，把上面的报错发我看看。'
    }
    & $VenvPython -c "import sys,libtorrent,imageio_ffmpeg;print('  Python    ', sys.version.split()[0]);print('  libtorrent', getattr(libtorrent,'__version__','?'));print('  ffmpeg    ', imageio_ffmpeg.get_ffmpeg_exe())"
}

# 5. 前端产物
$distIndex = Join-Path $Root 'web\dist\index.html'
if (Test-Path -LiteralPath $distIndex) {
    Good '  前端产物  web/dist 已就绪'
} else {
    Warn '  web/dist 不存在：这不是正常发布的包，需要自己 npm run build'
}

Info ''
Good '=========================================='
Good ' 安装完成'
Good '=========================================='
Info '双击「启动.cmd」（或 scripts\run.cmd）启动。'
Info '首次启动会打印一个随机密码，也可以先设 NEXLOAD_PASSWORD 环境变量。'
Info ''