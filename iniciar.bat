@echo off
cd /d "%~dp0"
if not exist .env (
  echo Falta el archivo .env. Copia .env.example como .env y pon tu token.
  pause
  exit /b
)
if not exist .venv (
  echo Creando entorno de Python por primera vez...
  py -m venv .venv || python -m venv .venv
)
call .venv\Scripts\activate.bat
pip install -q -r requirements.txt
python bot.py
pause
