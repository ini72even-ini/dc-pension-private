"""
Phase 7 — 포트폴리오 시뮬레이터
DC형 퇴직연금 ETF 투자 시스템

매도/매수 시나리오를 입력하면 실행 전후 상태를 비교합니다.
  - 위험자산 비중 변화
  - 종목 집중도 변화
  - ETF 중복도 변화
  - 포트폴리오 건강 점수 변화
  - Before / After HTML 리포트

실행 방법:
  python portfolio_simulator.py                         # 대화형 시나리오 입력
  python portfolio_simulator.py --sell 442580 30 --buy 360750   # 티커+매도비율
  python portfolio_simulator.py --scenario scenarios.json       # JSON 파일 일괄
  python portfolio_simulator.py --html                  # HTML 리포트 바로 열기
"""

import json
import os
import sys
import subprocess
from datetime import datetime
from copy import deepcopy
from collections import defaultdict

PIPELINE_DIR     = os.path.dirname(os.path.abspath(__file__))
DATA_DIR         = os.path.join(PIPELINE_DIR, "..", "data")
HOLDINGS_PATH    = os.path.join(DATA_DIR, "holdings_config.json")
CONSTITUENTS_PATH = os.path.join(DATA_DIR, "etf_constituents.json")

RISK_LIMIT   = 70.0
CONC_WARN    = 15.0
OVERLAP_WARN = 30.0
OVERLAP_HIGH = 45.0
RISK_WARN    = 68.0   # 위험자산 경고 임계 (70% 한도 근접)


# ══════════════════════════════════════════════════════════════════════════════
# 1. 데이터 로드
# ══════════════════════════════════════════════════════════════════════════════

def load_holdings():
    with open(HOLDINGS_PATH, encoding="utf-8") as f:
        cfg = json.load(f)
    return cfg["holdings"]


def load_constituents():
    if not os.path.exists(CONSTITUENTS_PATH):
        return {}
    with open(CONSTITUENTS_PATH, encoding="utf-8") as f:
        data = json.load(f)
    return {k: v for k, v in data.items() if not k.startswith("_")}


# ══════════════════════════════════════════════════════════════════════════════
# 2. 포트폴리오 지표 계산
# ══════════════════════════════════════════════════════════════════════════════

def calc_metrics(holdings, constituents):
    """포트폴리오 핵심 지표 계산"""
    total    = sum(h["value"] for h in holdings)
    risk_val = sum(h["value"] for h in holdings if h["class"] == "risk")
    risk_ratio = risk_val / total * 100 if total else 0

    # 종목 노출도
    stock_exp = defaultdict(float)
    etf_holdings = [h for h in holdings
                    if h["ticker"] not in ("CASH", "CASH_GUARANTEED")
                    and h["ticker"] in constituents]
    for h in etf_holdings:
        etf_wt = h["value"] / total
        for s in constituents[h["ticker"]].get("top_holdings", []):
            stock_exp[s["name"]] += etf_wt * s["weight"]

    top_stocks = sorted(
        [{"name": k, "pct": round(v, 2)} for k, v in stock_exp.items()],
        key=lambda x: -x["pct"]
    )[:10]

    # ETF 쌍 중복도
    tickers = [h["ticker"] for h in etf_holdings]
    pairs = []
    for i in range(len(tickers)):
        for j in range(i + 1, len(tickers)):
            ta, tb = tickers[i], tickers[j]
            a = {s["name"].lower(): s["weight"] for s in constituents[ta].get("top_holdings", [])}
            b = {s["name"].lower(): s["weight"] for s in constituents[tb].get("top_holdings", [])}
            common = set(a) & set(b)
            if not common:
                continue
            score = sum(min(a[n], b[n]) for n in common)
            pairs.append({
                "etf_a":  constituents[ta]["name"],
                "etf_b":  constituents[tb]["name"],
                "ticker_a": ta, "ticker_b": tb,
                "overlap": round(score, 1),
                "risk_level": "high" if score >= 10 else "medium" if score >= 5 else "low",
            })
    pairs.sort(key=lambda x: -x["overlap"])

    # 건강 점수
    score = 100
    if risk_ratio > RISK_LIMIT:   score -= 30
    elif risk_ratio > 68:          score -= 10
    top1 = top_stocks[0]["pct"] if top_stocks else 0
    if top1 >= 20:  score -= 20
    elif top1 >= CONC_WARN: score -= 10
    high_ov = [p for p in pairs if p["overlap"] >= OVERLAP_HIGH]
    score -= len(high_ov) * 10
    score = max(0, min(100, score))

    return {
        "total":       total,
        "risk_val":    risk_val,
        "risk_ratio":  round(risk_ratio, 2),
        "top_stocks":  top_stocks,
        "pairs":       pairs,
        "score":       score,
        "grade":       "A" if score >= 80 else "B" if score >= 65 else "C" if score >= 50 else "D",
    }


# ══════════════════════════════════════════════════════════════════════════════
# 3. 시나리오 적용
# ══════════════════════════════════════════════════════════════════════════════

def apply_scenario(holdings, scenario):
    """
    scenario: [
      {"action": "sell", "ticker": "442580", "pct": 30},    # 30% 매도
      {"action": "sell", "ticker": "442580", "amount": 10000000},  # 금액 매도
      {"action": "buy",  "ticker": "360750", "amount": 10000000},  # 금액 매수
      {"action": "buy",  "ticker": "360750", "pct_of_total": 5},   # 총액 대비 %
      {"action": "move_safe", "amount": 10000000},           # 이율보증형으로 이동
    ]
    """
    sim = deepcopy(holdings)
    total = sum(h["value"] for h in sim)
    emap  = {h["ticker"]: h for h in sim}
    log   = []

    for step in scenario:
        act    = step["action"]
        ticker = step.get("ticker")

        if act == "sell":
            h = emap.get(ticker)
            if not h:
                log.append(f"⚠️ {ticker} 미보유 — 건너뜀")
                continue
            if "pct" in step:
                sell_amt = h["value"] * step["pct"] / 100
            else:
                sell_amt = min(step.get("amount", 0), h["value"])
            sell_amt = min(sell_amt, h["value"])
            h["value"]  -= sell_amt
            h["cost"]    = max(0, (h.get("cost") or 0) * (1 - sell_amt / (h["value"] + sell_amt)))
            h["profit"]  = h["value"] - h["cost"]
            log.append(f"🔻 SELL {h['name']} {sell_amt/1e4:.0f}만원")

        elif act == "buy":
            h = emap.get(ticker)
            if "pct_of_total" in step:
                buy_amt = total * step["pct_of_total"] / 100
            else:
                buy_amt = step.get("amount", 0)

            if h:
                h["value"] += buy_amt
                h["cost"]   = (h.get("cost") or 0) + buy_amt
                h["profit"] = h["value"] - h["cost"]
                log.append(f"🔺 BUY  {h['name']} {buy_amt/1e4:.0f}만원 (기존 추가)")
            else:
                # 신규 종목 추가
                new_h = {
                    "ticker": ticker,
                    "name":   step.get("name", f"ETF {ticker}"),
                    "class":  step.get("class", "risk"),
                    "value":  buy_amt,
                    "avg_price": None,
                    "qty":    None,
                    "cost":   buy_amt,
                    "profit": 0,
                    "leverage_or_inverse": False,
                }
                sim.append(new_h)
                emap[ticker] = new_h
                log.append(f"🔺 BUY  {new_h['name']} {buy_amt/1e4:.0f}만원 (신규)")

        elif act == "move_safe":
            # 이율보증형으로 이동 (매도 후 안전자산 증가)
            amt = step.get("amount", 0)
            guaranteed = emap.get("CASH_GUARANTEED")
            if guaranteed:
                guaranteed["value"] += amt
                guaranteed["profit"] = guaranteed["value"] - (guaranteed.get("cost") or 0)
            log.append(f"🔒 SAFE 이율보증형 +{amt/1e4:.0f}만원")

    return sim, log


# ══════════════════════════════════════════════════════════════════════════════
# 4. HTML 리포트 빌더
# ══════════════════════════════════════════════════════════════════════════════

def _score_color(s):
    return "#16a34a" if s >= 80 else "#d97706" if s >= 65 else "#dc2626"

def _rr_color(rr):
    return "#dc2626" if rr >= 70 else "#f59e0b" if rr >= 68 else "#3b82f6"

def _delta_html(before, after, fmt=".1f", suffix="%", reverse=False):
    diff = after - before
    good = diff < 0 if reverse else diff >= 0
    col  = "#16a34a" if (diff == 0) else ("#16a34a" if good else "#dc2626")
    sign = "+" if diff > 0 else ""
    return f'<span style="color:{col};font-weight:700">{sign}{diff:{fmt}}{suffix}</span>'

def _stock_rows_html(stocks, max_pct):
    rows = ""
    for s in stocks[:8]:
        pct = s["pct"]
        col = "#dc2626" if pct >= 20 else "#f59e0b" if pct >= CONC_WARN else "#3b82f6"
        bar = min(int(pct / max(max_pct, 1) * 100), 100)
        rows += f"""<div style="display:flex;align-items:center;gap:8px;padding:4px 0">
          <div style="width:100px;font-size:0.8em;color:#334155;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">{s['name']}</div>
          <div style="flex:1;background:#f1f5f9;border-radius:4px;height:8px">
            <div style="width:{bar}%;height:100%;background:{col};border-radius:4px"></div>
          </div>
          <div style="width:40px;text-align:right;font-size:0.8em;font-weight:700;color:{col}">{pct:.1f}%</div>
        </div>"""
    return rows

def _overlap_rows_html(pairs):
    rows = ""
    for p in pairs[:5]:
        ov  = p["overlap"]
        col = "#dc2626" if ov >= OVERLAP_HIGH else "#d97706" if ov >= OVERLAP_WARN else "#94a3b8"
        bg  = "#fee2e2" if ov >= OVERLAP_HIGH else "#fef9c3" if ov >= OVERLAP_WARN else "#f8fafc"
        rows += f"""<div style="display:flex;justify-content:space-between;align-items:center;padding:5px 0;border-bottom:1px solid #f1f5f9;font-size:0.8em">
          <span style="color:#334155">{p['etf_a'][:14]} ↔ {p['etf_b'][:14]}</span>
          <span style="background:{bg};color:{col};padding:1px 8px;border-radius:8px;font-weight:700">{ov:.1f}%p</span>
        </div>"""
    return rows or '<div style="color:#94a3b8;font-size:0.85em;padding:8px 0">중복 없음</div>'


def build_html_report(scenarios_results, holdings_before, date_str):
    """여러 시나리오 비교 HTML 리포트"""

    scenario_cards = ""
    for idx, res in enumerate(scenarios_results):
        name    = res["name"]
        before  = res["before"]
        after   = res["after"]
        log     = res["log"]

        b_score = before["score"]
        a_score = after["score"]
        b_rr    = before["risk_ratio"]
        a_rr    = after["risk_ratio"]
        b_top   = before["top_stocks"][0]["pct"] if before["top_stocks"] else 0
        a_top   = after["top_stocks"][0]["pct"] if after["top_stocks"] else 0
        b_ov    = before["pairs"][0]["overlap"] if before["pairs"] else 0
        a_ov    = after["pairs"][0]["overlap"] if after["pairs"] else 0

        log_html = "".join(f'<div style="font-size:0.82em;color:#475569;padding:2px 0">{l}</div>' for l in log)

        max_pct_b = before["top_stocks"][0]["pct"] if before["top_stocks"] else 1
        max_pct_a = after["top_stocks"][0]["pct"] if after["top_stocks"] else 1
        max_pct   = max(max_pct_b, max_pct_a)

        score_improved = a_score > b_score
        summary_col    = "#16a34a" if score_improved else "#dc2626" if a_score < b_score else "#64748b"
        summary_text   = "✅ 개선됨" if score_improved else ("⚠️ 악화됨" if a_score < b_score else "➡️ 유지")

        scenario_cards += f"""
  <div style="background:white;border-radius:16px;padding:24px;box-shadow:0 1px 4px rgba(0,0,0,.08);margin-bottom:20px">
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:16px">
      <h2 style="font-size:1.05em;font-weight:800;color:#0f172a">시나리오 {idx+1}: {name}</h2>
      <span style="background:{summary_col}22;color:{summary_col};padding:4px 12px;border-radius:20px;font-size:0.82em;font-weight:700">{summary_text}</span>
    </div>

    <!-- 실행 내역 -->
    <div style="background:#f8fafc;border-radius:8px;padding:10px 14px;margin-bottom:16px">
      <div style="font-size:0.78em;font-weight:700;color:#475569;margin-bottom:4px">실행 내역</div>
      {log_html}
    </div>

    <!-- KPI 비교 -->
    <div style="display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin-bottom:20px">
      <div style="background:#f8fafc;border-radius:10px;padding:12px;text-align:center">
        <div style="font-size:0.72em;color:#64748b;margin-bottom:6px">포트폴리오 점수</div>
        <div style="font-size:1.3em;font-weight:800;color:{_score_color(b_score)}">{b_score}</div>
        <div style="font-size:0.8em;color:#94a3b8;margin:2px 0">→</div>
        <div style="font-size:1.3em;font-weight:800;color:{_score_color(a_score)}">{a_score}</div>
        <div style="margin-top:4px">{_delta_html(b_score, a_score, fmt=".0f", suffix="점")}</div>
      </div>
      <div style="background:#f8fafc;border-radius:10px;padding:12px;text-align:center">
        <div style="font-size:0.72em;color:#64748b;margin-bottom:6px">위험자산 비중</div>
        <div style="font-size:1.3em;font-weight:800;color:{_rr_color(b_rr)}">{b_rr:.1f}%</div>
        <div style="font-size:0.8em;color:#94a3b8;margin:2px 0">→</div>
        <div style="font-size:1.3em;font-weight:800;color:{_rr_color(a_rr)}">{a_rr:.1f}%</div>
        <div style="margin-top:4px">{_delta_html(b_rr, a_rr, reverse=True)}</div>
      </div>
      <div style="background:#f8fafc;border-radius:10px;padding:12px;text-align:center">
        <div style="font-size:0.72em;color:#64748b;margin-bottom:6px">최대 종목 집중도</div>
        <div style="font-size:1.1em;font-weight:800;color:#334155">{b_top:.1f}%</div>
        <div style="font-size:0.8em;color:#94a3b8;margin:2px 0">→</div>
        <div style="font-size:1.1em;font-weight:800;color:#334155">{a_top:.1f}%</div>
        <div style="margin-top:4px">{_delta_html(b_top, a_top, reverse=True)}</div>
      </div>
      <div style="background:#f8fafc;border-radius:10px;padding:12px;text-align:center">
        <div style="font-size:0.72em;color:#64748b;margin-bottom:6px">최대 ETF 중복도</div>
        <div style="font-size:1.1em;font-weight:800;color:#334155">{b_ov:.1f}%p</div>
        <div style="font-size:0.8em;color:#94a3b8;margin:2px 0">→</div>
        <div style="font-size:1.1em;font-weight:800;color:#334155">{a_ov:.1f}%p</div>
        <div style="margin-top:4px">{_delta_html(b_ov, a_ov, suffix="%p", reverse=True)}</div>
      </div>
    </div>

    <!-- Before / After 비교 -->
    <div style="display:grid;grid-template-columns:1fr 1fr;gap:16px">
      <div>
        <div style="font-size:0.8em;font-weight:700;color:#dc2626;margin-bottom:8px">BEFORE</div>
        {_stock_rows_html(before["top_stocks"], max_pct)}
        <div style="margin-top:10px;border-top:1px solid #f1f5f9;padding-top:10px">
          {_overlap_rows_html(before["pairs"])}
        </div>
      </div>
      <div>
        <div style="font-size:0.8em;font-weight:700;color:#16a34a;margin-bottom:8px">AFTER</div>
        {_stock_rows_html(after["top_stocks"], max_pct)}
        <div style="margin-top:10px;border-top:1px solid #f1f5f9;padding-top:10px">
          {_overlap_rows_html(after["pairs"])}
        </div>
      </div>
    </div>
  </div>"""

    return f"""<!DOCTYPE html>
<html lang="ko">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>포트폴리오 시뮬레이터 — {date_str}</title>
  <style>
    body{{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;background:#f0f4f8;color:#334155;margin:0;padding:24px;font-size:14px}}
    h1{{font-size:1.3em;font-weight:800;color:#0f172a;margin:0 0 4px}}
  </style>
</head>
<body>
  <div style="max-width:900px;margin:0 auto">
    <div style="background:linear-gradient(135deg,#1e3a5f,#2563eb);color:white;border-radius:16px;padding:20px 24px;margin-bottom:20px">
      <h1>🔬 포트폴리오 시뮬레이터</h1>
      <div style="font-size:0.82em;opacity:.75;margin-top:4px">{date_str} 기준 | 시나리오 {len(scenarios_results)}개</div>
    </div>
    {scenario_cards}
    <div style="text-align:center;color:#94a3b8;font-size:0.78em;padding:12px 0">
      ⚠️ 시뮬레이션 결과는 참고용이며 실제 수익을 보장하지 않습니다.
    </div>
  </div>
</body>
</html>"""


# ══════════════════════════════════════════════════════════════════════════════
# 5. 메인
# ══════════════════════════════════════════════════════════════════════════════

def run_scenario(name, scenario_steps, holdings, constituents):
    sim_holdings, log = apply_scenario(holdings, scenario_steps)
    before = calc_metrics(holdings, constituents)
    after  = calc_metrics(sim_holdings, constituents)
    return {"name": name, "before": before, "after": after, "log": log}


# ══════════════════════════════════════════════════════════════════════════════
# Phase B-3: 워치리스트 편입 시뮬레이터
# ══════════════════════════════════════════════════════════════════════════════

def simulate_watchlist_entry(
    candidate_ticker: str,
    candidate_name:   str,
    buy_amount:       float,
    sell_ticker:      str | None = None,
    sell_pct:         float      = 100.0,
    constituents:     dict | None = None,
) -> dict:
    """
    워치리스트 종목의 실제 편입 시나리오 시뮬레이션.

    워치리스트에서 승격(promote)할 때 실행 전 영향 분석:
      - 위험자산 비중 변화 및 70% 한도 검토
      - Look-through 방식 구성종목 중복도 변화
      - 포트폴리오 건강 점수 변화

    Args:
        candidate_ticker: 편입할 ETF 티커
        candidate_name:   편입할 ETF 이름
        buy_amount:       편입 금액 (원)
        sell_ticker:      매도할 기존 ETF (None이면 이율보증형에서 전환)
        sell_pct:         sell_ticker 매도 비율 (%)
        constituents:     etf_constituents 딕셔너리 (None이면 자동 로드)

    Returns:
        {
            "feasible":      bool,     # 편입 가능 여부 (위험자산 70% 이하)
            "warning":       str,      # 경고 메시지 (있으면)
            "risk_before":   float,    # 편입 전 위험자산 비중
            "risk_after":    float,    # 편입 후 위험자산 비중
            "risk_delta":    float,    # 변화량 (+%p)
            "overlap_added": float,    # 신규 최대 중복도 (편입 후)
            "score_before":  int,
            "score_after":   int,
            "log":           list[str],
            "recommendation": str,     # "BUY" | "BUY_WITH_SELL" | "WAIT" | "FORBIDDEN"
        }
    """
    holdings = load_holdings()
    if constituents is None:
        constituents = load_constituents()

    before_metrics = calc_metrics(holdings, constituents)

    # 시나리오 구성
    steps = []
    if sell_ticker:
        steps.append({"action": "sell", "ticker": sell_ticker, "pct": sell_pct})

    steps.append({
        "action": "buy",
        "ticker": candidate_ticker,
        "name":   candidate_name,
        "class":  "risk",
        "amount": buy_amount,
    })

    sim_holdings, log = apply_scenario(holdings, steps)
    after_metrics  = calc_metrics(sim_holdings, constituents)

    risk_before = before_metrics["risk_ratio"]
    risk_after  = after_metrics["risk_ratio"]
    risk_delta  = risk_after - risk_before

    # 중복도 변화 (후보 ETF와 기존 보유 ETF 간)
    # constituents에 후보 ETF 데이터가 있으면 Look-through 분석
    overlap_added = 0.0
    if candidate_ticker in constituents:
        cand_holdings = constituents[candidate_ticker].get("top_holdings", [])
        for h in holdings:
            t = h["ticker"]
            if t in constituents and t != candidate_ticker:
                exist_h = {s["name"].lower(): s["weight"]
                           for s in constituents[t].get("top_holdings", [])}
                cand_h  = {s["name"].lower(): s["weight"] for s in cand_holdings}
                common  = set(exist_h) & set(cand_h)
                if common:
                    ov = sum(min(exist_h[n], cand_h[n]) for n in common)
                    overlap_added = max(overlap_added, ov)

    # 판정
    feasible = True
    warning  = ""
    recommendation = "BUY"

    if risk_after > RISK_LIMIT:
        feasible = False
        warning  = (f"⛔ 위험자산 {risk_after:.1f}% > {RISK_LIMIT}% 한도 초과! "
                    f"편입 불가 — 이율보증형 {(risk_after - RISK_LIMIT):.1f}%p 이상 전환 필요")
        recommendation = "FORBIDDEN"
    elif risk_after > RISK_WARN:
        warning = (f"⚠️ 위험자산 {risk_after:.1f}% (한도 {RISK_LIMIT}% 근접) "
                   f"— 매도 병행 권장")
        recommendation = "BUY_WITH_SELL" if not sell_ticker else "BUY"
    elif overlap_added >= 70:
        warning = f"⚠️ 구성종목 중복도 {overlap_added:.1f}% 매우 높음"
        recommendation = "WAIT"

    result = {
        "feasible":       feasible,
        "warning":        warning,
        "risk_before":    round(risk_before, 2),
        "risk_after":     round(risk_after,  2),
        "risk_delta":     round(risk_delta,  2),
        "overlap_added":  round(overlap_added, 1),
        "score_before":   before_metrics["score"],
        "score_after":    after_metrics["score"],
        "score_delta":    after_metrics["score"] - before_metrics["score"],
        "log":            log,
        "recommendation": recommendation,
    }
    return result


def print_watchlist_simulation(
    candidate_ticker: str,
    candidate_name:   str,
    buy_amount:       float,
    sell_ticker:      str | None = None,
    sell_pct:         float      = 100.0,
):
    """워치리스트 편입 시뮬레이션 결과 터미널 출력."""
    r = simulate_watchlist_entry(
        candidate_ticker, candidate_name, buy_amount, sell_ticker, sell_pct
    )
    print(f"\n{'='*55}")
    print(f"  📊 워치리스트 편입 시뮬레이션")
    print(f"  종목: {candidate_name} ({candidate_ticker})")
    print(f"  매수금액: {buy_amount/1e4:.0f}만원", end="")
    if sell_ticker:
        print(f"  / 매도: {sell_ticker} {sell_pct:.0f}%")
    else:
        print()
    print(f"{'='*55}")
    for l in r["log"]:
        print(f"  {l}")
    print(f"\n  위험자산: {r['risk_before']:.1f}% → {r['risk_after']:.1f}% "
          f"({'+'if r['risk_delta']>=0 else ''}{r['risk_delta']:.1f}%p)")
    print(f"  포트폴리오 점수: {r['score_before']} → {r['score_after']} "
          f"({'+'if r['score_delta']>=0 else ''}{r['score_delta']}점)")
    if r["overlap_added"] > 0:
        print(f"  구성종목 최대 중복도: {r['overlap_added']:.1f}%")
    if r["warning"]:
        print(f"\n  {r['warning']}")
    print(f"\n  → 추천: {r['recommendation']}")
    if not r["feasible"]:
        print(f"  ⛔ 편입 불가")
    print()


def interactive_mode(holdings, constituents):
    """대화형 시나리오 입력"""
    emap = {h["ticker"]: h for h in holdings}
    print("\n  보유 ETF 목록:")
    for h in holdings:
        if h["ticker"] not in ("CASH", "CASH_GUARANTEED"):
            print(f"    [{h['ticker']}] {h['name']:<30} {h['value']/1e4:.0f}만원")

    scenarios = []

    while True:
        print(f"\n  시나리오 {len(scenarios)+1} 입력 (엔터로 종료)")
        sc_name = input("  시나리오 이름 (예: HBM30%매도후S&P매수): ").strip()
        if not sc_name:
            break

        steps = []
        print("  매도할 ETF 티커 (없으면 엔터): ", end="")
        sell_ticker = input().strip()
        if sell_ticker:
            print(f"  매도 비율 % (예: 30): ", end="")
            sell_pct = float(input().strip() or "30")
            steps.append({"action": "sell", "ticker": sell_ticker, "pct": sell_pct})
            sell_h = emap.get(sell_ticker)
            if sell_h:
                sell_amt = int(sell_h["value"] * sell_pct / 100)

                print(f"  매수 ETF 티커 (없으면 이율보증형으로): ", end="")
                buy_ticker = input().strip()
                if buy_ticker:
                    buy_name  = input(f"  매수 ETF 이름: ").strip() or f"ETF {buy_ticker}"
                    buy_class = input(f"  구분 [risk/safe]: ").strip() or "risk"
                    steps.append({
                        "action": "buy",
                        "ticker": buy_ticker,
                        "name":   buy_name,
                        "class":  buy_class,
                        "amount": sell_amt,
                    })
                else:
                    steps.append({"action": "move_safe", "amount": sell_amt})

        if steps:
            scenarios.append(run_scenario(sc_name, steps, holdings, constituents))

    return scenarios


def parse_cli_scenarios(args, holdings, constituents):
    """CLI 인자로 시나리오 파싱"""
    scenarios = []
    i = 0
    while i < len(args):
        if args[i] == "--sell" and i + 2 < len(args):
            sell_ticker = args[i+1]
            sell_pct    = float(args[i+2])
            buy_ticker  = None
            if i + 4 < len(args) and args[i+3] == "--buy":
                buy_ticker = args[i+4]
                i += 5
            else:
                i += 3

            emap     = {h["ticker"]: h for h in holdings}
            sell_h   = emap.get(sell_ticker)
            sell_amt = int(sell_h["value"] * sell_pct / 100) if sell_h else 0

            steps = [{"action": "sell", "ticker": sell_ticker, "pct": sell_pct}]
            if buy_ticker:
                buy_h = emap.get(buy_ticker)
                steps.append({
                    "action": "buy",
                    "ticker": buy_ticker,
                    "name":   buy_h["name"] if buy_h else f"ETF {buy_ticker}",
                    "class":  buy_h["class"] if buy_h else "risk",
                    "amount": sell_amt,
                })
                name = f"{sell_h['name'][:10] if sell_h else sell_ticker} {sell_pct:.0f}% 매도 → {buy_h['name'][:10] if buy_h else buy_ticker} 매수"
            else:
                steps.append({"action": "move_safe", "amount": sell_amt})
                name = f"{sell_h['name'][:10] if sell_h else sell_ticker} {sell_pct:.0f}% 매도 → 이율보증형"

            scenarios.append(run_scenario(name, steps, holdings, constituents))
        else:
            i += 1

    return scenarios


def main():
    args        = sys.argv[1:]
    open_html   = "--html" in args
    args_clean  = [a for a in args if a not in ("--html",)]

    # 워치리스트 편입 시뮬레이션 모드
    # 예: python portfolio_simulator.py --watchlist-sim 461550 "TIGER 글로벌AI로보틱스" 5000000
    if "--watchlist-sim" in args_clean:
        idx = args_clean.index("--watchlist-sim")
        params = args_clean[idx+1:]
        if len(params) >= 3:
            print_watchlist_simulation(
                candidate_ticker = params[0],
                candidate_name   = params[1],
                buy_amount       = float(params[2]),
                sell_ticker      = params[3] if len(params) > 3 else None,
                sell_pct         = float(params[4]) if len(params) > 4 else 100.0,
            )
        else:
            print("사용법: --watchlist-sim [ticker] [이름] [매수금액] [매도티커(선택)] [매도비율(선택)]")
        return

    print(f"\n{'='*55}")
    print(f"  포트폴리오 시뮬레이터")
    print(f"  {datetime.now().strftime('%Y-%m-%d %H:%M')}")
    print(f"{'='*55}")

    holdings     = load_holdings()
    constituents = load_constituents()

    # 기본 제공 시나리오 (인자 없을 때)
    if not args_clean:
        # 어드바이저 추천 시나리오 자동 생성
        try:
            adv_path = os.path.join(DATA_DIR, "advisor_latest.json")
            with open(adv_path, encoding="utf-8") as f:
                adv = json.load(f)
            recs = adv.get("recommendations", [])
            adv_scenarios = []
            for rec in recs:
                if rec.get("orders"):
                    steps = []
                    for o in rec["orders"]:
                        if o["direction"] == "SELL":
                            # 금액 기반
                            steps.append({"action": "sell", "ticker": o["ticker"],
                                          "amount": o["amount"]})
                        elif o["direction"] == "BUY":
                            steps.append({"action": "buy", "ticker": o["ticker"],
                                          "name": o["name"], "class": "risk",
                                          "amount": o["amount"]})
                        elif o["direction"] == "MOVE_TO_SAFE":
                            steps.append({"action": "move_safe", "amount": o["amount"]})
                    if steps:
                        adv_scenarios.append(
                            run_scenario(f"어드바이저 추천: {rec['title']}", steps,
                                        holdings, constituents))
            scenarios = adv_scenarios if adv_scenarios else []
        except Exception:
            scenarios = []

        # 기본 시나리오 3개 추가
        emap = {h["ticker"]: h for h in holdings}

        # 시나리오 A: HBM반도체 30% 매도 → 이율보증형
        if "442580" in emap:
            sell_amt = int(emap["442580"]["value"] * 0.30)
            scenarios.append(run_scenario(
                "A: HBM반도체 30% 매도 → 이율보증형",
                [{"action": "sell", "ticker": "442580", "pct": 30},
                 {"action": "move_safe", "amount": sell_amt}],
                holdings, constituents
            ))

        # 시나리오 B: HBM반도체 30% 매도 → S&P500 매수
        if "442580" in emap and "360750" in emap:
            sell_amt = int(emap["442580"]["value"] * 0.30)
            scenarios.append(run_scenario(
                "B: HBM반도체 30% 매도 → S&P500 매수",
                [{"action": "sell", "ticker": "442580", "pct": 30},
                 {"action": "buy",  "ticker": "360750",
                  "name": "TIGER 미국S&P500", "class": "risk", "amount": sell_amt}],
                holdings, constituents
            ))

        # 시나리오 C: 채권혼합 20% 매도 → 이율보증형
        if "0177N0" in emap:
            sell_amt = int(emap["0177N0"]["value"] * 0.20)
            scenarios.append(run_scenario(
                "C: 채권혼합 20% 매도 → 이율보증형",
                [{"action": "sell", "ticker": "0177N0", "pct": 20},
                 {"action": "move_safe", "amount": sell_amt}],
                holdings, constituents
            ))

    elif "--scenario" in args_clean:
        idx = args_clean.index("--scenario")
        sce_path = args_clean[idx + 1]
        with open(sce_path, encoding="utf-8") as f:
            sce_data = json.load(f)
        scenarios = [run_scenario(s["name"], s["steps"], holdings, constituents)
                     for s in sce_data]
    else:
        scenarios = parse_cli_scenarios(args_clean, holdings, constituents)

    if not scenarios:
        print("  시나리오가 없습니다. --sell [ticker] [pct] --buy [ticker] 형식으로 입력하세요.")
        return

    # 터미널 출력
    for res in scenarios:
        b, a = res["before"], res["after"]
        score_chg = a["score"] - b["score"]
        rr_chg    = a["risk_ratio"] - b["risk_ratio"]
        print(f"\n  ▶ {res['name']}")
        for l in res["log"]:
            print(f"     {l}")
        print(f"     점수: {b['score']} → {a['score']} ({'+' if score_chg>=0 else ''}{score_chg:.0f}점)")
        print(f"     위험비중: {b['risk_ratio']:.1f}% → {a['risk_ratio']:.1f}% ({'+' if rr_chg>=0 else ''}{rr_chg:.1f}%p)")
        top_b = b["top_stocks"][0] if b["top_stocks"] else {"name": "-", "pct": 0}
        top_a = a["top_stocks"][0] if a["top_stocks"] else {"name": "-", "pct": 0}
        print(f"     최대집중: {top_b['name']} {top_b['pct']:.1f}% → {top_a['name']} {top_a['pct']:.1f}%")

    # HTML 저장
    date_str  = datetime.now().strftime("%Y-%m-%d")
    html_path = os.path.join(DATA_DIR, f"simulation_{date_str}.html")
    html      = build_html_report(scenarios, holdings, date_str)
    with open(html_path, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"\n  📄 HTML 저장: {html_path}")

    if open_html:
        subprocess.Popen(["open", html_path])
        print(f"  🌐 브라우저에서 열기...")
    else:
        print(f"  브라우저에서 열기: open \"{html_path}\"")


# ══════════════════════════════════════════════════════════════════════════════
# 8. Monte Carlo VaR (5일, 95% 신뢰구간)
# ══════════════════════════════════════════════════════════════════════════════

def _fetch_returns_pykrx(tickers: list, lookback_days: int = 60) -> dict:
    """
    pykrx로 각 티커의 lookback_days 일간 일별 수익률 시계열 반환.
    반환: {ticker: [r1, r2, ...]} (float, 소수점)
    """
    import math
    from datetime import date, timedelta
    returns = {}
    try:
        import pykrx.stock as stock
        import io as _io, contextlib as _ctx
        end_d   = date.today()
        start_d = end_d - timedelta(days=lookback_days + 10)  # 공휴일 여유
        start_s = start_d.strftime("%Y%m%d")
        end_s   = end_d.strftime("%Y%m%d")
        for t in tickers:
            try:
                _buf = _io.StringIO()
                with _ctx.redirect_stdout(_buf), _ctx.redirect_stderr(_buf):
                    df = stock.get_market_ohlcv_by_date(start_s, end_s, t)
                if df is None or df.empty:
                    continue
                closes = df["종가"].dropna().tolist()
                rets = []
                for i in range(1, len(closes)):
                    if closes[i - 1] > 0:
                        r = (closes[i] - closes[i - 1]) / closes[i - 1]
                        if not math.isnan(r) and not math.isinf(r):
                            rets.append(r)
                if len(rets) >= 20:
                    returns[t] = rets[-lookback_days:]
            except Exception:
                continue
    except ImportError:
        pass
    return returns


def calc_var_monte_carlo(
    holdings:      list,
    prices:        dict | None = None,
    n_sim:         int   = 5000,
    horizon_days:  int   = 5,
    confidence:    float = 0.95,
    lookback_days: int   = 60,
) -> dict:
    """
    Monte Carlo 5일 VaR (95% 신뢰구간).

    Args:
        holdings:     holdings_config.json 의 holdings 리스트
        prices:       {ticker: {"price": int, ...}} (없으면 pykrx로 조회)
        n_sim:        시뮬레이션 횟수
        horizon_days: 예측 기간 (일)
        confidence:   신뢰 수준 (0.95 = 95%)

    Returns:
        {
          "var_krw":          float,  # 95%VaR 절대금액 (원)
          "var_pct":          float,  # 95%VaR 비율 (%)
          "cvar_krw":         float,  # CVaR (Expected Shortfall)
          "total_val":        int,
          "horizon_days":     int,
          "confidence":       float,
          "ticker_stats":     {ticker: {"mu": float, "sigma": float}},
          "n_sim":            int,
        }
    """
    import math, random
    from copy import deepcopy

    risk_holdings = [h for h in holdings if h.get("is_risk_asset", True)]
    tickers = [h.get("code", h.get("ticker", "")) for h in risk_holdings]
    tickers = [t for t in tickers if t]

    if not tickers:
        return {"var_krw": 0, "var_pct": 0, "cvar_krw": 0, "total_val": 0,
                "horizon_days": horizon_days, "confidence": confidence,
                "ticker_stats": {}, "n_sim": n_sim}

    # 현재가
    if prices is None:
        from pipeline.portfolio_simulator import _fetch_returns_pykrx  # self-import fallback
        prices = {}

    # 역사적 수익률 조회
    hist_rets = _fetch_returns_pykrx(tickers, lookback_days)

    # 종목별 mu/sigma 추정 (annualized → daily)
    import math as _math
    ticker_stats = {}
    for t in tickers:
        rets = hist_rets.get(t, [])
        if len(rets) < 10:
            # 데이터 부족 → 보수적 기본값 (일일 mu=0, sigma=1.5%)
            ticker_stats[t] = {"mu": 0.0, "sigma": 0.015, "n": 0}
        else:
            mu    = sum(rets) / len(rets)
            var_r = sum((r - mu) ** 2 for r in rets) / max(len(rets) - 1, 1)
            sigma = _math.sqrt(var_r)
            ticker_stats[t] = {"mu": mu, "sigma": sigma, "n": len(rets)}

    # 종목별 현재 평가금액
    h_by_code = {h.get("code", h.get("ticker", "")): h for h in risk_holdings}
    total_risk_val = 0
    weights        = {}   # {ticker: 평가금액}
    for t in tickers:
        h = h_by_code.get(t, {})
        qty = h.get("qty", 0)
        # 가격: prices 파라미터 → holdings avg_price 폴백
        p = None
        if isinstance(prices.get(t), dict):
            p = prices[t].get("price") or prices[t].get("close")
        elif isinstance(prices.get(t), (int, float)):
            p = prices[t]
        if p is None:
            p = h.get("avg_price", 0)
        val = qty * p if qty and p else h.get("total_invested", 0)
        weights[t] = val
        total_risk_val += val

    if total_risk_val <= 0:
        return {"var_krw": 0, "var_pct": 0, "cvar_krw": 0, "total_val": 0,
                "horizon_days": horizon_days, "confidence": confidence,
                "ticker_stats": ticker_stats, "n_sim": n_sim}

    # 총 포트폴리오 (안전자산 포함)
    total_all = sum(
        h.get("qty", 0) * h.get("avg_price", 0) or h.get("total_invested", 0)
        for h in holdings
    )
    if total_all <= 0:
        total_all = total_risk_val

    # Monte Carlo 시뮬레이션 (독립 정규분포, 상관관계 미반영 → 보수적)
    try:
        import numpy as np
        random_available = True
    except ImportError:
        random_available = False

    pnl_list = []
    if random_available:
        import numpy as np
        rng = np.random.default_rng(42)
        # 각 티커 mu/sigma를 horizon_days로 스케일
        mus    = np.array([ticker_stats[t]["mu"]    * horizon_days for t in tickers])
        sigmas = np.array([ticker_stats[t]["sigma"] * _math.sqrt(horizon_days) for t in tickers])
        vals   = np.array([weights[t] for t in tickers])
        # shape: (n_sim, n_tickers)
        z      = rng.standard_normal((n_sim, len(tickers)))
        r_sim  = mus + z * sigmas   # (n_sim, n_tickers)
        pnl    = np.dot(r_sim, vals)  # (n_sim,)
        pnl_list = pnl.tolist()
    else:
        # pure Python fallback (느림 — n_sim 축소)
        n_sim = min(n_sim, 1000)
        import random as rnd
        for _ in range(n_sim):
            port_pnl = 0.0
            for t in tickers:
                mu    = ticker_stats[t]["mu"]    * horizon_days
                sigma = ticker_stats[t]["sigma"] * _math.sqrt(horizon_days)
                z     = sum(rnd.gauss(0, 1) for _ in range(12)) / 12  # Box-Muller approx
                port_pnl += (mu + z * sigma) * weights[t]
            pnl_list.append(port_pnl)

    pnl_list.sort()
    # VaR: (1-confidence) 분위수에 해당하는 손실
    var_idx = int((1 - confidence) * len(pnl_list))
    var_idx = max(0, min(var_idx, len(pnl_list) - 1))
    var_pnl = pnl_list[var_idx]   # 음수 = 손실

    var_krw = -var_pnl            # 양수로 변환 (손실액)
    var_pct = var_krw / total_risk_val * 100

    # CVaR (Expected Shortfall): VaR 이하 손실의 평균
    tail = pnl_list[:max(1, var_idx)]
    cvar_pnl = sum(tail) / len(tail) if tail else var_pnl
    cvar_krw = -cvar_pnl

    return {
        "var_krw":      round(var_krw),
        "var_pct":      round(var_pct, 2),
        "cvar_krw":     round(cvar_krw),
        "total_val":    round(total_risk_val),
        "total_all":    round(total_all),
        "horizon_days": horizon_days,
        "confidence":   confidence,
        "ticker_stats": ticker_stats,
        "n_sim":        n_sim,
    }


# ══════════════════════════════════════════════════════════════════════════════
# 9. 스트레스 테스트 (KOSPI -10% / 환율 1,600원 / VIX 30)
# ══════════════════════════════════════════════════════════════════════════════

# 스트레스 시나리오 정의
# ETF 유형별 충격 계수 (negative = 손실)
STRESS_SCENARIOS = {
    "KOSPI_CRASH_10": {
        "name":        "KOSPI -10% 충격",
        "desc":        "국내 증시 10% 급락 시나리오 (2024.8 형태)",
        "tier_shocks": {
            "국내지수":  -0.10,
            "국내액티브": -0.12,
            "해외지수":  -0.04,  # 연동 효과 일부
            "해외테마":  -0.06,
        },
        "safe_asset_shock": 0.0,
    },
    "USD_KRW_1600": {
        "name":        "USD/KRW 1,600원 충격",
        "desc":        "원화 급격 약세 (현재 대비 +약 10% 이상 환율 상승)",
        "tier_shocks": {
            "국내지수":  -0.05,  # 수입물가 상승 → 내수 타격
            "국내액티브": -0.06,
            "해외지수":  +0.08,  # 달러자산 원화환산 이익
            "해외테마":  +0.07,
        },
        "safe_asset_shock": 0.0,
    },
    "VIX_30": {
        "name":        "VIX 30 공포 구간",
        "desc":        "극단적 공포 지수 30 진입 시나리오",
        "tier_shocks": {
            "국내지수":  -0.08,
            "국내액티브": -0.12,
            "해외지수":  -0.06,
            "해외테마":  -0.15,  # 테마·성장주 최대 타격
        },
        "safe_asset_shock": 0.0,
    },
    "COMBINED": {
        "name":        "복합 위기 시나리오",
        "desc":        "KOSPI -10% + VIX 30 + 환율 1,600원 동시 발생",
        "tier_shocks": {
            "국내지수":  -0.15,
            "국내액티브": -0.18,
            "해외지수":  +0.02,  # 달러 이익이 일부 상쇄
            "해외테마":  -0.10,
        },
        "safe_asset_shock": 0.0,
    },
}


def run_stress_test(holdings: list) -> dict:
    """
    4가지 스트레스 시나리오별 포트폴리오 충격 계산.

    Returns:
        {
          "scenarios": [
            {
              "key": str, "name": str, "desc": str,
              "total_pnl_krw": float,   # 손익 (원)
              "total_pnl_pct": float,   # 손익률 (%)
              "items": [
                {"code", "name", "tier", "shock_pct", "pnl_krw"}, ...
              ],
            }, ...
          ],
          "total_val": int,
        }
    """
    # 총 평가금액 계산
    total_val = 0
    for h in holdings:
        val = h.get("qty", 0) * h.get("avg_price", 0) if h.get("qty") else 0
        if val <= 0:
            val = h.get("total_invested", 0)
        total_val += val

    results = []
    for key, sc in STRESS_SCENARIOS.items():
        tier_shocks = sc["tier_shocks"]
        items       = []
        total_pnl   = 0

        for h in holdings:
            tier = h.get("tier", "국내지수")
            val  = h.get("qty", 0) * h.get("avg_price", 0) if h.get("qty") else 0
            if val <= 0:
                val = h.get("total_invested", 0)

            is_risk = h.get("is_risk_asset", True)
            if not is_risk:
                shock = sc.get("safe_asset_shock", 0.0)
            else:
                shock = tier_shocks.get(tier, -0.07)  # 기본 -7%

            pnl_krw = val * shock
            total_pnl += pnl_krw

            items.append({
                "code":      h.get("code", h.get("ticker", "")),
                "name":      h.get("name", ""),
                "tier":      tier,
                "shock_pct": shock * 100,
                "pnl_krw":   round(pnl_krw),
                "val":       round(val),
            })

        total_pnl_pct = total_pnl / total_val * 100 if total_val > 0 else 0
        results.append({
            "key":           key,
            "name":          sc["name"],
            "desc":          sc["desc"],
            "total_pnl_krw": round(total_pnl),
            "total_pnl_pct": round(total_pnl_pct, 2),
            "items":         items,
        })

    return {"scenarios": results, "total_val": total_val}


# ══════════════════════════════════════════════════════════════════════════════
# 10. VaR + 스트레스 테스트 HTML 리포트
# ══════════════════════════════════════════════════════════════════════════════

def build_var_stress_html(var_result: dict, stress_result: dict, date_str: str) -> str:
    """Monte Carlo VaR + 스트레스 테스트 결합 HTML 리포트."""
    import math as _math

    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")

    # VaR 섹션
    var_krw  = var_result.get("var_krw", 0)
    var_pct  = var_result.get("var_pct", 0)
    cvar_krw = var_result.get("cvar_krw", 0)
    total_v  = var_result.get("total_val", 0)
    n_sim    = var_result.get("n_sim", 0)
    horizon  = var_result.get("horizon_days", 5)
    conf     = var_result.get("confidence", 0.95)

    var_color = "#ef4444" if var_pct > 5 else "#f59e0b" if var_pct > 3 else "#22c55e"

    # 종목별 sigma 테이블
    ts = var_result.get("ticker_stats", {})
    stats_rows = ""
    for ticker, stat in ts.items():
        sigma_pct = stat.get("sigma", 0) * 100
        n_days    = stat.get("n", 0)
        col = "#ef4444" if sigma_pct > 2.5 else "#f59e0b" if sigma_pct > 1.5 else "#22c55e"
        stats_rows += (
            f'<tr style="border-bottom:1px solid #1e293b">'
            f'<td style="padding:8px">{ticker}</td>'
            f'<td style="padding:8px;text-align:right;color:{col}">'
            f'{sigma_pct:.2f}%</td>'
            f'<td style="padding:8px;text-align:right;color:#64748b">'
            f'{n_days}일</td>'
            f'</tr>'
        )

    # 스트레스 테스트 카드
    sc_cards = ""
    colors = {
        "KOSPI_CRASH_10": "#ef4444",
        "USD_KRW_1600":   "#8b5cf6",
        "VIX_30":         "#f97316",
        "COMBINED":       "#dc2626",
    }
    for sc in stress_result.get("scenarios", []):
        pnl_pct = sc["total_pnl_pct"]
        pnl_krw = sc["total_pnl_krw"]
        col     = colors.get(sc["key"], "#64748b")
        # 종목별 충격 행
        item_rows = "".join(
            f'<tr><td style="padding:4px 8px;font-size:0.78em;color:#94a3b8">{it["name"]}</td>'
            f'<td style="padding:4px 8px;text-align:right;font-size:0.78em;'
            f'color:{"#22c55e" if it["shock_pct"]>=0 else "#ef4444"}">'
            f'{it["shock_pct"]:+.1f}%</td>'
            f'<td style="padding:4px 8px;text-align:right;font-size:0.78em;'
            f'color:{"#22c55e" if it["pnl_krw"]>=0 else "#ef4444"}">'
            f'{"+" if it["pnl_krw"]>=0 else ""}₩{abs(it["pnl_krw"]):,}</td>'
            f'</tr>'
            for it in sc["items"]
        )
        sc_cards += f"""
        <div style="background:#1e293b;border-radius:10px;padding:14px;
                    border:1px solid {col}44;flex:1;min-width:220px">
          <div style="font-weight:700;color:{col};font-size:0.87em;margin-bottom:4px">
            {sc['name']}</div>
          <div style="font-size:0.74em;color:#64748b;margin-bottom:10px">{sc['desc']}</div>
          <div style="margin-bottom:10px">
            <span style="font-size:1.3em;font-weight:800;
                         color:{'#22c55e' if pnl_pct>=0 else '#ef4444'}">
              {'+' if pnl_pct>=0 else ''}{pnl_pct:.2f}%</span>
            <span style="font-size:0.78em;color:#64748b;margin-left:6px">
              {'+' if pnl_krw>=0 else ''}₩{abs(pnl_krw):,}</span>
          </div>
          <table style="width:100%;border-collapse:collapse">
            <thead><tr>
              <th style="font-size:0.68em;color:#475569;padding:4px 8px;text-align:left">종목</th>
              <th style="font-size:0.68em;color:#475569;padding:4px 8px;text-align:right">충격률</th>
              <th style="font-size:0.68em;color:#475569;padding:4px 8px;text-align:right">손익</th>
            </tr></thead>
            <tbody>{item_rows}</tbody>
          </table>
        </div>"""

    return f"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="UTF-8">
<title>📊 VaR · 스트레스 테스트 — {date_str}</title>
<style>
  * {{ box-sizing:border-box; margin:0; padding:0; }}
  body {{ font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;
          background:#0f172a; color:#e2e8f0; padding:20px;
          max-width:1000px; margin:0 auto; }}
  table {{ width:100%; border-collapse:collapse; }}
  th {{ font-size:0.72em; color:#64748b; padding:8px; border-bottom:1px solid #334155;
        text-align:left; }}
</style>
</head>
<body>
<div style="font-size:1.3em;font-weight:800;color:#f8fafc;margin-bottom:6px">
  📊 포트폴리오 리스크 — VaR · 스트레스 테스트
</div>
<div style="font-size:0.80em;color:#64748b;margin-bottom:22px">{now_str}</div>

<!-- Monte Carlo VaR -->
<div style="font-size:0.78em;font-weight:700;color:#64748b;letter-spacing:.08em;
            margin-bottom:12px">🎲 Monte Carlo VaR ({int(conf*100)}%, {horizon}일)</div>
<div style="display:flex;gap:12px;flex-wrap:wrap;margin-bottom:22px">
  <div style="background:#1e293b;border-radius:10px;padding:16px 20px;flex:1;min-width:160px">
    <div style="font-size:0.72em;color:#64748b">5일 VaR ({int(conf*100)}%)</div>
    <div style="font-size:1.4em;font-weight:800;color:{var_color}">₩{var_krw:,}</div>
    <div style="font-size:0.80em;color:{var_color};margin-top:2px">{var_pct:.2f}% 손실 위험</div>
  </div>
  <div style="background:#1e293b;border-radius:10px;padding:16px 20px;flex:1;min-width:160px">
    <div style="font-size:0.72em;color:#64748b">CVaR (Expected Shortfall)</div>
    <div style="font-size:1.4em;font-weight:800;color:#ef4444">₩{cvar_krw:,}</div>
    <div style="font-size:0.80em;color:#64748b;margin-top:2px">VaR 초과 시 기대 손실</div>
  </div>
  <div style="background:#1e293b;border-radius:10px;padding:16px 20px;flex:1;min-width:160px">
    <div style="font-size:0.72em;color:#64748b">위험자산 평가금액</div>
    <div style="font-size:1.2em;font-weight:700;color:#f1f5f9">₩{total_v:,}</div>
    <div style="font-size:0.78em;color:#475569;margin-top:2px">시뮬레이션 {n_sim:,}회</div>
  </div>
</div>

<!-- 종목별 변동성 -->
<div style="background:#1e293b;border-radius:10px;padding:14px 16px;margin-bottom:22px">
  <div style="font-size:0.72em;font-weight:700;color:#64748b;
              letter-spacing:.06em;margin-bottom:10px">📈 종목별 일일 변동성 (σ)</div>
  <table>
    <thead><tr>
      <th>티커</th>
      <th style="text-align:right">일일 σ</th>
      <th style="text-align:right">추정 기간</th>
    </tr></thead>
    <tbody>{stats_rows}</tbody>
  </table>
</div>

<!-- 스트레스 테스트 -->
<div style="font-size:0.78em;font-weight:700;color:#64748b;letter-spacing:.08em;
            margin-bottom:12px">⚡ 스트레스 테스트 — 4가지 위기 시나리오</div>
<div style="display:flex;flex-wrap:wrap;gap:12px;margin-bottom:20px">
  {sc_cards}
</div>

<div style="font-size:0.72em;color:#475569;border-top:1px solid #1e293b;
            padding-top:12px;margin-top:8px">
  Monte Carlo 시뮬레이션: 개별 종목 독립 정규분포 가정 (상관관계 미반영 → 보수적 추정).
  스트레스 충격은 ETF 유형(tier)별 추정 계수 적용. 실제 손실과 다를 수 있습니다.
</div>
</body>
</html>"""


def run_var_stress_pipeline(holdings=None, save_html: bool = True) -> dict:
    """
    Monte Carlo VaR + 스트레스 테스트 통합 실행 진입점.
    run_pipeline.py에서 호출하거나 단독 실행 가능.
    """
    if holdings is None:
        holdings = load_holdings()

    date_str = datetime.now().strftime("%Y-%m-%d")
    print("\n── VaR · 스트레스 테스트 ──────────────────────────")

    print("  [1/2] Monte Carlo VaR 계산 중...")
    var_result = calc_var_monte_carlo(holdings)
    print(f"       5일 VaR({int(var_result['confidence']*100)}%): "
          f"₩{var_result['var_krw']:,} ({var_result['var_pct']:.2f}%)")

    print("  [2/2] 스트레스 테스트 실행 중...")
    stress_result = run_stress_test(holdings)
    for sc in stress_result["scenarios"]:
        print(f"       {sc['name']}: {sc['total_pnl_pct']:+.2f}% "
              f"(₩{sc['total_pnl_krw']:,})")

    if save_html:
        html_path = os.path.join(DATA_DIR, f"var_stress_{date_str}.html")
        html = build_var_stress_html(var_result, stress_result, date_str)
        with open(html_path, "w", encoding="utf-8") as f:
            f.write(html)
        print(f"  📄 VaR·스트레스 리포트: {html_path}")
    else:
        html_path = None

    return {
        "var":    var_result,
        "stress": stress_result,
        "report": html_path,
    }


if __name__ == "__main__":
    main()
