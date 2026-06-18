@echo off
setlocal
set SCRIPT_DIR=%~dp0
set DATA_DIR=%SCRIPT_DIR%data
set REPO_DIR=%SCRIPT_DIR%worldcup.json

if not exist "%DATA_DIR%" mkdir "%DATA_DIR%"

if not exist "%REPO_DIR%\.git" (
    echo Clonando repositorio pela primeira vez...
    git clone https://github.com/openfootball/worldcup.json.git "%REPO_DIR%"
) else (
    echo Atualizando repositorio...
    cd /d "%REPO_DIR%"
    git pull origin master
)

echo Copiando arquivos JSON...
copy /Y "%REPO_DIR%\2026\worldcup.json"        "%DATA_DIR%\worldcup.json"
copy /Y "%REPO_DIR%\2026\worldcup.groups.json" "%DATA_DIR%\worldcup.groups.json" 2>nul
copy /Y "%REPO_DIR%\2026\worldcup.teams.json"  "%DATA_DIR%\worldcup.teams.json"  2>nul
copy /Y "%REPO_DIR%\2026\worldcup.squads.json" "%DATA_DIR%\worldcup.squads.json" 2>nul

echo.
echo Dados atualizados com sucesso!
echo Abra http://localhost:8080 no navegador.
pause
