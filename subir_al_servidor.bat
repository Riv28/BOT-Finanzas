@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
title Subir bot de finanzas a la nube

rem ---- Datos del servidor (se guardan en servidor.txt para la proxima vez) ----
if exist servidor.txt (
  for /f "usebackq tokens=1,* delims==" %%a in ("servidor.txt") do set "%%a=%%b"
)
rem Si lo guardado no es una IP valida (ej. 123.45.67.89), se vuelve a preguntar.
if defined IP (
  echo %IP%| findstr /r /x "[0-9]*\.[0-9]*\.[0-9]*\.[0-9]*" >nul || set "IP="
)
:pedir_ip
if not defined IP (
  echo.
  echo La IP aparece en Oracle: Compute ^> Instances ^> su maquina ^> "Public IP address".
  echo Se ve asi: 129.146.25.87
  set /p IP=IP publica del servidor de Oracle: 
)
set "IP=%IP: =%"
echo %IP%| findstr /r /x "[0-9]*\.[0-9]*\.[0-9]*\.[0-9]*" >nul || (
  echo "%IP%" no es una IP. Debe ser solo numeros y puntos.
  set "IP="
  goto pedir_ip
)

rem La llave: si hay un solo archivo .key en esta carpeta, se usa ese.
if defined LLAVE set "LLAVE=%LLAVE:"=%"
if defined LLAVE if not exist "%LLAVE%" set "LLAVE="
if not defined LLAVE (
  for %%k in ("%~dp0*.key") do set "LLAVE=%%~fk"
)
if not defined LLAVE (
  set /p LLAVE=Ruta de la llave privada ^(.key^), puedes arrastrar el archivo aqui: 
)
set "LLAVE=%LLAVE:"=%"
if not exist "%LLAVE%" (
  echo No encuentro la llave en: %LLAVE%
  pause & exit /b 1
)
echo Servidor: %IP%
echo Llave:    %LLAVE%
> servidor.txt echo IP=%IP%
>> servidor.txt echo LLAVE=%LLAVE%

rem ---- SSH exige que solo tu usuario pueda leer la llave ----
icacls "%LLAVE%" /inheritance:r /grant:r "%USERNAME%:R" >nul

set "SSH=ssh -i "%LLAVE%" -o StrictHostKeyChecking=accept-new ubuntu@%IP%"
set "SCP=scp -i "%LLAVE%" -o StrictHostKeyChecking=accept-new"

echo.
echo Asegurate de que la ventana del bot NO este abierta en este PC.
echo Si el bot corre en dos lugares a la vez, Telegram da error.
pause

echo.
echo ==^> Deteniendo el bot en el servidor...
%SSH% "mkdir -p ~/FinanzasPareja && (sudo systemctl stop finanzas-bot 2>/dev/null; true)" || goto error

rem ---- La base de datos de la NUBE es la buena: nunca se reemplaza ----
%SSH% "test -f ~/FinanzasPareja/finanzas.db || exit 3"
if errorlevel 255 goto error
if errorlevel 3 goto primera_vez

echo ==^> Trayendo copia actualizada de la base de datos a este PC...
%SCP% consolidar_db.py ubuntu@%IP%:~/FinanzasPareja/ || goto error
%SSH% "cd ~/FinanzasPareja && .venv/bin/python consolidar_db.py" || goto error
if exist finanzas.db move /y finanzas.db finanzas-pc-anterior.db >nul
if exist finanzas.db-wal del /q finanzas.db-wal
if exist finanzas.db-shm del /q finanzas.db-shm
%SCP% ubuntu@%IP%:~/FinanzasPareja/finanzas.db finanzas.db || goto error
set ARCHIVOS=bot.py nucleo.py db.py graficas.py config.py datos_iniciales.py pruebas.py consolidar_db.py requirements.txt instalar_servidor.sh .env
goto copiar

:primera_vez
echo ==^> Primera instalacion: se sube la base de datos de este PC.
if exist finanzas.db if exist .venv\Scripts\python.exe .venv\Scripts\python.exe consolidar_db.py
set ARCHIVOS=bot.py nucleo.py db.py graficas.py config.py datos_iniciales.py pruebas.py consolidar_db.py requirements.txt instalar_servidor.sh .env
if exist finanzas.db set ARCHIVOS=%ARCHIVOS% finanzas.db

:copiar
echo ==^> Copiando el codigo al servidor...
%SCP% %ARCHIVOS% ubuntu@%IP%:~/FinanzasPareja/ || goto error

echo.
echo ==^> Instalando en el servidor...
%SSH% "sed -i 's/\r$//' ~/FinanzasPareja/instalar_servidor.sh ~/FinanzasPareja/.env && bash ~/FinanzasPareja/instalar_servidor.sh" || goto error

echo.
echo Listo. Escribanle al bot en Telegram para comprobar que responde.
echo Desde ahora NO abran iniciar.bat en el PC, salvo que el servidor deje de funcionar.
pause
exit /b 0

:error
echo.
echo Algo fallo. Copia el mensaje de arriba y mandaselo a Claude.
echo Volviendo a encender el bot en el servidor con la version anterior...
%SSH% "sudo systemctl start finanzas-bot 2>/dev/null; true"
pause
exit /b 1
