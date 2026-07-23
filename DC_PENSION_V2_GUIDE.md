# DC 퇴직연금 시스템 v2 — MCP 활용 가이드

> 코워크 대화창에서 Claude가 자동으로 최신 시장 데이터를 수집·검증 후 전략을 제안하는 구조.
> 터미널 수동 실행 불필요.

---

## 시스템 구조 (v2)

```
대화창 질문
    │
    ▼
Claude (Cowork)
    │
    ├─ dc-pension-v2 MCP 서버 (자동 호출)
    │       │
    │       ├─ [Step 1] market_data_collector.py
    │       │     Naver Finance → pykrx → yfinance → FRED/ECOS
    │       │     출력: data/market_snapshot.json
    │       │
    │       ├─ [Step 2] data_validator.py
    │       │     범위·신선도·교차·급변 4중 검증
    │       │     실패 시 → Gmail + Telegram 경보
    │       │     출력: data/validated_market_data.json
    │       │
    │       └─ [Step 3] 도구 반환 → Claude 전략 분석
    │
    └─ korean-stock-api MCP 서버 (ETF 개별 종가)
            pykrx 기반 KRX 단일 소스
```

---

## MCP 서버 등록 확인

플러그인 파일(`financial-services.plugin`)의 `.mcp.json`에 두 서버가 등록됨:

```json
{
  "mcpServers": {
    "korean-stock-api": {
      "command": "python3",
      "args": ["pipeline/krx_mcp_server.py"]
    },
    "dc-pension-v2": {
      "command": "python3",
      "args": ["pipeline/dc_pension_mcp_v2.py"]
    }
  }
}
```

> **플러그인 재설치 필요**: 설정 변경이 반영되려면 Claude 재시작 또는 플러그인 재설치 필요.

---

## 제공 MCP 도구 목록

| 도구 | 설명 | 자동 실행 조건 |
|---|---|---|
| `get_market_snapshot` | 실시간 KOSPI·KOSDAQ·미국지수·환율·거시지표 수집 | 시장 현황 질문 시 |
| `get_portfolio_status` | 보유 종목 현황 + 5팩터 점수 + 신호 | 포트폴리오 분석 요청 시 |
| `run_daily_report` | daily_report.py 실행 → HTML 리포트 생성 | 리포트 생성 요청 시 |
| `get_watchlist_top` | 워치리스트 매수 후보 상위 조회 | 신규 편입 검토 시 |
| `collect_and_validate` | 즉시 수집 + 검증 (캐시 무시) | 데이터 갱신 명시 요청 시 |

---

## 데이터 수집 우선순위

### 국내 지수 (KOSPI/KOSDAQ)
1. **Naver Finance** — `m.stock.naver.com/api/index/{코드}/basic`
2. **pykrx** — `get_index_ohlcv()`
3. **yfinance** — `^KS11`, `^KQ11`
4. **폴백 없음** — 모두 실패 시 `null` 반환 (하드코딩 금지)

### ETF 종가
- **pykrx 단일 소스** (KRX 공식 데이터 원칙)

### 미국 지수 / 환율 / 원자재
- **yfinance**

### 거시 지표
- **FRED API** (미국 10년물, 기준금리, CPI)
- **ECOS API** (한국 기준금리)

---

## 검증 기준 (data_validator.py)

| 지표 | 허용 범위 | 급변 경보 |
|---|---|---|
| KOSPI | 1,000 ~ 20,000 | 전일 대비 ±15% |
| KOSDAQ | 200 ~ 5,000 | 전일 대비 ±15% |
| USD/KRW | 900 ~ 2,000원 | 전일 대비 ±15% |
| 미국 10년물 금리 | 0.1 ~ 15% | 전일 대비 ±15% |
| S&P500 | 1,000 ~ 10,000 | 전일 대비 ±15% |

검증 실패 → `data/validated_market_data.json`의 `valid: false` + Gmail/Telegram 경보 자동 발송.

---

## 터미널에서 단독 실행 (선택)

```bash
# 1. 시장 데이터 수집
cd /Users/leesangin/Documents/Claude/Projects/퇴직연금투자전략
python3 pipeline/market_data_collector.py --print

# 2. 검증만 (기존 snapshot 사용)
python3 pipeline/data_validator.py --print

# 3. 수집 + 검증 한번에
python3 pipeline/data_validator.py --collect-first --print

# 4. MCP 서버 수동 실행 (디버그)
python3 pipeline/dc_pension_mcp_v2.py

# 5. 일일 리포트 생성 + 알림
python3 pipeline/daily_report.py --notify
```

---

## 파일 경로

| 파일 | 역할 |
|---|---|
| `pipeline/market_data_collector.py` | 멀티소스 시장 데이터 수집 |
| `pipeline/data_validator.py` | 4중 검증 에이전트 |
| `pipeline/dc_pension_mcp_v2.py` | 대화창 연동 MCP 서버 |
| `pipeline/krx_mcp_server.py` | ETF 종가 조회 MCP 서버 (기존) |
| `data/market_snapshot.json` | 수집 결과 (자동 생성) |
| `data/validated_market_data.json` | 검증 완료 데이터 (자동 생성) |
| `data/validated_market_data_prev.json` | 전일 데이터 백업 (급변 감지용) |
| `financial-services.plugin` | MCP 서버 등록 파일 |

---

## 플러그인 재설치 방법

`financial-services.plugin`의 `.mcp.json`이 업데이트되었습니다.
반영하려면:

1. Claude 데스크탑 앱 재시작
2. 또는: 설정 > Capabilities > 플러그인 제거 후 `financial-services.plugin` 재설치
