@echo off
chcp 65001 > nul
title GestorArchivo - Lanzador de Servidores
cd /d "%~dp0"

echo ==================================================
echo   Iniciando GestorArchivo (Backend + Frontend)...
echo ==================================================
echo.

set "PYTHON_CMD="
set "CHECK_DEPS=import importlib.util, sys; sys.exit(0 if importlib.util.find_spec('uvicorn') and importlib.util.find_spec('streamlit') else 1)"

py -c "%CHECK_DEPS%" >nul 2>&1
if %errorlevel% equ 0 (
    set "PYTHON_CMD=py"
    goto :run_app
)

python -c "%CHECK_DEPS%" >nul 2>&1
if %errorlevel% equ 0 (
    set "PYTHON_CMD=python"
    goto :run_app
)

py -c "import sys" >nul 2>&1
if %errorlevel% equ 0 (
    set "PYTHON_CMD=py"
    goto :run_app
)

python -c "import sys" >nul 2>&1
if %errorlevel% equ 0 (
    set "PYTHON_CMD=python"
    goto :run_app
)

echo [ERROR] No se encontro Python instalado en esta PC (ni 'py' ni 'python').
echo         Instala Python y volve a intentar.
echo.
pause
exit /b 1

:run_app
echo [*] Usando interprete: %PYTHON_CMD%
echo.
set "PYTHONIOENCODING=utf-8"
set "PYTHONUTF8=1"

%PYTHON_CMD% launcher.py
if %errorlevel% neq 0 (
    echo.
    echo ================================================================
    echo [!] Es posible que falten paquetes en este usuario de Windows.
    echo [*] Instalando dependencias automaticamente (sin permisos de Admin)...
    echo ================================================================
    echo.
    %PYTHON_CMD% -m pip install -r requirements.txt --user
    echo.
    echo [*] Reintentando iniciar GestorArchivo...
    echo.
    %PYTHON_CMD% launcher.py
)

echo.
echo ==================================================
echo   El servidor se ha detenido.
echo ==================================================
pause
