# threads-coupang-poster 매일 자동 발행 작업 등록 (하루 2회: 오전 7시, 오후 7시)
# 사용법: powershell -ExecutionPolicy Bypass -File setup_daily_task.ps1
param(
    [string[]]$Times = @("07:00", "19:00")
)

$TaskName = "ThreadsCoupangPosterDaily"
$BatPath = Join-Path $PSScriptRoot "run_daily.bat"

if (-not (Test-Path $BatPath)) {
    Write-Host "run_daily.bat을 찾을 수 없습니다: $BatPath"
    exit 1
}

$Action = New-ScheduledTaskAction -Execute $BatPath -WorkingDirectory $PSScriptRoot
$Triggers = $Times | ForEach-Object { New-ScheduledTaskTrigger -Daily -At $_ }
$Settings = New-ScheduledTaskSettingsSet `
    -StartWhenAvailable `
    -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 30)

Register-ScheduledTask `
    -TaskName $TaskName `
    -Action $Action `
    -Trigger $Triggers `
    -Settings $Settings `
    -Description "쿠팡 판매 상품 1개를 골라 스레드 게시 + 릴스 제작, 하루 2회" `
    -Force | Out-Null

Write-Host "등록 완료: 매일 $($Times -join ', ') 에 자동 발행합니다. (작업 이름: $TaskName)"
Write-Host "지금 바로 테스트하려면: Start-ScheduledTask -TaskName $TaskName"
Write-Host "해제하려면: Unregister-ScheduledTask -TaskName $TaskName -Confirm:`$false"
Write-Host "실행 기록은 logs\daily.log 에 쌓입니다."
