@echo off
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0parar.ps1"
echo PromoBot parado.
timeout /t 3 >nul
