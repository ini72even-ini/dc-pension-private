# 시스템 업그레이드 완료 보고서 & 의사결정 항목
**작성일**: 2026-07-01  
**작성**: AI 자율 구축 (전권 위임 세션)

---

## 1. 업그레이드 완료 요약

### Phase A 잔여 ✅ 완료
| 항목 | 상태 | 파일 |
|------|------|------|
| ETF 구성종목 갱신 주기 분리 | ✅ | `update_etf_constituents.py` v2.0 |
| PLUS HBM(442580), KODEX 로봇(489250) → 주 1회 갱신 | ✅ | |
| 나머지 ETF → 월 1회 갱신 | ✅ | |
| `--force` 플래그로 강제 전체 갱신 지원 | ✅ | |

### Phase B ✅ 완료
| 항목 | 상태 | 파일 |
|------|------|------|
| **B-1: 수급 팩터** — pykrx 외국인+기관 순매수 20일 백분위 (20점) | ✅ | `etf_screener.py` |
| **B-2: 펀더멘탈 팩터** — 유형별 분리 구현 | ✅ | `etf_screener.py` |
| └ 국내 ETF: pykrx ROE·PER 가중평균 (30점) | ✅ | |
| └ 해외지수 ETF: yfinance PER 프록시 (10점) | ✅ | |
| └ 해외테마 ETF: 상대강도 + 매수 컨센서스 (30점) | ✅ | |
| **B-3: 포트폴리오 시뮬레이터 개선** | ✅ | `portfolio_simulator.py` |
| └ `simulate_watchlist_entry()` — 위험자산 자동 계산 | ✅ | |
| └ Look-through 중복도 변화 시뮬레이션 | ✅ | |
| └ `--watchlist-sim` CLI 플래그 | ✅ | |

### Phase C ✅ 완료 (API 키 설정 시 자동 활성화)
| 항목 | 상태 | 파일 |
|------|------|------|
| **C-1: 매크로 데이터 파이프라인** | ✅ | `macro_data.py` (신규) |
| └ FRED API: 미국 10Y 금리, 기준금리, CPI, GDP | ✅ | |
| └ ECOS API: 한국 국고채 3Y/10Y | ✅ | |
| └ 티어/섹터별 매크로 민감도 테이블 | ✅ | |
| └ 6시간 캐시 (`data/macro_cache.json`) | ✅ | |
| **C-2: 뉴스 감성 점수** | ✅ | `news_sentiment.py` (신규) |
| └ 네이버 뉴스 API (키 있을 때) / RSS 폴백 | ✅ | |
| └ ETF 27개 개별 검색 키워드 매핑 | ✅ | |
| └ 긍정/부정 키워드 가중치 기반 감성 계산 | ✅ | |
| └ 6시간 캐시 (`data/sentiment_cache.json`) | ✅ | |
| **C-3: 모멘텀 전략 백테스팅 (Snowball)** | ✅ | `momentum_backtest.py` (신규) |
| └ 상장 5년↑ ETF 13개 대상 | ✅ | |
| └ 월별 모멘텀 상위 N개 동일비중 전략 | ✅ | |
| └ 누적 수익률, CAGR, 샤프지수, MDD | ✅ | |
| └ `--mock` 플래그 (pykrx 없이 테스트) | ✅ | |

### 검증 결과
- 8개 파일 **syntax 전체 통과** (`ast.parse`)
- ETF 스크리너 Phase B 모드 통합 테스트 통과
- 중립 모드 점수: `50.0점` (API 없을 때)
- 모멘텀 백테스팅 mock 실행 성공

---

## 2. 현재 팩터 활성화 상태

```
모멘텀  (25점) ✅ LIVE     — pykrx KRX_ID/KRX_PW 인증 시
수급    (20점) ✅ LIVE     — pykrx 인증 시
펀더멘탈(10~30점) ⚠️ PARTIAL — pykrx(국내) + yfinance(해외) 인증 별도
매크로  (15~35점) ⏳ READY   — FRED_API_KEY + ECOS_API_KEY 설정 필요
감성    (10점) ⏳ READY   — NAVER_CLIENT_ID + NAVER_CLIENT_SECRET 설정 필요
```

**현재 유효 점수 범위**: pykrx 인증 후 약 10~90점 (B 팩터 LIVE)  
**Phase C 활성 후**: 0~100점 풀레인지

---

## 3. API 키 설정 가이드 (우선순위 순)

### 🔴 높은 우선순위
**FRED API** (무료, 즉시 발급)
```bash
# 1. https://fred.stlouisfed.org/docs/api/api_key.html 에서 발급
export FRED_API_KEY="your_key_here"
# 또는 ~/.zshrc / ~/.bash_profile에 영구 등록
```
→ 미국 금리/GDP/CPI 데이터 → 매크로 팩터 활성화 (해외지수 35점 최대 효과)

### 🟡 중간 우선순위
**ECOS API** (한국은행, 무료)
```bash
# 1. https://ecos.bok.or.kr/api/#/DevNote/guideFor 에서 발급
export ECOS_API_KEY="your_key_here"
```
→ 한국 국고채 금리 → 국내주식 매크로 팩터 정밀화

**네이버 뉴스 API** (무료)
```bash
# 1. https://developers.naver.com → 애플리케이션 등록 → 뉴스 검색 API
export NAVER_CLIENT_ID="your_id"
export NAVER_CLIENT_SECRET="your_secret"
```
→ ETF별 뉴스 감성 10점 팩터 활성화

### 🟢 이미 설정됨
```bash
KRX_ID=ini72even     # 모멘텀 + 수급 팩터 LIVE
KRX_PW=wntlreoqkr1104!!
```

---

## 4. ⚡ 의사결정 필요 항목 (귀환 후 순차 확인)

### 결정 1: KODEX AI테크TOP10 (485540) 처리 방향
**현재 상황**: 보유 중, 워치리스트에도 등재됨 (entry_score=50.0)  
**선택지**:
- **A) 보유 유지**: Phase B 모멘텀 점수가 48점 이상 유지되는 동안 관찰
- **B) 부분 매도 (30~50%)**: 위험자산 비중 완충, KODEX 코스닥150 편입 재원 확보
- **C) 전량 매도**: AI 빅테크 TIGER 나스닥100(133690)으로 집중

**추천**: B (부분 매도 30%) — `python portfolio_simulator.py --watchlist-sim 229200 "KODEX 코스닥150" 5000000 485540 30` 으로 시뮬레이션 실행

---

### 결정 2: KODEX 코스닥150 (229200) 편입
**현재 상황**: 워치리스트 등재됨, entry_price 미설정 (KRX 인증 필요)  
**고려사항**:
- 코스닥150은 위험자산 → 현재 69.7% 근접 상태에서 편입 시 70% 초과 가능성
- 편입 시 반드시 포트폴리오 시뮬레이터로 위험자산 비중 확인 선행

**필수 실행 전**:
```bash
python portfolio_simulator.py --watchlist-sim 229200 "KODEX 코스닥150" 5000000
```

---

### 결정 3: KODEX 코스닥글로벌 재검토 시기
**현재 상황**: 이전 분석에서 상장 후 추가 데이터 축적 대기로 결정  
**업데이트**: momentum_backtest.py가 완성됐으므로 코스닥글로벌 상장 후 **2026년 10월** 재검토 예정  
**결정 사항**: 재검토 일정 확정 (2026년 10월 / 2027년 초)

---

### 결정 4: Phase C API 키 설정 우선순위
항목 3에서 서술한 API 키 발급 순서 확정.  
**추천**: FRED → ECOS → 네이버 순서로 발급 (투자 의사결정 영향도 순)

---

### 결정 5: 워치리스트 가상 수익률 초기화 방법
**현재 상황**: 16개 watchlist 항목 모두 `entry_price: null`  
**해결 방법**: KRX 인증 후 `python paper_trading.py` 실행 → 오늘 종가 자동 설정  
**결정 사항**: 최초 실행 타이밍 (오늘 장 종료 후 15:30 이후 실행 권장)

---

### 결정 6: 모멘텀 백테스팅 실제 실행
**현재 상황**: `momentum_backtest.py` 완성, pykrx 인증 필요  
**실행 명령**:
```bash
cd ~/Documents/Claude/Projects/퇴직연금투자전략/pipeline
KRX_ID=ini72even KRX_PW=wntlreoqkr1104!! python momentum_backtest.py --years 3 --html
```
**결정 사항**: 실행 후 전략 성과 데이터 확인 → 스코어 진입 임계값 조정 검토

---

## 5. 신규 파일 목록

| 파일 | 역할 | 독립 실행 |
|------|------|-----------|
| `pipeline/macro_data.py` | FRED/ECOS 매크로 파이프라인 | `python macro_data.py` |
| `pipeline/news_sentiment.py` | 네이버 뉴스 감성 분석 | `python news_sentiment.py` |
| `pipeline/momentum_backtest.py` | 모멘텀 전략 백테스팅 | `python momentum_backtest.py --mock` |

## 6. 수정 파일 목록

| 파일 | 주요 변경 |
|------|-----------|
| `pipeline/etf_screener.py` | Phase B 팩터 통합, v3.0, `score_etf()` 팩터 파라미터화 |
| `pipeline/update_etf_constituents.py` | 주1회/월1회 갱신 주기 분리, `--force` 플래그 |
| `pipeline/portfolio_simulator.py` | `simulate_watchlist_entry()`, `--watchlist-sim` CLI |
| `data/watchlist.json` | `_meta.phase`: "A" → "B" |

---

## 7. 다음 세션 실행 순서 (권장)

```bash
# 1. KRX 인증 설정
export KRX_ID=ini72even
export KRX_PW=wntlreoqkr1104!!

# 2. 워치리스트 entry_price 초기화 (장 종료 후 15:30 이후)
cd ~/Documents/Claude/Projects/퇴직연금투자전략/pipeline
python paper_trading.py

# 3. ETF 스크리너 Phase B 모드 실행
python etf_screener.py --html

# 4. 코스닥150 편입 시뮬레이션
python portfolio_simulator.py --watchlist-sim 229200 "KODEX 코스닥150" 5000000

# 5. 모멘텀 백테스팅 (3년)
python momentum_backtest.py --years 3 --html

# 6. (선택) FRED API 키 설정 후 매크로 팩터 테스트
export FRED_API_KEY=your_key
python macro_data.py
```

---

*자율 구축 세션 종료. 위 의사결정 항목을 순서대로 검토하시면 됩니다.*
