# corazzon/finance-data-analysis 분석 리포트

> 작성일: 2026-06-30  
> 대상 레포: https://github.com/corazzon/finance-data-analysis  
> 목적: 현재 투자 시스템의 시장 데이터 수집 문제 해결 및 시스템 고도화 요소 도출

---

## 1. 레포지토리 개요

인프런 강의 코드로 공개된 파이썬 금융 데이터 분석 예제 모음. 2021년 기준으로 작성되었으며 아래 6개 챕터로 구성된다.

| 챕터 | 내용 |
|------|------|
| Ch2 | FDR + KRX 전종목 리스트 수집 |
| Ch3 | 개별 종목 데이터 수집 (FDR + Naver Finance + plotly) |
| Ch4 | **ETF 목록 및 가격 수집 (네이버 ETF API)** |
| Ch5 | 섹터/테마별 종목 수집 |
| Ch6 | 기술지표 계산 (RSI, MACD, 볼린저 밴드) |

---

## 2. 우리 시스템 현재 데이터 문제

현재 파이프라인에서 발생 중인 데이터 수집 문제를 정리한다.

### 문제 1: ETF 현재가 수집 불안정 (pykrx 의존)

`layer1_data_pipeline.py`의 `_fetch_etf_prices_naver()` 함수는 네이버 ETF API를 시도하고, 실패 시 `pykrx`로 fallback한다. pykrx는 KRX 공식 API가 아닌 웹 스크래핑 기반이라 다음 취약점이 있다.

- KRX 사이트 구조 변경 → 파싱 오류
- 장 마감 후 / 공휴일 → 데이터 없음 또는 None 반환
- 개별 ETF 조회 시 ticker 포맷 이슈 (종목코드 앞 0 처리 등)

### 문제 2: Mock 모드에서 하드코딩 의존

Live 모드 API 실패를 방지하기 위해 Mock 모드를 두었으나, HOLDINGS_BASE, EXPENSE_RATIO 등 여러 곳에 하드코딩이 분산되어 있어 포트폴리오 변경 시 누락이 발생한다 (이번 세션에서 KODEX 증권 관련 3개 버그가 이 원인).

### 문제 3: 글로벌 지수 데이터 수집

S&P500, 나스닥 등 글로벌 지수는 FDR 또는 외부 API 의존. FDR의 해외 지수 조회는 내부적으로 Yahoo Finance를 사용하는 경우가 많아 안정성이 불균일하다.

---

## 3. 레포에서 발견한 핵심 해결책

### ★★★ 핵심: 네이버 Finance ETF API (Ch 4.1)

```python
url = "https://finance.naver.com/api/sise/etfItemList.nhn?etfType=0&targetColumn=market_sum&sortOrder=desc"
response = requests.get(url)
etf_list = response.json()["result"]["etfItemList"]
df = pd.DataFrame(etf_list)
```

**반환 필드:**

| 필드 | 설명 |
|------|------|
| `itemcode` | 종목코드 (6자리) |
| `itemname` | ETF 이름 |
| `nowVal` | **현재가** ← 우리가 필요한 핵심 데이터 |
| `changeVal` | 전일 대비 등락액 |
| `changeRate` | 등락률 (%) |
| `nav` | 순자산가치 (NAV) |
| `threeMonthEarnRate` | **3개월 수익률** ← 현재 모멘텀 지표로 사용 중 |
| `quant` | 거래량 |
| `marketSum` | 시가총액 |

**왜 중요한가:**

- 단순 HTTP GET, 인증 없음 → 불안정 요소 없음
- 한국 거래소 상장 전체 ETF 한 번에 조회 (현재 약 930개)
- 우리 보유 5개 ETF (442580, 487240, 445290, 360750, 485540, 0177N0) 모두 포함
- `nowVal`이 현재가, `threeMonthEarnRate`가 3개월 수익률 → **layer1의 `_fetch_etf_prices_naver()`와 모멘텀 계산을 이 API 하나로 통합 가능**
- pykrx fallback 불필요해짐

**현재 우리 코드와의 비교:**

현재 `_fetch_etf_prices_naver()`도 같은 URL을 사용하고 있으나, 응답 파싱 후 `nowVal`을 `float` 변환하는 과정에서 간헐적으로 실패하거나 None이 들어오는 케이스가 있다. 이 레포의 코드처럼 전체 ETF를 DataFrame으로 받은 뒤 ticker로 필터링하는 방식이 더 안정적이다.

**적용 방향 (제안, 아직 미적용):**

```python
# 현재 방식: 개별 ticker별 요청 후 합산 → 실패 가능성 높음
# 개선 방식: 전체 ETF 한 번에 받고 dict로 인덱싱

def fetch_all_etf_prices() -> dict:
    url = "https://finance.naver.com/api/sise/etfItemList.nhn?etfType=0&targetColumn=market_sum&sortOrder=desc"
    r = requests.get(url, timeout=10)
    items = r.json()["result"]["etfItemList"]
    return {item["itemcode"]: item for item in items}

# 사용
all_etf = fetch_all_etf_prices()
price = all_etf.get("442580", {}).get("nowVal")  # PLUS 글로벌HBM반도체
three_month_return = all_etf.get("442580", {}).get("threeMonthEarnRate")
```

---

### Ch3: 종목명 → 코드 변환 패턴

```python
import FinanceDataReader as fdr
df_krx = fdr.StockListing('KRX')
name_to_code = dict(zip(df_krx.Name, df_krx.Code))
code = name_to_code.get("삼성전자")  # → "005930"
```

우리 시스템의 `etf_holdings.json` 구성 및 종목 스크리닝 시 활용 가능.

---

### Ch6: 기술지표 계산 (RSI, MACD, 볼린저 밴드)

레포의 Ch6은 pandas로 직접 기술지표를 구현한다. TA-Lib 없이 순수 pandas로 계산한다는 점이 의존성 측면에서 유리하다.

**RSI 계산 (pandas 순수 구현):**

```python
def calc_rsi(df, period=14):
    delta = df['Close'].diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.rolling(window=period).mean()
    avg_loss = loss.rolling(window=period).mean()
    rs = avg_gain / avg_loss
    rsi = 100 - (100 / (1 + rs))
    return rsi
```

**볼린저 밴드:**

```python
def calc_bollinger(df, window=20):
    ma = df['Close'].rolling(window).mean()
    std = df['Close'].rolling(window).std()
    upper = ma + 2 * std
    lower = ma - 2 * std
    return upper, ma, lower
```

**MACD:**

```python
ema12 = df['Close'].ewm(span=12).mean()
ema26 = df['Close'].ewm(span=26).mean()
macd = ema12 - ema26
signal = macd.ewm(span=9).mean()
```

**우리 시스템 적용 포인트:**

현재 `layer3_quant.py`의 퀀트 신호는 `momentum_3m`과 `momentum_1m` 두 가지에만 의존한다. RSI와 MACD를 추가하면 과매수/과매도 판단 및 추세 전환 감지가 가능해진다.

---

### Ch5: 섹터/테마별 종목 수집

```python
# KRX 테마 분류 → ETF 스크리닝에 활용 가능
df_sector = fdr.StockListing('KRX')
# 'Sector', 'Industry' 컬럼으로 테마 필터링
```

ETF 스크리너(`etf_screener.py`)의 유니버스 확장에 참고할 수 있다. 다만 테마 분류 기준이 자주 변경되므로 참고용으로만 활용 권장.

---

## 4. 업그레이드 우선순위 및 제안 로드맵

### 우선순위 1 (즉시 적용 권장): ETF API 안정화

**파일:** `pipeline/layer1_data_pipeline.py`

`_fetch_etf_prices_naver()` 내부 구현을 "전체 ETF 한 번에 조회 → dict 인덱싱" 방식으로 교체. 현재 개별 ticker 파싱 방식보다 훨씬 안정적이다. 변경 범위가 함수 하나로 국한되며 인터페이스(반환값 형태)는 동일하게 유지 가능.

예상 효과: `nowVal` None 오류 제거, pykrx fallback 의존 제거, `threeMonthEarnRate` 직접 수집으로 별도 수익률 계산 불필요.

### 우선순위 2 (중기): 기술지표 신호 추가

**파일:** `pipeline/layer3_quant.py`

ETF 가격 히스토리를 FDR로 가져와 RSI 14일, MACD 신호선 교차를 계산, 기존 모멘텀 점수에 가중치로 반영. 단, 가격 히스토리 수집이 추가 API 호출을 의미하므로 캐싱 전략(일 1회 수집 후 파일 저장)이 필요하다.

```
신호 조합 예시:
- momentum_3m 점수 (기존) + RSI < 30 (과매도) → 매수 신호 강화
- momentum_3m 점수 (기존) + RSI > 70 (과매수) → 매도/관망 신호
- MACD 골든크로스 발생 → 상승 추세 진입 신호
```

### 우선순위 3 (선택): NAV 프리미엄/디스카운트 모니터링

네이버 ETF API의 `nav` 필드를 활용해 `nowVal / nav - 1` = NAV 대비 프리미엄률을 계산. ETF가 NAV 대비 지나치게 고평가(+1% 이상)되어 있으면 매수 유보 신호로 활용 가능.

---

## 5. 한계 및 주의사항

| 항목 | 내용 |
|------|------|
| **코드 작성 시점** | 2021년. 일부 Naver Finance API 파라미터가 변경되었을 수 있음. 단, Ch4.1의 ETF API URL은 현재도 정상 동작 확인됨 (실제 우리 layer1에서 사용 중) |
| **글로벌 지수** | S&P500, 나스닥 등 글로벌 지수 수집 방법은 제공하지 않음. FDR 의존 유지 필요 |
| **Naver 스크래핑 리스크** | 네이버 측 정책 변경 시 API 응답 형식이 바뀔 수 있음. 에러 처리 코드 필수 |
| **실시간 데이터 아님** | `nowVal`은 장 중 갱신되나, 장 마감 후에는 종가 기준으로 고정됨. 우리 파이프라인이 장 마감 후 실행되므로 실제로는 종가와 동일 |
| **cufflinks/QuantFig** | Ch6 시각화에 cufflinks 사용 — 현재 유지보수 중단 라이브러리. 우리 시스템에는 적용 불필요 |

---

## 6. 결론

이 레포에서 가장 즉각적인 가치는 **Ch4.1의 네이버 ETF API 패턴**이다. 현재 우리 layer1이 이미 같은 URL을 사용하고 있으나 파싱 방식이 불안정한 상태인데, 이 레포의 "전체 리스트 DataFrame → dict 인덱싱" 패턴으로 교체하면 None 오류와 pykrx 의존을 동시에 제거할 수 있다.

기술지표(RSI, MACD)는 layer3 퀀트 엔진을 고도화하는 데 직접 활용 가능하며, 별도 외부 라이브러리 없이 pandas만으로 구현 가능하다는 점이 장점이다.

적용 전 확인 요청 사항:

1. **ETF API 안정화 (우선순위 1)** 먼저 적용할지 여부
2. **기술지표 추가 (우선순위 2)** 시 가격 히스토리 수집 주기 (일 1회 캐싱 vs. 매 파이프라인 실행 시마다)
3. **NAV 모니터링 (우선순위 3)** 포함 여부
