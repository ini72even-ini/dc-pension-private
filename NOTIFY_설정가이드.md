# Gmail + Telegram 알림 설정 가이드

설정 완료 후 `python3 run_pipeline.py` 실행 시 분석 결과가 이메일 + 텔레그램으로 자동 발송됩니다.

---

## 1단계 — Gmail 앱 비밀번호 발급

> 일반 Gmail 비밀번호가 아닌 **앱 전용 비밀번호**가 필요합니다.

1. [https://myaccount.google.com/security](https://myaccount.google.com/security) 접속
2. **2단계 인증** 활성화 (이미 켜져 있으면 건너뜀)
3. 검색창에 **"앱 비밀번호"** 검색 → 클릭
4. 앱: **기타(직접 입력)** → 이름: `퇴직연금봇` → **생성**
5. 표시된 **16자리 비밀번호**를 복사 (띄어쓰기 없이 입력)

---

## 2단계 — Telegram 봇 생성

1. 텔레그램에서 **@BotFather** 검색 → 채팅 시작
2. `/newbot` 명령 입력
3. 봇 이름 입력 (예: `퇴직연금 투자봇`)
4. 봇 username 입력 (예: `my_pension_bot`) — 반드시 `bot`으로 끝나야 함
5. 발급된 **Bot Token** 복사 (예: `1234567890:ABCdefGHIjklMNO...`)

### chat_id 확인 방법

1. 방금 만든 봇을 텔레그램에서 검색 → `/start` 입력
2. 브라우저에서 아래 URL 열기 (TOKEN 자리에 실제 토큰 입력):
   ```
   https://api.telegram.org/bot{TOKEN}/getUpdates
   ```
3. 응답 JSON에서 `"chat":{"id": 123456789}` 숫자가 chat_id

---

## 3단계 — notify_config.json 수정

`pipeline/notify_config.json` 파일을 열어 아래 항목을 채웁니다:

```json
{
  "gmail": {
    "enabled": true,
    "sender_email": "ini72even@gmail.com",
    "app_password": "abcd efgh ijkl mnop",   ← 1단계에서 복사한 16자리
    "recipients": ["ini72even@gmail.com"],
    "subject_prefix": "[퇴직연금]"
  },
  "telegram": {
    "enabled": true,
    "bot_token": "1234567890:ABCdefGHI...",  ← 2단계에서 복사한 토큰
    "chat_id": "123456789"                   ← 2단계에서 확인한 숫자
  }
}
```

---

## 4단계 — 테스트 발송

터미널에서 실행:

```bash
cd ~/Documents/Claude/Projects/퇴직연금투자전략/pipeline

# 메시지 미리보기 (실제 발송 없음)
python3 layer5_notify.py --mock

# 실제 발송 테스트
python3 layer5_notify.py
```

성공 시 출력:
```
✅ Gmail 발송 완료 → ini72even@gmail.com
✅ Telegram 발송 완료 → chat_id 123456789
```

---

## 5단계 — 전체 파이프라인 실행

```bash
# 분석 + 발송 전체 실행
python3 run_pipeline.py

# 발송 없이 분석만
python3 run_pipeline.py --no-notify

# Mock 테스트 (발송 없음)
python3 run_pipeline.py --mock
```

---

## 문제 해결

| 오류 메시지 | 원인 | 해결 |
|------------|------|------|
| `SMTPAuthenticationError` | 앱 비밀번호 오류 | 일반 비밀번호 대신 앱 비밀번호 사용 |
| `Telegram HTTP 401` | 봇 토큰 오류 | BotFather에서 토큰 재확인 |
| `Telegram HTTP 400: chat not found` | chat_id 오류 | 봇에 `/start` 후 getUpdates 재시도 |
| Gmail 탭에 보안 경고 | 덜 안전한 앱 차단 | 앱 비밀번호 방식으로 해결됨 |

---

## 수신 채널별 특징

| | Gmail | Telegram |
|--|-------|----------|
| 형식 | HTML (테이블, 색상) | 마크다운 텍스트 |
| 모바일 | 이메일 앱 | 텔레그램 앱 알림 |
| 즉시성 | 보통 | 즉시 |
| 첨부 | HTML 리포트 링크 | 없음 (텍스트만) |
