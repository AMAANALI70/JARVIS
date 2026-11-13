@echo off
REM One-time setup: virtual environment, dependencies, local model, .env file.
cd /d "%~dp0"
where uv >nul 2>nul && (uv venv .venv --python 3.13 && uv pip install --python .venv\Scripts\python.exe -r requirements.txt) || (python -m venv .venv && .venv\Scripts\pip install -r requirements.txt)
where ollama >nul 2>nul && ollama pull qwen2.5:3b
if not exist .env copy .env.example .env
.venv\Scripts\python.exe scripts\make_icons.py
.venv\Scripts\python.exe -m jarvis --install
echo.
echo Setup done. JARVIS is in your Start Menu and on your Desktop, and starts at login.
echo Put your cloud API key in .env, then open JARVIS.
pause
