@echo off
setlocal

cd /d %~dp0\..

if exist ".venv\Scripts\activate.bat" (
    call ".venv\Scripts\activate.bat"
)

for /f "usebackq delims=" %%i in (`powershell -NoProfile -Command "(Get-Date -Day 1).ToString('yyyy-MM')"`) do set "CURRENT_YM=%%i"
for /f "usebackq delims=" %%i in (`powershell -NoProfile -Command "(Get-Date -Day 1).AddMonths(-3).ToString('yyyy-MM')"`) do set "APPLICANT_FROM_YM=%%i"

echo [Scheduler] 掲載費用データを当月で更新します: %CURRENT_YM%
python scripts\run_jom_cost_pipeline.py --date-from %CURRENT_YM% --date-to %CURRENT_YM%
if errorlevel 1 (
    echo [Scheduler] エラー: 掲載費用データ更新に失敗しました。
    exit /b 1
)

echo [Scheduler] 応募者データを過去4か月で更新します: %APPLICANT_FROM_YM% - %CURRENT_YM%
python scripts\run_pipeline.py --selenium-site findin --date-from %APPLICANT_FROM_YM% --date-to %CURRENT_YM% --export-powerquery-csv
if errorlevel 1 (
    echo [Scheduler] エラー: 応募者データ更新に失敗しました。
    exit /b 1
)

echo [Scheduler] 完了しました（PowerQuery向けCSV出力を含む）。

endlocal