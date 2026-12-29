@echo off
chcp 65001 >nul
setlocal EnableExtensions EnableDelayedExpansion

set "ROOT_DIR=%~dp0"
if "%ROOT_DIR:~-1%"=="\" set "ROOT_DIR=%ROOT_DIR:~0,-1%"

REM 1. 加载可选的本地环境配置 (.env.local)
if exist "%ROOT_DIR%\.env.local" (
    for /f "usebackq tokens=1,* delims==" %%A in ("%ROOT_DIR%\.env.local") do (
        set "K=%%A"
        set "V=%%B"
        if defined K if not "!K:~0,1!"=="#" if not "!K:~0,1!"==";" (
            set "!K!=!V!"
        )
    )
)

REM 2. 自动探测可用的 Python 解释器
set "PY_CMD="
call :find_python
if not defined PY_CMD (
    echo [错误] 未检测到可用的 Python 3 环境！
    echo.
    echo 请任选以下方式解决：
    echo   1. 安装 Python 3.10+ 并勾选 "Add Python to PATH"
    echo   2. 在项目根目录复制 .env.local.example 为 .env.local，并填写 PYTHON_EXE=你的python.exe路径
    echo.
    pause
    exit /b 1
)

echo [信息] 使用 Python: %PY_CMD%

REM 3. 检查核心依赖是否就绪，缺失时自动安装（优先使用国内镜像源，失败自动切换）
%PY_CMD% -c "import fastapi, uvicorn, aiosqlite, httpx, websockets, jwt, psutil, aiohttp, numpy" >nul 2>&1
if errorlevel 1 (
    echo [信息] 检测到首次运行或缺少依赖，正在自动安装 v1\requirements.txt ...
    call :install_deps
    if errorlevel 1 (
        echo.
        echo [错误] 所有镜像源均安装失败，可能原因：
        echo   1. 网络断开或公司/校园网拦截
        echo   2. 开启了失效的系统代理（可在命令提示符运行 set HTTP_PROXY= ^& set HTTPS_PROXY= 后重试）
        echo.
        echo 可尝试手动执行：
        echo   %PY_CMD% -m pip install -r "%ROOT_DIR%\v1\requirements.txt" -i https://pypi.tuna.tsinghua.edu.cn/simple --trusted-host pypi.tuna.tsinghua.edu.cn --timeout 60
        pause
        exit /b 1
    )
)

echo [信息] 正在启动 chatbot...
cd /d "%ROOT_DIR%\v1"
set "CHATBOT_WRAPPER=1"
:run_server
%PY_CMD% "%ROOT_DIR%\v1\main.py"
set "EXIT_CODE=%errorlevel%"
if "%EXIT_CODE%"=="75" (
    echo.
    echo [信息] 收到面板重启指令，正在重新启动服务...
    timeout /t 1 /nobreak >nul
    goto :run_server
)
if not "%EXIT_CODE%"=="0" pause
exit /b %EXIT_CODE%

:find_python
if defined PYTHON_EXE (
    if exist "%PYTHON_EXE%" (
        set "PY_CMD="%PYTHON_EXE%""
        exit /b 0
    )
)
for %%P in (
    "%ROOT_DIR%\.venv\Scripts\python.exe"
    "%ROOT_DIR%\venv\Scripts\python.exe"
    "%ROOT_DIR%\v1\.venv\Scripts\python.exe"
) do (
    if exist "%%~P" (
        set "PY_CMD="%%~P""
        exit /b 0
    )
)
where python >nul 2>&1
if not errorlevel 1 (
    python -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>&1
    if not errorlevel 1 (
        set "PY_CMD=python"
        exit /b 0
    )
)
where py >nul 2>&1
if not errorlevel 1 (
    py -3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>&1
    if not errorlevel 1 (
        set "PY_CMD=py -3"
        exit /b 0
    )
)
for %%P in (
    "%CONDA_PREFIX%\python.exe"
    "%USERPROFILE%\anaconda3\python.exe"
    "%USERPROFILE%\miniconda3\python.exe"
    "%LOCALAPPDATA%\anaconda3\python.exe"
    "%LOCALAPPDATA%\miniconda3\python.exe"
    "C:\ProgramData\anaconda3\python.exe"
    "C:\ProgramData\miniconda3\python.exe"
    "D:\anaconda3\python.exe"
    "D:\miniconda3\python.exe"
    "E:\softwares\Anaconda\python.exe"
) do (
    if exist "%%~P" (
        set "PY_CMD="%%~P""
        exit /b 0
    )
)
exit /b 1

:install_deps
if exist "%ROOT_DIR%\v1\wheels\*.whl" (
    echo [信息] 检测到本地离线依赖包 v1\wheels，优先执行离线安装...
    %PY_CMD% -m pip install --no-index --find-links="%ROOT_DIR%\v1\wheels" -r "%ROOT_DIR%\v1\requirements.txt"
    if not errorlevel 1 (
        echo [信息] 离线依赖安装成功。
        exit /b 0
    )
    echo [警告] 本地离线安装失败（可能是当前 Python 版本未包含在离线包中），将自动切换在线镜像源...
)

if defined PIP_INDEX_URL (
    echo [信息] 使用 .env.local 指定的镜像源: !PIP_INDEX_URL!
    %PY_CMD% -m pip install -r "%ROOT_DIR%\v1\requirements.txt" -i "!PIP_INDEX_URL!" --timeout 60 --retries 3
    if not errorlevel 1 exit /b 0
    echo [警告] 指定镜像源安装失败，将自动切换备用镜像源...
)

for %%M in (
    "https://pypi.tuna.tsinghua.edu.cn/simple|pypi.tuna.tsinghua.edu.cn|清华源"
    "https://mirrors.aliyun.com/pypi/simple/|mirrors.aliyun.com|阿里云源"
    "https://mirrors.cloud.tencent.com/pypi/simple|mirrors.cloud.tencent.com|腾讯云源"
    "https://pypi.org/simple|pypi.org|PyPI官方源"
) do (
    for /f "tokens=1,2,3 delims=|" %%U in ("%%~M") do (
        echo [信息] 正在尝试通过 %%W ^(%%U^) 安装依赖...
        %PY_CMD% -m pip install -r "%ROOT_DIR%\v1\requirements.txt" -i "%%U" --trusted-host "%%V" --timeout 60 --retries 3
        if not errorlevel 1 (
            echo [信息] 依赖安装成功（来源：%%W）。
            exit /b 0
        )
        echo [警告] %%W 安装失败或超时，正在切换下一个源...
    )
)
exit /b 1
