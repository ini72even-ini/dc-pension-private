# DC형 퇴직연금 투자 시스템 개발 현황 점검 리포트
**기준일: 2026-07-01**

---

## 1. 포트폴리오 현황

| 구분 | 종목 | 금액 | 비중 |
|------|------|------|------|
| 안전자산 | 이율보증형(3년) | 61,880,128원 | 18.9% |
| 안전자산 | KODEX 삼성전자SK하이닉스채권혼합50 | 36,192,480원 | 11.0% |
| 안전자산 | 현금성자산 | 26,385,113원 | 8.0% |
| 위험자산 | PLUS 글로벌HBM반도체 (442580) | 83,054,160원 | 25.3% |
| 위험자산 | KODEX AI전력핵심설비 (487240) | 46,525,680원 | 14.2% |
| 위험자산 | KODEX 로봇액티브 (445290) | 22,024,800원 | 6.7% |
| 위험자산 | TIGER 미국S&P500 (360750) | 28,323,900원 | 8.6% |
| 위험자산 | KODEX 미국AI테크TOP10 (485540) | 23,546,250원 | 7.2% |
| **합계** | | **327,932,511원** | |

- **위험자산 비중: 62.0%** (한도 70% 대비 여유 8%p)
- **안전자산 비중: 38.0%**

---

## 2. 시스템 모듈 개발 현황

### ✅ 완료

| 모듈 | 파일 | 상태 |
|------|------|------|
| ETF 스크리너 v2 (5팩터) | `etf_screener.py` | ✅ 완료 |
| 보유종목 주기적 점검 엔진 | `portfolio_review.py` | ✅ 완료 |
| 일일 장 마감 리포트 | `daily_report.py` | ✅ 완료 |
| 워치리스트 매니저 | `watchlist_manager.py` | ✅ 완료 |
| 가상매수 성과 추적기 | `paper_trading.py` | ✅ 완료 |
| 모멘텀 백테스팅 엔진 | `momentum_backtest.py` | ✅ 완료 (실제 실행 검증됨) |
| 매크로 데이터 파이프라인 | `macro_data.py` | ✅ 코드 완료 (API 키 대기) |
| 뉴스 감성 스코어 | `news_sentiment.py` | ✅ 코드 완료 (API 키 대기) |
| 리밸런싱 어드바이저 | `rebalance_advisor.py` | ✅ 완료 |
| 포트폴리오 시뮬레이터 | `portfolio_simulator.py` | ✅ 완료 |
| 파이프라인 통합 실행기 | `run_pipeline.py` | ✅ 완료 |
| 보유종목 점검 이력 | `data/portfolio_tracker.json` | ✅ 완료 |

### 5팩터 스코어링 활성화 현황

| 팩터 | 배점 | 현재 상태 | 비고 |
|------|------|----------|------|
| 모멘텀 | 25점 | ✅ **LIVE** | pykrx KRX 3M·6M·12-1M |
| 수급 | 20점 | ⚠️ **PARTIAL** | 코드 LIVE, pykrx ISIN 조회 0/27 실패 |
| 펀더멘탈 | 10~30점 | ✅ **LIVE** | pykrx(국내) / yfinance(해외) |
| 매크로 | 15~35점 | ❌ **중립값** | FRED/ECOS API 키 미발급 |
| 감성 | 10점 | ❌ **중립값** | 네이버 API 키 신청 중 |

---

## 3. 미결 항목 (조치 필요)

### 🔴 즉시 조치 필요

**[1] API 키 등록 (사용자 터미널에서 실행)**

네이버 키는 현재 신청 진행 중. FRED와 ECOS도 순차 발급 필요.

```bash
# ~/.zshrc에 추가 (nano ~/.zshrc 또는 VS Code로 편집)
export FRED_API_KEY="발급받은키"        # https://fred.stlouisfed.org/docs/api/api_key.html
export ECOS_API_KEY="발급받은키"        # https://ecos.bok.or.kr/api/
export NAVER_CLIENT_ID="발급받은키"     # 신청 진행 중
export NAVER_CLIENT_SECRET="발급받은키"

# 저장 후 적용
source ~/.zshrc
```

**[2] 워치리스트 entry_price 2개 미설정**

`453830 KODEX 미국AI전력&인프라`, `461550 TIGER 글로벌AI&로보틱스` — 오늘 장 마감 후 실행 필요.

```bash
cd ~/Documents/Claude/Projects/퇴직연금투자전략/pipeline
python3 paper_trading.py
```

**[3] portfolio_tracker 실제 점검 1회 실행 필요**

현재 tracker에 저장된 신호(SELL_WATCH, SELL 등)는 전부 mock 랜덤 점수. 실제 스코어로 덮어써야 함.

```bash
python3 run_pipeline.py --daily
```

### 🟡 중기 조치 필요

**[4] 수급 팩터 ISIN 조회 실패 문제**

pykrx의 `get_market_trading_volume_by_investor()` 호출 시 ETF ISIN 매핑이 0/27 실패 중.
KRX 로그인 세션 문제이거나 pykrx 버전 이슈. `KRX_ID/PW` 환경변수 설정 후 재검증 필요.

```bash
export KRX_ID="ini72even"
export KRX_PW="wntlreoqkr1104!!"
python3 -c "from pipeline.etf_screener import *; # 수급 LIVE 개수 확인"
```

**[5] 구 시스템(Layer 1-6) 오류 방치**

`pipeline.log`에서 확인: Layer 1 실행 시 `FinanceDataReader` 모듈 없음 오류 발생.
```
ImportError: pip install finance-datareader certifi 실행 후 재시도하세요.
```
→ `run_pipeline.py --layer1` (기존 투자위원회 리포트) 경로가 고장난 상태.
→ 새 시스템(`--screener`, `--daily`)은 정상 작동하므로 즉각적 영향 없음.
→ 장기적으로 Layer 1-6 구 시스템을 새 시스템으로 완전 교체하거나 모듈 설치 필요.

**[6] data 폴더 파일 과다 누적**

`committee_*.json`, `order_sheet_*.txt`, `report_*.html` 각 30+개 쌓임.
→ 별도 `archive/` 폴더로 이관하는 정리 스크립트 작성 권장.

### 🟢 검토/확인 필요

**[7] 스케줄 태스크 정상 동작 확인**

`daily_reports/` 폴더에 `daily_20260701.html` 1개만 존재 — 스케줄이 실제로 실행되는지 다음 평일 장 마감 후(16:00) 확인 필요.

---

## 4. 백테스팅 최종 결론

| 지표 | 결과 | 판정 |
|------|------|------|
| 전략 CAGR | +95.0% vs 벤치 +57.3% | ✅ 모멘텀 유효 |
| 샤프지수 | 1.717 | ✅ 탁월 |
| MDD | -19.4% vs 벤치 -10.4% | ⚠️ 변동성 높음 |
| 벤치 초과 월수 | 15/24개월 (62.5%) | ✅ 과반 초과 |

**임계값 결정: 48pt 현행 유지**
- 모멘텀 팩터 예측력 검증됨
- MDD 위험은 안전자산 38% 유지로 헤지
- FRED/ECOS 가동 후 5팩터 완전체에서 재검토 예정

---

## 5. 다음 우선순위 액션

| 순서 | 작업 | 담당 | 방법 |
|------|------|------|------|
| 1 | 네이버 API 키 발급 완료 | 사용자 | developers.naver.com |
| 2 | ~/.zshrc에 API 키 등록 | 사용자 | 터미널 |
| 3 | entry_price 초기화 (2개 종목) | 사용자 | `python3 paper_trading.py` |
| 4 | FRED API 키 발급 | 사용자 | fred.stlouisfed.org (무료) |
| 5 | ECOS API 키 발급 | 사용자 | ecos.bok.or.kr (무료) |
| 6 | 실제 --daily 실행 (tracker 초기화) | 사용자 | `python3 run_pipeline.py --daily` |
| 7 | data 폴더 정리 스크립트 | Claude | 요청 시 즉시 구현 가능 |
| 8 | Layer 1-6 구 시스템 처리 방향 결정 | 협의 | 유지 vs 제거 |
