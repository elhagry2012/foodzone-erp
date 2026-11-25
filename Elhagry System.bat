@echo off
REM نظام الحاجري المالي - واجهة الويب. الشركة العاملة تُحدَّد في .env (ELHAGRY_CLIENT)
cd /d "%~dp0"
streamlit run streamlit_app.py
pause
