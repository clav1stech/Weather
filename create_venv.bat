@echo off
REM Installe les prerequis du projet sur un nouveau poste Windows — double-clic.
REM Cree un environnement virtuel (.venv\) puis installe requirements.txt.
REM Cherche Python dans l'ordre : Anaconda utilisateur, Anaconda partage, PATH.
setlocal

set "PY=%USERPROFILE%\anaconda3\python.exe"
if not exist "%PY%" set "PY=C:\Users\Public\Anaconda3\python.exe"
if not exist "%PY%" set "PY=python"

cd /d "%~dp0"

REM --- Environnement virtuel ---
if not exist "%~dp0.venv\Scripts\python.exe" (
    echo [*] Creation du venv ^(.venv\^)...
    "%PY%" -m venv "%~dp0.venv"
    if errorlevel 1 (
        echo [X] Echec de la creation du venv. Python 3 est-il installe ^(https://www.python.org^) ?
        pause
        exit /b 1
    )
)

REM --- Dependances ---
echo [*] Mise a jour de pip et installation des dependances ^(requirements.txt^)...
"%~dp0.venv\Scripts\python.exe" -m pip install --upgrade pip
"%~dp0.venv\Scripts\python.exe" -m pip install -r "%~dp0requirements.txt"
if errorlevel 1 (
    echo [X] Echec de l'installation des dependances.
    pause
    exit /b 1
)

REM --- Garde git : refuse le commit d'un parquet suivi (copies gelees) ---
git config core.hooksPath .githooks

echo.
echo [OK] Environnement pret. Lance le dashboard avec lancer_dashboard_PC.bat
pause
