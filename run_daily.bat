@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist logs mkdir logs
echo ===== %date% %time% ===== >> logs\daily.log
python get_threads_token.py --check >> logs\daily.log 2>&1
python main.py >> logs\daily.log 2>&1
echo. >> logs\daily.log
