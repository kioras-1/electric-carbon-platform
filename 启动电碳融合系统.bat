@echo off
setlocal
title 电碳知识图谱与决策融合平台 (:18109)

set "ROOT=%~dp0"
set "PY=%ROOT%.venv\Scripts\python.exe"
set "SERVER=%ROOT%ec\server"

if not exist "%PY%" (
    echo [提示] 未检测到虚拟环境 .venv，请先双击「一键安装依赖.bat」完成依赖安装。
    pause
    exit /b 1
)

echo ============================================================
echo   电碳知识图谱与决策融合平台
echo   项目目录: %ROOT%
echo   访问地址: http://127.0.0.1:18109
echo   注意: 请保持本窗口开启，关闭窗口将停止服务。
echo ============================================================
echo.

cd /d "%SERVER%"
start "" cmd /c "timeout /t 3 /nobreak >nul & start http://127.0.0.1:18109"
"%PY%" -u app.py
pause
