#!/bin/bash
# DC형 퇴직연금 투자 시스템 — API 키 환경변수 설정
# 실행: bash ~/Documents/Claude/Projects/퇴직연금투자전략/setup_api_keys.sh
#
# 최초 설치: ~/.zshrc에 블록 추가
# 재실행(비밀번호 변경 등): 기존 블록 삭제 후 새 값으로 재추가

ZSHRC="$HOME/.zshrc"
MARKER="# === 퇴직연금 투자 시스템 API 키 ==="

# 기존 블록이 있으면 삭제
if grep -q "$MARKER" "$ZSHRC" 2>/dev/null; then
  python3 -c "
import re, pathlib
path = pathlib.Path('$ZSHRC')
text = path.read_text(encoding='utf-8')
new_text = re.sub(r'\n# === 퇴직연금 투자 시스템 API 키 ===.*?# =====+\n?', '\n', text, flags=re.DOTALL)
path.write_text(new_text, encoding='utf-8')
print('기존 블록 제거 완료')
"
fi

# 새 블록 추가
cat >> "$ZSHRC" << 'EOF'

# === 퇴직연금 투자 시스템 API 키 ===
export FRED_API_KEY="f2ddc539c51d5d7fc926c54854a56838"
export ECOS_API_KEY="74Q40RBM07OD1GTLW8QV"
export NAVER_CLIENT_ID="J6IKhTWTSDaheJlB3gN1"
export NAVER_CLIENT_SECRET="QEp03d0JdZ"
export KRX_ID="Ini72even"
export KRX_PW="Pg!2mYp!zW9hrdjfh"
export KRX_API_KEY="F8ED4BEB0D1C47E581E192E5DC88EB51E2CB179F"
export GMAIL_APP_PASSWORD="gztq pmvo ojyl nmku"
export TELEGRAM_BOT_TOKEN="8707146994:AAEsgPfpXcmSKLy2K5_LhgFGNypBXrlFDZc"
export TELEGRAM_CHAT_ID="195723207"
# =====================================
EOF

echo ""
echo "✅ ~/.zshrc API 키 설정 완료 (10개)"
echo ""
echo "지금 바로 적용:"
echo "  source ~/.zshrc"
echo ""
echo "KRX 로그인 확인:"
echo "  python3 -c \"from pykrx.website.comm import auth; s=auth.build_krx_session('\$KRX_ID','\$KRX_PW'); print('✅ 로그인 성공' if s else '❌ 실패')\""
