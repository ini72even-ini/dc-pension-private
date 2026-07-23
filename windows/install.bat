@echo off
REM DC형 퇴직연금 투자 시스템 - Windows 초기 설치 스크립트
REM 이 파일이 있는 경로: C:\dc-pension\windows\install.bat
REM 실행 전 Python 3.11이 설치되어 있어야 합니다.

echo ============================================
echo  DC형 퇴직연금 투자 시스템 - Windows 설치
echo ============================================
echo.

REM 프로젝트 루트로 이동 (windows 폴더의 상위)
cd /d "%~dp0.."
set PROJECT_DIR=%CD%
echo 프로젝트 경로: %PROJECT_DIR%
echo.

REM Python 확인
python --version 2>nul
if errorlevel 1 (
    echo ❌ Python이 설치되어 있지 않습니다.
    echo    https://python.org 에서 Python 3.11을 설치하세요.
    echo    설치 시 "Add Python to PATH" 옵션을 반드시 체크하세요.
    pause
    exit /b 1
)

REM 가상환경 생성
echo [1/4] 가상환경 생성 중...
python -m venv venv
if errorlevel 1 (
    echo ❌ 가상환경 생성 실패
    pause
    exit /b 1
)
echo ✅ 가상환경 생성 완료

REM 가상환경 활성화
call venv\Scripts\activate

REM pip 업그레이드
echo.
echo [2/4] pip 업그레이드 중...
python -m pip install --upgrade pip --quiet

REM 기본 패키지 설치
echo.
echo [3/4] 기본 패키지 설치 중...
pip install finance-datareader pandas openpyxl PyPortfolioOpt requests certifi pyopenssl numpy scipy --quiet

REM 추가 패키지 설치
echo.
echo [4/4] 추가 패키지 설치 중 (pykrx, yfinance)...
pip install pykrx yfinance --quiet

echo.
echo ============================================
echo ✅ 패키지 설치 완료!
echo.
echo 다음 단계:
echo   1. setup_api_keys.bat 을 관리자 권한으로 실행하세요
echo   2. 새 CMD 창을 열고 테스트 실행:
echo      cd %PROJECT_DIR%
echo      venv\Scripts\activate
echo      python pipeline\run_pipeline.py --mock
echo ============================================
echo.
pause
