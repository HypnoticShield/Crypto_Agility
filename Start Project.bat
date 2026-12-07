@echo off
setlocal
title Crypto-Agility Orchestrator
cd /d "%~dp0"
rem 8001 so the container does not clash with a local dev backend on 8000
if not defined API_PORT set "API_PORT=8001"
if not defined DASHBOARD_PORT set "DASHBOARD_PORT=3000"
set "URL=http://localhost:%DASHBOARD_PORT%"

where docker >nul 2>&1
if errorlevel 1 (
  echo Docker Desktop is not installed. Get it from https://www.docker.com/products/docker-desktop/
  echo Then double-click this file again.
  goto fail
)

docker info >nul 2>&1
if not errorlevel 1 goto build
echo Starting Docker Desktop...
if exist "%ProgramFiles%\Docker\Docker\Docker Desktop.exe" start "" "%ProgramFiles%\Docker\Docker\Docker Desktop.exe"
set /a tries=0
:waitdocker
call :sleep 3
docker info >nul 2>&1
if not errorlevel 1 goto build
set /a tries+=1
if %tries% lss 60 goto waitdocker
echo Docker did not start. Open Docker Desktop yourself, wait until it says it is running, and try again.
goto fail

:build
echo Building and starting the project. The first time can take several minutes...
docker compose up -d --build dashboard
if errorlevel 1 (
  echo.
  echo The project could not start. The message above says why.
  goto fail
)

echo Waiting for the app to be ready...
set /a tries=0
:waitapp
curl -fs -m 5 -o nul %URL%/health
if not errorlevel 1 goto ready
set /a tries+=1
if %tries% geq 60 (
  echo The app did not respond. These are its latest messages:
  docker compose logs --tail 30 orchestrator-api
  goto fail
)
call :sleep 2
goto waitapp

:ready
start "" %URL%
echo.
echo The project is running at %URL%
echo Close this window to leave it running, or
echo press any key here to STOP the project. Your data is kept.
pause >nul
echo Stopping...
docker compose stop dashboard orchestrator-api orchestrator-db
exit /b 0

:fail
echo.
pause
exit /b 1

:sleep
ping -n %1 127.0.0.1 >nul
exit /b 0
