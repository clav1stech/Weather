@echo off
REM Lance le dashboard neige (Megeve) Streamlit en local (Windows) - double-clic.
REM Cherche Python dans l'ordre : venv du projet (cree par create_venv.bat), Anaconda utilisateur, Anaconda partage, PATH.
setlocal

set "PY=%~dp0.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=%USERPROFILE%\anaconda3\python.exe"
if not exist "%PY%" set "PY=C:\Users\Public\Anaconda3\python.exe"
if not exist "%PY%" set "PY=python"

REM Mode local force : active la page "Lancer le pipeline".
set WEATHER_LOCAL=1

cd /d "%~dp0"
"%PY%" -m streamlit run "%~dp0snow_app.py"

pause
