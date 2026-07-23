"""
보유 포트폴리오 정기 점검 엔진 — DC형 퇴직연금 ETF 투자 시스템
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

보유 위험자산 ETF 전체에 5팩터 스코어링 적용 + 매도 신호 판단
→ portfolio_tracker.json 이력 업데이트
→ 일일 리포트(daily_report.py)에서 import하여 사용

매도 신호 기준:
  HOLD        : score >= 55
  MONITOR     : 48 <= score < 55   (주의 관찰)
  SELL_WATCH  : 45 <= score < 48   (매도 검토 시작)
  SELL        : score < 45, 4주 연속  (매도 강력 권고)

실행:
  python portfolio_review.py           # 실제 채점
  python portfolio_review.py --mock    # pykrx 없이 테스트
"""

import json
import os
import sys
from datetime import date, datetime, timedelta

PIPELINE_DIR   = os.path.dirname(os.path.abspath(__file__))
DATA_DIR       = os.path.join(PIPELINE_DIR, "..", "data")
HOLDINGS_PATH  = os.path.join(DATA_DIR, "holdings_config.json")
TRACKER_PATH   = os.path.join(DATA_DIR, "portfolio_tracker.json")
CONSTITUENTS_PATH = os.path.join(DATA_DIR, "etf_constituents.json")
sys.path.insert(0, PIPELINE_DIR)

# ── 신호 임계값 ────────────────────────────────────────────────────────────
SIGNAL_THRESHOLDS = {
    "hold":       55,
    "monitor":    48,
    "sell_watch": 45,
    "sell_consecutive_weeks": 4,
}

# ── 보유 ETF 메타 (ETF_UNIVERSE에 없는 종목 보완) ─────────────────────────
# etf_screener.py ETF_UNIVERSE에 있으면 자동으로 매핑, 없으면 여기서 정의
HOLDING_META = {
    "442580": {
        "ticker": "442580", "name": "PLUS 글로벌HBM반도체",
        "tier": "국내주식", "domestic_sector": "반도체/IT",
        "top_holdings": [
            {"name": "SK하이닉스", "weight": 25.0}, {"name": "삼성전자", "weight": 20.0},
            {"name": "마이크론", "weight": 10.0}, {"name": "엔비디아", "weight": 8.0},
        ],
    },
    "487240": {
        "ticker": "487240", "name": "KODEX AI전력핵심설비",
        "tier": "국내주식", "domestic_sector": "에너지/인프라",
        "top_holdings": [
            {"name": "HD현대일렉트릭", "weight": 20.0}, {"name": "효성중공업", "weight": 15.0},
            {"name": "LS일렉트릭", "weight": 12.0}, {"name": "현대일렉트릭", "weight": 8.0},
        ],
    },
    "445290": {
        "ticker": "445290", "name": "KODEX 로봇액티브",
        "tier": "국내주식", "domestic_sector": "AI/로봇",
        "top_holdings": [
            {"name": "레인보우로보틱스", "weight": 15.0}, {"name": "두산로보틱스", "weight": 12.0},
            {"name": "에스피지", "weight": 8.0},
        ],
    },
    "461450": {
        "ticker": "461450", "name": "KODEX 코스닥글로벌",
        "tier": "국내지수", "domestic_sector": "코스닥/중소형",
        "top_holdings": [
            {"name": "에코프로비엠", "weight": 7.2}, {"name": "셀트리온", "weight": 6.1},
            {"name": "HLB", "weight": 4.9}, {"name": "포스코DX", "weight": 4.3},
        ],
    },
    "360750": {
        "ticker": "360750", "name": "TIGER 미국S&P500",
        "tier": "해외지수", "region": "미국S&P500",
        "yfinance_proxy": "SPY",
        "top_holdings": [
            {"name": "Apple", "weight": 7.0}, {"name": "NVIDIA", "weight": 6.5},
            {"name": "Microsoft", "weight": 6.0}, {"name": "Amazon", "weight": 3.5},
        ],
    },
    "485540": {
        "ticker": "485540", "name": "KODEX AI테크TOP10",
        "tier": "해외테마", "theme": "AI/빅테크",
        "yfinance_proxy": "QQQ",
        "top_holdings": [
            {"name": "NVIDIA", "weight": 15.0}, {"name": "Microsoft", "weight": 12.0},
            {"name": "Apple", "weight": 10.0}, {"name": "Alphabet", "weight": 8.0},
        ],
    },
}


# ══════════════════════════════════════════════════════════════════════════════
# 점검 실행
# ══════════════════════════════════════════════════════════════════════════════

def run_portfolio_review(mock: bool = False) -> dict:
    """
    보유 위험자산 전체 5팩터 스코어링.
    반환:
      {
        "date": "2026-07-01",
        "holdings": [ {...scored holding...}, ... ],
        "alerts": [ "⚠️ 485540 매도 신호 4주 연속" ],
        "risk_pct": 69.7,
      }
    """
    from etf_screener import (
        fetch_momentum_data, calc_momentum_scores,
        fetch_supply_demand_data, calc_supply_scores,
        fetch_fundamental_data, score_etf,
        PYKRX_OK, KRX_AUTH_OK, NEUTRAL_RATIO, SCORE_WEIGHTS,
    )

    today_str = date.today().isoformat()

    # ── 보유 종목 로드 ─────────────────────────────────────────────────────
    with open(HOLDINGS_PATH, encoding="utf-8") as f:
        cfg = json.load(f)

    risk_holdings = [h for h in cfg["holdings"] if h.get("class") == "risk"]
    total_val = sum(h["value"] for h in cfg["holdings"])
    risk_val  = sum(h["value"] for h in risk_holdings)
    risk_pct  = risk_val / total_val * 100 if total_val else 0.0

    # ── ETF 메타 구성 ──────────────────────────────────────────────────────
    # ETF_UNIVERSE에서 매핑 가능하면 우선 사용
    try:
        from etf_screener import ETF_UNIVERSE
        universe_map = {e["ticker"]: e for e in ETF_UNIVERSE}
    except Exception:
        universe_map = {}

    etf_list = []
    for h in risk_holdings:
        tk = h["ticker"]
        if tk in universe_map:
            meta = dict(universe_map[tk])
        elif tk in HOLDING_META:
            meta = dict(HOLDING_META[tk])
        else:
            meta = {"ticker": tk, "name": h["name"], "tier": "국내주식",
                    "top_holdings": []}
        # 보유 수량·금액 정보 병합
        meta["value"]     = h.get("value", 0)
        meta["qty"]       = h.get("qty", 0)
        meta["avg_price"] = h.get("avg_price")
        meta["cost"]      = h.get("cost", 0)
        meta["profit"]    = h.get("profit", 0)
        meta["profit_pct"]= (h["profit"] / h["cost"] * 100) if h.get("cost") else 0.0
        etf_list.append(meta)

    tickers  = [e["ticker"] for e in etf_list]
    tier_map = {e["ticker"]: e.get("tier", "국내주식") for e in etf_list}

    # ── 구성종목 로드 ──────────────────────────────────────────────────────
    constituents = {}
    if os.path.exists(CONSTITUENTS_PATH):
        with open(CONSTITUENTS_PATH, encoding="utf-8") as f:
            raw = json.load(f)
        constituents = {k: v for k, v in raw.items() if not k.startswith("_")}

    # ── 팩터 수집 ──────────────────────────────────────────────────────────
    print("  [포트폴리오 점검] 모멘텀 수집 중...")
    if mock:
        import random
        mom_raw = {t: {"ret_3m": random.uniform(-0.05, 0.15),
                       "ret_6m": random.uniform(-0.1, 0.2),
                       "ret_12_1m": random.uniform(-0.1, 0.3), "ok": True}
                   for t in tickers}
    else:
        mom_raw = fetch_momentum_data(tickers)

    mom_scores = calc_momentum_scores(mom_raw, tier_map=tier_map)

    supply_scores = {}
    if not mock and PYKRX_OK:
        try:
            supply_raw    = fetch_supply_demand_data(tickers, momentum_data=mom_raw)
            supply_scores = calc_supply_scores(supply_raw, tier_map=tier_map)
            print(f"  [포트폴리오 점검] 수급 LIVE: {sum(1 for v in supply_raw.values() if v.get('ok'))}/{len(tickers)}")
        except Exception as e:
            print(f"  [포트폴리오 점검] 수급 실패: {e}")
    elif mock:
        import random
        supply_scores = {t: round(random.uniform(8, 18), 1) for t in tickers}

    fundamental_scores = {}
    if not mock:
        try:
            fundamental_scores = fetch_fundamental_data(etf_list, constituents)
        except Exception as e:
            print(f"  [포트폴리오 점검] 펀더멘탈 실패: {e}")
    elif mock:
        import random
        for e in etf_list:
            tk  = e["ticker"]
            tier = e.get("tier", "국내주식")
            w   = SCORE_WEIGHTS.get(tier, SCORE_WEIGHTS["국내주식"])
            fundamental_scores[tk] = round(random.uniform(w["fundamental"] * 0.4,
                                                           w["fundamental"] * 0.9), 1)

    macro_scores = {}
    try:
        from macro_data import get_macro_scores as _get_macro
        macro_scores = _get_macro(etf_list, SCORE_WEIGHTS)
    except Exception:
        pass

    sentiment_scores = {}
    try:
        from news_sentiment import get_sentiment_scores as _get_sentiment
        sentiment_scores = _get_sentiment(etf_list, SCORE_WEIGHTS)
    except Exception:
        pass

    # ── 통합 스코어링 ──────────────────────────────────────────────────────
    held_tickers = set(tickers)
    scored = []
    for etf in etf_list:
        tk   = etf["ticker"]
        tier = etf.get("tier", "국내주식")
        mom_neutral = round(
            SCORE_WEIGHTS.get(tier, SCORE_WEIGHTS["국내주식"])["momentum"] * NEUTRAL_RATIO, 2
        )
        sc = score_etf(
            etf, mom_scores.get(tk, mom_neutral), 0.0, held_tickers,
            supply_score      = supply_scores.get(tk),
            fundamental_score = fundamental_scores.get(tk),
            macro_score       = macro_scores.get(tk),
            sentiment_score   = sentiment_scores.get(tk),
        )
        # 안전 출력: total이 NaN이면 숫자 대신 'nan' 문자열 출력
        import math as _math
        def _sfmt(v): return "—" if v is None or (isinstance(v, float) and _math.isnan(v)) else f"{v:.1f}"
        f = sc["factors"]
        print(f"  [{tk}] 총점={_sfmt(sc['total'])}  "
              f"모멘텀={_sfmt(f['momentum'])}  수급={_sfmt(f['supply'])}  "
              f"매크로={_sfmt(f['macro'])}  펀더멘탈={_sfmt(f['fundamental'])}  "
              f"감성={_sfmt(f['sentiment'])}")
        mom_d = mom_raw.get(tk, {})
        scored.append({
            "ticker":     tk,
            "name":       etf["name"],
            "tier":       etf.get("tier", "국내주식"),
            "value":      etf.get("value", 0),
            "qty":        etf.get("qty", 0),
            "avg_price":  etf.get("avg_price"),
            "profit":     etf.get("profit", 0),
            "profit_pct": etf.get("profit_pct", 0.0),
            "score":      sc["total"],
            "factors":    sc["factors"],
            "live_flags": sc["live_flags"],
            "mom_ret_3m":    mom_d.get("ret_3m",    0) * 100,
            "mom_ret_6m":    mom_d.get("ret_6m",    0) * 100,
            "mom_ret_12_1m": mom_d.get("ret_12_1m", 0) * 100,
        })

    # ── 트래커 업데이트 + 신호 판단 ───────────────────────────────────────
    alerts = _update_tracker(scored, today_str)

    # 트래커에서 신호 반영
    tracker = _load_tracker()
    for item in scored:
        tk = item["ticker"]
        item["signal"] = tracker["holdings"].get(tk, {}).get("signal", "UNSCORED")
        item["consecutive_low_score_weeks"] = \
            tracker["holdings"].get(tk, {}).get("consecutive_low_score_weeks", 0)

    scored.sort(key=lambda x: x["score"])  # 낮은 순 먼저 (주의 필요한 것 우선)

    return {
        "date":     today_str,
        "holdings": scored,
        "alerts":   alerts,
        "risk_pct": round(risk_pct, 1),
        "total_val": total_val,
        "risk_val":  risk_val,
    }


# ══════════════════════════════════════════════════════════════════════════════
# 트래커 관리
# ══════════════════════════════════════════════════════════════════════════════

def _load_tracker() -> dict:
    if not os.path.exists(TRACKER_PATH):
        return {"_meta": {}, "holdings": {}}
    with open(TRACKER_PATH, encoding="utf-8") as f:
        return json.load(f)


def _update_tracker(scored: list, today_str: str) -> list:
    """
    scored 결과를 portfolio_tracker.json에 기록.
    신호 판단 후 alerts 반환.
    """
    tracker = _load_tracker()
    alerts  = []
    thr     = SIGNAL_THRESHOLDS

    for item in scored:
        tk    = item["ticker"]
        score = item["score"]

        if tk not in tracker["holdings"]:
            tracker["holdings"][tk] = {
                "name": item["name"],
                "tier": item["tier"],
                "class": "risk",
                "score_history": [],
                "consecutive_low_score_weeks": 0,
                "signal": "UNSCORED",
                "last_signal_change": None,
                "sell_watch_started": None,
            }

        rec = tracker["holdings"][tk]

        # 이미 오늘 기록이 있으면 덮어쓰기 (당일 재실행 시 카운터 중복 방지용 플래그)
        hist = rec["score_history"]
        is_same_day = hist and hist[-1]["date"] == today_str
        if is_same_day:
            hist[-1]["score"] = score
        else:
            hist.append({"date": today_str, "score": score})
        # 최근 52주(52개) 이력만 보존
        rec["score_history"] = hist[-52:]

        # ── 연속 저점수 주차 계산 (주 1회 기준) ──────────────────────────
        # score < sell_watch 임계값이면 카운트 증가, 아니면 리셋
        # is_same_day=True이면 당일 재실행 → 카운터 중복 증가 방지
        prev_signal = rec["signal"]
        if score < thr["sell_watch"]:
            # 당일 재실행이 아니고, 마지막 기록이 새 주(7일+)일 때만 증가
            if not is_same_day and _is_new_week(hist, today_str):
                rec["consecutive_low_score_weeks"] += 1
            if rec["sell_watch_started"] is None:
                rec["sell_watch_started"] = today_str
        else:
            rec["consecutive_low_score_weeks"] = 0
            rec["sell_watch_started"] = None

        # ── 신호 판단 ─────────────────────────────────────────────────────
        if score >= thr["hold"]:
            new_signal = "HOLD"
        elif score >= thr["monitor"]:
            new_signal = "MONITOR"
        elif score >= thr["sell_watch"]:
            new_signal = "SELL_WATCH"
        else:
            weeks = rec["consecutive_low_score_weeks"]
            new_signal = "SELL" if weeks >= thr["sell_consecutive_weeks"] else "SELL_WATCH"

        if new_signal != prev_signal:
            rec["last_signal_change"] = today_str

        rec["signal"] = new_signal
        rec["name"]   = item["name"]
        rec["tier"]   = item["tier"]

        # ── 알림 생성 ──────────────────────────────────────────────────────
        if new_signal == "SELL":
            weeks = rec["consecutive_low_score_weeks"]
            alerts.append(
                f"🔴 {item['name']}({tk}) SELL 신호 — 점수 {score:.1f}점 {weeks}주 연속 45점 미만"
            )
        elif new_signal == "SELL_WATCH" and prev_signal not in ("SELL_WATCH", "SELL"):
            if score >= thr["sell_watch"]:
                range_desc = "45~47점대"
            else:
                weeks = rec["consecutive_low_score_weeks"]
                range_desc = f"45점 미만 — {weeks}주차 경과"
            alerts.append(
                f"⚠️  {item['name']}({tk}) 매도 검토 진입 — 점수 {score:.1f}점 ({range_desc})"
            )
        elif new_signal == "MONITOR" and prev_signal == "HOLD":
            alerts.append(
                f"📉 {item['name']}({tk}) 모니터링 전환 — 점수 {score:.1f}점 (48~55점대)"
            )

    tracker["_meta"]["last_updated"] = today_str
    with open(TRACKER_PATH, "w", encoding="utf-8") as f:
        json.dump(tracker, f, ensure_ascii=False, indent=2)

    return alerts


def _is_new_week(score_history: list, today_str: str) -> bool:
    """이전 기록이 7일 이상 전이면 True (새 주)"""
    if len(score_history) < 2:
        return True
    prev_date_str = score_history[-2]["date"]
    prev_date = datetime.strptime(prev_date_str, "%Y-%m-%d").date()
    today     = datetime.strptime(today_str,     "%Y-%m-%d").date()
    return (today - prev_date).days >= 7


# ══════════════════════════════════════════════════════════════════════════════
# 단독 실행
# ══════════════════════════════════════════════════════════════════════════════

def _signal_emoji(sig: str) -> str:
    return {"HOLD": "✅", "MONITOR": "⚠️ ", "SELL_WATCH": "🔶", "SELL": "🔴",
            "UNSCORED": "⬜"}.get(sig, "⬜")


if __name__ == "__main__":
    mock = "--mock" in sys.argv

    print("\n" + "═"*60)
    print("  보유 포트폴리오 정기 점검")
    print("═"*60)

    result = run_portfolio_review(mock=mock)

    print(f"\n  기준일: {result['date']}")
    print(f"  위험자산 비중: {result['risk_pct']:.1f}%")
    print(f"\n  {'티커':<8} {'종목명':<22} {'점수':>6}  {'신호':<12} {'수익률':>8}  {'팩터요약'}")
    print("  " + "─"*80)

    for h in sorted(result["holdings"], key=lambda x: -x["score"]):
        sig = h.get("signal", "UNSCORED")
        emoji = _signal_emoji(sig)
        f = h["factors"]
        factor_str = (f"M{f['momentum']:.0f} S{f['supply']:.0f} "
                      f"F{f['fundamental']:.0f} Ma{f['macro']:.0f} Se{f['sentiment']:.0f}")
        ret_str = f"{h['profit_pct']:+.1f}%" if h.get("profit_pct") is not None else "—"
        print(f"  {h['ticker']:<8} {h['name']:<22} {h['score']:>6.1f}  "
              f"{emoji} {sig:<10} {ret_str:>8}  {factor_str}")

    if result["alerts"]:
        print("\n  ── 알림 ──────────────────────────────────────────")
        for a in result["alerts"]:
            print(f"  {a}")

    print("\n  ✅ 트래커 업데이트 완료: data/portfolio_tracker.json\n")
