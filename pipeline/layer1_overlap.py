"""
레이어 1 보조 모듈 — ETF 실제 중복도 분석
DC형 퇴직연금 ETF 투자 시스템

data/etf_constituents.json 기반으로 보유 ETF 간 구성종목 중복도를 계산합니다.
월 1회 update_etf_constituents.py 를 실행해 데이터를 갱신하세요.
"""

import json
import os
from collections import defaultdict

PIPELINE_DIR       = os.path.dirname(os.path.abspath(__file__))
CONSTITUENTS_PATH  = os.path.join(PIPELINE_DIR, "..", "data", "etf_constituents.json")


def load_constituents():
    if not os.path.exists(CONSTITUENTS_PATH):
        return {}
    with open(CONSTITUENTS_PATH, encoding="utf-8") as f:
        data = json.load(f)
    # _comment 등 메타 키 제거
    return {k: v for k, v in data.items() if not k.startswith("_")}


def calc_overlap(ticker_a, ticker_b, constituents):
    """두 ETF의 가중치 기반 중복도 계산 (Overlap Coefficient)"""
    a = constituents.get(ticker_a, {}).get("top_holdings", [])
    b = constituents.get(ticker_b, {}).get("top_holdings", [])

    names_a = {h["name"].lower(): h["weight"] for h in a}
    names_b = {h["name"].lower(): h["weight"] for h in b}

    common = set(names_a.keys()) & set(names_b.keys())
    if not common:
        return 0.0, []

    # 가중치 기반 중복 점수 = 공통 종목의 min(wA, wB) 합
    overlap_score = sum(min(names_a[n], names_b[n]) for n in common)
    common_names  = sorted(common, key=lambda n: -min(names_a[n], names_b[n]))

    return round(overlap_score, 1), [n.title() for n in common_names[:5]]


def analyze_portfolio_overlap(holdings):
    """
    보유 포트폴리오 전체 ETF 간 중복도 분석
    returns: {
        "pairs": [...],           # ETF 쌍별 중복도
        "top_stocks": [...],      # 포트폴리오 전체 비중 기준 상위 종목
        "concentration_risk": str,
        "updated": str,
    }
    """
    constituents = load_constituents()
    if not constituents:
        return _mock_overlap()

    # 분석 대상 ETF (현금·이율보증형 제외)
    etf_holdings = [h for h in holdings
                    if h.get("ticker") not in ("CASH", "CASH_GUARANTEED")
                    and h.get("ticker") in constituents]

    tickers = [h["ticker"] for h in etf_holdings]
    total_portfolio = sum(h["value"] for h in holdings)

    # ── 쌍별 중복도 ──────────────────────────────────────────────────────────
    pairs = []
    for i in range(len(tickers)):
        for j in range(i + 1, len(tickers)):
            ta, tb = tickers[i], tickers[j]
            score, common = calc_overlap(ta, tb, constituents)
            if score > 0:
                pairs.append({
                    "etf_a":  constituents[ta]["name"],
                    "etf_b":  constituents[tb]["name"],
                    "overlap": score,
                    "common_stocks": common,
                    "risk_level": "high" if score >= 10 else "medium" if score >= 5 else "low",
                })
    pairs.sort(key=lambda x: -x["overlap"])

    # ── 포트폴리오 전체 종목 집계 ─────────────────────────────────────────────
    stock_exposure = defaultdict(float)
    for h in etf_holdings:
        ticker   = h["ticker"]
        etf_wt   = h["value"] / total_portfolio  # 포트폴리오 내 ETF 비중
        top_list = constituents[ticker].get("top_holdings", [])
        # 상위 구성종목 비중 합 (보통 60~80% 커버)
        top_sum  = sum(s["weight"] for s in top_list) / 100
        for s in top_list:
            # 포트폴리오 내 실질 노출도 = ETF 비중 × ETF 내 종목 비중
            exposure = etf_wt * (s["weight"] / 100)
            stock_exposure[s["name"]] += round(exposure * 100, 2)

    top_stocks = sorted(
        [{"name": k, "portfolio_pct": round(v, 2)} for k, v in stock_exposure.items()],
        key=lambda x: -x["portfolio_pct"]
    )[:15]

    # ── 집중도 리스크 평가 ────────────────────────────────────────────────────
    high_overlap_pairs = [p for p in pairs if p["risk_level"] == "high"]
    top1_pct = top_stocks[0]["portfolio_pct"] if top_stocks else 0

    if len(high_overlap_pairs) >= 3 or top1_pct >= 10:
        concentration_risk = "🔴 높음 — 특정 종목 집중 위험, 분산 검토 필요"
    elif len(high_overlap_pairs) >= 1 or top1_pct >= 6:
        concentration_risk = "🟠 중간 — 일부 ETF 간 중복, 모니터링 권장"
    else:
        concentration_risk = "🟢 낮음 — ETF 간 중복도 양호"

    # 공통 종목 전체 요약
    all_common = set()
    for p in pairs:
        all_common.update(p["common_stocks"])

    # 데이터 기준일
    updated = ""
    try:
        with open(CONSTITUENTS_PATH, encoding="utf-8") as f:
            meta = json.load(f)
        updated = meta.get("_updated", "")
    except Exception:
        pass

    return {
        "pairs":              pairs,
        "top_stocks":         top_stocks,
        "top_overlap_pct":    pairs[0]["overlap"] if pairs else 0,
        "top_overlap_pair":   f"{pairs[0]['etf_a']} ↔ {pairs[0]['etf_b']}" if pairs else "",
        "top_names":          list(all_common)[:8],
        "concentration_risk": concentration_risk,
        "high_overlap_count": len(high_overlap_pairs),
        "note":               f"상위 중복 종목: {', '.join(n for n in list(all_common)[:5])}",
        "updated":            updated,
    }


def _mock_overlap():
    """etf_constituents.json 없을 때 폴백"""
    return {
        "pairs": [],
        "top_stocks": [],
        "top_overlap_pct": 0,
        "top_overlap_pair": "",
        "top_names": [],
        "concentration_risk": "⚠️ 데이터 없음 — update_etf_constituents.py 실행 필요",
        "high_overlap_count": 0,
        "note": "etf_constituents.json 없음",
        "updated": "",
    }


def print_overlap_report(overlap):
    """중복도 분석 결과 터미널 출력"""
    print(f"\n  ── ETF 중복도 분석 ({'기준: ' + overlap['updated'] if overlap['updated'] else '데이터 없음'})")
    print(f"  집중 리스크: {overlap['concentration_risk']}")

    if overlap.get("pairs"):
        print(f"\n  ETF 쌍별 중복도 (상위 5):")
        for p in overlap["pairs"][:5]:
            risk_icon = {"high": "🔴", "medium": "🟠", "low": "🟢"}.get(p["risk_level"], "")
            print(f"  {risk_icon} {p['etf_a'][:20]:<20} ↔ {p['etf_b'][:20]:<20}  {p['overlap']:5.1f}%p")
            if p["common_stocks"]:
                print(f"     공통: {', '.join(p['common_stocks'])}")

    if overlap.get("top_stocks"):
        print(f"\n  포트폴리오 실질 노출 상위 종목:")
        for s in overlap["top_stocks"][:8]:
            bar = "█" * int(s["portfolio_pct"] / 0.5)
            print(f"  {s['name']:<25} {s['portfolio_pct']:5.2f}%  {bar}")


# ── 단독 실행 ─────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    import sys
    sys.path.insert(0, PIPELINE_DIR)

    # holdings_config.json 로드
    config_path = os.path.join(PIPELINE_DIR, "..", "data", "holdings_config.json")
    with open(config_path, encoding="utf-8") as f:
        cfg = json.load(f)

    overlap = analyze_portfolio_overlap(cfg["holdings"])
    print_overlap_report(overlap)
