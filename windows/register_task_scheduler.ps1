# DC형 퇴직연금 투자 시스템 - Windows 작업 스케줄러 등록
# PowerShell을 관리자 권한으로 실행 후: .\windows\register_task_scheduler.ps1

$ProjectDir = "C:\dc-pension"
$BatFile    = "$ProjectDir\windows\run_daily.bat"

# 이미 존재하면 삭제 후 재등록
Unregister-ScheduledTask -TaskName "DC퇴직연금_일일리포트" -Confirm:$false -ErrorAction SilentlyContinue

# 트리거: 평일(월~금) 16:05
$trigger = New-ScheduledTaskTrigger `
    -Weekly `
    -DaysOfWeek Monday,Tuesday,Wednesday,Thursday,Friday `
    -At "16:05"

# 동작: run_daily.bat 실행
$action = New-ScheduledTaskAction `
    -Execute "cmd.exe" `
    -Argument "/c `"$BatFile`""

# 설정: 절전 해제 + 시작 지연 허용 + 30분 제한
$settings = New-ScheduledTaskSettingsSet `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 30) `
    -StartWhenAvailable `
    -WakeToRun

Register-ScheduledTask `
    -TaskName "DC퇴직연금_일일리포트" `
    -Action $action `
    -Trigger $trigger `
    -Settings $settings `
    -RunLevel Highest `
    -Force

Write-Host ""
Write-Host "✅ 작업 스케줄러 등록 완료"
Write-Host "   작업명: DC퇴직연금_일일리포트"
Write-Host "   실행: 평일(월~금) 16:05"
Write-Host "   파일: $BatFile"
Write-Host ""
Write-Host "수동 테스트 실행:"
Write-Host "   Start-ScheduledTask -TaskName 'DC퇴직연금_일일리포트'"
