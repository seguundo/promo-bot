@echo off
start "" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0bot.py"
echo PromoBot ligado (roda em segundo plano). Log: %~dp0promobot.log
timeout /t 4 >nul
