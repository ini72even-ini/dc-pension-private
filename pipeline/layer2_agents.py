"""
레이어 2 — 5인 병렬 에이전트 위원회 + 리드 오케스트레이터
DC형 퇴직연금 ETF 투자 시스템

실행 방법:
  python layer2_agents.py                          # 최신 summary JSON 자동 사용
  python layer2_agents.py --file data/summary_xxx.json  # 파일 지정
  python layer2_agents.py --mock                   # API 없이 구조 테스트

필요 환경변수:
  export ANTHROPIC_API_KEY="sk-ant-..."

출력: data/committee_YYYYMMDD_HHMM.json  (리밸런싱 제약조건 포함)
"""

import json
import os
import sys
import glob
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor, as_completed

# ── Anthropic 클라이언트 초기화 ─────────────────────────────────────────────
def get_client():
    api_key = os.getenv("ANTHROPIC_API_KEY")
    if not api_key:
        return None
    try:
        import anthropic
        return anthropic.Anthropic(api_key=api_key)
    except ImportError:
        print("  [경고] anthropic 패키지 없음. pip3 install anthropic 실행하세요.")
        return None

def call_claude(client, prompt, agent_name, max_tokens=1500):
    """Claude API 호출 — JSON 응답 파싱"""
    try:
        resp = client.messages.create(
            model="claude-sonnet-4-6",
            max_tokens=max_tokens,
            messages=[{"role": "user", "content": prompt}]
        )
        text = resp.content[0].text.strip()
        # JSON 블록 추출
        if "```json" in text:
            text = text.split("```json")[1].split("```")[0].strip()
        elif "```" in text:
            text = text.split("```")[1].split("```")[0].strip()
        return json.loads(text)
    except json.JSONDecodeError as e:
        print(f"  [경고] {agent_name} JSON 파싱 실패: {e}")
        return {"error": str(e), "raw": text[:300]}
    except Exception as e:
        print(f"  [오류] {agent_name}: {e}")
        return {"error": str(e)}


# ── 수급 데이터 → 텍스트 요약 (에이전트 프롬프트용) ───────────────────────────
def _format_flow_for_prompt(investor_flow):
    """investor_flow dict를 에이전트 프롬프트용 텍스트로 변환 (단위: 억원)"""
    if not investor_flow:
        return "  (수급 데이터 없음 — pykrx 로컬 실행 시 자동 수집)"

    lines = []
    for market, key in [("KOSPI", "kospi"), ("KOSDAQ", "kosdaq")]:
        fd = investor_flow.get(key)
        if not fd:
            lines.append(f"  {market}: 데이터 없음")
            continue
        date = fd.get("date", "")
        flow = fd.get("flow", {})
        mkt_lines = [f"  [{market}] ({date})"]
        for inv in ["기관합계", "외국인합계", "개인"]:
            d = flow.get(inv, {})
            buy   = d.get("매수", 0)
            sell  = d.get("매도", 0)
            net   = d.get("순매수", 0)
            sign  = "+" if net >= 0 else ""
            label = {"기관합계": "기관", "외국인합계": "외국인", "개인": "개인"}[inv]
            mkt_lines.append(
                f"    {label}: 매수 {buy/100:,.0f}억 / 매도 {sell/100:,.0f}억 / 순매수 {sign}{net/100:,.0f}억"
            )
        lines.extend(mkt_lines)
    return "\n".join(lines)


# ══════════════════════════════════════════════════════════════════════════════
# 에이전트 1 — 매크로 국면 (레이 달리오 철학)
# ══════════════════════════════════════════════════════════════════════════════
def agent_macro(summary, client=None, mock=False):
    if mock or client is None:
        return _mock_macro_agent(summary)

    macro = summary["macro"]
    risk_ratio = summary["risk_asset_ratio"]
    holdings_brief = [
        f"{h['name']} ({h['class']}, {h['weight']:.1f}%)"
        for h in summary["holdings"]
    ]

    # 투자자 수급 요약 생성
    flow_summary = _format_flow_for_prompt(summary.get("investor_flow"))

    prompt = f"""당신은 레이 달리오의 '올웨더 포트폴리오' 철학을 따르는 매크로 국면 분석 전문가입니다.
아래 데이터를 바탕으로 현재 경제 국면을 진단하고, 자산 배분 방향을 제시하세요.

## 현재 매크로 지표
- KOSPI: {macro.get('kospi', 'N/A')} ({macro.get('kospi_zone', 'N/A')})
- KOSDAQ: {macro.get('kosdaq', 'N/A')}
- S&P500: {macro.get('sp500', 'N/A')} / NASDAQ: {macro.get('nasdaq', 'N/A')} / NASDAQ100: {macro.get('nasdaq100', 'N/A')}
- 미국 기준금리(FFR): {macro.get('base_rate_us', 'N/A')}%  |  한국 기준금리: {macro.get('base_rate_kr', 'N/A')}%
- 미국 10년 국채: {macro.get('us_10y_yield', 'N/A')}%
- USD/KRW 환율: {macro.get('usdkrw', 'N/A')}원
- 미국 CPI 지수: {macro.get('cpi_us', 'N/A')}
- 매크로 국면 판단: {macro.get('regime', 'N/A')}

## 투자자별 매매동향 (수급 신호)
{flow_summary}

## 현재 포트폴리오
- 위험자산 비중: {risk_ratio}% (DC형 한도: 70%)
- 보유 종목: {', '.join(holdings_brief)}

## 분석 지시
1. 현재 경제 국면을 달리오의 4분면(성장↑/↓ × 인플레↑/↓)으로 분류하세요.
2. 이 국면에서 유리한 자산군과 불리한 자산군을 명시하세요.
3. 투자자별 수급 동향(외국인·기관 순매수/순매도)이 시장 방향에 어떤 신호를 주는지 분석하세요.
4. 현재 포트폴리오의 매크로 정합성을 평가하세요.
5. 수급 신호를 반영하여 위험자산/안전자산 비중 조정 방향을 제시하세요.

반드시 아래 JSON 형식으로만 응답하세요:
```json
{{
  "economic_phase": "달리오 4분면 국면명",
  "phase_description": "현재 국면 설명 2-3문장",
  "flow_signal": "수급 신호 평가 (bullish/neutral/bearish) 및 1문장 설명",
  "favorable_assets": ["유리한 자산1", "유리한 자산2"],
  "unfavorable_assets": ["불리한 자산1", "불리한 자산2"],
  "portfolio_alignment": "현재 포트폴리오 정합성 평가 (good/neutral/poor)",
  "risk_ratio_direction": "increase/maintain/decrease",
  "risk_ratio_target_range": "권고 위험자산 비중 범위 (예: 60-65%)",
  "key_concern": "가장 주의해야 할 매크로 리스크 1가지",
  "opinion": "종합 의견 3-5문장"
}}
```"""

    print("  → 매크로 에이전트 분석 중...")
    result = call_claude(client, prompt, "매크로")
    result["agent"] = "macro_dallio"
    return result


def _mock_macro_agent(summary):
    """[동적 mock] summary 데이터에서 실제 수치를 가져와 생성"""
    macro = summary["macro"]
    dc = summary["dc_constraint"]
    usdkrw = macro.get("usdkrw") or 1365
    base_us = macro.get("base_rate_us") or 4.5
    base_kr = macro.get("base_rate_kr") or 2.75
    usdkrw_str = f"{usdkrw:,.0f}" if usdkrw else "실시간 조회 불가"
    base_us_str = str(base_us) if base_us else "실시간 조회 불가"
    risk_pct = dc.get("current_risk_pct", 0)
    return {
        "agent": "macro_dallio",
        "economic_phase": "성장↑ × 인플레↓ (골디락스 전환 초입)",
        "phase_description": (
            f"미국 기준금리 {base_us_str}%로 하락 전환 중. 달러/원 {usdkrw_str}원의 강달러 환경. "
            f"한국 기준금리 {base_kr}%. KOSPI 상승추세 유지 중으로 위험자산 선호 국면이나 고환율 리스크 공존."
        ),
        "favorable_assets": ["미국 주식 ETF (환차익 포함)", "글로벌 테크", "단기 국채"],
        "unfavorable_assets": ["원화 채권", "내수 소비재"],
        "portfolio_alignment": "neutral",
        "risk_ratio_direction": "maintain" if risk_pct < 65 else "decrease",
        "risk_ratio_target_range": "60-65%" if risk_pct >= 65 else "65-70%",
        "key_concern": f"강달러({usdkrw_str}원) 지속 시 수입 물가 상승으로 국내 금리 인하 지연 가능",
        "opinion": (
            f"현재 금리인하 전환 + 강달러 국면은 미국 자산 보유에 유리합니다. "
            f"위험자산 {risk_pct}%로 한도 70%까지 {dc.get('headroom_pct',0):.1f}%p 여유가 있습니다. "
            "기존 미국 ETF 비중을 유지하고 국내 테마 ETF의 모멘텀을 모니터링해야 합니다."
        )
    }


# ══════════════════════════════════════════════════════════════════════════════
# 에이전트 2 — ETF 구조 검증 (데이비드 스웬슨 철학)
# ══════════════════════════════════════════════════════════════════════════════
def agent_etf_structure(summary, client=None, mock=False):
    if mock or client is None:
        return _mock_etf_structure_agent(summary)

    holdings = summary["holdings"]
    overlap = summary["overlap"]
    etf_holdings_detail = [
        f"- {h['name']} (비중 {h['weight']:.1f}%, 수익률 {h.get('profit_rate',0):.1f}%"
        f", 3M모멘텀 {h.get('momentum_3m','?')}%, 수수료 {h.get('expense_ratio','?')}%)"
        for h in holdings if h["class"] == "risk"
    ]

    prompt = f"""당신은 예일대 기금을 운용한 데이비드 스웬슨의 분산투자 철학을 따르는 ETF 포트폴리오 구조 분석가입니다.
스웬슨은 "진정한 분산은 상관관계가 낮은 자산군을 섞는 것"이라고 강조했습니다.

## 위험자산 ETF 현황
{chr(10).join(etf_holdings_detail)}

## ETF 중복도 분석
- 상위 중복 비율: {overlap.get('top_overlap_pct', 'N/A')}%
- 중복 핵심 종목: {', '.join(overlap.get('top_names', []))}
- 비고: {overlap.get('note', '')}

## 분석 지시
1. 섹터/테마 쏠림을 진단하세요 (AI·반도체 집중도 특히 주목).
2. ETF 간 실질 중복도가 포트폴리오 다양성에 미치는 영향을 평가하세요.
3. 수익률이 과도하게 불어난 종목(비중 왜곡) 여부를 확인하세요.
4. 스웬슨 관점에서 추가하거나 줄여야 할 자산군을 제안하세요.

반드시 아래 JSON 형식으로만 응답하세요:
```json
{{
  "concentration_risk": "high/medium/low",
  "dominant_theme": "가장 과도한 테마 (예: AI·반도체)",
  "dominant_theme_pct": 추정_비중_숫자,
  "overlap_assessment": "중복도 평가 (high/medium/low)",
  "bloated_positions": ["비중이 과도하게 불어난 종목명"],
  "missing_asset_classes": ["부재한 자산군 (예: 원자재, 리츠, 인도 등)"],
  "reduce_candidates": ["비중 축소 검토 종목명"],
  "add_candidates": ["추가 검토 자산군 또는 ETF 유형"],
  "opinion": "종합 의견 3-5문장"
}}
```"""

    print("  → ETF구조 에이전트 분석 중...")
    result = call_claude(client, prompt, "ETF구조")
    result["agent"] = "etf_structure_swensen"
    return result


def _mock_etf_structure_agent(summary):
    """[동적 mock] summary 보유 종목에서 실제 집중도·비중 왜곡 계산"""
    holdings = summary["holdings"]
    risk_h = sorted(
        [h for h in holdings if h["class"] == "risk"],
        key=lambda h: h.get("weight", 0), reverse=True
    )

    # AI·반도체 계열 키워드
    ai_keywords = {"HBM", "AI", "반도체", "테크", "반도체"}
    ai_sum = sum(
        h.get("weight", 0) for h in risk_h
        if any(kw in h["name"] for kw in ai_keywords)
    )

    # 비중 왜곡 종목 (수익률 50% 이상 + 상위 비중)
    bloated = [
        f"{h['name']} (수익률 +{h.get('profit_rate',0):.0f}%, 비중 {h.get('weight',0):.1f}%)"
        for h in risk_h if h.get("profit_rate", 0) > 50
    ]

    # 비중 축소 후보 = 수익률 50% 초과이면서 비중 상위
    reduce_candidates = [
        h["name"] for h in risk_h
        if h.get("profit_rate", 0) > 50
    ][:2]

    conc_level = "high" if ai_sum > 35 else ("medium" if ai_sum > 20 else "low")

    return {
        "agent": "etf_structure_swensen",
        "concentration_risk": conc_level,
        "dominant_theme": "AI·반도체·기술",
        "dominant_theme_pct": round(ai_sum, 1),
        "overlap_assessment": "high" if len(risk_h) >= 3 and ai_sum > 30 else "medium",
        "bloated_positions": bloated,
        "missing_asset_classes": ["원자재/에너지", "리츠(부동산)", "인도·신흥국", "글로벌 채권"],
        "reduce_candidates": reduce_candidates,
        "add_candidates": ["글로벌 배당 ETF", "원자재 ETF", "미국 단기채 ETF"],
        "opinion": (
            f"포트폴리오의 {ai_sum:.1f}%가 AI·반도체·기술 테마에 집중되어 있어 "
            "스웬슨 기준의 진정한 분산과는 거리가 멉니다. "
            f"{'  '.join(bloated) if bloated else '비중 왜곡 종목 없음'}. "
            "일부 차익 실현 후 원자재·글로벌 배당 등 상관관계가 낮은 자산군으로 분산할 것을 권고합니다."
        )
    }


# ══════════════════════════════════════════════════════════════════════════════
# 에이전트 3 — 제도·세제 준수 (DC형 규정 감시자)
# ══════════════════════════════════════════════════════════════════════════════
def agent_compliance(summary, client=None, mock=False):
    if mock or client is None:
        return _mock_compliance_agent(summary)

    dc = summary["dc_constraint"]
    holdings = summary["holdings"]
    total_value = summary["total_value"]

    leverage_check = [h["name"] for h in holdings if h.get("leverage_or_inverse")]
    high_expense = [
        f"{h['name']} ({h.get('expense_ratio',0):.2f}%)"
        for h in holdings if (h.get("expense_ratio") or 0) > 0.5
    ]

    prompt = f"""당신은 DC형 퇴직연금 규정 준수 전문가입니다. 금융감독원 가이드라인과 근로자퇴직급여 보장법을 기준으로 포트폴리오를 점검합니다.

## DC형 퇴직연금 절대 제약
1. 위험자산(주식형 ETF) 최대 70% / 안전자산 최소 30%
2. 국내 상장 ETF만 투자 가능 (해외 직접 투자 불가)
3. 레버리지·인버스·고위험 파생형 ETF 금지
4. 총보수(수수료)가 과도하게 높은 상품 주의

## 현재 포트폴리오 상태
- 위험자산 비중: {dc['current_risk_pct']}% (한도 {dc['risk_limit_pct']}%)
- 한도까지 여유: {dc['headroom_pct']}%p
- 총 평가액: {total_value:,.0f}원
- 레버리지·인버스 보유: {leverage_check if leverage_check else '없음 (이상 없음)'}
- 고비용 ETF (0.5% 초과): {high_expense if high_expense else '없음'}

## 분석 지시
1. 모든 DC형 규정 위반 여부를 점검하세요.
2. 위험자산 한도 기준으로 추가 매수 가능 금액을 계산하세요.
3. 리밸런싱 시 지켜야 할 제약 조건을 명시하세요.
4. 수수료 측면에서 비용 절감 가능한 대안을 제시하세요.

반드시 아래 JSON 형식으로만 응답하세요:
```json
{{
  "compliance_status": "pass/warning/fail",
  "violations": [],
  "risk_ratio_status": {{
    "current": {dc['current_risk_pct']},
    "limit": {dc['risk_limit_pct']},
    "headroom_pct": {dc['headroom_pct']},
    "max_additional_buy_krw": 추가매수가능금액_숫자
  }},
  "rebalancing_constraints": [
    "리밸런싱 시 반드시 지켜야 할 조건들"
  ],
  "expense_ratio_concern": "수수료 관련 평가",
  "recommended_action": "즉시 필요한 조치 (없으면 '현상 유지')",
  "opinion": "종합 제도 준수 의견 2-3문장"
}}
```"""

    print("  → 제도준수 에이전트 분석 중...")
    result = call_claude(client, prompt, "제도준수")
    result["agent"] = "compliance"
    return result


def _mock_compliance_agent(summary):
    dc = summary["dc_constraint"]
    total = summary["total_value"]
    max_buy = max(0, (70.0 - dc["current_risk_pct"]) / 100 * total)
    return {
        "agent": "compliance",
        "compliance_status": "warning",
        "violations": [],
        "risk_ratio_status": {
            "current": dc["current_risk_pct"],
            "limit": dc["risk_limit_pct"],
            "headroom_pct": dc["headroom_pct"],
            "max_additional_buy_krw": round(max_buy, 0)
        },
        "rebalancing_constraints": [
            "위험자산 추가 매수 최대 한도: 약 85만원 (시가 기준)",
            "ETF 매도 후 안전자산 재배치 시 위험자산 비중 즉시 재계산 필요",
            "레버리지·인버스 ETF 매수 절대 금지",
            "국내 상장 ETF만 매수 가능 (미국 직상장 ETF 불가)"
        ],
        "expense_ratio_concern": "PLUS 글로벌HBM반도체(0.45%), KODEX 로봇액티브(0.40%) 수수료가 상대적으로 높음. TIGER 미국S&P500(0.07%)과 비교하면 장기 비용 차이가 큼.",
        "recommended_action": "신규 ETF 매수 금지. 기존 보유 조정(일부 매도 → 안전자산 이동)만 가능.",
        "opinion": "레버리지·인버스 보유 없어 상품 적격성은 이상 없습니다. 단, 위험자산 69.7%는 한도 70%까지 0.3%p 여유로 사실상 신규 매수 불가 상태입니다. 리밸런싱은 고수익 ETF 일부 매도 → 안전자산 보강 방향으로만 진행해야 합니다."
    }


# ══════════════════════════════════════════════════════════════════════════════
# 에이전트 4 — 리스크·모멘텀
# ══════════════════════════════════════════════════════════════════════════════
def agent_risk(summary, client=None, mock=False):
    if mock or client is None:
        return _mock_risk_agent(summary)

    holdings = summary["holdings"]
    risk_etfs = [h for h in holdings if h["class"] == "risk" and h.get("momentum_3m") is not None]
    etf_detail = "\n".join([
        f"- {h['name']}: 3M모멘텀 {h.get('momentum_3m','?')}%, "
        f"1M모멘텀 {h.get('momentum_1m','?')}%, "
        f"MDD(6M) {h.get('mdd_6m','?')}%, "
        f"연환산변동성 {h.get('vol_annualized','?')}%, "
        f"비중 {h['weight']:.1f}%"
        for h in risk_etfs
    ])

    flow_summary = _format_flow_for_prompt(summary.get("investor_flow"))

    prompt = f"""당신은 퇴직연금 포트폴리오의 리스크와 모멘텀을 분석하는 전문가입니다.
손실 보호를 최우선으로, 추세 신호와 수급 흐름을 바탕으로 포지션 조정을 조언합니다.

## ETF별 리스크·모멘텀 지표
{etf_detail}

## 투자자별 매매동향 (시장 수급 신호)
{flow_summary}

## 분석 지시
1. 각 ETF의 모멘텀 신호를 분류하세요 (강한매수/매수/중립/매도/강한매도).
2. MDD가 과도한 ETF를 식별하고 포트폴리오 영향을 평가하세요.
3. 외국인·기관 수급 방향이 포트폴리오 위험도에 미치는 영향을 평가하세요.
4. 포트폴리오 전체의 집합적 리스크 수준을 평가하세요.
5. 즉시 주의가 필요한 종목(모멘텀 약화 + 높은 비중)을 경보 지정하세요.

반드시 아래 JSON 형식으로만 응답하세요:
```json
{{
  "portfolio_risk_level": "high/medium/low",
  "momentum_signals": {{
    "종목명": "강한매수/매수/중립/매도/강한매도"
  }},
  "high_mdd_warning": ["MDD 경보 종목명 (MDD -30% 이상)"],
  "red_alert_positions": [
    {{"name": "종목명", "reason": "경보 이유"}}
  ],
  "portfolio_beta_estimate": "전체 포트폴리오 추정 베타 (숫자)",
  "stop_loss_candidates": ["손절 검토 종목명"],
  "opinion": "종합 리스크·모멘텀 의견 3-5문장"
}}
```"""

    print("  → 리스크·모멘텀 에이전트 분석 중...")
    result = call_claude(client, prompt, "리스크")
    result["agent"] = "risk_momentum"
    return result


def _mock_risk_agent(summary):
    """[동적 mock] summary 모멘텀·MDD 지표에서 실제 신호 계산"""
    holdings = summary["holdings"]

    # 모멘텀 신호 동적 계산
    momentum_signals = {}
    high_mdd_warning = []
    red_alert_positions = []
    stop_loss_candidates = []

    for h in holdings:
        if h.get("ticker") in ("CASH_GUARANTEED", "CASH"):
            continue
        m3  = h.get("momentum_3m")
        m1  = h.get("momentum_1m")
        mdd = h.get("mdd_6m")
        wt  = h.get("weight", 0)

        # 모멘텀 신호 판정
        if m3 is not None:
            if m3 > 15:   signal = "강한매수"
            elif m3 > 5:  signal = "매수"
            elif m3 > -3: signal = "중립"
            elif m3 > -10:signal = "매도"
            else:          signal = "강한매도"
        else:
            signal = "중립 (데이터 없음)"
        momentum_signals[h["name"]] = signal

        # MDD 경보
        if mdd is not None and mdd < -30:
            high_mdd_warning.append(f"{h['name']} (MDD {mdd:.1f}%)")
            if wt > 10:
                red_alert_positions.append({
                    "name": h["name"],
                    "reason": f"MDD {mdd:.1f}%로 대낙폭 주의, 비중 {wt:.1f}% — 모니터링 필요"
                })

        # 손절 후보: 모멘텀 매도 이상 + MDD 과도
        if signal in ("매도", "강한매도") and mdd is not None and mdd < -25:
            stop_loss_candidates.append(h["name"])

    # 전체 리스크 수준
    alert_count = len(red_alert_positions)
    risk_level = "high" if alert_count >= 2 else ("medium" if alert_count == 1 else "low")

    # 최대 MDD 종목 찾기
    mdd_sorted = sorted(
        [h for h in holdings if h.get("mdd_6m") is not None],
        key=lambda h: h["mdd_6m"]
    )
    worst_mdd_name = mdd_sorted[0]["name"] if mdd_sorted else "없음"
    worst_mdd_val  = mdd_sorted[0]["mdd_6m"] if mdd_sorted else 0

    return {
        "agent": "risk_momentum",
        "portfolio_risk_level": risk_level,
        "momentum_signals": momentum_signals,
        "high_mdd_warning": high_mdd_warning,
        "red_alert_positions": red_alert_positions,
        "portfolio_beta_estimate": "1.2",
        "stop_loss_candidates": stop_loss_candidates,
        "opinion": (
            f"포트폴리오 전체 베타 약 1.2로 시장 대비 변동성이 높습니다. "
            f"{'MDD 경보 없음' if not high_mdd_warning else ', '.join(high_mdd_warning[:2]) + '에 주의 필요'}. "
            f"최대 낙폭 종목은 {worst_mdd_name}(MDD {worst_mdd_val:.1f}%)입니다. "
            "모멘텀 긍정 신호 유지 중에는 보유 유지, 신호 반전 시 즉시 대응하세요."
        )
    }


# ══════════════════════════════════════════════════════════════════════════════
# 에이전트 5 — 밸류에이션
# ══════════════════════════════════════════════════════════════════════════════
def agent_valuation(summary, client=None, mock=False):
    if mock or client is None:
        return _mock_valuation_agent(summary)

    holdings = summary["holdings"]
    macro = summary["macro"]

    valuation_brief = "\n".join([
        f"- {h['name']}: 비중 {h['weight']:.1f}%, 매입 대비 수익률 {h.get('profit_rate',0):.1f}%"
        for h in holdings
    ])

    prompt = f"""당신은 퇴직연금 포트폴리오의 밸류에이션을 분석하는 전문가입니다.
과열 여부와 저평가 기회를 식별하여 장기 수익률 극대화를 지원합니다.

## 보유 종목 현황
{valuation_brief}

## 매크로 환경
- 미국 기준금리: {macro.get('base_rate_us','N/A')}%
- 환율: {macro.get('usdkrw','N/A')}원
- 국면: {macro.get('regime','N/A')}

## 7대 황금지표 관점 (ETF 수준에서 가능한 범위 내 분석)
1. 수익률 이미 +186%, +119% 등 크게 불어난 포지션의 과열 여부
2. 현재 금리/환율 환경에서 각 섹터의 적정 밸류 수준
3. 장기 보유 관점에서의 매력도

반드시 아래 JSON 형식으로만 응답하세요:
```json
{{
  "overall_attractiveness": "attractive/neutral/expensive",
  "overheated_positions": [
    {{"name": "종목명", "profit_rate": 수익률, "concern": "과열 우려 이유"}}
  ],
  "attractive_positions": [
    {{"name": "종목명", "reason": "매력적인 이유"}}
  ],
  "valuation_by_sector": {{
    "AI·반도체": "expensive/fair/cheap",
    "국내금융(증권)": "expensive/fair/cheap",
    "로봇·자동화": "expensive/fair/cheap",
    "미국대형주(S&P500)": "expensive/fair/cheap",
    "채권혼합": "expensive/fair/cheap"
  }},
  "profit_taking_urgency": "high/medium/low",
  "profit_taking_candidates": ["차익실현 검토 종목명"],
  "opinion": "밸류에이션 종합 의견 3-5문장"
}}
```"""

    print("  → 밸류에이션 에이전트 분석 중...")
    result = call_claude(client, prompt, "밸류에이션")
    result["agent"] = "valuation"
    return result


def _mock_valuation_agent(summary):
    return {
        "agent": "valuation",
        "overall_attractiveness": "expensive",
        "overheated_positions": [
            {"name": "PLUS 글로벌HBM반도체", "profit_rate": 186.8, "concern": "단기 급등 후 고평가 구간. HBM 사이클 피크 리스크."},
            {"name": "KODEX AI전력핵심설비", "profit_rate": 119.1, "concern": "AI 전력 테마 단기 과열. 실적 가시성 확인 필요."}
        ],
        "attractive_positions": [
            {"name": "TIGER 미국S&P500", "reason": "MDD가 낮고 금리인하 수혜. 장기 코어 자산으로 적합."},
            {"name": "이율보증형(3년)", "reason": "확정 이율로 안전자산 역할 충실. 금리 하락 전 이율 확정 유효."}
        ],
        "valuation_by_sector": {
            "AI·반도체": "expensive",
            "국내금융(증권)": "fair",
            "로봇·자동화": "fair",
            "미국대형주(S&P500)": "fair",
            "채권혼합": "fair"
        },
        "profit_taking_urgency": "high",
        "profit_taking_candidates": ["PLUS 글로벌HBM반도체", "KODEX AI전력핵심설비"],
        "opinion": "포트폴리오 전체 수익률이 +56.4%로 훌륭하지만, HBM반도체(+187%)와 AI전력(+119%)은 단기 급등 후 조정 리스크가 높습니다. 이 두 종목의 차익 일부를 실현하여 안전자산을 보강하는 것이 적절한 시점입니다. TIGER 미국S&P500은 금리인하 국면에서 장기 보유 매력이 있어 유지 권고합니다."
    }


# ══════════════════════════════════════════════════════════════════════════════
# 리드 오케스트레이터 — 5개 의견 종합 → 제약조건 JSON 발행
# ══════════════════════════════════════════════════════════════════════════════
def lead_orchestrator(summary, agent_results, client=None, mock=False):
    if mock or client is None:
        return _mock_lead_agent(summary, agent_results)

    opinions = "\n\n".join([
        f"### {r.get('agent','?').upper()} 에이전트\n{r.get('opinion','(없음)')}"
        for r in agent_results if "opinion" in r
    ])

    dc = summary["dc_constraint"]
    total = summary["total_value"]

    flow_summary = _format_flow_for_prompt(summary.get("investor_flow"))

    prompt = f"""당신은 DC형 퇴직연금 ETF 투자 시스템의 수석 오케스트레이터입니다.
5개 전문가 에이전트의 분석을 종합하여 리밸런싱 지침(제약조건 JSON)을 발행합니다.

## 핵심 제약 (절대 불변)
- 위험자산 현재 {dc['current_risk_pct']}% → 한도 70% → 여유 {dc['headroom_pct']}%p
- 레버리지·인버스 ETF 매수 금지
- 국내 상장 ETF만 가능

## 5인 위원회 의견 요약
{opinions}

## 시장 수급 동향 (투자자별 매매동향)
{flow_summary}

## 매크로 국면: {summary['macro'].get('regime','?')}
## 시장 지수: KOSPI {summary['macro'].get('kospi','N/A')} / KOSDAQ {summary['macro'].get('kosdaq','N/A')} / S&P500 {summary['macro'].get('sp500','N/A')}
## 총 평가액: {total:,.0f}원

## 지시
위 5개 의견을 종합하여 리밸런싱 방향을 결정하고 퀀트 엔진에 전달할 제약조건 JSON을 발행하세요.
의견 불일치 시 보수적 의견을 우선합니다. DC 제약을 항상 최우선으로 합니다.

반드시 아래 JSON 형식으로만 응답하세요:
```json
{{
  "decision_summary": "핵심 결정 2-3문장",
  "rebalancing_direction": "reduce_risk/maintain/increase_risk",
  "target_risk_ratio": 목표_위험자산_비중_숫자,
  "target_safe_ratio": 목표_안전자산_비중_숫자,
  "action_items": [
    {{"action": "매도/매수/유지", "ticker": "티커", "name": "종목명", "direction": "비중_조정_방향", "priority": "high/medium/low", "reason": "이유"}}
  ],
  "constraints_for_quant": {{
    "max_weight_per_etf": 최대_단일_ETF_비중_숫자,
    "min_safe_ratio": 최소_안전자산_비중_숫자,
    "max_risk_ratio": 최대_위험자산_비중_숫자,
    "sector_caps": {{"AI·반도체": 최대_비중_숫자}},
    "forbidden_actions": ["금지 행동 목록"]
  }},
  "committee_consensus": "strong/moderate/split",
  "overall_opinion": "최종 종합 의견 4-6문장"
}}
```"""

    print("  → 리드 에이전트 종합 중...")
    result = call_claude(client, prompt, "리드", max_tokens=2000)
    result["agent"] = "lead_orchestrator"
    return result


def _mock_lead_agent(summary, agent_results):
    """[동적 mock] 실제 보유 종목 기반으로 액션 아이템 생성"""
    dc = summary["dc_constraint"]
    holdings = summary["holdings"]
    risk_pct = dc.get("current_risk_pct", 0)
    headroom = dc.get("headroom_pct", 0)

    # 위험자산을 수익률 내림차순 정렬
    risk_h = sorted(
        [h for h in holdings if h["class"] == "risk" and h.get("ticker") not in ("CASH_GUARANTEED", "CASH")],
        key=lambda h: h.get("profit_rate", 0), reverse=True
    )

    # 수익률·비중 상위 종목 → 매도 후보
    action_items = []
    for i, h in enumerate(risk_h):
        pr    = h.get("profit_rate", 0)
        wt    = h.get("weight", 0)
        m3    = h.get("momentum_3m")
        mdd   = h.get("mdd_6m")

        if pr > 50 and wt > 18:
            action = "매도"
            priority = "high"
            target_dir = f"{wt:.1f}% → ~18%"
            reason = f"수익률 +{pr:.0f}% 차익실현. 단일 집중 비중 {wt:.1f}% 과도."
        elif mdd is not None and mdd < -35 and wt > 10:
            action = "유지"
            priority = "medium"
            target_dir = f"{wt:.1f}% 관찰"
            reason = f"MDD {mdd:.1f}% 주의하나 모멘텀 긍정. 단기 관찰 후 재평가."
        else:
            action = "유지"
            priority = "low"
            target_dir = f"{wt:.1f}% 유지"
            reason = "안정적 보유. 지속 모니터링."

        action_items.append({
            "action": action, "ticker": h["ticker"], "name": h["name"],
            "direction": target_dir, "priority": priority, "reason": reason
        })

    # 리밸런싱 방향
    if risk_pct > 67:
        direction = "reduce_risk"
        target_risk = 65.0
    elif risk_pct < 55:
        direction = "increase_risk"
        target_risk = 60.0
    else:
        direction = "reduce_risk" if headroom < 5 else "maintain"
        target_risk = 65.0

    # 수익률 최상위 종목 이름
    top_name = risk_h[0]["name"] if risk_h else "없음"
    top_pr   = risk_h[0].get("profit_rate", 0) if risk_h else 0

    return {
        "agent": "lead_orchestrator",
        "decision_summary": (
            f"위험자산 {risk_pct:.1f}%로 한도까지 {headroom:.1f}%p 여유. "
            f"{'AI·반도체 섹터 집중도 과도 — 차익실현 방향으로 결정.' if risk_pct > 60 else '현재 비중 적정 — 유지 기조.'}"
        ),
        "rebalancing_direction": direction,
        "target_risk_ratio": target_risk,
        "target_safe_ratio": round(100 - target_risk, 1),
        "action_items": action_items,
        "constraints_for_quant": {
            "max_weight_per_etf": 20.0,
            "min_safe_ratio": 35.0,
            "max_risk_ratio": target_risk,
            "sector_caps": {"AI·반도체": 35.0},
            "forbidden_actions": ["레버리지·인버스 ETF 매수", "해외 직상장 ETF 매수", "위험자산 신규 종목 추가"]
        },
        "committee_consensus": "strong",
        "overall_opinion": (
            f"5인 위원회는 현재 위험자산 {risk_pct:.1f}% 수준을 검토했습니다. "
            f"수익률 +{top_pr:.0f}%인 {top_name}의 집중도가 높아 부분 차익실현을 권고합니다. "
            f"목표 위험자산 비중 {target_risk}%로 DC형 한도 70%에서 {70-target_risk:.0f}%p 여유를 두는 보수적 운용을 유지합니다. "
            "퀀트 엔진에서 이 제약 조건을 반영해 최적 비중을 계산해 주세요."
        )
    }


# ══════════════════════════════════════════════════════════════════════════════
# 메인 실행 — 병렬 위원회
# ══════════════════════════════════════════════════════════════════════════════
def run_committee(summary, mock=False, output_dir="."):
    client = None if mock else get_client()
    if not mock and client is None:
        print("  [안내] ANTHROPIC_API_KEY 없음 → Mock 모드로 전환합니다.")
        print("  실제 AI 분석을 원하면: export ANTHROPIC_API_KEY='sk-ant-...'")
        mock = True

    mode = "MOCK" if mock else "LIVE (Claude API)"
    print(f"\n{'='*55}")
    print(f"  레이어 2 — 5인 병렬 에이전트 위원회  [{mode}]")
    print(f"  {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"{'='*55}\n")

    # 5개 에이전트 병렬 실행
    agent_funcs = [
        ("① 매크로 국면 (달리오)",    lambda: agent_macro(summary, client, mock)),
        ("② ETF 구조 검증 (스웬슨)",  lambda: agent_etf_structure(summary, client, mock)),
        ("③ 제도·세제 준수",          lambda: agent_compliance(summary, client, mock)),
        ("④ 리스크·모멘텀",           lambda: agent_risk(summary, client, mock)),
        ("⑤ 밸류에이션",              lambda: agent_valuation(summary, client, mock)),
    ]

    results = [None] * 5
    print("  [병렬 실행] 5인 에이전트 동시 분석 시작...\n")

    with ThreadPoolExecutor(max_workers=5) as executor:
        futures = {executor.submit(fn): (i, name) for i, (name, fn) in enumerate(agent_funcs)}
        for future in as_completed(futures):
            i, name = futures[future]
            try:
                results[i] = future.result()
                print(f"  ✓ {name} 완료")
            except Exception as e:
                print(f"  ✗ {name} 실패: {e}")
                results[i] = {"agent": f"agent_{i}", "error": str(e)}

    agent_results = [r for r in results if r is not None]

    # 리드 오케스트레이터
    print(f"\n  [리드] 5개 의견 종합 중...")
    lead_result = lead_orchestrator(summary, agent_results, client, mock)

    # 최종 출력 조립
    output = {
        "as_of": datetime.now().strftime("%Y-%m-%dT%H:%M:%S+09:00"),
        "mode": mode,
        "input_summary_as_of": summary.get("as_of"),
        "dc_constraint_check": summary["dc_constraint"],
        "committee_results": {
            "macro":      results[0],
            "etf_struct": results[1],
            "compliance": results[2],
            "risk":       results[3],
            "valuation":  results[4],
        },
        "lead_decision": lead_result,
        "constraints_for_quant_engine": lead_result.get("constraints_for_quant", {}),
    }

    # 핵심 결과 출력
    print(f"\n{'─'*55}")
    print(f"  ▶ 위원회 합의: {lead_result.get('committee_consensus','?').upper()}")
    print(f"  ▶ 리밸런싱 방향: {lead_result.get('rebalancing_direction','?')}")
    print(f"  ▶ 목표 위험자산 비중: {lead_result.get('target_risk_ratio','?')}%")
    print(f"\n  ■ 핵심 결정:")
    print(f"  {lead_result.get('decision_summary','')}")
    print(f"\n  ■ 우선순위 액션:")
    for item in lead_result.get("action_items", [])[:3]:
        priority = "🔴" if item.get("priority") == "high" else "🟡"
        print(f"  {priority} {item.get('action','?')} {item.get('name','?')} ({item.get('direction','?')})")
    print(f"{'─'*55}\n")

    # JSON 저장
    timestamp = datetime.now().strftime("%Y%m%d_%H%M")
    filename = os.path.join(output_dir, f"committee_{timestamp}.json")
    with open(filename, "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)
    print(f"  ✓ 저장 완료: {filename}")
    return output


# ══════════════════════════════════════════════════════════════════════════════
# 진입점
# ══════════════════════════════════════════════════════════════════════════════
if __name__ == "__main__":
    mock = "--mock" in sys.argv

    # summary JSON 파일 찾기
    summary_file = None
    for arg in sys.argv[1:]:
        if arg.startswith("--file="):
            summary_file = arg.split("=", 1)[1]
        elif not arg.startswith("--") and arg.endswith(".json"):
            summary_file = arg

    if summary_file is None:
        script_dir = os.path.dirname(os.path.abspath(__file__))
        data_dir = os.path.join(script_dir, "..", "data")
        candidates = sorted(glob.glob(os.path.join(data_dir, "summary_*.json")), reverse=True)
        if not candidates:
            print("오류: summary_*.json 파일을 찾을 수 없습니다. 먼저 layer1_data_pipeline.py를 실행하세요.")
            sys.exit(1)
        summary_file = candidates[0]

    print(f"  입력 파일: {summary_file}")
    with open(summary_file, encoding="utf-8") as f:
        summary = json.load(f)

    script_dir = os.path.dirname(os.path.abspath(__file__))
    out_dir = os.path.join(script_dir, "..", "data")
    os.makedirs(out_dir, exist_ok=True)

    run_committee(summary, mock=mock, output_dir=out_dir)
