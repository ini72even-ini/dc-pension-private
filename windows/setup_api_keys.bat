@echo off
REM DC형 퇴직연금 투자 시스템 - Windows 환경변수 설정
REM 관리자 권한으로 실행하세요

echo DC형 퇴직연금 투자 시스템 환경변수 설정 중...

setx FRED_API_KEY "f2ddc539c51d5d7fc926c54854a56838"
setx ECOS_API_KEY "74Q40RBM07OD1GTLW8QV"
setx NAVER_CLIENT_ID "J6IKhTWTSDaheJlB3gN1"
setx NAVER_CLIENT_SECRET "QEp03d0JdZ"
setx KRX_ID "Ini72even"
setx KRX_PW "Pg!2mYp!zW9hrdjfh"
setx KRX_API_KEY "F8ED4BEB0D1C47E581E192E5DC88EB51E2CB179F"
setx GMAIL_APP_PASSWORD "gztq pmvo ojyl nmku"
setx TELEGRAM_BOT_TOKEN "8707146994:AAEsgPfpXcmSKLy2K5_LhgFGNypBXrlFDZc"
setx TELEGRAM_CHAT_ID "195723207"

echo.
echo ✅ 환경변수 10개 설정 완료
echo ⚠️  PowerShell/CMD 창을 닫고 새로 열어야 적용됩니다
echo.
pause
