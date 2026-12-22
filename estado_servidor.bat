@echo off
chcp 65001 >nul
cd /d "%~dp0"
for /f "usebackq tokens=1,* delims==" %%a in ("servidor.txt") do set "%%a=%%b"
set "LLAVE=%LLAVE:"=%"
echo Ultimos mensajes del bot en el servidor:
ssh -i "%LLAVE%" ubuntu@%IP% "systemctl is-active finanzas-bot; sudo journalctl -u finanzas-bot -n 25 --no-pager -o cat"
pause
