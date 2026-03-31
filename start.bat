@echo off
echo ========================================
echo   CADX — AI-Driven CAD Validation Agent
echo ========================================
echo.

REM Check Python
python --version >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python not found. Install Python 3.11+
    pause
    exit /b 1
)

echo [1/4] Installing dependencies...
pip install -r requirements.txt --quiet

echo.
echo [2/4] Checking Ollama...
curl -s http://localhost:11434/api/tags >nul 2>&1
if errorlevel 1 (
    echo [WARNING] Ollama not running. Start it with: ollama serve
    echo [WARNING] AI features will be unavailable.
) else (
    echo [OK] Ollama is running.
)

echo.
echo [3/5] Starting FastAPI backend on port 8001...
start "CADX Backend" cmd /c "python -m uvicorn app:app --host 0.0.0.0 --port 8001"

echo.
echo [4/5] Starting Streamlit UI on port 8501...
timeout /t 3 >nul
start "CADX UI" cmd /c "streamlit run ui.py --server.port 8501 --server.headless true"

echo.
echo [5/5] Starting AI Panel (floating sidebar)...
timeout /t 2 >nul
start "CADX Panel" cmd /c "python panel.py"

echo.
echo ========================================
echo   CADX is running!
echo   AI Panel:  Floating window (right side)
echo   Dashboard: http://localhost:8501
echo   API Docs:  http://localhost:8001/docs
echo   Sidebar:   http://localhost:8001/panel
echo ========================================
echo.
echo AutoCAD commands (load cadx.lsp first):
echo   CADX       — Validate drawing
echo   CADXFIX    — AI fix issues
echo   CADXDESIGN — Generate design from prompt
echo   CADXCLEAR  — Clear validation markers
echo   CADXPANEL  — Open AI sidebar (needs .NET plugin)
echo.
echo Press Ctrl+C to stop.
pause
