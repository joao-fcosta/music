@echo off
:: O MSI App Player roda como administrador, entao o programa tambem precisa
net session >nul 2>&1
if %errorlevel% neq 0 (
    powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
    exit /b
)
cd /d "%~dp0"
python -m pip install -q -r requirements.txt
start "" pythonw musica_chat.py
