@echo off
chcp 65001 >nul
setlocal EnableExtensions EnableDelayedExpansion

set "ROOT_DIR=%~dp0"
if "%ROOT_DIR:~-1%"=="\" set "ROOT_DIR=%ROOT_DIR:~0,-1%"

if exist "%ROOT_DIR%\.env.local" (
    for /f "usebackq tokens=1,* delims==" %%A in ("%ROOT_DIR%\.env.local") do (
        set "K=%%A"
        set "V=%%B"
        if defined K if not "!K:~0,1!"=="#" if not "!K:~0,1!"==";" (
            set "!K!=!V!"
        )
    )
)

set "PY_CMD="
call :find_python
if not defined PY_CMD (
    echo [错误] 未检测到可用的 Python 3 环境！
    echo 请先安装 Python 3.9+（勾选 Add Python to PATH），或配置 .env.local 中的 PYTHON_EXE。
    pause
    exit /b 1
)

%PY_CMD% "%ROOT_DIR%\napcat_setup\setup_napcat.py"
pause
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
