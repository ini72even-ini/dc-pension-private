"""
레이어 6 — 포트폴리오 히스토리 추적
DC형 퇴직연금 ETF 투자 시스템

파이프라인 실행마다 포트폴리오 스냅샷을 누적 저장하고,
전일 대비 변화량을 계산하여 알림 메시지에 활용.

저장 파일: data/history.json
"""

import json
import os
import glob
from datetime import datetime, date


# ── 히스토리 로드/저장 ────────────────────────────────────────────────────
def load_history(data_dir):
    path = os.path.join(data_dir, "history.json")
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def save_history(history, data_dir):
    path = os.path.join(data_dir, "history.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(history, f, ensure_ascii=False, indent=2)
    return path


# ── 스냅샷 생성 ──────────────────────────────────────────────────────────
def build_snapshot(summary, committee, quant):
    """현재 파이프라인 결과를 스냅샷 딕셔너리로 변환"""
    lead   = committee.get("lead_decision", {})
    v      = quant["validation"]
    dc     = summary["dc_constraint"]

    total_val  = summary["total_value"]
    total_prof = summary["total_profit"]
    total_cost = total_val - total_prof
    profit_pct = round(total_prof / total_cost * 100, 2) if total_cost > 0 else 0

    # 종목별 비중 스냅샷 (summary JSON 필드명에 맞게 처리)
    holdings = []
    for h in summary.get("holdings", []):
        holdings.append({
            "code":       h.get("ticker", h.get("code", "")),
            "name":       h.get("name", ""),
            "value":      h.get("value", h.get("current_value", 0)),
            "weight_pct": h.get("weight", h.get("weight_pct", 0)),
            "profit_pct": h.get("profit_rate", h.get("profit_pct", 0)),
        })

    orders = [o for o in quant.get("orders", []) if o["action"] != "유지"]

    return {
        "timestamp":          datetime.now().strftime("%Y-%m-%d %H:%M"),
        "date":               date.today().isoformat(),
        "total_value":        total_val,
        "total_profit":       total_prof,
        "profit_pct":         profit_pct,
        "risk_asset_ratio":   dc["current_risk_pct"],
        "safe_asset_ratio":   round(100 - dc["current_risk_pct"], 2),
        "headroom_pct":       dc["headroom_pct"],
        "macro_regime":       summary.get("macro", {}).get("regime", ""),
        "dff":                summary.get("macro", {}).get("dff", None),
        "usd_krw":            summary.get("macro", {}).get("usd_krw", None),
        "rebalancing_direction": lead.get("rebalancing_direction", ""),
        "target_risk_ratio":  lead.get("target_risk_ratio", None),
        "after_risk_pct":     v["after_risk_pct"],
        "order_count":        len(orders),
        "sell_amount":        sum(o["trade_value"] for o in orders if o["action"] == "매도"),
        "buy_amount":         sum(o["trade_value"] for o in orders if o["action"] == "매수"),
        "holdings":           holdings,
    }


# ── 전일 대비 계산 ────────────────────────────────────────────────────────
def calc_delta(current, previous):
    """현재 스냅샷과 직전 스냅샷의 차이를 계산"""
    if previous is None:
        return None

    val_change    = current["total_value"]      - previous["total_value"]
    profit_change = current["profit_pct"]        - previous["profit_pct"]
    risk_change   = current["risk_asset_ratio"]  - previous["risk_asset_ratio"]

    # 보유 종목별 비중 변화
    prev_weights = {h["code"]: h["weight_pct"] for h in previous.get("holdings", [])}
    holding_deltas = []
    for h in current.get("holdings", []):
        prev_w = prev_weights.get(h["code"], 0)
        diff   = round(h["weight_pct"] - prev_w, 2)
        if abs(diff) >= 0.1:
            holding_deltas.append({
                "name":   h["name"],
                "before": prev_w,
                "after":  h["weight_pct"],
                "change": diff,
            })

    # 날짜 차이
    try:
        d1 = datetime.strptime(current["date"], "%Y-%m-%d").date()
        d2 = datetime.strptime(previous["date"], "%Y-%m-%d").date()
        days_gap = (d1 - d2).days
    except Exception:
        days_gap = 1

    return {
        "compared_to":     previous["timestamp"],
        "days_gap":        days_gap,
        "value_change":    val_change,
        "profit_pct_change": round(profit_change, 2),
        "risk_change":     round(risk_change, 2),
        "holding_deltas":  sorted(holding_deltas, key=lambda x: abs(x["change"]), reverse=True),
    }


# ── 메인 ─────────────────────────────────────────────────────────────────
def run(summary, committee, quant, output_dir="."):
    print(f"\n  레이어 6 — 포트폴리오 히스토리 기록")
    print(f"  {'─'*50}")

    history  = load_history(output_dir)
    snapshot = build_snapshot(summary, committee, quant)

    # 직전 스냅샷 (오늘 것이 이미 있으면 덮어쓰기, 없으면 마지막 항목과 비교)
    previous = None
    if history:
        last = history[-1]
        if last["date"] == snapshot["date"]:
            # 오늘 이미 저장된 게 있으면 비교 후 덮어쓰기
            if len(history) >= 2:
                previous = history[-2]
            history[-1] = snapshot
        else:
            previous = last
            history.append(snapshot)
    else:
        history.append(snapshot)

    delta = calc_delta(snapshot, previous)
    path  = save_history(history, output_dir)

    total_records = len(history)
    print(f"  ✅ 스냅샷 저장 완료 (누적 {total_records}회)")

    if delta:
        val_sign  = "+" if delta["value_change"] >= 0 else ""
        pct_sign  = "+" if delta["profit_pct_change"] >= 0 else ""
        risk_sign = "+" if delta["risk_change"] >= 0 else ""
        gap_label = f"{delta['days_gap']}일 전" if delta["days_gap"] > 1 else "전일"
        print(f"  ┌─ {gap_label} 대비 변화 ─────────────────────────────┐")
        print(f"  │  평가액   {val_sign}{delta['value_change']:>15,.0f}원          │")
        print(f"  │  수익률   {pct_sign}{delta['profit_pct_change']:.2f}%p                           │")
        print(f"  │  위험자산  {risk_sign}{delta['risk_change']:.2f}%p                           │")
        print(f"  └──────────────────────────────────────────────┘")
    else:
        print(f"  ℹ️  첫 번째 기록 — 내일부터 전일 대비 표시")

    return snapshot, delta


# ── 단독 실행 ─────────────────────────────────────────────────────────────
if __name__ == "__main__":
    import sys

    script_dir = os.path.dirname(os.path.abspath(__file__))
    data_dir   = os.path.join(script_dir, "..", "data")

    def latest(pattern):
        files = sorted(glob.glob(os.path.join(data_dir, pattern)), reverse=True)
        if not files:
            return None
        with open(files[0], encoding="utf-8") as f:
            return json.load(f)

    summary   = latest("summary_*.json")
    committee = latest("committee_*.json")
    quant     = latest("rebalancing_*.json")

    if not all([summary, committee, quant]):
        print("❌ data/ 폴더에 JSON 파일이 없습니다.")
        sys.exit(1)

    snapshot, delta = run(summary, committee, quant, output_dir=data_dir)

    # 히스토리 요약 출력
    history = load_history(data_dir)
    print(f"\n  📊 히스토리 요약 ({len(history)}개 기록)")
    print(f"  {'날짜':<12} {'평가액':>14} {'수익률':>8} {'위험자산':>8}")
    print(f"  {'─'*46}")
    for h in history[-10:]:  # 최근 10개
        print(f"  {h['date']:<12} {h['total_value']:>14,.0f} {h['profit_pct']:>7.1f}% {h['risk_asset_ratio']:>7.1f}%")
