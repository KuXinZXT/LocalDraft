@echo off
rem 双击启动本地轮抓。日志在 data\app.log
cd /d "%~dp0"
if exist "%~dp0.venv\Scripts\pythonw.exe" (
  start "" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0run.py"
) else (
  start "" pythonw "%~dp0run.py"
)
