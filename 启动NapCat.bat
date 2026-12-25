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

set "FOUND_BAT="
if defined NAPCAT_BAT if exist "%NAPCAT_BAT%" set "FOUND_BAT=%NAPCAT_BAT%"
if not defined FOUND_BAT if defined NAPCAT_DIR if exist "%NAPCAT_DIR%\napcat.bat" set "FOUND_BAT=%NAPCAT_DIR%\napcat.bat"

if not defined FOUND_BAT (
    for %%D in (
        "%ROOT_DIR%\NapCat"
        "%ROOT_DIR%\..\NapCat"
        "C:\NapCat"
        "D:\NapCat"
        "E:\NapCat"
        "C:\softwares\NapCat"
        "D:\softwares\NapCat"
        "E:\softwares\NapCat"
    ) do (
        if not defined FOUND_BAT (
            if exist "%%~D\napcat.bat" (
                set "FOUND_BAT=%%~D\napcat.bat"
            ) else if exist "%%~D" (
                for /d %%S in ("%%~D\NapCat*") do (
                    if not defined FOUND_BAT if exist "%%~S\napcat.bat" (
                        set "FOUND_BAT=%%~S\napcat.bat"
                    )
                )
            )
        )
    )
)

if not defined FOUND_BAT (
    echo [提示] 未自动检测到 NapCat 的 napcat.bat。
    echo 请复制 .env.local.example 为 .env.local，并设置：
    echo   NAPCAT_BAT=你的NapCat目录\napcat.bat
    pause
    exit /b 1
)

for %%F in ("%FOUND_BAT%") do set "FOUND_DIR=%%~dpF"
echo [信息] 正在启动 NapCat: %FOUND_BAT%
cd /d "%FOUND_DIR%"
start "" "%FOUND_BAT%"
exit /b 0
