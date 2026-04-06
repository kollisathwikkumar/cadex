@echo off
echo ============================================
echo   CADX Plugin — Build for AutoCAD 2026
echo ============================================
echo.

:: Check dotnet CLI
where dotnet >nul 2>&1
if errorlevel 1 (
    echo ERROR: .NET SDK not found. Install from:
    echo   https://dotnet.microsoft.com/download/dotnet/8.0
    echo.
    echo After installing, restart this terminal and try again.
    pause
    exit /b 1
)

echo Building CadxPlugin.dll ...
dotnet build "%~dp0CadxPlugin.csproj" -c Release -o "%~dp0..\build5"

if errorlevel 1 (
    echo.
    echo BUILD FAILED — check the errors above.
    pause
    exit /b 1
)

echo.
echo ============================================
echo   BUILD SUCCESSFUL!
echo ============================================
echo.
echo Output: ..\build5\CadxPlugin.dll
echo.
echo TO LOAD IN AUTOCAD:
echo   1. Open AutoCAD 2026
echo   2. Type NETLOAD in the command line
echo   3. Browse to: %~dp0..\build5\CadxPlugin.dll
echo   4. Type CADXPANEL to open the AI sidebar
echo.
echo TO AUTO-LOAD ON STARTUP:
echo   Copy CadxPlugin.dll to AutoCAD's plugin folder or
echo   add it to the Startup Suite (APPLOAD command).
echo.
pause
