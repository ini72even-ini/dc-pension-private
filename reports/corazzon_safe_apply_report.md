# corazzon 레포 → 우리 시스템 안전 적용 분석 (2차 정밀 리포트)

> 작성일: 2026-06-30  
> 기준: layer1~layer4 실제 코드 직접 분석 후 작성

---

## 핵심 결론

레포에서 현재 우리 시스템에 **안전하게 적용 가능한 것은 1가지**다.  
나머지는 모두 에러 유발, 전략 훼손, 아키텍처 충돌 위험으로 배제한다.

---

## ✅ 적용 가능 (1가지): Naver ETF API 3차 폴백 — 가격(price)만

### 무엇을 하는가

현재 `collect_etf_metrics()`의 데이터 수집 흐름:

```
FDR (1차) → pykrx (2차) → ⚠️ 여기서 실패 시 해당 ticker 완전 누락
```

여기에 Naver ETF API를 3차 폴백으로 추가:

```
FDR (1차) → pykrx (2차) → Naver ETF API (3차, 가격만) → 최종 실패 경고
```

### 왜 안전한가

코드를 직접 확인한 결과:

- **layer2_agents.py 339번째 줄**: `[h for h in holdings if h.get("momentum_3m") is not None]`  
  → momentum이 None이면 해당 ETF를 조용히 제외한다. None 처리가 이미 되어 있음.
- **layer3_quant.py**: `update_prices_from_summary()`에서 `price`만 읽는다. momentum은 전혀 사용하지 않음.
- **layer4_report.py 234번째 줄**: `h.get("momentum_3m")` → None 반환 후 별도 처리함.
- **기존 FDR/pykrx 로직 완전 유지**: 기존 코드 한 줄도 변경 없음. 뒤에 추가만 함.

### 무엇을 가져오는가 (정확히 명시)

| 필드 | 가져오는가 | 이유 |
|------|-----------|------|
| `price` (nowVal) | ✅ | Naver API 직접 제공 |
| `momentum_3m` | ❌ | OHLCV 200일 히스토리 필요. 단순 가격으로 계산 불가 |
| `momentum_1m` | ❌ | 동일 |
| `mdd_6m` | ❌ | 동일 |
| `vol_annualized` | ❌ | 동일 |

→ **가격만 확보한 부분 결과**를 반환. 모멘텀/MDD/변동성은 None으로 두고 각 레이어의 기존 None 처리에 위임.

### 적용할 코드

`layer1_data_pipeline.py`의 `collect_etf_metrics()` 내, pykrx 루프 종료 직후:

```python
# ── 3차 시도: Naver Finance ETF API (현재가만) ─────────────────────────
# Naver API는 threeMonthEarnRate도 제공하지만 계산 방식(역일 3개월)이
# 우리 momentum_3m(63 거래일 수익률)과 달라 혼용하지 않는다.
if failed:
    try:
        import requests
        naver_url = (
            "https://finance.naver.com/api/sise/etfItemList.nhn"
            "?etfType=0&targetColumn=market_sum&sortOrder=desc"
        )
        r = requests.get(naver_url, timeout=8)
        r.raise_for_status()
        naver_dict = {
            item["itemcode"]: item
            for item in r.json()["result"]["etfItemList"]
        }
        for ticker in failed[:]:
            item = naver_dict.get(ticker)
            if item and item.get("nowVal"):
                metrics.append({
                    "ticker":         ticker,
                    "price":          float(item["nowVal"]),
                    "expense_ratio":  EXPENSE_RATIO.get(ticker, 0.30),
                    "momentum_3m":    None,   # OHLCV 없어 계산 불가
                    "momentum_1m":    None,
                    "mdd_6m":         None,
                    "vol_annualized": None,
                })
                failed.remove(ticker)
                print(f"  ✓ {ticker} (Naver 가격만): {float(item['nowVal']):,.0f}원")
    except Exception as e:
        print(f"  [경고] Naver ETF API: {e}")
```

변경 범위: **`collect_etf_metrics()` 함수 내 15줄 추가, 기존 코드 변경 없음**.

---

## ✅ 추가 정리 (코드 정비, 기능 변화 없음): layer3 죽은 코드 제거

`layer3_quant.py` 110번째 줄:

```python
elif ticker == "102970":  # KODEX 증권 — 매도
    etf_targets[ticker] = {"name": h["name"], "class": "risk",
                           "target_pct": 0.0, "locked": True}
```

KODEX 증권(102970)은 이미 HOLDINGS_BASE에서 제거된 상태라 이 조건은 절대 실행되지 않는다.  
그러나 코드에 남아 있어 혼란을 줄 수 있다. 삭제해도 동작에 전혀 영향 없다.

---

## ❌ 배제 항목 및 이유

### 1. `threeMonthEarnRate`를 `momentum_3m` 대체값으로 사용

**문제**: Naver의 `threeMonthEarnRate`는 **역일(calendar) 3개월 수익률**이다.  
우리 `momentum_3m`은 `_compute_from_series()`에서 **63 거래일 기준**으로 계산한다.

```python
# 현재 코드
idx_3m = max(0, len(close_series) - 63)
mom_3m = (price / float(close_series.iloc[idx_3m]) - 1) * 100
```

두 값은 같은 기간을 지칭해도 계산 결과가 다르다. layer2 에이전트는 ETF 간 momentum_3m을 **상대 비교**해 투자 판단을 내린다. 계산 방식이 섞이면 랭킹이 왜곡된다.

→ **전략 훼손. 배제.**

---

### 2. RSI / MACD / 볼린저 밴드를 layer3 퀀트 엔진에 추가

**문제**: Layer3는 `summary JSON`에서 가격만 읽어 **포트폴리오 금액 최적화**를 수행한다. 기술지표를 추가하려면:

- Layer3가 직접 OHLCV를 FDR/pykrx에서 새로 가져와야 함 → **layer3에 새로운 네트워크 의존성 추가**
- 기술지표 신호를 layer3 제약 조건에 반영하려면 `determine_target_weights()` 로직 대폭 수정 필요
- 기술지표를 layer2 에이전트가 인식하도록 프롬프트도 수정 필요

변경 범위가 layer1→layer2→layer3에 걸쳐 연쇄되며, 각 연결 지점마다 새로운 실패 경로가 생긴다.

→ **에러 발생 위험 + 아키텍처 교란. 배제.**

---

### 3. NAV 프리미엄/디스카운트 모니터링 (`nowVal / nav - 1`)

**문제**: 우리가 보유한 ETF(HBM반도체, AI전력, S&P500, 로봇, AI테크TOP10)는 모두 일평균 거래대금이 수백억 원 이상인 유동성 높은 ETF다. 이 ETF들의 NAV 프리미엄은 일반적으로 ±0.1~0.3% 내외로, 투자 결정에 영향을 주는 수준이 아니다.

지표를 추가해도 layer2 에이전트 프롬프트에 반영하지 않으면 수집만 하고 사용되지 않는 **죽은 데이터**가 된다.

→ **실익 없음. 배제.**

---

### 4. 섹터/테마별 종목 수집 (Ch5)

우리 시스템은 신규 ETF 스크리닝이 목적이 아니다. DC형 퇴직연금 가능 ETF 중 이미 선택된 종목을 운용하는 시스템이다. 섹터 분류 데이터는 적용처 없음.

→ **불필요. 배제.**

---

### 5. cufflinks / QuantFig 시각화

2021년 이후 유지보수가 중단된 라이브러리. 현재 layer4는 직접 HTML 리포트를 생성한다. 충돌 위험만 있고 이점 없음.

→ **배제.**

---

## 요약

| 항목 | 판단 | 적용 범위 |
|------|------|-----------|
| Naver ETF API 3차 폴백 (가격만) | ✅ 적용 | layer1 `collect_etf_metrics()` +15줄 |
| layer3 죽은 코드(102970) 제거 | ✅ 적용 | layer3 4줄 삭제 |
| threeMonthEarnRate → momentum_3m 대체 | ❌ 배제 | 전략 훼손 |
| RSI/MACD/볼린저 layer3 추가 | ❌ 배제 | 에러 발생·아키텍처 교란 |
| NAV 프리미엄 모니터링 | ❌ 배제 | 실익 없음 |
| 섹터/테마 수집 (Ch5) | ❌ 배제 | 불필요 |
| cufflinks/QuantFig | ❌ 배제 | 라이브러리 위험 |

---

## 다음 단계

적용 승인 시:
1. `layer1_data_pipeline.py` — Naver 3차 폴백 코드 삽입
2. `layer3_quant.py` — 102970 죽은 코드 4줄 삭제
3. mock 테스트 → live 파이프라인 재실행으로 검증
