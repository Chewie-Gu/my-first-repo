@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion
title AI 学习助手（追问式）· 启动器
cd /d "%~dp0"

if not exist "src\backend\app.py" (
    echo [错误] 没有找到程序文件 src\backend\app.py。
    echo.
    echo        本文件必须放在项目根目录（和 src、data、requirements.txt 同一层）才能运行。
    echo        如果你只收到了这一个 .bat，需要向对方索要整个项目文件夹或压缩包。
    echo.
    pause
    exit /b 1
)

echo ============================================
echo    AI 学习助手（追问式）· 一键启动
echo ============================================
echo.

rem ---------- 1. 找 Python ----------
set "PY="
if exist ".venv\Scripts\python.exe" (
    set "PY=.venv\Scripts\python.exe"
    echo [1/4] 找到已有虚拟环境 .venv
    goto :check_deps
)

where py >nul 2>nul
if not errorlevel 1 (
    py -3 -c "import sys;sys.exit(0 if sys.version_info>=(3,11) else 1)" >nul 2>nul
    if not errorlevel 1 set "PY=py -3"
)
if not defined PY (
    where python >nul 2>nul
    if not errorlevel 1 (
        python -c "import sys;sys.exit(0 if sys.version_info>=(3,11) else 1)" >nul 2>nul
        if not errorlevel 1 set "PY=python"
    )
)
if not defined PY (
    echo [错误] 没有找到 Python 3.11 或更高版本。
    echo.
    echo        请先安装 Python：https://www.python.org/downloads/
    echo        安装时务必勾选 "Add Python to PATH"，装完重新双击本文件。
    echo.
    pause
    exit /b 1
)

echo [1/4] 找到 Python：%PY%
echo [2/4] 首次运行，正在创建虚拟环境 .venv（约 10 秒）...
%PY% -m venv .venv
if errorlevel 1 (
    echo.
    echo [错误] 创建虚拟环境失败，请检查 Python 安装是否完整。
    pause
    exit /b 1
)
set "PY=.venv\Scripts\python.exe"

:check_deps
rem ---------- 2. 装依赖（装过一次就跳过） ----------
if exist ".venv\.deps_ok" (
    echo [3/4] 依赖已就绪
) else (
    echo [3/4] 正在安装依赖，首次约 1-3 分钟，请不要关闭窗口...
    if exist "wheels\" (
        echo       检测到离线依赖目录 wheels\，优先从本地安装
        "%PY%" -m pip install --no-index --find-links wheels -r requirements.txt
    ) else (
        "%PY%" -m pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
    )
    if errorlevel 1 (
        echo.
        echo [错误] 依赖安装失败。常见原因：
        echo        1. 网络不通 —— 换网络后重试，或把依赖换成能访问的镜像源
        echo        2. 权限不足 —— 把整个文件夹放到 D 盘或桌面再试
        echo.
        pause
        exit /b 1
    )
    echo ok> ".venv\.deps_ok"
    echo       依赖安装完成
)

rem ---------- 3. 配置文件 ----------
if not exist ".env" (
    if exist ".env.example" (
        copy /y ".env.example" ".env" >nul
        echo [4/4] 已根据模板生成 .env：不填 API Key 也能完整演示（回答取自课件原文）
    ) else (
        echo [4/4] 未找到 .env，将使用默认配置
    )
) else (
    echo [4/4] 已存在 .env
)

rem ---------- 4. 端口已占用则直接开页面 ----------
netstat -ano | findstr ":8000" | findstr "LISTENING" >nul 2>nul
if not errorlevel 1 (
    echo.
    echo [提示] 8000 端口已有服务在运行，直接打开页面。
    start "" "src\frontend\index.html"
    ping -n 3 127.0.0.1 >nul
    exit /b 0
)

rem ---------- 5. 起服务，就绪后自动开浏览器 ----------
echo.
echo 正在启动服务，就绪后会自动打开浏览器页面。
echo 使用期间请保持本窗口开启；关闭本窗口即停止服务。
echo.
start "" /b powershell -NoProfile -ExecutionPolicy Bypass -Command "$u='http://127.0.0.1:8000/health'; for($i=0;$i -lt 60;$i++){ try{ if((Invoke-WebRequest -Uri $u -UseBasicParsing -TimeoutSec 2).StatusCode -eq 200){ Start-Process (Join-Path (Get-Location) 'src\frontend\index.html'); break } }catch{}; Start-Sleep -Milliseconds 500 }"

"%PY%" src\backend\app.py

echo.
echo 服务已停止。如需重新开始，再次双击本文件即可。
pause
