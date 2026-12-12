@echo off
chcp 65001 >nul
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [AUTODEFENSE] .venv bulunamadi, olusturuluyor...
    where uv >nul 2>nul
    if %errorlevel%==0 (
        uv venv --python 3.14.7
        uv pip install pytest streamlit pandas plotly
    ) else (
        python -m venv .venv
        .venv\Scripts\python.exe -m pip install pytest streamlit pandas plotly
    )
)

.\.venv\Scripts\python.exe -c "import streamlit, pandas, plotly" >nul 2>nul
if errorlevel 1 (
    echo [AUTODEFENSE] Eksik kutuphaneler yukleniyor...
    where uv >nul 2>nul
    if %errorlevel%==0 (
        uv pip install pytest streamlit pandas plotly
    ) else (
        .venv\Scripts\python.exe -m pip install pytest streamlit pandas plotly
    )
)

echo [AUTODEFENSE] Streamlit arayuzu baslatiliyor: http://localhost:8501
.\.venv\Scripts\python.exe -m streamlit run app.py --server.port 8501
pause
