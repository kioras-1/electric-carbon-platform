@echo off
setlocal
title 电碳融合系统 - 一键安装依赖

set "ROOT=%~dp0"
set "VENV=%ROOT%.venv"

echo ============================================================
echo   电碳知识图谱与决策融合平台 - Python 依赖一键安装
echo   工作目录: %ROOT%
echo ============================================================
echo.

where python >nul 2>&1
if errorlevel 1 (
    echo [错误] 未检测到 Python，请先安装 Python 3.11 或 3.12 并勾选 Add Python to PATH。
    pause
    exit /b 1
)

if not exist "%VENV%\Scripts\python.exe" (
    echo [1/4] 正在创建独立虚拟环境 .venv ...
    python -m venv "%VENV%"
    if errorlevel 1 (
        echo [错误] 虚拟环境创建失败，请检查 Python 安装是否完整。
        pause
        exit /b 1
    )
) else (
    echo [1/4] 检测到已有 .venv，跳过创建。
)

set "PY=%VENV%\Scripts\python.exe"

echo [2/4] 正在安装 PyTorch CPU 版本 ...
"%PY%" -m pip install --upgrade pip -i https://pypi.tuna.tsinghua.edu.cn/simple
"%PY%" -m pip install torch --index-url https://download.pytorch.org/whl/cpu
if errorlevel 1 (
    echo [提示] 官方 CPU 源较慢或失败，正在尝试清华镜像安装 torch ...
    "%PY%" -m pip install torch -i https://pypi.tuna.tsinghua.edu.cn/simple
)

echo [3/4] 正在安装系统依赖 requirements.txt ...
"%PY%" -m pip install -r "%ROOT%requirements.txt" -i https://pypi.tuna.tsinghua.edu.cn/simple
if errorlevel 1 (
    echo [错误] 依赖安装过程中出现报错，请检查网络或上方日志。
    pause
    exit /b 1
)

echo [4/4] 正在离线安装 spaCy 中文 NER 权重 ...
if exist "%ROOT%wheels\zh_core_web_sm-3.8.0-py3-none-any.whl" (
    "%PY%" -m pip install --no-deps "%ROOT%wheels\zh_core_web_sm-3.8.0-py3-none-any.whl"
) else (
    "%PY%" -m spacy download zh_core_web_sm
)

echo.
echo ============================================================
echo   全部依赖安装完成！现在可以双击「启动电碳融合系统.bat」运行。
echo ============================================================
pause
