"""
레이어 3 — 퀀트 엔진 (비중 최적화 + 리밸런싱 주문서)
DC형 퇴직연금 ETF 투자 시스템

실행 방법:
  python layer3_quant.py          # 최신 committee + summary JSON 자동 사용
  python layer3_quant.py --mock   # 모의 데이터 테스트

출력:
  data/rebalancing_YYYYMMDD_HHMM.json  — 퀀트 계산 결과
  data/order_sheet_YYYYMMDD_HHMM.txt   — 사람이 읽는 주문서

【개선 2026-06-30】Single Source of Truth 확립
  - HOLDINGS_BASE 하드코딩 완전 제거
  - 포트폴리오 정보는 data/holdings_config.json 하나에서만 로드
  - 포트폴리오 변경 시 holdings_config.json만 수정하면 전체 파이프라인 반영
"""

import json
import os
import sys
import glob
from datetime import datetime

# 즉시 매매 불가능한 자산 티커 목록 (원리금보장형, 현금성)
_NON_TRADEABLE = {"CASH_GUARANTEED", "CASH"}


def load_holdings(config_path: str) -> list:
    """
    data/holdings_config.json에서 보유 종목을 로드한다.
    SSOT(Single Source of Truth) — 이 파일 하나가 전체 파이프라인의 포트폴리오 기준.
    """
    if not os.path.exists(config_path):
        raise FileNotFoundError(
            f"holdings_config.json을 찾을 수 없습니다: {config_path}\n"
            "update_portfolio.py를 먼저 실행하거나 파일 경로를 확인하세요."
        )

    with open(config_path, encoding="utf-8") as f:
        config = json.load(f)

    holdings = []
    for h in config.get("holdings", []):
        ticker = h["ticker"]
        # 즉시 매매 불가 자산 판별 (현금·원리금보장형)
        tradeable = ticker not in _NON_TRADEABLE
        holdings.append({
            "ticker":    ticker,
            "name":      h["name"],
            "class":     h["class"],
            "tradeable": tradeable,
            "qty":       h.get("qty"),
            "avg_price": h.get("avg_price"),
            "value":     h.get("value", 0),
        })

    print(f"  [SSOT] holdings_config.json 로드 완료 — {len(holdings)}종목 "
          f"(기준일: {config.get('_updated', '?')})")
    return holdings


# ── 1. 현재가 반영 ────────────────────────────────────────────────────────
def update_prices_from_summary(holdings, summary):
    """summary JSON의 실시간 가격으로 보유 수량 × 현재가 = 평가액 갱신"""
    price_map = {}
    for h in summary.get("holdings", []):
        if h.get("price"):
            price_map[h["ticker"]] = h["price"]

    for h in holdings:
        if h["ticker"] in price_map and h["qty"]:
            h["current_price"] = price_map[h["ticker"]]
            h["current_value"] = h["qty"] * h["current_price"]
        else:
            h["current_price"] = h.get("avg_price")
            h["current_value"] = h["value"]
    return holdings


# ── 2. 목표 비중 결정 ────────────────────────────────────────────────────
def determine_target_weights(holdings, constraints, total_value):
    """
    위원회 제약 조건을 바탕으로 각 ETF의 목표 비중과 목표 금액 결정.
    - 원리금보장형은 고정 (즉시 해지 불가)
    - 목표 위험자산: constraints['max_risk_ratio']%
    - 목표 안전자산: constraints['min_safe_ratio']%
    """
    max_risk  = constraints.get("max_risk_ratio", 65.0)
    min_safe  = constraints.get("min_safe_ratio", 35.0)
    max_single = constraints.get("max_weight_per_etf", 20.0)
    sector_caps = constraints.get("sector_caps", {})
    ai_cap = sector_caps.get("AI·반도체", 35.0)

    # 고정 자산 금액 (이율보장형 + 현금)
    fixed_value = sum(h["current_value"] for h in holdings if not h["tradeable"])
    tradeable   = [h for h in holdings if h["tradeable"]]

    # 목표 총액 기준 각 자산 한도
    target_risk_value = total_value * max_risk / 100
    target_safe_value = total_value * min_safe / 100

    # 안전자산 목표 (고정 제외 후 채권혼합으로 조정)
    safe_tradeable_target = target_safe_value - fixed_value

    # AI·반도체 계열 티커
    AI_SEMI_TICKERS = {"442580", "487240", "485540"}

    # 초기 목표 비중 설정 (위원회 지시 반영)
    # - HBM반도체: max_single(20%) 이하
    # - KODEX 증권: 0% (매도)
    # - 나머지 위험자산: 비례 유지
    etf_targets = {}
    for h in tradeable:
        ticker = h["ticker"]
        cur_w  = h["current_value"] / total_value * 100
        if h["class"] == "safe":
            # 채권혼합은 안전자산 목표로 조정
            etf_targets[ticker] = {"name": h["name"], "class": "safe",
                                   "target_pct": None, "locked": False}
        elif ticker == "442580":  # HBM반도체 — 최대 비중 제한
            etf_targets[ticker] = {"name": h["name"], "class": "risk",
                                   "target_pct": min(cur_w, max_single), "locked": True}
        else:
            etf_targets[ticker] = {"name": h["name"], "class": "risk",
                                   "target_pct": cur_w, "locked": False}

    # AI·반도체 합계 cap 적용
    ai_sum = sum(
        etf_targets[t]["target_pct"]
        for t in AI_SEMI_TICKERS
        if t in etf_targets and etf_targets[t]["target_pct"] is not None
    )
    if ai_sum > ai_cap:
        scale = ai_cap / ai_sum
        for t in AI_SEMI_TICKERS:
            if t in etf_targets and not etf_targets[t].get("locked"):
                etf_targets[t]["target_pct"] = round(etf_targets[t]["target_pct"] * scale, 2)

    # 위험자산 합계 max_risk 초과 시 비례 축소
    risk_sum = sum(
        v["target_pct"] for v in etf_targets.values()
        if v["class"] == "risk" and v["target_pct"] is not None
    )
    if risk_sum > max_risk:
        scale = max_risk / risk_sum
        for t, v in etf_targets.items():
            if v["class"] == "risk" and not v.get("locked") and v["target_pct"] is not None:
                v["target_pct"] = round(v["target_pct"] * scale, 2)
        # 재계산
        risk_sum = sum(
            v["target_pct"] for v in etf_targets.values()
            if v["class"] == "risk" and v["target_pct"] is not None
        )

    # 채권혼합 목표 = 전체 - 고정자산 - 위험자산 합
    used_risk_value = total_value * risk_sum / 100
    bond_target_value = total_value - fixed_value - used_risk_value
    bond_target_pct   = bond_target_value / total_value * 100
    for t, v in etf_targets.items():
        if v["class"] == "safe":
            v["target_pct"] = round(bond_target_pct, 2)

    # 목표 금액 계산
    for h in tradeable:
        t = h["ticker"]
        v = etf_targets[t]
        v["target_value"] = round(total_value * v["target_pct"] / 100, 0)
        v["current_value"] = h["current_value"]
        v["current_price"] = h.get("current_price") or h.get("avg_price")
        v["current_qty"]   = h["qty"]

    return etf_targets, risk_sum, bond_target_pct


# ── 3. 주문 수량 계산 ────────────────────────────────────────────────────
def calculate_orders(etf_targets, total_value=None):
    """목표 금액 - 현재 금액 → 매수/매도 주문 수량
    total_value: 전체 포트폴리오 평가액 (current_pct 계산 기준 — 미전달 시 거래가능 자산 합으로 폴백)
    """
    # 전체 포트폴리오 기준으로 비중 계산 (비거래 자산 포함)
    _tradeable_sum = sum(vv["current_value"] for vv in etf_targets.values() if vv.get("current_value"))
    global _total_value
    _total_value = total_value if total_value else _tradeable_sum

    orders = []
    for ticker, v in etf_targets.items():
        delta_value = v["target_value"] - v["current_value"]
        price = v.get("current_price")
        if not price or price == 0:
            continue

        if abs(delta_value) < price:  # 1주 미만 차이는 무시
            action = "유지"
            qty = 0
        elif delta_value < 0:
            action = "매도"
            qty = abs(int(delta_value / price))  # 내림 (시장가 기준)
        else:
            action = "매수"
            qty = int(delta_value / price)        # 내림

        # 실제 거래 금액
        trade_value = qty * price if qty else 0
        after_qty   = (v["current_qty"] or 0) - qty if action == "매도" else (v["current_qty"] or 0) + qty
        after_value = after_qty * price

        orders.append({
            "ticker":        ticker,
            "name":          v["name"],
            "class":         v["class"],
            "action":        action,
            "current_qty":   v["current_qty"] or 0,
            "order_qty":     qty,
            "after_qty":     after_qty,
            "current_price": round(price, 0),
            "trade_value":   round(trade_value, 0),
            "current_value": round(v["current_value"], 0),
            "target_value":  round(v["target_value"], 0),
            "after_value":   round(after_value, 0),
            # ✅ BUG FIX: 전체 포트폴리오 기준 비중 (기존: 거래가능 자산 합계 → 오류)
            "current_pct":   round(v["current_value"] / _total_value * 100, 1) if v.get("current_value") and _total_value else 0,
            "target_pct":    round(v["target_pct"], 1),
        })

    # 우선순위 정렬: 매도 먼저, 그 다음 매수
    priority = {"매도": 0, "매수": 1, "유지": 2}
    return sorted(orders, key=lambda x: (priority[x["action"]], -abs(x["trade_value"])))


# ── 4. DC 제약 최종 검증 ─────────────────────────────────────────────────
def validate_dc_constraints(orders, etf_targets, total_value, fixed_safe_value):
    """리밸런싱 후 위험자산 비중이 70% 이내인지 검증"""
    after_risk  = sum(o["after_value"] for o in orders if o["class"] == "risk")
    after_safe  = sum(o["after_value"] for o in orders if o["class"] == "safe") + fixed_safe_value
    after_total = after_risk + after_safe

    risk_pct = after_risk / after_total * 100
    safe_pct = after_safe / after_total * 100

    return {
        "after_risk_value":  round(after_risk, 0),
        "after_safe_value":  round(after_safe, 0),
        "after_total":       round(after_total, 0),
        "after_risk_pct":    round(risk_pct, 2),
        "after_safe_pct":    round(safe_pct, 2),
        "dc_limit_ok":       risk_pct <= 70.0,
        "dc_min_safe_ok":    safe_pct >= 30.0,
        "alert":             "✅ DC 제약 준수" if risk_pct <= 70.0 else "🔴 DC 한도 초과 — 재계산 필요"
    }


# ── 5. 주문서 텍스트 출력 ────────────────────────────────────────────────
def format_order_sheet(orders, validation, total_value, as_of):
    lines = [
        "=" * 62,
        "  DC형 퇴직연금 리밸런싱 주문서",
        f"  생성일시: {as_of}",
        f"  총 평가액: {total_value:>15,.0f}원",
        "=" * 62,
        "",
        f"  {'종목명':<28} {'현재가':>8}  {'액션':>4}  {'수량':>6}  {'거래금액':>12}",
        "  " + "-" * 58,
    ]

    sell_total = 0
    buy_total  = 0

    for o in orders:
        if o["action"] == "유지":
            continue
        icon = "🔴" if o["action"] == "매도" else "🟢"
        sign = "-" if o["action"] == "매도" else "+"
        lines.append(
            f"  {icon} {o['name']:<26} {o['current_price']:>8,.0f}  "
            f"{o['action']:>4}  {o['order_qty']:>5}주  {sign}{o['trade_value']:>11,.0f}원"
        )
        if o["action"] == "매도":
            sell_total += o["trade_value"]
        else:
            buy_total  += o["trade_value"]

    lines += [
        "  " + "-" * 58,
        f"  매도 합계:  {sell_total:>14,.0f}원",
        f"  매수 합계:  {buy_total:>14,.0f}원",
        f"  순 현금흐름: {sell_total - buy_total:>13,.0f}원 (양수=현금 증가)",
        "",
        "  ── 리밸런싱 후 자산 배분 ──",
        f"  위험자산: {validation['after_risk_pct']:.1f}%  ({validation['after_risk_value']:,.0f}원)",
        f"  안전자산: {validation['after_safe_pct']:.1f}%  ({validation['after_safe_value']:,.0f}원)",
        f"  DC 제약 검증: {validation['alert']}",
        "",
        "  ── 종목별 변화 요약 ──",
    ]

    for o in orders:
        arrow = "→"
        lines.append(
            f"  {o['name']:<28}  {o['current_pct']:.1f}% {arrow} {o['target_pct']:.1f}%"
            f"  ({o['current_qty']}주 {arrow} {o['after_qty']}주)"
        )

    lines += [
        "",
        "  ※ 시장가 주문 기준. 실제 체결가에 따라 수량 조정 필요.",
        "  ※ DC형 규정상 반드시 퇴직연금 전용 계좌에서 매매하세요.",
        "=" * 62,
    ]
    return "\n".join(lines)


# ── 메인 실행 ────────────────────────────────────────────────────────────
def run(summary=None, committee=None, mock=False, output_dir=".",
        holdings_config_path: str = None):
    as_of = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"\n{'='*55}")
    print(f"  레이어 3 — 퀀트 엔진")
    print(f"  {as_of}")
    print(f"{'='*55}\n")

    # ── 보유 종목 로드 (SSOT: holdings_config.json) ──
    if holdings_config_path is None:
        # output_dir 기준으로 data/ 탐색
        _base = os.path.dirname(output_dir) if output_dir.endswith("data") else output_dir
        holdings_config_path = os.path.join(_base, "data", "holdings_config.json")
        if not os.path.exists(holdings_config_path):
            # pipeline/ 기준으로도 탐색
            holdings_config_path = os.path.join(
                os.path.dirname(os.path.abspath(__file__)), "..", "data", "holdings_config.json"
            )

    import copy
    holdings = copy.deepcopy(load_holdings(holdings_config_path))

    if summary:
        holdings = update_prices_from_summary(holdings, summary)
        total_value = summary["total_value"]
    else:
        for h in holdings:
            h["current_price"] = h.get("avg_price")
            h["current_value"] = h.get("value", 0)
        total_value = sum(h["current_value"] for h in holdings)

    print(f"  총 평가액: {total_value:,.0f}원")

    # 위원회 제약 조건 로드
    if committee and "constraints_for_quant_engine" in committee:
        constraints = committee["constraints_for_quant_engine"]
        print(f"  제약 조건: 위원회 JSON 사용 (목표 위험자산 {constraints.get('max_risk_ratio','?')}%)")
    else:
        # 기본 제약 (위원회 없을 때)
        constraints = {
            "max_risk_ratio": 65.0,
            "min_safe_ratio": 35.0,
            "max_weight_per_etf": 20.0,
            "sector_caps": {"AI·반도체": 35.0},
        }
        print("  제약 조건: 기본값 사용 (목표 위험자산 65%)")

    # 목표 비중 계산
    etf_targets, risk_sum, bond_pct = determine_target_weights(holdings, constraints, total_value)

    print(f"\n  [목표 비중]")
    print(f"  위험자산: {risk_sum:.1f}%  |  안전자산: {100-risk_sum:.1f}%")

    # 주문 수량 계산 (전체 포트폴리오 금액 전달 → current_pct 정확도 보장)
    orders = calculate_orders(etf_targets, total_value=total_value)

    # DC 제약 최종 검증
    fixed_safe = sum(h["current_value"] for h in holdings if not h["tradeable"])
    validation = validate_dc_constraints(orders, etf_targets, total_value, fixed_safe)

    # 결과 출력
    print(f"\n  [주문 내역]")
    for o in orders:
        if o["action"] == "유지":
            continue
        icon = "🔴" if o["action"] == "매도" else "🟢"
        print(f"  {icon} {o['action']} {o['name']}  {o['order_qty']}주  ({o['trade_value']:,.0f}원)")

    print(f"\n  [리밸런싱 후]")
    print(f"  위험자산: {validation['after_risk_pct']:.1f}%   {validation['alert']}")

    # 주문서 텍스트
    order_text = format_order_sheet(orders, validation, total_value, as_of)
    print(f"\n{order_text}")

    # JSON 저장
    timestamp = datetime.now().strftime("%Y%m%d_%H%M")
    result = {
        "as_of": as_of,
        "total_value": total_value,
        "constraints_used": constraints,
        "orders": orders,
        "validation": validation,
    }
    json_path = os.path.join(output_dir, f"rebalancing_{timestamp}.json")
    txt_path  = os.path.join(output_dir, f"order_sheet_{timestamp}.txt")

    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    with open(txt_path, "w", encoding="utf-8") as f:
        f.write(order_text)

    print(f"\n  ✓ JSON: {json_path}")
    print(f"  ✓ 주문서: {txt_path}")
    return result


# ── PyPortfolioOpt 최적화 엔진 ───────────────────────────────────────────
# 원안 마스터플랜 핵심 요소: MPT / HRP / Black-Litterman 3가지 모드
#
# 모드:
#   MVO  — 최대 샤프 비율 (Mean-Variance Optimization, 효율적 투자선)
#   HRP  — 계층적 위험 균형 (Hierarchical Risk Parity, 클러스터 기반)
#   BL   — Black-Litterman (위원회 견해를 시장 균형에 통합)
#
# 실행:  python layer3_quant.py --pypfopt MVO   (또는 HRP, BL)
# ────────────────────────────────────────────────────────────────────────

def _get_historical_returns(tickers: list[str], lookback_days: int = 252) -> "pd.DataFrame | None":
    """
    pykrx로 보유 ETF의 과거 수익률 행렬을 수집한다.
    DC 제약 검증에서 tradeable=True인 위험자산 + 채권혼합 ETF만 포함.
    Returns: pd.DataFrame (날짜 × 종목), 실패 시 None
    """
    try:
        import pandas as pd
        from pykrx import stock as krx_stock
        from datetime import date, timedelta
        import io, sys as _sys

        end_date   = date.today()
        start_date = end_date - timedelta(days=lookback_days + 30)
        start_str  = start_date.strftime("%Y%m%d")
        end_str    = end_date.strftime("%Y%m%d")

        prices = {}
        for ticker in tickers:
            try:
                import os as _os
                devnull = open(_os.devnull, "w")
                old_stderr = _sys.stderr
                _sys.stderr = devnull
                df = krx_stock.get_market_ohlcv(start_str, end_str, ticker)
                _sys.stderr = old_stderr
                devnull.close()
                if df is not None and not df.empty and "종가" in df.columns:
                    prices[ticker] = df["종가"]
            except Exception:
                pass

        if len(prices) < 2:
            print(f"  [PYPFOPT] 수익률 데이터 부족 ({len(prices)}개 종목만 수집됨)")
            return None

        price_df = pd.DataFrame(prices).dropna()
        if len(price_df) < 30:
            print(f"  [PYPFOPT] 거래일 데이터 부족 ({len(price_df)}일)")
            return None

        returns = price_df.pct_change().dropna()
        print(f"  [PYPFOPT] 수익률 데이터 수집 완료: {len(returns)}일 × {len(returns.columns)}종목")
        return returns

    except ImportError as e:
        print(f"  [PYPFOPT] 패키지 없음: {e}")
        return None


def optimize_with_pypfopt(
    holdings: list,
    total_value: float,
    mode: str = "MVO",
    committee_views: dict | None = None,
    constraints: dict | None = None,
) -> dict | None:
    """
    PyPortfolioOpt로 최적 비중을 계산하고 DC 제약에 맞게 조정한다.

    Args:
        holdings:        레이어3 holdings 리스트
        total_value:     총 포트폴리오 평가액
        mode:            "MVO" | "HRP" | "BL"
        committee_views: Black-Litterman용 위원회 견해
                         예: {"442580": 0.12, "360750": 0.08}  (절대 수익률 견해)
        constraints:     DC 제약 조건 (max_risk_ratio 등)

    Returns:
        {mode, weights, expected_annual_return, annual_volatility, sharpe_ratio,
         dc_valid, orders}
        실패 시 None
    """
    try:
        import numpy as np
        import pandas as pd
        from pypfopt import expected_returns, risk_models, EfficientFrontier
        from pypfopt.hierarchical_portfolio import HRPOpt
        from pypfopt import black_litterman, BlackLittermanModel
        from pypfopt import DiscreteAllocation
    except ImportError:
        print("  [PYPFOPT] 패키지 설치 필요: pip install PyPortfolioOpt --break-system-packages")
        return None

    if constraints is None:
        constraints = {
            "max_risk_ratio": 65.0,
            "min_safe_ratio": 35.0,
            "max_weight_per_etf": 0.30,
        }

    # tradeable ETF만 최적화 대상
    tradeable = [h for h in holdings
                 if h["tradeable"] and h["ticker"] not in {"CASH_GUARANTEED", "CASH"}]
    tickers = [h["ticker"] for h in tradeable]

    if len(tickers) < 2:
        print("  [PYPFOPT] 최적화 대상 종목 2개 미만")
        return None

    print(f"\n  ── PyPortfolioOpt {mode} 최적화 ──────────────────────────────")
    print(f"  대상 종목: {tickers}")

    # 과거 수익률 수집
    returns_df = _get_historical_returns(tickers)
    if returns_df is None:
        return None

    # 데이터가 없는 종목 제외
    valid_tickers = [t for t in tickers if t in returns_df.columns]
    if len(valid_tickers) < 2:
        print("  [PYPFOPT] 유효 종목 부족")
        return None
    returns_df = returns_df[valid_tickers]

    weights = {}
    perf = {}

    try:
        # ── MVO (최대 샤프 비율) ──────────────────────────────────────────
        if mode == "MVO":
            mu     = expected_returns.mean_historical_return(returns_df, returns_data=True)
            sigma  = risk_models.sample_cov(returns_df, returns_data=True)
            ef     = EfficientFrontier(mu, sigma)
            # DC 제약: 단일 종목 최대 30%
            max_w  = constraints.get("max_weight_per_etf", 0.30)
            ef.add_constraint(lambda w: w <= max_w)
            ef.max_sharpe(risk_free_rate=0.035)  # 무위험 수익률 3.5% (한국 기준금리)
            w_clean = ef.clean_weights()
            perf    = dict(zip(["expected_annual_return", "annual_volatility", "sharpe_ratio"],
                               ef.portfolio_performance(verbose=False, risk_free_rate=0.035)))
            weights = dict(w_clean)

        # ── HRP (계층적 위험 균형) ────────────────────────────────────────
        elif mode == "HRP":
            hrp    = HRPOpt(returns=returns_df)
            hrp.optimize()
            w_clean = hrp.clean_weights()
            weights = dict(w_clean)
            # HRP는 portfolio_performance 지원 (변동성·샤프)
            try:
                p = hrp.portfolio_performance(verbose=False, risk_free_rate=0.035)
                perf = dict(zip(["expected_annual_return", "annual_volatility", "sharpe_ratio"], p))
            except Exception:
                perf = {}

        # ── Black-Litterman ───────────────────────────────────────────────
        elif mode == "BL":
            sigma  = risk_models.sample_cov(returns_df, returns_data=True)
            # 시장 균형 수익률 (시장가중)
            mcaps  = {h["ticker"]: h["current_value"]
                      for h in tradeable if h["ticker"] in valid_tickers}
            delta  = black_litterman.market_implied_risk_aversion(
                expected_returns.mean_historical_return(returns_df, returns_data=True))
            prior  = black_litterman.market_implied_prior_returns(mcaps, delta, sigma)

            # 위원회 견해 (없으면 사전분포만 사용)
            if committee_views:
                # 종목코드 → 수익률 견해 딕셔너리만 필터링
                views = {k: v for k, v in committee_views.items() if k in valid_tickers}
            else:
                # 기본 견해: 없음 (사전분포 = 균형)
                views = {}

            if views:
                bl = BlackLittermanModel(sigma, pi=prior, absolute_views=views)
                ret_bl = bl.bl_returns()
                cov_bl = bl.bl_cov()
            else:
                ret_bl = prior
                cov_bl = sigma

            ef = EfficientFrontier(ret_bl, cov_bl)
            max_w = constraints.get("max_weight_per_etf", 0.30)
            ef.add_constraint(lambda w: w <= max_w)
            ef.max_sharpe(risk_free_rate=0.035)
            w_clean = ef.clean_weights()
            perf    = dict(zip(["expected_annual_return", "annual_volatility", "sharpe_ratio"],
                               ef.portfolio_performance(verbose=False, risk_free_rate=0.035)))
            weights = dict(w_clean)

        else:
            print(f"  [PYPFOPT] 알 수 없는 모드: {mode} (MVO|HRP|BL 중 선택)")
            return None

    except Exception as e:
        print(f"  [PYPFOPT] 최적화 오류: {e}")
        return None

    # ── DC 제약 적용: 위험자산 비중 ≤ max_risk_ratio ──────────────────────
    max_risk = constraints.get("max_risk_ratio", 65.0) / 100.0

    # 각 종목의 클래스 매핑
    class_map = {h["ticker"]: h["class"] for h in tradeable}
    risk_tickers = [t for t in valid_tickers if class_map.get(t) == "risk"]
    safe_tickers = [t for t in valid_tickers if class_map.get(t) == "safe"]

    # 위험자산 비중 합계 계산
    risk_weight_sum = sum(weights.get(t, 0) for t in risk_tickers)

    # 위험자산 > 한도 이면 비례 축소
    if risk_weight_sum > max_risk:
        scale = max_risk / risk_weight_sum
        for t in risk_tickers:
            weights[t] = weights.get(t, 0) * scale
        # 안전자산은 나머지를 채움
        safe_sum = 1.0 - sum(weights.get(t, 0) for t in risk_tickers)
        if safe_tickers:
            for t in safe_tickers:
                weights[t] = safe_sum / len(safe_tickers)
        print(f"  [PYPFOPT-DC] 위험자산 비중 {risk_weight_sum*100:.1f}% → {max_risk*100:.1f}%로 축소")

    # 비중 정규화
    total_w = sum(weights.values())
    if total_w > 0:
        weights = {t: round(w / total_w, 4) for t, w in weights.items()}

    # ── 결과 정리 ──────────────────────────────────────────────────────────
    final_risk_w = sum(weights.get(t, 0) for t in risk_tickers)
    dc_valid = final_risk_w <= (max_risk + 0.001)

    print(f"\n  [PYPFOPT {mode}] 최적 비중:")
    ticker_name = {h["ticker"]: h["name"] for h in tradeable}
    for t, w in sorted(weights.items(), key=lambda x: -x[1]):
        cls  = class_map.get(t, "?")
        name = ticker_name.get(t, t)
        bar  = "█" * int(w * 30)
        print(f"    {name:<28} {w*100:>5.1f}%  {bar}  [{cls}]")

    print(f"\n  위험자산 합계: {final_risk_w*100:.1f}%  {'✅' if dc_valid else '❌ DC한도 초과'}")
    if perf:
        print(f"  기대 수익률:  {perf.get('expected_annual_return', 0)*100:.1f}%/년")
        print(f"  변동성:       {perf.get('annual_volatility', 0)*100:.1f}%/년")
        print(f"  샤프 비율:    {perf.get('sharpe_ratio', 0):.3f}")

    # 비중 → 주문 수량 변환
    pypfopt_orders = []
    price_map = {h["ticker"]: h.get("current_price") or h.get("avg_price", 0) for h in tradeable}

    for t in valid_tickers:
        h = next((x for x in tradeable if x["ticker"] == t), None)
        if not h:
            continue
        w       = weights.get(t, 0)
        price   = price_map.get(t, 0)
        target_value = total_value * w
        target_qty   = int(target_value / price) if price else 0
        cur_qty      = h.get("qty") or 0
        delta_qty    = target_qty - cur_qty

        if abs(delta_qty) < 1:
            action = "유지"
        elif delta_qty > 0:
            action = "매수"
        else:
            action = "매도"

        pypfopt_orders.append({
            "ticker":       t,
            "name":         ticker_name.get(t, t),
            "class":        class_map.get(t, "?"),
            "optimal_weight": round(w * 100, 2),
            "action":       action,
            "current_qty":  cur_qty,
            "target_qty":   target_qty,
            "order_qty":    abs(delta_qty),
            "current_price": price,
            "trade_value":  abs(delta_qty) * price,
        })

    result = {
        "mode":      mode,
        "weights":   weights,
        "dc_valid":  dc_valid,
        "risk_weight_pct": round(final_risk_w * 100, 2),
        "performance": {
            "expected_annual_return": round(perf.get("expected_annual_return", 0) * 100, 2),
            "annual_volatility":      round(perf.get("annual_volatility", 0) * 100, 2),
            "sharpe_ratio":           round(perf.get("sharpe_ratio", 0), 4),
        },
        "orders": pypfopt_orders,
    }
    return result


# ── 진입점 ───────────────────────────────────────────────────────────────
if __name__ == "__main__":
    mock = "--mock" in sys.argv
    script_dir = os.path.dirname(os.path.abspath(__file__))
    data_dir   = os.path.join(script_dir, "..", "data")
    os.makedirs(data_dir, exist_ok=True)

    # PyPortfolioOpt 모드 감지
    pypfopt_mode = None
    for arg in sys.argv:
        if arg.startswith("--pypfopt"):
            parts = arg.split("=")
            pypfopt_mode = parts[1].upper() if len(parts) > 1 else "MVO"
    if "--mvo" in sys.argv: pypfopt_mode = "MVO"
    if "--hrp" in sys.argv: pypfopt_mode = "HRP"
    if "--bl"  in sys.argv: pypfopt_mode = "BL"

    # 최신 summary JSON
    summary = None
    summaries = sorted(glob.glob(os.path.join(data_dir, "summary_*.json")), reverse=True)
    if summaries:
        with open(summaries[0], encoding="utf-8") as f:
            summary = json.load(f)
        print(f"  summary: {summaries[0]}")

    # 최신 committee JSON
    committee = None
    committees = sorted(glob.glob(os.path.join(data_dir, "committee_*.json")), reverse=True)
    if committees:
        with open(committees[0], encoding="utf-8") as f:
            committee = json.load(f)
        print(f"  committee: {committees[0]}")

    holdings_cfg = os.path.join(data_dir, "holdings_config.json")
    result = run(summary=summary, committee=committee, mock=mock,
                 output_dir=data_dir, holdings_config_path=holdings_cfg)

    # PyPortfolioOpt 추가 최적화 실행
    if pypfopt_mode and result:
        import copy
        holdings_for_pypfopt = copy.deepcopy(
            __import__("json").load(open(holdings_cfg, encoding="utf-8")).get("holdings", [])
        )
        # current_price 보정
        price_ref = {o["ticker"]: o["current_price"] for o in result.get("orders", [])}
        for h in holdings_for_pypfopt:
            h["tradeable"] = h["ticker"] not in {"CASH_GUARANTEED", "CASH"}
            h["current_price"] = price_ref.get(h["ticker"]) or h.get("avg_price", 0)
            h["current_value"] = h.get("value", 0)

        # 위원회 Black-Litterman 견해 추출
        bl_views = None
        if pypfopt_mode == "BL" and committee:
            views_raw = committee.get("bl_views") or committee.get("views") or {}
            if views_raw:
                bl_views = views_raw

        total_val = result.get("total_value", sum(h.get("value", 0) for h in holdings_for_pypfopt))
        constraints_for_pf = {
            "max_risk_ratio":     65.0,
            "max_weight_per_etf": 0.30,
        }

        pf_result = optimize_with_pypfopt(
            holdings=holdings_for_pypfopt,
            total_value=total_val,
            mode=pypfopt_mode,
            committee_views=bl_views,
            constraints=constraints_for_pf,
        )

        if pf_result:
            pf_path = os.path.join(
                data_dir,
                f"pypfopt_{pypfopt_mode}_{__import__('datetime').datetime.now().strftime('%Y%m%d_%H%M')}.json"
            )
            import json as _json
            with open(pf_path, "w", encoding="utf-8") as f:
                _json.dump(pf_result, f, ensure_ascii=False, indent=2)
            print(f"\n  ✅ PyPortfolioOpt {pypfopt_mode} 결과 저장: {pf_path}")
        else:
            print(f"\n  ❌ PyPortfolioOpt {pypfopt_mode} 최적화 실패")

