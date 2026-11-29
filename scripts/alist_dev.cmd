@echo off
rem ALIST 开发环境（Docker）
rem
rem 为什么需要它：NexLoad 通过 WebDAV 接网盘，而 WebDAV 端点由 ALIST 提供。
rem 这样我们代码里不用内置任何网盘的逆向接口。
rem
rem 用法：
rem   scripts\alist_dev.cmd           启动（已存在就重启）
rem   scripts\alist_dev.cmd logs      看初始 admin 密码
rem   scripts\alist_dev.cmd stop      停止并删除容器
rem
rem 国内直连 Docker Hub 大概率连不上，这里默认走镜像源；
rem 镜像源失效时可以用环境变量覆盖，例如：
rem   set ALIST_IMAGE=docker.1ms.run/xhofe/alist:latest

setlocal
chcp 65001 >nul
cd /d "%~dp0.."

if "%~1"=="stop" (
    docker rm -f alist
    exit /b 0
)

if "%~1"=="logs" (
    docker logs alist 2>&1 | findstr /i "username password"
    exit /b 0
)

if "%ALIST_IMAGE%"=="" set "ALIST_IMAGE=docker.m.daocloud.io/xhofe/alist:latest"

if not exist ".alist\local" mkdir ".alist\local"

echo [*] 使用镜像 %ALIST_IMAGE%
docker pull %ALIST_IMAGE%
if errorlevel 1 (
    echo [!] 拉取失败。换一个镜像源试试：
    echo     set ALIST_IMAGE=docker.1ms.run/xhofe/alist:latest
    exit /b 1
)

docker rm -f alist >nul 2>&1
docker run -d --name alist --restart unless-stopped -p 5244:5244 ^
    -v "%CD%\.alist:/opt/alist/data" %ALIST_IMAGE%
if errorlevel 1 exit /b 1

echo.
echo [*] 等 ALIST 启动...
timeout /t 6 /nobreak >nul

echo [*] 管理界面 http://127.0.0.1:5244
echo [*] WebDAV    http://127.0.0.1:5244/dav
echo.
echo 初始账号密码（只打印一次，记下来）：
docker logs alist 2>&1 | findstr /i "username password"
echo.
echo 在 ALIST 里挂好网盘后，到 NexLoad 的「网盘下载」页绑定：
echo   地址   http://127.0.0.1:5244/dav
echo   用户名 admin
echo   密码   上面打印的那个

endlocal
