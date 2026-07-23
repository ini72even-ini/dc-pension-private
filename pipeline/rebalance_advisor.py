"""
Phase 4 — 리밸런싱 추천 엔진
DC형 퇴직연금 ETF 투자 시스템

현재 포트폴리오 상태를 분석하고 구체적인 매매 주문을 추천합니다.

투자 원칙:
  - 합리적·전략적, 수익성과 안정성의 최적 밸런스를 최우선 목표로 함
  - 위험자산 70% 한도: 초과해도 강제매각 의무 없음 (참고 기준으로만 활용)
  - 단, 신규 ETF 매수 시 70% 초과하면 주문 거절 가능 → 매수 계획에 반영
  - 이슈 우선순위: ETF 중복도 해소 > 단일종목 집중도 완화 > 위험비중 참고

DC형 제약 조건:
  - 위험자산 비중 ≤ 70% (신규 매수 기준, 보유 초과는 유지 가능)
  - 레버리지/인버스 ETF 금지
  - 국내 상장 ETF만 허용

실행 방법:
  python rebalance_advisor.py            # 분석 + JSON 저장
  python rebalance_advisor.py --html     # HTML 리포트 생성
  python rebalance_advisor.py --mock     # 모의 데이터로 테스트
"""

import json
import os
import sys
from datetime import datetime
from collections import defaultdict

PIPELINE_DIR    = os.path.dirname(os.path.abspath(__file__))
DATA_DIR        = os.path.join(PIPELINE_DIR, "..", "data")
HOLDINGS_PATH   = os.path.join(DATA_DIR, "holdings_config.json")
ADVISOR_PATH    = os.path.join(DATA_DIR, "advisor_latest.json")

# ── DC 제약 상수 ──────────────────────────────────────────────────────────────
RISK_LIMIT       = 70.0   # 위험자산 비중 한도 (%) — 신규 매수 기준, 보유 초과 자체는 강제매각 의무 없음
RISK_TARGET      = 65.0   # 권장 목표 위험자산 비중 (%) — 리밸런싱 기회 시 참고
RISK_WARN        = 68.0   # 참고 경고 임계값 (%) — 신규 매수 시 주의
CONC_WARN        = 15.0   # 단일 종목 집중도 경고 (%)  ← 1차 이슈 기준
CONC_HIGH        = 20.0   # 단일 종목 집중도 위험 (%)  ← 1차 이슈 기준
OVERLAP_WARN     = 30.0   # ETF 쌍 중복도 경고 (%p)   ← 1차 이슈 기준
OVERLAP_HIGH     = 45.0   # ETF 쌍 중복도 위험 (%p)   ← 1차 이슈 기준
MIN_ORDER_AMT    = 500_000  # 최소 주문 금액 (원)


# ══════════════════════════════════════════════════════════════════════════════
# 1. 포트폴리오 상태 분석
# ══════════════════════════════════════════════════════════════════════════════

def load_holdings():
    with open(HOLDINGS_PATH, encoding="utf-8") as f:
        cfg = json.load(f)
    return cfg["holdings"], cfg.get("_total_value", 0)


def calc_state(holdings):
    """현재 포트폴리오 상태 계산"""
    total = sum(h["value"] for h in holdings)
    risk_val  = sum(h["value"] for h in holdings if h["class"] == "risk")
    safe_val  = total - risk_val
    risk_ratio = risk_val / total * 100 if total else 0

    # ETF별 비중
    weights = {h["ticker"]: h["value"] / total * 100 for h in holdings}

    # 집중도: 레이어1 중복도 데이터 활용
    top_stocks = []
    overlap_pairs = []
    try:
        sys.path.insert(0, PIPELINE_DIR)
        from layer1_overlap import analyze_portfolio_overlap
        overlap = analyze_portfolio_overlap(holdings)
        top_stocks   = overlap.get("top_stocks", [])
        overlap_pairs = overlap.get("pairs", [])
    except Exception:
        pass

    return {
        "total":       total,
        "risk_val":    risk_val,
        "safe_val":    safe_val,
        "risk_ratio":  round(risk_ratio, 2),
        "risk_buffer": round(RISK_LIMIT - risk_ratio, 2),
        "weights":     weights,
        "top_stocks":  top_stocks,
        "overlap_pairs": overlap_pairs,
    }


# ══════════════════════════════════════════════════════════════════════════════
# 2. 이슈 식별
# ══════════════════════════════════════════════════════════════════════════════

def identify_issues(state):
    """포트폴리오 문제점 목록 반환 — 우선순위: 중복도 > 집중도 > 위험비중(참고)"""
    issues = []

    rr = state["risk_ratio"]

    # ── ① ETF 중복도 (1순위) ───────────────────────────────────────────────────
    for p in state["overlap_pairs"]:
        ov = p["overlap"]
        if ov >= OVERLAP_HIGH:
            issues.append({
                "code":     "OVERLAP_HIGH",
                "severity": "warning",
                "title":    f"ETF 중복도 위험: {p['etf_a'][:15]} ↔ {p['etf_b'][:15]} ({ov:.1f}%p)",
                "detail":   f"공통 종목: {', '.join(p['common_stocks'][:3])}. 실질 분산 효과가 낮습니다.",
            })
        elif ov >= OVERLAP_WARN:
            issues.append({
                "code":     "OVERLAP_WARN",
                "severity": "info",
                "title":    f"ETF 중복도 주의: {p['etf_a'][:15]} ↔ {p['etf_b'][:15]} ({ov:.1f}%p)",
                "detail":   f"공통 종목: {', '.join(p['common_stocks'][:3])}.",
            })

    # ── ② 단일 종목 집중도 (2순위) ────────────────────────────────────────────
    for s in state["top_stocks"][:5]:
        pct = s["portfolio_pct"]
        if pct >= CONC_HIGH:
            issues.append({
                "code":     "CONCENTRATION_HIGH",
                "severity": "warning",
                "title":    f"단일 종목 집중 위험: {s['name']} ({pct:.1f}%)",
                "detail":   "여러 ETF에 걸쳐 같은 종목에 과도하게 노출됨. 분산 강화 검토 필요.",
            })
        elif pct >= CONC_WARN:
            issues.append({
                "code":     "CONCENTRATION_WARN",
                "severity": "info",
                "title":    f"단일 종목 비중 주의: {s['name']} ({pct:.1f}%)",
                "detail":   "분산 투자 관점에서 모니터링 필요.",
            })

    # ── ③ 위험자산 비중 (참고용, 3순위) ───────────────────────────────────────
    # 보유 초과는 강제매각 의무 없음. 신규 매수 시에만 실질 영향.
    if rr >= RISK_LIMIT:
        issues.append({
            "code":     "RISK_OVER_LIMIT",
            "severity": "warning",   # critical 아님 — 강제매각 의무 없음
            "title":    f"위험자산 비중 {rr:.1f}% (기준 {RISK_LIMIT}% 초과)",
            "detail":   f"보유 유지는 가능하나, 신규 ETF 매수 시 주문 거절될 수 있습니다. 매수 여력: 0원.",
        })
    elif rr >= RISK_WARN:
        buy_room = int((RISK_LIMIT / 100 * state["total"]) - state["risk_val"])
        issues.append({
            "code":     "RISK_NEAR_LIMIT",
            "severity": "info",   # 단순 참고
            "title":    f"위험자산 비중 {rr:.1f}% (신규 위험자산 매수 가능 여력 {buy_room:,}원)",
            "detail":   "현재 비중 참고용. 투자 전략상 유지 판단 가능.",
        })

    return issues


# ══════════════════════════════════════════════════════════════════════════════
# 3. 리밸런싱 추천 생성
# ══════════════════════════════════════════════════════════════════════════════

def _etf_map(holdings):
    return {h["ticker"]: h for h in holdings}


def _sell_order(holding, sell_amount, reason):
    """매도 주문 생성"""
    ticker = holding["ticker"]
    avg_p  = holding.get("avg_price") or 0
    qty    = holding.get("qty") or 0
    cur_val = holding["value"]

    sell_amt = min(sell_amount, cur_val * 0.9)  # 전량 매도 방지 (최대 90%)
    if avg_p and avg_p > 0:
        qty_sell = max(1, int(sell_amt / avg_p))
        actual_amt = qty_sell * avg_p
    else:
        qty_sell = 0
        actual_amt = sell_amt

    return {
        "direction": "SELL",
        "ticker":    ticker,
        "name":      holding["name"],
        "amount":    int(actual_amt),
        "qty_est":   qty_sell,
        "reason":    reason,
    }


def _buy_order(holding, buy_amount, reason):
    """매수 주문 생성"""
    ticker = holding["ticker"]
    avg_p  = holding.get("avg_price") or 0

    if avg_p and avg_p > 0:
        qty_buy = max(1, int(buy_amount / avg_p))
        actual_amt = qty_buy * avg_p
    else:
        qty_buy = 0
        actual_amt = buy_amount

    return {
        "direction": "BUY",
        "ticker":    ticker,
        "name":      holding["name"],
        "amount":    int(actual_amt),
        "qty_est":   qty_buy,
        "reason":    reason,
    }


def generate_recommendations(holdings, state, issues):
    """
    이슈 기반 구체적 매매 추천 생성
    우선순위: ① ETF 중복도 해소 → ② 단일종목 집중 완화 → ③ 위험비중 참고
    """
    total    = state["total"]
    rr       = state["risk_ratio"]
    recs     = []
    priority = 1

    issue_codes = [i["code"] for i in issues]

    risk_holdings = [h for h in holdings if h["class"] == "risk"]

    # 중복도 높은 ETF tickers 목록
    overlap_tickers = []
    for p in state["overlap_pairs"]:
        if p["overlap"] >= OVERLAP_WARN:
            for h in risk_holdings:
                if h["name"] in (p["etf_a"], p["etf_b"]):
                    if h["ticker"] not in overlap_tickers:
                        overlap_tickers.append(h["ticker"])

    # ── 추천 1: ETF 중복도 해소 (최우선) ─────────────────────────────────────
    high_overlap = [p for p in state["overlap_pairs"] if p["overlap"] >= OVERLAP_HIGH]
    if high_overlap:
        top_pair = high_overlap[0]

        # 중복 쌍에서 위험자산인 것 중 더 작은 포지션 매도
        pair_holdings = [
            h for h in holdings
            if h["name"] in (top_pair["etf_a"], top_pair["etf_b"]) and h["class"] == "risk"
        ]
        pair_holdings.sort(key=lambda x: x["value"])

        if pair_holdings:
            target_h = pair_holdings[0]
            sell_amt = int(target_h["value"] * 0.3)  # 30% 매도

            # 덜 중복되는 다른 위험자산으로 교체 (단, 위험비중 70% 넘으면 안전자산으로)
            non_overlap_risk = [
                h for h in holdings
                if h["class"] == "risk"
                and h["ticker"] not in overlap_tickers
                and h["ticker"] != target_h["ticker"]
            ]
            non_overlap_risk.sort(key=lambda x: x["value"])

            orders = [_sell_order(target_h, sell_amt,
                f"중복도 해소: {top_pair['etf_a'][:12]} ↔ {top_pair['etf_b'][:12]} ({top_pair['overlap']:.0f}%p)")]

            if non_overlap_risk and rr < RISK_LIMIT:
                # 매수 후 위험비중 계산 → 70% 이하면 위험자산 교체, 초과면 안전자산으로
                post_buy_rr = rr  # 매도·매수 상쇄 → 동일
                if post_buy_rr < RISK_LIMIT:
                    buy_h = non_overlap_risk[0]
                    orders.append(_buy_order(buy_h, sell_amt,
                        f"분산 강화: {buy_h['name']} 비중 확대"))
                else:
                    orders.append({
                        "direction": "MOVE_TO_SAFE", "ticker": "CASH_GUARANTEED",
                        "name": "이율보증형(3년)", "amount": sell_amt, "qty_est": None,
                        "reason": "위험비중 70% 이상 → 신규 위험자산 매수 대신 안전자산 편입",
                    })
            elif rr >= RISK_LIMIT:
                orders.append({
                    "direction": "MOVE_TO_SAFE", "ticker": "CASH_GUARANTEED",
                    "name": "이율보증형(3년)", "amount": sell_amt, "qty_est": None,
                    "reason": "위험비중 70% 이상 → 신규 위험자산 매수 시 주문 거절 가능, 안전자산 편입",
                })

            recs.append({
                "priority":  priority,
                "code":      "REDUCE_OVERLAP",
                "title":     f"ETF 중복 해소: {top_pair['etf_a'][:15]} ↔ {top_pair['etf_b'][:15]}",
                "urgency":   "높음",
                "reason":    (f"두 ETF 중복도 {top_pair['overlap']:.1f}%p — 실질 분산 효과 낮음. "
                              f"소규모 ETF 일부 매도 후 비중복 자산으로 교체해 분산 강화."),
                "orders":    orders,
                "expected_change": {
                    "overlap_before": top_pair["overlap"],
                    "overlap_after":  round(top_pair["overlap"] * 0.7, 1),
                },
            })
            priority += 1

    # ── 추천 2: 단일 종목 집중도 완화 ────────────────────────────────────────
    conc_issues = [i for i in issues if i["code"] in ("CONCENTRATION_HIGH",)]
    if conc_issues:
        # 집중도 높은 ETF 중 중복도도 높은 것 우선 매도
        sell_candidates = sorted(
            [h for h in risk_holdings if h["ticker"] in overlap_tickers],
            key=lambda h: -(h["profit"] / h["cost"] if h.get("cost") and h["cost"] > 0 else 0)
        )
        if sell_candidates:
            target_h = sell_candidates[0]
            sell_amt = int(target_h["value"] * 0.2)  # 20% 점진 축소

            non_overlap = [
                h for h in holdings
                if h["class"] == "risk"
                and h["ticker"] not in overlap_tickers
                and h["ticker"] != target_h["ticker"]
            ]

            orders = [_sell_order(target_h, sell_amt, "단일종목 집중도 완화 (점진 축소)")]
            if non_overlap and rr < RISK_LIMIT:
                buy_h = sorted(non_overlap, key=lambda x: x["value"])[0]
                orders.append(_buy_order(buy_h, sell_amt, f"분산 강화: {buy_h['name']}"))
            else:
                orders.append({
                    "direction": "MOVE_TO_SAFE", "ticker": "CASH_GUARANTEED",
                    "name": "이율보증형(3년)", "amount": sell_amt, "qty_est": None,
                    "reason": "집중 ETF 축소 후 안전자산 편입",
                })

            recs.append({
                "priority":  priority,
                "code":      "REDUCE_CONCENTRATION",
                "title":     f"단일종목 집중도 완화 ({conc_issues[0]['title'].split(':')[1].strip() if ':' in conc_issues[0]['title'] else ''})",
                "urgency":   "중간",
                "reason":    "단일 종목에 과도하게 노출된 ETF를 점진적으로 줄여 분산도를 개선합니다.",
                "orders":    orders,
                "expected_change": {},
            })
            priority += 1

    # ── 추천 3: 위험비중 참고 (신규 매수 가능 여력 안내) ─────────────────────
    # 위험비중 > 70% 이지만 다른 추천이 없을 경우에만 표시
    if "RISK_OVER_LIMIT" in issue_codes and not recs:
        buy_room = 0  # 이미 초과, 신규 위험자산 매수 불가
        recs.append({
            "priority":  priority,
            "code":      "RISK_INFO",
            "title":     f"위험자산 비중 {rr:.1f}% — 신규 위험자산 매수 가능 여력 없음",
            "urgency":   "낮음",
            "reason":    (f"현재 위험비중 {rr:.1f}%로 70% 기준 초과 중. 보유 유지는 가능하며 강제매각 의무 없음. "
                          f"단, 신규 위험자산 ETF 매수 주문은 거절될 수 있으니 매수 전 비중 확인 필요."),
            "orders":    [],
            "expected_change": {"risk_ratio_before": rr, "buy_room": buy_room},
        })
        priority += 1

    # ── 추천 없음: 유지 ───────────────────────────────────────────────────────
    if not recs:
        recs.append({
            "priority":  1,
            "code":      "MAINTAIN",
            "title":     "현재 포트폴리오 전략 유지",
            "urgency":   "낮음",
            "reason":    f"ETF 중복도·집중도 이슈 없음. 위험자산 {rr:.1f}% 유지. 정기 점검 시 재평가.",
            "orders":    [],
            "expected_change": {},
        })

    return recs


# ══════════════════════════════════════════════════════════════════════════════
# 4. 포트폴리오 건강 점수
# ══════════════════════════════════════════════════════════════════════════════

def calc_score(state, issues):
    """
    0~100점 포트폴리오 건강 점수
    배점 기준 (수익성·분산·안정성 밸런스 중심):
      ETF 중복도 위험  -20점/쌍
      단일종목 집중 위험 -15점/종목
      단일종목 집중 주의 -5점/종목
      ETF 중복도 주의  -5점/쌍
      위험비중 70% 초과 -5점 (참고 수준만)
      위험비중 68~70%  -2점 (단순 참고)
      위험비중 < 50%   -5점 (너무 보수적)
    """
    score = 100
    rr = state["risk_ratio"]

    # ── 분산도 (주요 배점) ─────────────────────────────────────────────────────
    for i in issues:
        if i["code"] == "OVERLAP_HIGH":
            score -= 20
        elif i["code"] == "OVERLAP_WARN":
            score -= 5
        elif i["code"] == "CONCENTRATION_HIGH":
            score -= 15
        elif i["code"] == "CONCENTRATION_WARN":
            score -= 5

    # ── 위험비중 (참고용, 소폭 감점) ──────────────────────────────────────────
    if rr > RISK_LIMIT:
        score -= 5   # 보유 초과 자체는 참고 수준
    elif rr > RISK_WARN:
        score -= 2
    elif rr < 50:
        score -= 5   # 너무 보수적인 포트폴리오

    score = max(0, min(100, score))

    if score >= 85:
        grade = "A"
        comment = "우수 — 최적 분산"
    elif score >= 70:
        grade = "B"
        comment = "양호 — 소폭 개선 여지"
    elif score >= 55:
        grade = "C"
        comment = "개선 권장 — 분산 강화 필요"
    else:
        grade = "D"
        comment = "집중 위험 — 리밸런싱 필요"

    return {"score": score, "grade": grade, "comment": comment}


# ══════════════════════════════════════════════════════════════════════════════
# 5. HTML 리포트
# ══════════════════════════════════════════════════════════════════════════════

def _severity_badge(sev):
    colors = {
        "critical": ("#fee2e2", "#991b1b", "🔴 위험"),
        "warning":  ("#fef9c3", "#92400e", "🟠 경고"),
        "info":     ("#eff6ff", "#1e40af", "🔵 정보"),
    }
    bg, fg, label = colors.get(sev, ("#f1f5f9", "#475569", sev))
    return f'<span style="background:{bg};color:{fg};padding:2px 8px;border-radius:12px;font-size:0.78em;font-weight:600">{label}</span>'


def _urgency_color(urgency):
    return {"높음": "#dc2626", "중간": "#d97706", "낮음": "#16a34a"}.get(urgency, "#64748b")


def _order_row(o):
    dir_style = {
        "SELL":         ("🔻", "#dc2626"),
        "BUY":          ("🔺", "#16a34a"),
        "MOVE_TO_SAFE": ("🔒", "#2563eb"),
    }
    icon, color = dir_style.get(o["direction"], ("•", "#64748b"))
    qty = f"{o['qty_est']:,}주" if o.get("qty_est") else "–"
    amt = f"{o['amount']:,}원" if o.get("amount") else "–"
    return f"""
      <tr>
        <td style="padding:8px 12px;color:{color};font-weight:700">{icon} {o['direction']}</td>
        <td style="padding:8px 12px">{o['name']}</td>
        <td style="padding:8px 12px;text-align:right">{qty}</td>
        <td style="padding:8px 12px;text-align:right;font-weight:600">{amt}</td>
        <td style="padding:8px 12px;color:#64748b;font-size:0.87em">{o.get('reason','')}</td>
      </tr>"""


def build_html_report(advisor_data):
    holdings = advisor_data["holdings_summary"]
    state    = advisor_data["state"]
    issues   = advisor_data["issues"]
    recs     = advisor_data["recommendations"]
    sc       = advisor_data["score"]
    date_str = advisor_data["date"]

    rr = state["risk_ratio"]
    rr_bar_color = "#dc2626" if rr >= 70 else "#f59e0b" if rr >= 68 else "#3b82f6"

    # 이슈 HTML
    issues_html = ""
    if issues:
        for iss in issues:
            issues_html += f"""
        <div style="display:flex;gap:10px;align-items:flex-start;padding:10px 0;border-bottom:1px solid #f1f5f9">
          <div style="margin-top:2px">{_severity_badge(iss['severity'])}</div>
          <div>
            <div style="font-weight:600;color:#1e293b;margin-bottom:2px">{iss['title']}</div>
            <div style="color:#64748b;font-size:0.88em">{iss['detail']}</div>
          </div>
        </div>"""
    else:
        issues_html = '<div style="color:#16a34a;padding:12px 0">✅ 이슈 없음</div>'

    # 추천 HTML
    recs_html = ""
    for rec in recs:
        orders_rows = "".join(_order_row(o) for o in rec.get("orders", []))
        orders_table = f"""
        <table style="width:100%;border-collapse:collapse;margin-top:12px;background:#f8fafc;border-radius:8px;overflow:hidden">
          <thead>
            <tr style="background:#e2e8f0;font-size:0.82em;color:#475569">
              <th style="padding:6px 12px;text-align:left">방향</th>
              <th style="padding:6px 12px;text-align:left">종목</th>
              <th style="padding:6px 12px;text-align:right">수량</th>
              <th style="padding:6px 12px;text-align:right">금액</th>
              <th style="padding:6px 12px;text-align:left">사유</th>
            </tr>
          </thead>
          <tbody>{orders_rows}</tbody>
        </table>""" if rec.get("orders") else ""

        chg = rec.get("expected_change", {})
        chg_html = ""
        if "risk_ratio_before" in chg:
            chg_html = f'<span style="font-size:0.85em;color:#64748b">위험비중: {chg["risk_ratio_before"]:.1f}% → {chg["risk_ratio_after"]:.1f}% &nbsp;|&nbsp; 이동금액: {chg["amount_moved"]:,}원</span>'
        elif "overlap_before" in chg:
            chg_html = f'<span style="font-size:0.85em;color:#64748b">중복도: {chg["overlap_before"]:.1f}%p → {chg["overlap_after"]:.1f}%p (예상)</span>'

        urgency_color = _urgency_color(rec["urgency"])
        recs_html += f"""
      <div style="background:white;border:1px solid #e2e8f0;border-radius:12px;padding:20px;margin-bottom:16px">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px">
          <div style="font-size:1.05em;font-weight:700;color:#1e293b">
            #{rec['priority']} {rec['title']}
          </div>
          <span style="background:{urgency_color}22;color:{urgency_color};padding:3px 10px;border-radius:20px;font-size:0.82em;font-weight:600">긴급도: {rec['urgency']}</span>
        </div>
        <div style="color:#475569;font-size:0.9em;margin-bottom:8px">{rec['reason']}</div>
        {chg_html}
        {orders_table}
      </div>"""

    # 상위 종목 노출도
    top_stocks_rows = ""
    for s in state["top_stocks"][:8]:
        pct = s["portfolio_pct"]
        bar_w = min(int(pct * 4), 100)
        bar_c = "#dc2626" if pct >= 15 else "#f59e0b" if pct >= 8 else "#3b82f6"
        top_stocks_rows += f"""
        <tr>
          <td style="padding:7px 12px;color:#1e293b">{s['name']}</td>
          <td style="padding:7px 12px">
            <div style="display:flex;align-items:center;gap:8px">
              <div style="width:{bar_w}px;height:8px;background:{bar_c};border-radius:4px"></div>
              <span style="font-weight:600;color:{bar_c}">{pct:.2f}%</span>
            </div>
          </td>
        </tr>"""

    # 중복도 상위
    overlap_rows = ""
    for p in state["overlap_pairs"][:5]:
        ov = p["overlap"]
        bar_c = "#dc2626" if ov >= OVERLAP_HIGH else "#f59e0b" if ov >= OVERLAP_WARN else "#94a3b8"
        overlap_rows += f"""
        <tr>
          <td style="padding:7px 12px;font-size:0.88em;color:#334155">{p['etf_a'][:18]}</td>
          <td style="padding:7px 12px;font-size:0.88em;color:#334155">{p['etf_b'][:18]}</td>
          <td style="padding:7px 12px;font-weight:700;color:{bar_c}">{ov:.1f}%p</td>
          <td style="padding:7px 12px;color:#64748b;font-size:0.82em">{', '.join(p['common_stocks'][:3])}</td>
        </tr>"""

    score_color = "#16a34a" if sc["score"] >= 80 else "#d97706" if sc["score"] >= 65 else "#dc2626"

    html = f"""<!DOCTYPE html>
<html lang="ko">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>리밸런싱 추천 리포트 — {date_str}</title>
  <style>
    body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
            background:#f8fafc; color:#334155; margin:0; padding:24px; }}
    .card {{ background:white; border-radius:16px; padding:24px; margin-bottom:20px;
             box-shadow:0 1px 3px rgba(0,0,0,.08); }}
    h1 {{ font-size:1.4em; font-weight:800; color:#0f172a; margin:0 0 4px }}
    h2 {{ font-size:1.05em; font-weight:700; color:#0f172a; margin:0 0 16px }}
    .kpi-grid {{ display:grid; grid-template-columns:repeat(4,1fr); gap:16px }}
    .kpi {{ background:#f8fafc; border-radius:12px; padding:16px; text-align:center }}
    .kpi-val {{ font-size:1.6em; font-weight:800; }}
    .kpi-label {{ font-size:0.78em; color:#64748b; margin-top:4px }}
    table {{ width:100%; border-collapse:collapse }}
    thead tr {{ background:#f1f5f9 }}
    tbody tr:hover {{ background:#f8fafc }}
    th {{ text-align:left; padding:8px 12px; font-size:0.82em; color:#64748b; font-weight:600 }}
  </style>
</head>
<body>
  <div class="card">
    <h1>📊 리밸런싱 추천 리포트</h1>
    <div style="color:#64748b;font-size:0.88em">{date_str} 기준</div>
  </div>

  <!-- KPI -->
  <div class="card">
    <div class="kpi-grid">
      <div class="kpi">
        <div class="kpi-val" style="color:{score_color}">{sc['score']}</div>
        <div class="kpi-label">포트폴리오 건강 점수 (등급 {sc['grade']})</div>
      </div>
      <div class="kpi">
        <div class="kpi-val" style="color:{rr_bar_color}">{rr:.1f}%</div>
        <div class="kpi-label">위험자산 비중 (한도 70%)</div>
      </div>
      <div class="kpi">
        <div class="kpi-val" style="color:#dc2626">{len([i for i in issues if i['severity']=='warning' or i['severity']=='critical'])}</div>
        <div class="kpi-label">경고/위험 이슈</div>
      </div>
      <div class="kpi">
        <div class="kpi-val" style="color:#7c3aed">{len(recs)}</div>
        <div class="kpi-label">추천 액션</div>
      </div>
    </div>
    <!-- 위험자산 게이지 -->
    <div style="margin-top:20px">
      <div style="display:flex;justify-content:space-between;font-size:0.82em;color:#64748b;margin-bottom:4px">
        <span>안전자산 {100-rr:.1f}%</span>
        <span>위험자산 {rr:.1f}% / 한도 70%</span>
      </div>
      <div style="background:#e2e8f0;border-radius:8px;height:16px;position:relative">
        <div style="width:{rr}%;background:{rr_bar_color};height:100%;border-radius:8px;transition:width 0.5s"></div>
        <div style="position:absolute;top:0;left:70%;width:2px;height:100%;background:#0f172a"></div>
      </div>
      <div style="font-size:0.78em;color:#94a3b8;margin-top:4px;text-align:right">▲ 70% 한도</div>
    </div>
  </div>

  <!-- 이슈 -->
  <div class="card">
    <h2>⚠️ 이슈 목록 ({len(issues)}건)</h2>
    {issues_html}
  </div>

  <!-- 추천 -->
  <div class="card">
    <h2>💡 리밸런싱 추천</h2>
    {recs_html}
  </div>

  <!-- 종목 집중도 -->
  <div class="card">
    <h2>🏢 포트폴리오 실질 종목 노출도</h2>
    <table>
      <thead><tr><th>종목</th><th>포트폴리오 비중</th></tr></thead>
      <tbody>{top_stocks_rows}</tbody>
    </table>
  </div>

  <!-- ETF 중복도 -->
  <div class="card">
    <h2>🔗 ETF 구성종목 중복도</h2>
    <table>
      <thead><tr>
        <th>ETF A</th><th>ETF B</th><th>중복도</th><th>공통 종목</th>
      </tr></thead>
      <tbody>{overlap_rows}</tbody>
    </table>
  </div>

  <div style="text-align:center;color:#94a3b8;font-size:0.8em;padding:16px 0">
    ⚠️ 본 리포트는 참고용이며 투자 결정의 최종 책임은 투자자 본인에게 있습니다. | {date_str}
  </div>
</body>
</html>"""
    return html


# ══════════════════════════════════════════════════════════════════════════════
# 6. 메인
# ══════════════════════════════════════════════════════════════════════════════

def run(mock=False, save_html=False):
    holdings, total_value = load_holdings()

    state   = calc_state(holdings)
    issues  = identify_issues(state)
    recs    = generate_recommendations(holdings, state, issues)
    score   = calc_score(state, issues)

    date_str = datetime.now().strftime("%Y-%m-%d")

    advisor_data = {
        "date":              date_str,
        "total_value":       state["total"],
        "state":             state,
        "issues":            issues,
        "recommendations":   recs,
        "score":             score,
        "holdings_summary": [
            {"ticker": h["ticker"], "name": h["name"],
             "class": h["class"], "value": h["value"],
             "weight": round(state["weights"].get(h["ticker"], 0), 2)}
            for h in holdings
        ],
    }

    # JSON 저장
    with open(ADVISOR_PATH, "w", encoding="utf-8") as f:
        json.dump(advisor_data, f, ensure_ascii=False, indent=2)
    print(f"  💾 JSON 저장: {ADVISOR_PATH}")

    # HTML 저장
    if save_html:
        html_path = os.path.join(DATA_DIR, f"advisor_{date_str}.html")
        html      = build_html_report(advisor_data)
        with open(html_path, "w", encoding="utf-8") as f:
            f.write(html)
        print(f"  📄 HTML 저장: {html_path}")
        return html_path

    return advisor_data


def print_summary(advisor_data):
    sc    = advisor_data["score"]
    state = advisor_data["state"]
    recs  = advisor_data["recommendations"]
    issues = advisor_data["issues"]

    print(f"\n{'='*55}")
    print(f"  리밸런싱 추천 리포트  {advisor_data['date']}")
    print(f"{'='*55}")
    print(f"  포트폴리오 점수: {sc['score']}점 (등급 {sc['grade']}) — {sc['comment']}")
    print(f"  위험자산 비중: {state['risk_ratio']:.1f}% (한도 70%, 여유 {state['risk_buffer']:.1f}%p)")
    print(f"  이슈: {len(issues)}건 (경고/위험 {len([i for i in issues if i['severity'] in ('warning','critical')])}건)")

    if state["top_stocks"]:
        print(f"\n  실질 종목 집중도 (상위 3):")
        for s in state["top_stocks"][:3]:
            icon = "🔴" if s["portfolio_pct"] >= CONC_HIGH else "🟠" if s["portfolio_pct"] >= CONC_WARN else "🟢"
            print(f"    {icon} {s['name']:<20} {s['portfolio_pct']:.2f}%")

    print(f"\n  ── 추천 액션 ({len(recs)}건) ──")
    for rec in recs:
        print(f"\n  [{rec['priority']}] {rec['title']}  (긴급도: {rec['urgency']})")
        print(f"      {rec['reason']}")
        for o in rec.get("orders", []):
            qty = f"{o['qty_est']}주" if o.get("qty_est") else ""
            amt = f"{o['amount']:,}원" if o.get("amount") else ""
            print(f"      → {o['direction']:12} {o['name']:<25} {qty:>8}  {amt:>15}")


if __name__ == "__main__":
    args      = sys.argv[1:]
    mock      = "--mock" in args
    save_html = "--html" in args

    result = run(mock=mock, save_html=save_html)

    if save_html:
        print(f"\n  🌐 브라우저에서 열기: open \"{result}\"")
    else:
        print_summary(result)
