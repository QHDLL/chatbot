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

REM 3. 检查核心依赖是否就绪，缺失时自动安装
%PY_CMD% -c "import fastapi, uvicorn, aiosqlite, httpx, websockets, jwt, psutil" >nul 2>&1
if errorlevel 1 (
    echo [信息] 检测到首次运行或缺少依赖，正在自动安装 v1\requirements.txt ...
    %PY_CMD% -m pip install -r "%ROOT_DIR%\v1\requirements.txt"
    if errorlevel 1 (
        echo [错误] 依赖安装失败，请检查网络或手动执行：
        echo        %PY_CMD% -m pip install -r "%ROOT_DIR%\v1\requirements.txt"
        pause
        exit /b 1
    )
)

echo [信息] 正在启动 QQ AI 角色伴侣系统...
cd /d "%ROOT_DIR%\v1"
%PY_CMD% "%ROOT_DIR%\v1\main.py"
if errorlevel 1 pause
exit /b %errorlevel%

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
