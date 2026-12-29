@echo off
chcp 65001 >nul
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
cd /d "%~dp0"
if not exist logs mkdir logs
echo ===== %date% %time% ===== >> logs\daily.log
python get_threads_token.py --check >> logs\daily.log 2>&1
python main.py >> logs\daily.log 2>&1
python reel_maker.py >> logs\daily.log 2>&1
python sync_reels.py >> logs\daily.log 2>&1
echo. >> logs\daily.log
