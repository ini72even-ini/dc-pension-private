---
name: daily-report-orchestrator
description: DC형 퇴직연금 ETF 투자 시스템의 데일리 리포트를 5-Agent 위원회(매크로/ETF구조/제도준수/리스크/밸류) 실제 분석 → 리드 오케스트레이터 종합 → 섹션별 자연어 서술 변환을 거쳐 생성한다. "리포트 생성", "데일리 리포트", "daily_report 실행" 요청 시 이 파이프라인을 반드시 따른다. 원본 데이터를 임의로 요약/재구성하지 않고, 각 에이전트의 JSON 출력에 근거해서만 서술을 작성한다.
---

# 데일리 리포트 오케스트레이션 지시서

## 0. 목적
지금까지의 리포트 개선안(v4)에서 등장한 "🤖 매크로 레짐 에이전트", "🤖 리스크/모멘텀 에이전트" 같은 서술은 목업이었다.
이 문서는 그 서술이 **실제로 5-Agent 위원회의 산출값에서 나오도록** 파이프라인 명령을 코드/프롬프트 수준으로 못박는다.

핵심 원칙: **LLM은 숫자를 만들지 않는다. 에이전트 JSON에 있는 숫자만 문장으로 옮긴다.**

---

## 1. 파이프라인 5단계

```
[Step 0] 데이터 수집          layer0: market_data_collector.py, data_validator.py
    ↓
[Step 1] 5-Agent 병렬 분석     layer2_agents.py → 에이전트별 표준 JSON 출력 (섹션 2 참조)
    ↓
[Step 2] 리드 오케스트레이터 종합   layer2_orchestrator.py → constraints.json + committee_opinion.json
    ↓
[Step 3] 섹션별 LLM 서술 변환    report_writer.py → 프롬프트 템플릿에 JSON 주입 → 문장 생성 (섹션 3 참조)
    ↓
[Step 4] 리포트 조립/발행       daily_report.py → HTML/텔레그램/이메일
```

기존 마스터플랜 대비 **신규로 필요한 것은 Step 1의 "표준 JSON 출력 형식"과 Step 3의 "프롬프트 템플릿"뿐**이다.
Step 0, 2(부분), 4는 이미 존재하는 모듈을 재사용한다.

---

## 2. 에이전트별 표준 출력 스키마

5개 에이전트는 각자 담당 도메인에 대해 **아래 형식을 반드시 지켜서** JSON을 출력한다. 서술 없이 판단/근거/신뢰도만 담는다 — 문장은 Step 3에서 LLM이 만든다.

```json
// agent_macro.json — ① 매크로 에이전트 (달러오 철학: 금리·환율·국면)
{
  "agent": "macro",
  "regime": "risk_off_caution",              // risk_on | risk_off_caution | risk_off
  "signals": {
    "kospi_5d_pct": 2.3, "kosdaq_5d_pct": 0.8,
    "usdkrw_1d_pct": 0.41, "vix_level": 17.8, "vix_1d_pct": 6.1,
    "foreign_net_buy_5d_krw": [-32000000000, 85000000000, -18000000000, 210000000000, 178000000000]
  },
  "sector_moves": {"domestic": [{"sector":"반도체","pct":2.8},{"sector":"자동차","pct":-1.2}],
                     "overseas": [{"sector":"반도체·AI인프라","pct":1.4},{"sector":"에너지","pct":-1.9}]},
  "us_kr_linkage_note_id": "semiconductor_chain_sync",   // 사전 정의된 상관관계 룰 ID (임의 서술 금지)
  "confidence": 0.82
}

// agent_etf_structure.json — ② ETF구조 에이전트 (스웬슨 철학: 중복·쏠림 검증)
{
  "agent": "etf_structure",
  "overlap_warnings": [
    {"pair": ["461450","tiger_kosdaq150"], "correlation": 0.81, "flag": "high_overlap"}
  ],
  "theme_concentration": {"반도체·AI": 0.307, "로보틱스": 0.142},   // 위험자산 내 테마 비중
  "confidence": 0.9
}

// agent_compliance.json — ③ 제도준수 에이전트 (70% 한도, 적격성, 수수료) — 거부권 보유
{
  "agent": "compliance",
  "risk_asset_ratio": 0.656, "limit": 0.70, "headroom_pct": 0.044,
  "violations": [], "watchlist_flags": [
    {"code":"tiger_csi300","flag":"em_exposure_review"}
  ],
  "veto": false
}

// agent_risk.json — ④ 리스크 에이전트 (변동성·MDD·모멘텀 신호)
{
  "agent": "risk",
  "holdings": [
    {"code":"445290","score":28.7,"signal":"SELL_WATCH","weeks_below_45":0,
     "factor_delta_1d":{"M":0,"S":0,"F":15,"Ma":7,"Se":7},
     "score_delta_1d":-3.8,"score_delta_7d":-15.1,
     "supply_percentile_20d":5, "pattern_flag":"dead_cat_bounce"}
    // ... 종목별 반복
  ],
  "optimal_weights_source": "portfolio_simulator.py::HRP_BL",
  "weight_gap": [
    {"code":"485540","current":0.074,"target":0.040,"gap":-0.034}
    // ... 종목별 반복
  ]
}

// agent_value.json — ⑤ 밸류 에이전트 (7대 황금지표: 매력도 지수)
{
  "agent": "value",
  "holdings": [
    {"code":"442580","valuation_score":22,"percentile_vs_sector":74,"flag":"premium_but_justified"}
  ],
  "watchlist": [
    {"code":"482620","valuation_score":68,"target_entry_pct_below_current":-2.0,"backtest_winrate":0.71}
  ]
}
```

**규칙**: 각 에이전트 스크립트(`layer2_agents.py` 내 5개 함수)는 반드시 위 스키마로 리턴한다. 필드 추가는 자유지만 필드 삭제·이름 변경 금지 (Step 3 템플릿이 이 키를 직접 참조하기 때문).

---

## 3. 리드 오케스트레이터 종합 규칙

`layer2_orchestrator.py`가 5개 JSON을 입력받아 아래 순서로 병합한다.

1. **거부권 체크**: `agent_compliance.veto == true`면 다른 4개 의견과 무관하게 해당 액션 차단, `committee_opinion.json`에 `"blocked_by":"compliance"` 기록.
2. **충돌 해소 우선순위**: 종목 신호가 에이전트 간 상충할 경우 `risk(45%) > compliance(25%) > value(15%) > macro(10%) > etf_structure(5%)` 가중치로 최종 신호 결정. (가중치는 조정 가능한 설정값으로 분리)
3. **종합 출력** `committee_opinion.json`:
```json
{
  "date": "2026-07-04",
  "market_regime": "risk_off_caution",
  "risk_budget": {"current":0.656,"limit":0.70,"headroom":0.044},
  "holdings_final": [
    {"code":"445290","final_signal":"SELL_WATCH","driving_agent":"risk","supporting_agents":["value"]}
  ],
  "watchlist_final": [
    {"code":"482620","status":"trigger_pending","driving_agent":"value"}
  ],
  "constraints_json_ref": "constraints_20260704.json"
}
```
이 JSON이 스크린샷의 "5개 의견 종합 → 제약조건 JSON 발행" 단계의 실제 산출물이다.

---

## 4. 섹션별 LLM 서술 변환 프롬프트 (Step 3)

`report_writer.py`가 섹션마다 아래 **고정 프롬프트**에 해당 JSON을 주입해 호출한다. 모델은 Claude(Sonnet)로, temperature 낮게(0.2~0.3) 설정해 숫자 왜곡을 방지한다.

### 4-1. 시장 해설 프롬프트
```
당신은 매크로 에이전트의 대변인이다. 아래 JSON(agent_macro.json)에 있는 수치만 사용해
3~4문장의 시장 해설을 작성하라. JSON에 없는 수치나 섹터명을 만들어내지 마라.
반드시 포함: regime 판정, 국내/해외 섹터 상위 등락 1개씩, us_kr_linkage_note_id에 해당하는
사전 정의 설명(별도 lookup table 참조), 전략 시사점 1문장.
출력은 한국어 존댓말, 광고성 표현 금지, 최대 120단어.
[JSON 삽입]
```

### 4-2. 위험자산/비중 괴리 프롬프트
```
당신은 리스크 에이전트와 오케스트레이터의 대변인이다. agent_risk.json의 weight_gap 배열과
agent_compliance.json의 headroom_pct만 근거로 사용하라. 종목별 괴리(gap)가 -0.02 이하인
종목은 "과다 편입", +0.02 이상인 종목은 "과소 편입"으로 표기하고 액션을 1줄로 제안하라.
숫자는 JSON 값을 그대로 %p로 변환해 표기하라. 새로운 숫자를 계산하거나 추정하지 마라.
```

### 4-3. 보유종목 서술 프롬프트 (종목당 1회 호출)
```
당신은 리스크·밸류 에이전트의 대변인이다. 아래 종목 JSON(agent_risk.holdings[i],
agent_value.holdings[i])만 근거로 2~3문장을 작성하라.
1문장: 오늘 신호(signal)와 그 직접 원인이 된 팩터(factor_delta_1d 중 절댓값 최대 항목).
2문장: score_delta_7d 부호에 따른 추세 코멘트.
3문장(선택): pattern_flag가 있으면 그 의미를 설명.
공급망/실적 등 JSON에 없는 정보를 추정해서 넣지 마라.
```

### 4-4. 워치리스트 트리거 프롬프트 (후보당 1회 호출)
```
당신은 밸류 에이전트의 대변인이다. agent_value.watchlist[i]의 target_entry_pct_below_current와
backtest_winrate만으로 진입 조건 문장을 작성하라. 값이 없으면 "조건부 트리거"로만 표기하고
숫자를 지어내지 마라.
```

**검증 게이트**: `report_writer.py`는 LLM 출력에 JSON에 없는 숫자(정규식으로 숫자 토큰 추출 후 JSON 값과 대조)가 포함되면 해당 문장을 폐기하고 재시도(최대 2회) → 실패 시 신호/점수만 표기한 템플릿 문장으로 폴백한다. 이 가드레일이 없으면 v4에서처럼 "그럴듯하지만 근거 없는 서술"이 그대로 나간다.

---

## 5. daily_report.py 통합 지점 (의사코드)

```python
# daily_report.py
opinions = {
  "macro": layer2_agents.run_macro(),
  "etf_structure": layer2_agents.run_etf_structure(),
  "compliance": layer2_agents.run_compliance(),
  "risk": layer2_agents.run_risk(),
  "value": layer2_agents.run_value(),
}
committee = layer2_orchestrator.synthesize(opinions)   # 섹션 3

sections = {
  "market_commentary": report_writer.write(TEMPLATE_MARKET, opinions["macro"]),
  "risk_gap": report_writer.write(TEMPLATE_RISK_GAP, opinions["risk"], opinions["compliance"]),
  "holdings_narratives": [
      report_writer.write(TEMPLATE_HOLDING, h_risk, h_value)
      for h_risk, h_value in zip(opinions["risk"]["holdings"], opinions["value"]["holdings"])
  ],
  "watchlist_triggers": [
      report_writer.write(TEMPLATE_WATCHLIST, w) for w in opinions["value"]["watchlist"]
  ],
}
render_html(sections, committee)   # 기존 v4 템플릿 구조 그대로 재사용
```

---

## 6. 단계적 적용 순서 (한 번에 다 하지 않는다)

| 단계 | 작업 | 산출물 |
|---|---|---|
| 1 | 5개 에이전트 함수에 섹션 2 스키마로 JSON 리턴 추가 (기존 스코어링 로직은 그대로 두고 출력 포맷만 표준화) | `agent_*.json` 5종 |
| 2 | `layer2_orchestrator.py`에 섹션 3 병합 로직 구현 | `committee_opinion.json` |
| 3 | `report_writer.py` 신설, 섹션 4 프롬프트 4종 + 검증 게이트 구현 | 섹션별 서술 텍스트 |
| 4 | `daily_report.py`에서 v4 HTML 템플릿의 목업 텍스트를 `report_writer` 출력으로 교체 | 실제 데일리 리포트 |

---

## 7. Cowork 적용 방법 (가장 효율적인 경로)

1. 이 문서를 그대로 `~/InvestmentAgent/.claude/skills/daily-report-orchestrator/SKILL.md` (또는 Cowork 프로젝트의 `skills/` 폴더)에 저장한다. Cowork/Claude Code가 "리포트 생성", "daily_report 돌려줘" 같은 요청을 받으면 이 스킬을 자동으로 참조하도록 description에 트리거 문구를 넣어뒀다.
2. 기존 `Handoff_to_Cowork.md`에 "리포트 생성 시 daily-report-orchestrator 스킬을 따를 것"이라는 한 줄만 추가하면, 대화창 세션이 바뀌어도 규칙이 유지된다.
3. 구현은 위 표(섹션 6)의 1→4 순서로 Cowork에 개별 요청하면 된다. 예: "1단계만 먼저 해줘 — layer2_agents.py에 표준 JSON 출력 추가" 식으로 나눠서 시키는 게 한 번에 전체를 시키는 것보다 검증하기 쉽다.
4. 각 단계가 끝날 때마다 산출된 JSON을 실제로 열어서 섹션 2 스키마와 맞는지 눈으로 확인 — 이 검증을 건너뛰면 3단계(LLM 서술)에서 스키마 불일치로 프롬프트가 조용히 깨진다.
