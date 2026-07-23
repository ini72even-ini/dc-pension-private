@echo off
REM DC형 퇴직연금 투자 시스템 - 일일 자동 실행 (작업 스케줄러용)
REM 작업 스케줄러에서 이 파일을 매일 평일 16:05에 실행합니다.

set PROJECT_DIR=C:\dc-pension
cd /d %PROJECT_DIR%

REM 날짜/시각 로그
echo [%date% %time%] ===== 파이프라인 시작 ===== >> data\windows_scheduler.log

REM 최신 코드 동기화 (git pull)
git pull origin main >> data\windows_scheduler.log 2>&1

REM 가상환경 활성화
call venv\Scripts\activate

REM 전체 파이프라인 실행 (레이어1~5: 데이터 수집 → 분석 → Gmail + Telegram 발송)
python pipeline\run_pipeline.py >> data\windows_scheduler.log 2>&1

echo [%date% %time%] ===== 파이프라인 완료 ===== >> data\windows_scheduler.log
