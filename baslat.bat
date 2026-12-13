@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [AUTODEFENSE] .venv bulunamadi, olusturuluyor...
    where uv >nul 2>nul
    if not errorlevel 1 (
        uv venv --seed --python 3.14.7 2>nul
        if errorlevel 1 uv venv --seed
        if errorlevel 1 (
            echo [HATA] uv ile sanal ortam olusturulamadi.
            pause
            exit /b 1
        )
        uv pip install --python ".venv\Scripts\python.exe" "pytest>=8.3" "streamlit>=1.51" "pandas>=2.2" "plotly>=5.20"
    ) else (
        where py >nul 2>nul
        if not errorlevel 1 (
            py -3 -m venv .venv
        ) else (
            python -m venv .venv
        )
        if errorlevel 1 (
            echo [HATA] Python sanal ortam olusturulamadi. Python 3.13+ veya uv kurulu oldugundan emin olun.
            pause
            exit /b 1
        )
        ".venv\Scripts\python.exe" -m pip install "pytest>=8.3" "streamlit>=1.51" "pandas>=2.2" "plotly>=5.20"
    )
    if errorlevel 1 (
        echo [HATA] Gerekli kutuphaneler yuklenemedi. Internet baglantinizi kontrol edin.
        pause
        exit /b 1
    )
)

if not exist ".venv\Scripts\python.exe" (
    echo [HATA] .venv\Scripts\python.exe bulunamadi. Kurulum tamamlanamadi.
    pause
    exit /b 1
)

".venv\Scripts\python.exe" -c "import streamlit, pandas, plotly" >nul 2>nul
if errorlevel 1 (
    echo [AUTODEFENSE] Eksik kutuphaneler yukleniyor...
    where uv >nul 2>nul
    if not errorlevel 1 (
        uv pip install --python ".venv\Scripts\python.exe" "pytest>=8.3" "streamlit>=1.51" "pandas>=2.2" "plotly>=5.20"
    ) else (
        ".venv\Scripts\python.exe" -m ensurepip --upgrade >nul 2>nul
        ".venv\Scripts\python.exe" -m pip install "pytest>=8.3" "streamlit>=1.51" "pandas>=2.2" "plotly>=5.20"
    )
    if errorlevel 1 (
        echo [HATA] Gerekli kutuphaneler yuklenemedi. Internet baglantinizi kontrol edin.
        pause
        exit /b 1
    )
)

echo [AUTODEFENSE] Streamlit arayuzu baslatiliyor: http://localhost:8501
".venv\Scripts\python.exe" -m streamlit run app.py --server.port 8501
pause
