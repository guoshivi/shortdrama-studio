@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo 正在启动 ShortDrama Studio Web 控制台 (http://127.0.0.1:8765)...
"%~dp0.venv\Scripts\shortdrama.exe" serve --host 127.0.0.1 --port 8765
pause
