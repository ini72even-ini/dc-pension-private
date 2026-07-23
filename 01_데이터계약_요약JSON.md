# 데이터 계약 — 요약 JSON 스키마 (시스템의 공용어)

데이터 레이어(FinanceDataReader + ETF-it)가 점검 때마다 만들어
**모든 에이전트에게 똑같이 건네주는 입력 데이터**의 형식이다.
원본 데이터를 다 넘기지 않고, 이 가벼운 요약만 넘겨 토큰을 아낀다.

## 들어가는 항목

| 묶음 | 필드 | 설명 |
|---|---|---|
| 포트폴리오 | `holdings[]` | 보유 ETF 목록(티커·이름·분류·비중·평가액) |
| 포트폴리오 | `risk_asset_ratio` | 현재 위험자산 비중(%) — 70% 한도 점검용 |
| 포트폴리오 | `cash` | 예수금 |
| 중복도 | `overlap` | ETF 간 실질 종목 중복(상위 겹침 종목·중복률) |
| 매크로 | `macro` | KOSPI 국면, 기준금리, 환율(USD/KRW), 인플레 등 |
| 개별 ETF | `etf_metrics[]` | ETF별 총보수(수수료), 모멘텀, 최근 낙폭(MDD) |
| 밸류 | `valuation` | 헌장의 7대 황금지표·매력도 지수(있으면) |
| 메타 | `as_of` | 데이터 기준 시각 |

## 예시 (구조 이해용 — 실제 값 아님)

```json
{
  "as_of": "2026-06-28T08:00:00+09:00",
  "cash": 1200000,
  "risk_asset_ratio": 68.5,
  "holdings": [
    { "ticker": "360750", "name": "TIGER 미국S&P500", "class": "risk",
      "weight": 35.0, "value": 7000000, "leverage_or_inverse": false },
    { "ticker": "133690", "name": "TIGER 미국나스닥100", "class": "risk",
      "weight": 20.0, "value": 4000000, "leverage_or_inverse": false },
    { "ticker": "305080", "name": "TIGER 미국채10년", "class": "safe",
      "weight": 25.0, "value": 5000000, "leverage_or_inverse": false }
  ],
  "overlap": { "top_overlap_pct": 38.0,
               "top_names": ["엔비디아", "애플", "마이크로소프트"] },
  "macro": { "kospi_zone": "주식비중 축소 구간", "base_rate_kr": 2.75,
             "usdkrw": 1365, "regime": "고금리 후반" },
  "etf_metrics": [
    { "ticker": "360750", "expense_ratio": 0.07, "momentum_3m": 4.2, "mdd_6m": -9.1 }
  ],
  "valuation": { "attractiveness_index": "unknown" }
}
```

> `class` 는 `risk`(위험) / `safe`(안전) 둘 중 하나. 이 분류로 70% 한도를 자동 점검한다.
> `leverage_or_inverse: true` 면 제도·세제 에이전트가 즉시 위반으로 잡는다.
