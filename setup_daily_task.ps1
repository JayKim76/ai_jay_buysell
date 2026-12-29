# threads-coupang-poster 매일 자동 발행 작업 등록
# 사용법: powershell -ExecutionPolicy Bypass -File setup_daily_task.ps1 [-Time "19:00"]
param(
    [string]$Time = "19:00"
)

$TaskName = "ThreadsCoupangPosterDaily"
$BatPath = Join-Path $PSScriptRoot "run_daily.bat"

if (-not (Test-Path $BatPath)) {
    Write-Host "run_daily.bat을 찾을 수 없습니다: $BatPath"
    exit 1
}

$Action = New-ScheduledTaskAction -Execute $BatPath -WorkingDirectory $PSScriptRoot
$Trigger = New-ScheduledTaskTrigger -Daily -At $Time
$Settings = New-ScheduledTaskSettingsSet `
    -StartWhenAvailable `
    -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 30)

Register-ScheduledTask `
    -TaskName $TaskName `
    -Action $Action `
    -Trigger $Trigger `
    -Settings $Settings `
    -Description "쿠팡 판매 상품 1개를 골라 스레드에 매일 자동 발행" `
    -Force | Out-Null

Write-Host "등록 완료: 매일 $Time 에 자동 발행합니다. (작업 이름: $TaskName)"
Write-Host "지금 바로 테스트하려면: Start-ScheduledTask -TaskName $TaskName"
Write-Host "해제하려면: Unregister-ScheduledTask -TaskName $TaskName -Confirm:`$false"
Write-Host "실행 기록은 logs\daily.log 에 쌓입니다."
