@echo off
rem Ocean go 工作台：双击启动，浏览器打开 http://127.0.0.1:8180/
rem 用项目自己的 .venv 解释器（PATH 上的 python 是 LibreOffice 自带的，没有 FastAPI）；
rem PYTHONPATH 指到本目录，这样在哪个目录双击都能起。
rem 关掉这个窗口就是停掉服务；改了 app 里的 Python 代码后要关掉重开才能生效（页面样式不用，刷新即可）。
title Ocean go 工作台 (端口 8180)
cd /d "%~dp0"
set "PYTHONPATH=%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo [错误] 没找到 .venv\Scripts\python.exe。先在项目目录里运行: uv venv ^&^& uv pip install -r requirements.lock.txt
  pause
  exit /b 1
)
rem 4 秒后自动用默认浏览器打开工作台（给服务留出启动时间）
start "" /min cmd /c "timeout /t 4 /nobreak >nul & start http://127.0.0.1:8180/"
".venv\Scripts\python.exe" -m app.pipeline serve --port 8180
pause
