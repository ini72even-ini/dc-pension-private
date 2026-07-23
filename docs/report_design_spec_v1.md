# DC형 퇴직연금 ETF 투자 시스템
## 데일리 리포트 섹션 설계서 v1
**작성일**: 2026-07-04  
**기준**: 마스터플랜 v2 Layer 구조 정렬 · 샘플 리포트 A/B 비교 통합  
**원칙**: 각 섹션은 반드시 마스터플랜 특정 Layer의 산출물에 매핑되어야 함 (시스템 구축 3번째 원칙)

---

## 전체 섹션 구조 (10개)

```
① 헤더 & 성과 요약          Layer 6 이력
② 오늘의 위원회 브리핑       Layer 2 오케스트레이터 (독자 편의상 결론 선제)
③ 시장 현황                 Layer 0+1 데이터 + Layer 2-① 매크로 에이전트
④ 제도준수 현황              Layer 2-③ 제도준수 에이전트  [독립 섹션 승격]
⑤ 매매 전략 가이드           Layer 2 오케스트레이터 → 구체적 행동 지침
⑥ ETF 구조 리스크            Layer 2-② ETF구조 에이전트  [앞으로 이동]
⑦ 보유종목 상세 분석          Layer 2-④ 리스크 + Layer 2-⑤ 밸류 에이전트
⑧ 최적 비중 괴리 분석         Layer 3 퀀트엔진 (HRP/BL) + Layer 2-④ 리스크  [위상 복원]
⑨ 워치리스트                 Layer 2-⑤ 밸류 에이전트 + Layer 1 ETF 스크리너
⑩ 오케스트레이터 최종 결론     Layer 2 오케스트레이터 종합
```

---

## 섹션별 상세 명세

---

### ① 헤더 & 성과 요약
**매핑**: Layer 6 — `portfolio_tracker.json`, `layer6_history.py`

**표시 항목**
| 항목 | 내용 | 데이터 소스 |
|---|---|---|
| 총 적립금 | 현재 평가액 (원) | holdings_config.json |
| 전일 대비 | 금액 + % | portfolio_tracker.json → prev_value |
| 7일 전 대비 | 금액 + % | layer6_history.py 스냅샷 |
| 7일 추이 미니바 | 최근 7거래일 적립금 추이 | history.json |
| 레짐 배지 | risk_on / risk_off_caution / risk_off | Layer 2-① 매크로 |
| 리포트 버전 태그 | v4 · 목표과 비중 · 수급 팩터 · 워치리스트 진입 | 고정 |

**설계 의도**: 투자자가 리포트를 열자마자 포트폴리오 성과 흐름을 1초 안에 파악. Layer 6 이력이 없으면 빈칸 처리(하드코딩 금지).

---

### ② 오늘의 위원회 브리핑
**매핑**: Layer 2 — 오케스트레이터 종합 JSON (`committee_opinion.json`)

> **독자 편의 설계**: 마스터플랜 처리 순서상 오케스트레이터는 5개 에이전트 분석 후 마지막에 실행되지만, 리포트에서는 "결론 먼저, 근거 뒤"로 배치해 독자가 전체 맥락을 먼저 잡도록 한다.

**표시 항목**
| 항목 | 내용 | 데이터 소스 |
|---|---|---|
| 5-Agent 패널 카드 | 각 에이전트 판정·핵심 수치 | committee_opinion.json |
| 위원회 신호 테이블 | 종목별 최종 신호 + 점수 + 주도 에이전트 | committee_opinion.holdings_final |
| 가중치 명시 | risk(45%) > compliance(25%) > value(15%) > macro(10%) > etf(5%) | 시스템 고정값 |
| 오늘의 알림 박스 | SELL_WATCH 종목 강조 + 즉각 주의 사항 | committee_opinion.holdings_final |

**5-Agent 패널 카드 구성**
```
① 매크로    → regime 판정 + 신뢰도%
② ETF구조   → 집중도 경고 + AI·반도체% 
③ 제도준수   → DC 상태 + 헤드룸%p
④ 리스크    → SELL_WATCH 종목 수
⑤ 밸류     → 워치리스트 후보 수
```

---

### ③ 시장 현황
**매핑**: Layer 0 — `market_data_collector.py` + Layer 1 — `macro_data.py`, `news_sentiment.py` + Layer 2-① 매크로 에이전트

**표시 항목**

**A. 주요 지수 KPI 그리드**
| 지표 | 값 | 변동 | 소스 |
|---|---|---|---|
| KOSPI | 8,088.34 | +5.76% | Naver Finance (Layer 0) |
| KOSDAQ | 868.41 | +0.19% | Naver Finance (Layer 0) |
| NASDAQ | 25,832.67 | -0.80% | yfinance (Layer 0) |
| VIX | 15.81 | -2.11% | yfinance (Layer 0) |
| USD/KRW | 1,530.74 | — | yfinance (Layer 0) |
| S&P500 | 7,483.24 | +0.00% | yfinance (Layer 0) |
| DOW | 52,900.07 | +1.14% | yfinance (Layer 0) |
| WTI | $68.71 | — | yfinance (Layer 0) |
| GOLD | $4,177.5 | — | yfinance (Layer 0) |
| 한국 기준금리 | 2.5% | — | ECOS API (Layer 0) |
| 미국 10년물 | 4.48% | — | FRED API (Layer 0) |
| Fed Funds | 3.63% | — | FRED API (Layer 0) |

**B. 국내·해외 섹터별 일간 등락 테이블** (Layer 1 macro_data.py)
- 국내 KOSPI/KOSDAQ 섹터별 등락 상위 5개
- 미국 NASDAQ/S&P500 섹터별 등락 상위 5개

**C. 외국인·기관 순매수 5거래일 바 차트** (Layer 1 pykrx 수급 데이터)
- KOSPI 기준 최근 5거래일 외국인·기관 순매수 흐름
- 색상: 순매수 = 초록, 순매도 = 빨강

**D. 매크로 에이전트 해설 텍스트** (Layer 2-① 매크로)
- agent_macro.json 값만 근거로 3~4문장
- regime 판정 근거, 주요 지표 시사점, 전략 방향 1문장

**설계 의도**: Layer 0 수집 → Layer 1 가공 → Layer 2-① 해석의 흐름이 리포트 섹션 내에서 위에서 아래로 자연스럽게 이어짐.

---

### ④ 제도준수 현황
**매핑**: Layer 2-③ 제도준수 에이전트 — `agent_compliance.json`

> **승격 이유**: 기존에 포트폴리오 요약에 통합되어 있었으나, DC형 퇴직연금의 법적 한도(70%)는 모든 매매 결정의 전제 조건이므로 독립 섹션으로 분리.

**표시 항목**
| 항목 | 값 | 소스 |
|---|---|---|
| 위험자산 비중 | 65.6% | holdings_config.json 계산값 |
| 법적 한도 | 70% | 시스템 고정 |
| 헤드룸 | 4.4%p (잔여 약 ₩13.8M) | agent_compliance.headroom_pct |
| DC 준수 상태 | ✅ 정상 / ⚠️ 주의 / 🚨 위반 | agent_compliance.veto |
| 거부권 | 미발동 / 발동 | agent_compliance.veto |
| 위반 사항 | 리스트 (없으면 "없음") | agent_compliance.violations |

**비중 시각화**: 위험자산 비중 수평 바 (0~100%), 70% 위치에 빨간 기준선

**리스크 에이전트 코멘트**: "헤드룸 내 신규 매수 가능 금액 ₩OOO" 계산 (Layer 2-③ + 현금 잔고)

---

### ⑤ 매매 전략 가이드
**매핑**: Layer 2 오케스트레이터 → Layer 3 퀀트엔진 종합 → 구체적 행동 지침

> **역할**: 오케스트레이터가 5개 에이전트 의견을 종합한 후, Layer 3 퀀트 제약조건과 결합해 "오늘 당장 해야 할 것"을 5개 항목으로 정리.

**5개 항목 고정 구조**
```
1. 비중 유지  — 현재 위험자산 비중 상태 + 신규 매수 가능 여부
2. 섹터 로테이션 — Layer 2-① 매크로 국면에 따른 섹터 자금 이동 방향
3. 편입 타이밍  — 워치리스트 우선순위 (Layer 2-⑤ 밸류 + Layer 1 스크리너)
4. 갭 리스크 관리 — 미국 변동성(VIX)·환율 급변 시 국내 시장 갭 개장 대비
5. 이익 실현 후보 — SELL_WATCH 종목의 실현 손익 + 대기 여력 계산
```

**데이터 소스**: committee_opinion.json + agent_risk.weight_gap + agent_compliance + holdings_config.json

---

### ⑥ ETF 구조 리스크
**매핑**: Layer 2-② ETF구조 에이전트 — `agent_etf_structure.json` + Layer 1 — `layer1_overlap.py`, `etf_constituents.json`

> **이동 이유**: 마스터플랜 위원회 순서 ②번(ETF구조)이 리스크④보다 앞. 종목 상세 분석 전에 구조적 리스크를 먼저 파악해야 개별 종목 판단의 맥락이 생김.

**표시 항목**

**A. 위험자산 내 테마 집중도** (수평 바)
- AI·반도체·전력인프라, 미국광범위, 로보틱스, 코스닥글로벌 등
- 스웬슨 철학: 단일 테마 권장 최대 ~30% 기준선 표시

**B. ETF 간 구성종목 중복도 테이블**
| 페어 | 중복율 | 공통 상위주 |
|---|---|---|
| 442580 ↔ 485540 | 42.3% | Micron, AMD, Broadcom, Intel, Nvidia |
| 0177N0 ↔ 445290 | 18.7% | 삼성전자, SK하이닉스 |

**C. 포트폴리오 내 단일 종목 집중도 TOP3**
- NVIDIA 4.96%, 삼성전자 3.52%, SK하이닉스 3.20%
- 단일 종목 5% 초과 시 경고

**D. ETF구조 에이전트 코멘트**: 스웬슨 철학 기준 구조적 개선 방향 1~2문장

**설계 의도**: 이 섹션이 리포트에서 "포트폴리오 전체 구조"를 보는 창이며, 이후 보유종목 상세 섹션의 개별 판단에 맥락을 제공.

---

### ⑦ 보유종목 상세 분석
**매핑**: Layer 2-④ 리스크 에이전트 + Layer 2-⑤ 밸류 에이전트 + Layer 1 — pykrx 수급 데이터

**종목별 표시 항목 (위험자산 ETF 한정)**
| 항목 | 내용 | 소스 |
|---|---|---|
| 종목명·코드 | — | holdings_config.json |
| 현재가 | ₩XXX | pykrx (Layer 0) |
| 보유수량 | X주 | holdings_config.json |
| 5팩터 점수 | 78.8점 | portfolio_review.py (Layer 2-④) |
| 신호 배지 | HOLD / MONITOR / SELL_WATCH | portfolio_tracker.json |
| 팩터 분해 바 | M·S·Ma·F·Se 각 팩터별 진행 바 | agent_risk.holdings.factors |
| **외국인·기관 20일 백분위** | 상위 XX% (배경색 시각화) | pykrx 수급 (Layer 1) |
| 수익률 | +XX.X% | holdings_config 계산 |
| **7일 점수 추이 바** | 최근 7거래일 점수 미니 바 | portfolio_tracker.score_history |
| AI 에이전트 서술 | 2~3문장 (JSON 값만 사용) | agent_risk + agent_value |

**팩터 분해 표기**
```
M=모멘텀(0-25) · S=수급(0-20) · Ma=매크로(0-25) · F=펀더멘탈(0-25) · Se=감성(0-5)
```

**SELL_WATCH 추가 표시**
- SELL_WATCH 시작일, 현재 관찰 주차, 4주 매도 실행 카운트다운

**에이전트 서술 원칙** (daily-report-orchestrator 스킬 § 4-3):
- 1문장: 신호 + 직접 원인 팩터 (factor_delta 최대 항목)
- 2문장: score_delta_7d 추세 코멘트
- 3문장: pattern_flag 설명 (있는 경우만)

---

### ⑧ 최적 비중 괴리 분석
**매핑**: Layer 3 — `portfolio_simulator.py` (HRP/Black-Litterman) + Layer 2-④ 리스크 에이전트

> **위상 복원 이유**: Layer 3 퀀트엔진(HRP/BL)이 계산한 최적 비중이 리포트에서 "목표 비중"으로만 표시되어 있었음. 이 숫자가 Layer 3 산출물임을 명확히 레이블링하고 독립 섹션으로 분리.

**표시 항목**

**A. HRP/BL 옵티마이저 종합 해설** (Layer 3 출처 명시)
- 현재 사용 최적화 방식: HRP (Hierarchical Risk Parity) + Black-Litterman 뷰 반영
- 제약조건: AI·반도체 섹터 캡 35%, ETF당 최대 비중 20%, 위험자산 최대 65%

**B. 현재 vs 목표 비중 테이블**
| 종목 | 현재 비중 | HRP 목표 | 괴리 | 판정 | 액션 |
|---|---|---|---|---|---|
| 442580 | 23.2% | 20.0% | -3.2%p | 과다편입 | 분할 매도 검토 |
| 487240 | 14.6% | 12.0% | -2.6%p | 과다편입 | 분할 매도 검토 |
| 485540 | 7.4% | 6.1% | -1.3%p | 과다편입 | SELL_WATCH 병행 |
| 나머지 | — | — | 0%p | 유지 | — |

**C. HRP/BL 통합 해설** (오케스트레이터 종합)
- AI·반도체 테마 과집중 → 분산 방향 제시
- SELL_WATCH 신호와 괴리 방향 일치 여부 교차 검증

**설계 의도**: 매도 판단이 "내 감"이 아니라 Layer 3 수학적 최적화 + Layer 2 에이전트 판단의 교차 확인이라는 것을 명확히 보여줌.

---

### ⑨ 워치리스트
**매핑**: Layer 2-⑤ 밸류 에이전트 + Layer 1 — `etf_screener.py` (ETF 스크리너) + Layer 6 — `paper_trading.py` (가상매수 추적)

> **복원 이유**: 샘플 B(위원회 리포트)에서 3종목·미산출 상태로 정보가 빈약했음. 샘플 A 수준으로 복원 필요.

**종목별 표시 (상위 6종목)**

각 후보 카드 포함 항목:
| 항목 | 내용 | 소스 |
|---|---|---|
| 종목명·코드 | — | watchlist.json |
| 분류 | 국내주식·국내지수·해외지수 등 | etf_screener.py 티어 |
| 3M 모멘텀 | +XX.X% | etf_screener.py (Layer 1) |
| 5팩터 점수 | XX.X점 (미산출 시 "분석 대기") | portfolio_review.py |
| 편입 트리거 | 조건부 / 즉시 / 대기 | watchlist.json trigger |
| 목표 매수가 | 현재가 대비 -X.X% | agent_value.watchlist |
| Snowball 백테스트 승률 | XX% | backtest.py (Layer 3) |
| 가상매수 성과 | ±XX% (paper_trading 추적 중) | paper_trading.py (Layer 6) |
| ETF구조 에이전트 경고 | 포트폴리오 내 중복 위험 여부 | agent_etf_structure (Layer 2-②) |

**트리거 상태 색상**
- 🟢 즉시 트리거 충족
- 🟡 조건부 (목표가 -X% 도달 시)
- ⚪ 관찰 대기

---

### ⑩ 오케스트레이터 최종 결론
**매핑**: Layer 2 — 오케스트레이터 (`committee_opinion.json`) 최종 산출물

> **역할**: 섹션 ②에서 "결론 먼저" 보여줬다면, 섹션 ⑩은 ③~⑨의 모든 근거를 읽은 후 "다시 보는 최종 결론"으로 완결성 제공.

**4분할 박스 구조**
```
┌─────────────────────┬─────────────────────┐
│  ✅ 유지 / HOLD     │  🔴 SELL_WATCH       │
│  (종목별 근거 요약) │  (관찰 주차 + 근거)  │
├─────────────────────┼─────────────────────┤
│  🟡 MONITOR         │  🔍 구조적 핵심 리스크│
│  (회복 조건 명시)   │  (집중도·중복 수치)  │
└─────────────────────┴─────────────────────┘
```

**오케스트레이터 결론 텍스트**
- 전체 3~5문장
- 가중치 적용 결과 요약
- 다음 리포트까지 우선 모니터링 포인트 1~2개
- 거부권 발동 여부 명시

**푸터**
- 생성 시스템: "DC형 퇴직연금 ETF 투자 시스템 v4"
- 가중치: risk(45%) > compliance(25%) > value(15%) > macro(10%) > etf_structure(5%)
- 거부권 상태
- 면책 고지

---

## Layer → 섹션 매핑 요약

| 마스터플랜 Layer | 핵심 파일 | 리포트 섹션 |
|---|---|---|
| Layer 0 데이터 수집 | market_data_collector.py, data_validator.py | ③ 시장 현황 (A·B·C 항목) |
| Layer 1 파이프라인 | macro_data.py, news_sentiment.py, etf_screener.py, layer1_overlap.py | ③-D 매크로 해설, ⑥-B 중복도, ⑨ 워치리스트 모멘텀 |
| Layer 2-① 매크로 | agent_macro.json | ③-D 해설 + ① 헤더 레짐 배지 |
| Layer 2-② ETF구조 | agent_etf_structure.json | ⑥ ETF 구조 리스크 (독립 섹션) |
| Layer 2-③ 제도준수 | agent_compliance.json | ④ 제도준수 현황 (독립 섹션) |
| Layer 2-④ 리스크 | agent_risk.json, portfolio_tracker.json | ⑦ 보유종목 상세 + ⑧ 비중 괴리 |
| Layer 2-⑤ 밸류 | agent_value.json, watchlist.json | ⑨ 워치리스트 + ⑦ 에이전트 서술 |
| Layer 2 오케스트레이터 | committee_opinion.json | ② 위원회 브리핑 + ⑤ 전략 가이드 + ⑩ 최종 결론 |
| Layer 3 퀀트 | portfolio_simulator.py (HRP/BL), backtest.py | ⑧ 최적 비중 괴리 (HRP 목표 비중) + ⑨ 백테스트 승률 |
| Layer 4 리포트 | daily_report.py, layer4_report.py | 전체 조립·HTML 렌더링 |
| Layer 5 알림 | layer5_notify.py | Gmail / Telegram 발송 (리포트 외부) |
| Layer 6 이력 | layer6_history.py, portfolio_tracker.json, paper_trading.py | ① 헤더 시계열 + ⑦ 7일 추이 + ⑨ 가상매수 성과 |

---

## 샘플 A/B 대비 주요 변경 사항

| 항목 | 샘플 A (기존 v4) | 샘플 B (위원회) | 통합 설계서 v1 |
|---|---|---|---|
| 5-Agent 패널 카드 | ❌ 없음 | ✅ 있음 | ✅ ② 위원회 브리핑 |
| 오늘의 알림 박스 | ✅ 있음 | ❌ 없음 | ✅ ② 위원회 브리핑 내 통합 |
| 시계열 헤더 (전일/7일) | ✅ 있음 | ❌ 없음 | ✅ ① 헤더 |
| 섹터 등락 테이블 | ✅ 있음 | ❌ 없음 | ✅ ③ 시장 현황 |
| 외국인 5일 순매수 바 | ✅ 있음 | ❌ 없음 | ✅ ③ 시장 현황 |
| 제도준수 독립 섹션 | ❌ 통합 | ⚠️ 포트폴리오 내 통합 | ✅ ④ 독립 섹션 |
| ETF구조 독립 섹션 | ❌ 없음 | ✅ 있음 (후반부) | ✅ ⑥ 앞으로 이동 |
| 외국인·기관 백분위 (종목별) | ✅ 있음 | ❌ 없음 | ✅ ⑦ 보유종목 복원 |
| 7일 점수 추이 바 | ✅ 있음 | ❌ 없음 | ✅ ⑦ 보유종목 복원 |
| Layer 3 HRP/BL 레이블 | ❌ "목표 비중"만 | ❌ 동일 | ✅ ⑧ 독립 섹션 + 출처 명시 |
| 워치리스트 상세도 | ✅ 6종목 + 트리거 | ⚠️ 3종목 미산출 | ✅ ⑨ 6종목 복원 |

---

## 다음 단계

1. **이 설계서 확인 후 합의** → ini님 검토 및 수정
2. **HTML 작업 착수** → daily_report.py에 v5 섹션 구조 반영
3. **Layer 3 HRP 목표 비중 연동 확인** → portfolio_simulator.py 출력 포맷 점검
4. **워치리스트 5팩터 자동 산출** → SELL_WATCH 종목 교체 시 후보 스코어링 자동화

---

*본 설계서는 마스터플랜 v2 기준 · 시스템 구축 3번째 원칙(유기적 통합) 적용*  
*daily-report-orchestrator 스킬 § 2~4 스키마와 완전 호환*
