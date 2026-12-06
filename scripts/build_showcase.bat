@echo off
rem Rebuild the public demo (showcase/) from real runs, then pack it into showcase/workbench/worker.js.
rem Needs .env with ZHIHU_ACCESS_SECRET (the research example refuses to write a snapshot-only run)
rem and build/ already built (python -m app.pipeline build --skip-data). About 3 to 5 minutes; a dozen Zhihu calls.
chcp 65001 >nul
cd /d "%~dp0.."
set "PYTHONPATH=%CD%"
set "PY=.venv\Scripts\python.exe"
if not exist "%PY%" ( echo [错误] 没找到 %PY% & pause & exit /b 1 )

echo [1/4] 日本精华调研示例（实时知乎：错位卡 + 问过来人）
"%PY%" showcase\workbench\prepare-research.py || goto :fail
echo [1a/4] 上新任务示例（AI 总监 + 四个专员，日本精华）
"%PY%" showcase\workbench\prepare-launch.py || goto :fail
echo [1b/4] 开放市场示例（韩国宠物烘干箱）与追问回放
"%PY%" showcase\workbench\prepare-plus.py || goto :fail
echo [2/4] 德国询盘调研示例
"%PY%" showcase\workbench\prepare-trade-research.py || goto :fail
echo [3/4] 三个场景的回放、洞察、对比、分发与运行环境说明
"%PY%" showcase\workbench\prepare.py || goto :fail
echo [4/4] 打包 worker.js
"%PY%" showcase\workbench\prepare-checklists.py || goto :fail
node showcase\workbench\build-worker.cjs || goto :fail
"%PY%" scripts\check_showcase.py || goto :fail
echo 完成。把 showcase\workbench\worker.js 重新部署即可。
pause
exit /b 0

:fail
echo [失败] 上一步出错，演示数据没有全部更新。
pause
exit /b 1
