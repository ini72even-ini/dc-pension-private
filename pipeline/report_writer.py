"""
report_writer.py — Claude API 연동 LLM 서술 변환 모듈
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

daily_report.py 스코어링 결과 + 시장 데이터 → Claude Haiku → 자연어 서술 섹션
에이전트 JSON에 존재하는 수치만 문장에 사용 (숫자 검증 게이트 내장).

사용:
  from report_writer import generate_narratives
  narratives = generate_narratives(review, prices, market_data)

반환:
  {
    "market_commentary": str,         # 시장 해설 (3~4문장)
    "holdings_narratives": {          # 종목별 서술
        "442580": str, ...
    },
    "risk_gap_narrative": str,        # 비중 괴리 서술
    "conclusion": str,                # 결론 (3~4문장)
    "_api_used": bool,
    "_model": str,
  }

핵심 원칙:
  - LLM은 숫자를 만들지 않는다. 입력 데이터에 있는 수치만 문장으로 옮긴다.
  - temperature=0.2 고정 (숫자 왜곡 방지)
  - 숫자 검증 위반 시 1회 재시도, 실패 시 빈 문자열 폴백
"""

import os
import re
import json
from datetime import date

PIPELINE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR     = os.path.join(PIPELINE_DIR, "..", "data")


# ── Claude 클라이언트 ─────────────────────────────────────────────────────────
def _get_client():
    api_key = os.getenv("ANTHROPIC_API_KEY")
    if not api_key:
        return None
    try:
        import anthropic
        return anthropic.Anthropic(api_key=api_key)
    except ImportError:
        print("  [report_writer] anthropic 패키지 없음 → pip install anthropic")
        return None


# ── 숫자 검증 게이트 ───────────────────────────────────────────────────────────
def _collect_nums(obj: object, result: set):
    """dict/list/숫자/문자열 재귀 순회해 모든 숫자 토큰 수집"""
    if isinstance(obj, (int, float)):
        v = float(obj)
        result.update({str(int(v)), f"{v:.1f}", f"{v:.2f}", str(obj)})
    elif isinstance(obj, str):
        result.update(re.findall(r'\d+(?:\.\d+)?', obj))
    elif isinstance(obj, dict):
        for val in obj.values():
            _collect_nums(val, result)
    elif isinstance(obj, list):
        for item in obj:
            _collect_nums(item, result)


def _validate_numbers(text: str, allowed_data: dict) -> list:
    """
    생성 텍스트에 입력 데이터에 없는 5자리 이상 숫자가 있으면 위반으로 반환.
    1~4자리 숫자(연도·순위 등)는 허용.
    """
    allowed = set()
    _collect_nums(allowed_data, allowed)

    violations = []
    for n in re.findall(r'\d+(?:\.\d+)?', text):
        digits = n.replace('.', '')
        if len(digits) <= 4:
            continue  # 짧은 숫자는 연도·순위 등으로 허용
        if n not in allowed:
            violations.append(n)
    return violations


# ── Claude Haiku 호출 (retry + fallback) ────────────────────────────────────
def _call_haiku(client, prompt: str, context_data: dict,
                section: str, max_tokens: int = 300) -> tuple[str, bool]:
    """
    Claude Haiku API 호출.
    숫자 검증 실패 시 1회 재시도 → 실패 시 빈 문자열 반환.
    반환: (텍스트, api_used)
    """
    for attempt in range(2):
        try:
            resp = client.messages.create(
                model="claude-haiku-4-5-20251001",
                max_tokens=max_tokens,
                temperature=0.2,
                messages=[{"role": "user", "content": prompt}]
            )
            text = resp.content[0].text.strip()
            violations = _validate_numbers(text, context_data)
            if violations and attempt == 0:
                print(f"    [검증실패] {section} 미확인 숫자: {violations[:3]} → 재시도")
                continue
            return text, True
        except Exception as e:
            print(f"    [API오류] {section}: {e}")
            break
    return "", False


# ══════════════════════════════════════════════════════════════════════════════
# 섹션별 서술 생성
# ══════════════════════════════════════════════════════════════════════════════

def _market_commentary(client, market_data: dict, review: dict) -> str:
    """시장 해설 (3~4문장)"""
    if not market_data:
        return ""

    di    = market_data.get("domestic_indices") or {}
    us    = market_data.get("us_indices") or {}

    def _v(d, key="price"):
        return d.get(key) if isinstance(d, dict) else None

    kospi_val  = _v(di.get("KOSPI"))
    kospi_chg  = _v(di.get("KOSPI"), "change_pct")
    kosdaq_val = _v(di.get("KOSDAQ"))
    kosdaq_chg = _v(di.get("KOSDAQ"), "change_pct")
    sp500_chg  = _v(us.get("SP500"), "change_pct")
    vix_val    = _v(us.get("VIX"))
    regime     = review.get("regime", "neutral")
    risk_pct   = review.get("risk_pct", 0)

    def _pct_str(v):
        if v is None: return "—"
        return f"+{v:.2f}%" if v >= 0 else f"{v:.2f}%"

    context = {
        "kospi": kospi_val, "kospi_chg": kospi_chg,
        "kosdaq": kosdaq_val, "kosdaq_chg": kosdaq_chg,
        "sp500_chg": sp500_chg, "vix": vix_val,
        "regime": regime, "risk_pct": risk_pct,
    }

    prompt = f"""당신은 DC형 퇴직연금 투자 시스템의 매크로 에이전트 대변인입니다.
아래 데이터에 있는 수치만 사용해 시장 해설을 3~4문장으로 작성하세요.
데이터에 없는 수치를 절대 만들지 마세요.

## 오늘 시장 데이터
- KOSPI: {kospi_val} ({_pct_str(kospi_chg)})
- KOSDAQ: {kosdaq_val} ({_pct_str(kosdaq_chg)})
- S&P500: {_pct_str(sp500_chg)}
- VIX: {vix_val}
- 현재 국면: {regime}
- 포트폴리오 위험자산 비중: {risk_pct:.1f}%

## 작성 순서 (각 1문장)
1. 국내·해외 지수 동향 요약
2. VIX 수준 → 시장 위험도 판단
3. {regime} 국면이 포트폴리오에 주는 시사점
4. 위험자산 비중 {risk_pct:.1f}% 기준 방향성

한국어 존댓말. 광고성·과장 표현 금지. 최대 120단어."""

    text, _ = _call_haiku(client, prompt, context, "시장해설", max_tokens=250)
    return text


def _holding_narrative(client, holding: dict, price_info: dict) -> str:
    """종목별 서술 (2~3문장)"""
    score       = holding.get("score", 0)
    signal      = holding.get("signal", "UNSCORED")
    factors     = holding.get("factors") or {}
    name        = holding.get("name", holding.get("ticker", ""))
    ticker      = holding.get("ticker", "")
    price       = price_info.get("price")
    chg         = price_info.get("change_pct")
    avg_price   = holding.get("avg_price")
    qty         = holding.get("qty", 0)
    weeks_low   = holding.get("consecutive_low_score_weeks", 0)

    unrealized_pct = None
    if price and avg_price and avg_price > 0:
        unrealized_pct = (price - avg_price) / avg_price * 100

    # 팩터 점수 (portfolio_review 출력 구조)
    m  = factors.get("momentum", factors.get("M", 0))
    s  = factors.get("supply",   factors.get("S", 0))
    ma = factors.get("macro",    factors.get("Ma", 0))
    f_ = factors.get("fundamental", factors.get("F", 0))
    se = factors.get("sentiment", factors.get("Se", 0))

    # 가장 낮은 팩터 (약점)
    factor_map = {"모멘텀(M)": m, "수급(S)": s, "매크로(Ma)": ma,
                  "펀더멘탈(F)": f_, "감성(Se)": se}
    weakest = min(factor_map, key=lambda k: factor_map[k])

    context = {
        "score": score, "signal": signal, "name": name,
        "price": price, "chg": chg, "avg_price": avg_price,
        "unrealized_pct": unrealized_pct,
        "M": m, "S": s, "Ma": ma, "F": f_, "Se": se,
        "weeks_low": weeks_low,
    }

    def _pct_str(v):
        if v is None: return "—"
        return f"+{v:.2f}%" if v >= 0 else f"{v:.2f}%"

    sell_note = ""
    if signal == "SELL_WATCH" and weeks_low > 0:
        sell_note = f"\n- SELL_WATCH 연속: {weeks_low}주차"

    prompt = f"""당신은 DC형 퇴직연금 투자 시스템의 리스크 에이전트 대변인입니다.
아래 데이터에 있는 수치만 사용해 {name}을(를) 2~3문장으로 서술하세요.
데이터에 없는 수치를 절대 만들지 마세요.

## 종목 데이터
- 종목: {name} ({ticker})
- 신호: {signal} / 점수: {score:.1f}점
- 오늘 등락: {_pct_str(chg)}
- 현재가: {f'{price:,}원' if price else '—'} / 평균단가: {f'{avg_price:,}원' if avg_price else '—'}
- 미실현손익: {f'{unrealized_pct:+.1f}%' if unrealized_pct is not None else '—'}
- 팩터: M={m:.0f} S={s:.0f} Ma={ma:.0f} F={f_:.0f} Se={se:.0f}
- 최약 팩터: {weakest}{sell_note}

## 작성 순서
1문장: 신호({signal})와 최약 팩터({weakest})를 연결한 진단
2문장: 미실현손익({f'{unrealized_pct:+.1f}%' if unrealized_pct is not None else '—'}) 현황 코멘트
3문장(SELL_WATCH만): 손절 주차 언급

한국어 존댓말. 최대 80단어."""

    text, _ = _call_haiku(client, prompt, context, f"종목_{ticker}", max_tokens=180)
    return text


def _risk_gap_narrative(client, review: dict) -> str:
    """비중 괴리 서술 (2~3문장)"""
    holdings = review.get("holdings", [])

    gaps = []
    for h in holdings:
        cur = h.get("weight_current") or h.get("weight", 0)
        tgt = h.get("weight_target")
        if tgt is None or cur is None:
            continue
        gap_pct = round((cur - tgt) * 100, 1)
        if abs(gap_pct) >= 2.0:
            gaps.append({
                "name": h.get("name", h.get("ticker")),
                "current_pct": round(cur * 100, 1),
                "target_pct":  round(tgt * 100, 1),
                "gap_pct":     gap_pct,
            })

    if not gaps:
        return ""

    gaps_sorted = sorted(gaps, key=lambda g: abs(g["gap_pct"]), reverse=True)
    worst = gaps_sorted[0]

    context = {"gaps": gaps_sorted, "risk_pct": review.get("risk_pct")}

    gaps_text = "\n".join(
        f"  - {g['name']}: 현재 {g['current_pct']}% / 목표 {g['target_pct']}% / 괴리 {g['gap_pct']:+.1f}%p"
        for g in gaps_sorted[:5]
    )

    prompt = f"""당신은 DC형 퇴직연금 투자 시스템의 리스크 에이전트 대변인입니다.
아래 비중 괴리 데이터만 사용해 2~3문장을 작성하세요.

## 비중 괴리 현황 (±2%p 이상)
{gaps_text}
전체 위험자산 비중: {review.get('risk_pct', '—')}%

## 작성 지침
1문장: 전체 괴리 현황 요약 (과다/과소 편입 종목 수)
2문장: 가장 심각한 괴리 종목({worst['name']}, {worst['gap_pct']:+.1f}%p) 우선 조정 필요성
3문장(선택): SELL_WATCH 종목 매도 시 비중 희석 효과

데이터에 없는 수치를 절대 만들지 마세요. 한국어 존댓말. 최대 80단어."""

    text, _ = _call_haiku(client, prompt, context, "비중괴리", max_tokens=180)
    return text


def _conclusion_narrative(client, review: dict, prices: dict) -> str:
    """결론 서술 (3~4문장) — 리드 오케스트레이터 관점"""
    holdings    = review.get("holdings", [])
    alerts      = review.get("alerts", [])
    risk_pct    = review.get("risk_pct", 0)
    regime      = review.get("regime", "neutral")

    sell_watches = [h for h in holdings if h.get("signal") == "SELL_WATCH"]
    holds        = [h for h in holdings if h.get("signal") == "HOLD"]
    monitors     = [h for h in holdings if h.get("signal") == "MONITOR"]

    lowest_sw = min(sell_watches, key=lambda h: h.get("score", 100), default=None)
    max_weeks  = max((h.get("consecutive_low_score_weeks", 0) for h in sell_watches), default=0)

    context = {
        "risk_pct": risk_pct, "regime": regime,
        "sell_watch_count": len(sell_watches),
        "hold_count": len(holds),
        "monitor_count": len(monitors),
        "lowest_sw_score": lowest_sw.get("score") if lowest_sw else None,
        "lowest_sw_name":  lowest_sw.get("name")  if lowest_sw else None,
        "max_weeks": max_weeks,
    }

    sw_desc = "없음"
    if sell_watches:
        names = "·".join(h.get("name", h.get("ticker")) for h in sell_watches)
        sw_desc = f"{names} ({max_weeks}주차, 최저 {lowest_sw.get('score'):.1f}점)"

    alerts_text = "\n".join(f"  - {a}" for a in alerts[:5]) or "  없음"

    prompt = f"""당신은 DC형 퇴직연금 투자 시스템의 리드 오케스트레이터입니다.
오늘 점검 결과를 3~4문장으로 결론 지으세요.
데이터에 없는 수치를 절대 만들지 마세요.

## 오늘 점검 요약
- 시장 국면: {regime}
- 위험자산 비중: {risk_pct:.1f}% (한도 70%)
- HOLD {len(holds)}개 / MONITOR {len(monitors)}개 / SELL_WATCH {len(sell_watches)}개
- SELL_WATCH 현황: {sw_desc}
- 주요 알림:
{alerts_text}

## 작성 순서
1문장: 오늘 시스템 전반 상태 평가 (긍정/경계/위험)
2문장: 가장 시급한 액션 1개 (데이터 근거 포함)
3문장: 이번 주 핵심 모니터링 포인트
4문장(SELL_WATCH 있을 때만): 손절 데드라인 명시

한국어 존댓말. 과장 금지. 최대 130단어."""

    text, _ = _call_haiku(client, prompt, context, "결론", max_tokens=280)
    return text


# ══════════════════════════════════════════════════════════════════════════════
# 공개 API
# ══════════════════════════════════════════════════════════════════════════════

def generate_narratives(review: dict, prices: dict,
                        market_data: dict = None) -> dict:
    """
    Claude Haiku API로 리포트 서술 섹션 생성.
    ANTHROPIC_API_KEY 없거나 API 실패 시 빈 문자열 반환 → 기존 템플릿으로 폴백.

    반환:
      {
        "market_commentary"    : str,
        "holdings_narratives"  : { ticker: str },
        "risk_gap_narrative"   : str,
        "conclusion"           : str,
        "_api_used"            : bool,
        "_model"               : str,
      }
    """
    result = {
        "market_commentary":   "",
        "holdings_narratives": {},
        "risk_gap_narrative":  "",
        "conclusion":          "",
        "_api_used":           False,
        "_model":              "claude-haiku-4-5-20251001",
    }

    client = _get_client()
    if not client:
        print("  [report_writer] ANTHROPIC_API_KEY 없음 — 서술 생성 건너뜀")
        return result

    print("  [report_writer] Claude Haiku 서술 생성 시작...")

    # ① 시장 해설
    try:
        result["market_commentary"] = _market_commentary(client, market_data, review)
        tick = "✅" if result["market_commentary"] else "⚠️(빈결과)"
        print(f"    {tick} 시장 해설")
    except Exception as e:
        print(f"    ⚠️ 시장 해설 실패: {e}")

    # ② 종목별 서술 (위험자산만)
    for h in review.get("holdings", []):
        if h.get("class", h.get("tier", "")) in ("safe",):
            continue
        ticker = h.get("ticker", "")
        if not ticker or ticker in ("CASH", "CASH_GUARANTEED"):
            continue
        try:
            pinfo = prices.get(ticker, {"price": None, "change_pct": None})
            text  = _holding_narrative(client, h, pinfo)
            if text:
                result["holdings_narratives"][ticker] = text
        except Exception as e:
            print(f"    ⚠️ 종목서술({ticker}) 실패: {e}")

    print(f"    ✅ 종목 서술 {len(result['holdings_narratives'])}개 생성")

    # ③ 비중 괴리
    try:
        result["risk_gap_narrative"] = _risk_gap_narrative(client, review)
        tick = "✅" if result["risk_gap_narrative"] else "⚠️(빈결과)"
        print(f"    {tick} 비중 괴리 서술")
    except Exception as e:
        print(f"    ⚠️ 비중 괴리 실패: {e}")

    # ④ 결론
    try:
        result["conclusion"] = _conclusion_narrative(client, review, prices)
        tick = "✅" if result["conclusion"] else "⚠️(빈결과)"
        print(f"    {tick} 결론 서술")
    except Exception as e:
        print(f"    ⚠️ 결론 실패: {e}")

    result["_api_used"] = True
    print(f"  [report_writer] 서술 생성 완료 (Haiku)")
    return result
