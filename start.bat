@echo off
title ClipSAI - AI Viral Clip Generator
cd /d "%~dp0"

:: =========================================
:: HEADER
:: =========================================
cls
echo ==========================================
echo  ClipSAI Launcher v1.0
echo  AI-Powered Viral Clip Generator
echo ==========================================
echo.

:: =========================================
:: PRASYARAT CHECK
:: =========================================
echo [CEK PRASYARAT]
echo.

python --version >nul 2>&1
if %errorlevel% neq 0 (
    echo [ERR] Python tidak ditemukan di PATH.
    echo     Install dari: python.org
    echo.
    pause
    exit /b 1
)
echo [OK] Python terdeteksi

node --version >nul 2>&1
if %errorlevel% neq 0 (
    echo [ERR] Node.js tidak ditemukan di PATH.
    echo     Install dari: nodejs.org
    echo.
    pause
    exit /b 1
)
echo [OK] Node.js terdeteksi

if not exist "backend\app.py" (
    echo [ERR] Folder backend tidak lengkap.
    pause
    exit /b 1
)
if not exist "frontend\app\page.tsx" (
    echo [ERR] Folder frontend tidak lengkap.
    pause
    exit /b 1
)
echo [OK] Struktur folder valid

echo.
echo ==========================================
echo 1. Install dependensi (pertama kali)
echo 2. Jalankan Semua (Backend + Frontend)
echo 3. Hanya Backend (port 8000)
echo 4. Hanya Frontend (port 3000)
echo.

:: Bisa dipanggil: start.bat 1 | start.bat 2 | start.bat 3 | start.bat 4
:: Jika tidak ada argumen, tanya user
if "%~1"=="" (
    set /p choice=Pilih opsi [1-4] [default=2]: 
    if "%choice%"=="" set "choice=2"
) else (
    set "choice=%~1"
)

rem Debug removed

:: =========================================
:: OPTION 1: INSTALL DEPS
:: =========================================
if "%choice%"=="1" goto OPT1
if "%choice%"=="2" goto OPT2
if "%choice%"=="3" goto OPT3
if "%choice%"=="4" goto OPT4

echo [ERR] Pilihan tidak valid: %choice%
pause
goto :eof

:OPT1
echo.
echo [1] Install Python deps...
pip install -r requirements.txt -r backend\requirements.txt
echo.
echo [2] Install Frontend deps...
cd frontend
npm install
cd ..
echo.
echo Semua dependensi terinstal.
echo.
pause
goto :eof

:OPT2
echo.
echo [INFO] Cek dan install dependensi...
pip install -r requirements.txt -r backend\requirements.txt >nul 2>&1
cd frontend
if not exist "node_modules" npm install
cd ..
echo.
echo [INFO] Membuka Backend di window terpisah (port 8000)...
start "" /min cmd /c "python -m uvicorn backend.api:api --port 8000 --reload"
echo [INFO] Menjalankan Frontend di window INI (port 3000)...
echo [INFO] Tekan Ctrl+C untuk berhenti.
echo.
timeout /t 3 /nobreak >nul 2>&1
cd frontend
npm run dev
cd ..
echo.
echo Frontend dihentikan.
pause
goto :eof

:OPT3
echo.
echo [INFO] Menjalankan Backend (port 8000)...
echo [INFO] Tekan Ctrl+C untuk berhenti.
echo.
python -m uvicorn backend.api:api --port 8000 --reload
pause
goto :eof

:OPT4
echo.
echo [INFO] Menjalankan Frontend (port 3000)...
echo [INFO] Tekan Ctrl+C untuk berhenti.
echo.
cd frontend
npm run dev
cd ..
pause
goto :eof
