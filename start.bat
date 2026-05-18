@echo off
setlocal

cd /d "%~dp0"

echo Starting Universal AI Intelligence Engine with Docker...
echo.

where docker >nul 2>nul
if %ERRORLEVEL% NEQ 0 (
    echo Docker was not found. Install and start Docker Desktop first.
    pause
    exit /b 1
)

docker info >nul 2>nul
if %ERRORLEVEL% NEQ 0 (
    echo Docker Desktop is installed but the Linux engine is not running.
    echo Start Docker Desktop, wait until it says it is running, then retry.
    pause
    exit /b 1
)

docker compose up -d
if %ERRORLEVEL% NEQ 0 (
    echo.
    echo Startup failed. Run this to inspect logs:
    echo   docker compose logs -f
    pause
    exit /b 1
)

echo.
echo Universal AI Engine is running locally.
echo.
echo App:        http://localhost:18080
echo HTTPS:      https://localhost:10443
echo Grafana:    http://localhost:3001
echo Prometheus: http://localhost:9090
echo.
echo Login:
echo   username: ayush
echo   password: ayush1234
echo.
echo Useful commands:
echo   docker compose ps
echo   docker compose logs -f backend
echo   docker compose down
echo.

pause
