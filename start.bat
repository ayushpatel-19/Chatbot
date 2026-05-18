@echo off
echo Starting Universal AI Intelligence Engine...

REM Check Ollama
where ollama >nul 2>nul
if %ERRORLEVEL% NEQ 0 (
    echo Ollama not found. Please install from https://ollama.ai
    pause
    exit /b 1
)

REM Start Ollama
echo Starting Ollama...
start /B ollama serve
timeout /t 3 >nul

REM Pull model if needed
ollama list | find "llama3:8b-instruct" >nul
if %ERRORLEVEL% NEQ 0 (
    echo Downloading Llama3 model...
    ollama pull llama3:8b-instruct
)

REM Start Backend
echo Starting Backend...
cd backend
call venv\Scripts\activate
start /B python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
cd ..

timeout /t 3 >nul

REM Start Frontend
echo Starting Frontend...
cd frontend
start /B npm run dev
cd ..

echo.
echo ========================================
echo Universal AI Engine is running!
echo ========================================
echo.
echo Frontend: http://localhost:3000
echo Backend: http://localhost:8000
echo.
echo Press Ctrl+C to stop
echo.

pause