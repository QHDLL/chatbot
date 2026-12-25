@echo off
chcp 65001 >nul
echo 正在启动 QQ AI 角色伴侣系统...
"E:\softwares\Anaconda\python.exe" "%~dp0v1\main.py"
if %errorlevel% neq 0 pause
