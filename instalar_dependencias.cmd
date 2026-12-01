@echo off
chcp 65001 > nul
title GestorArchivo - Instalador de Dependencias
cd /d "%~dp0"

echo ================================================================
echo   Instalando dependencias de GestorArchivo para este usuario
echo   (No requiere permisos de Administrador)
echo ================================================================
echo.

set "PYTHON_CMD="

py -c "import sys" >nul 2>&1
if %errorlevel% equ 0 (
    set "PYTHON_CMD=py"
    goto :install_deps
)

python -c "import sys" >nul 2>&1
if %errorlevel% equ 0 (
    set "PYTHON_CMD=python"
    goto :install_deps
)

echo [ERROR] No se encontro Python instalado en esta PC (ni 'py' ni 'python').
echo         Instala Python y volve a intentar.
echo.
pause
exit /b 1

:install_deps
echo [*] Usando interprete: %PYTHON_CMD%
echo.
%PYTHON_CMD% -m pip install -r requirements.txt --user

echo.
echo ================================================================
echo   Instalacion finalizada. Ya puedes ejecutar iniciar.cmd o iniciar_oculto.vbs
echo ================================================================
pause
