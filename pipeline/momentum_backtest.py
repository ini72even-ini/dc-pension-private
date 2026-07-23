"""
모멘텀 전략 백테스팅 — Phase C-3 (Snowball)
DC형 퇴직연금 ETF 투자 시스템

■ 검증 목적
  ETF 스크리너의 모멘텀 팩터(3M×0.4 + 6M×0.3 + 12-1M×0.3)가
  실제로 미래 수익률 예측력을 갖는지 역사 데이터로 검증.

■ 대상 ETF (상장 5년↑, 2021년 이전 상장)
  국내주식: KODEX 200, TIGER 200, KODEX 코스닥150, KODEX 반도체,
            TIGER KRX반도체, TIGER 헬스케어, KODEX 2차전지산업,
            TIGER 금융, KODEX 배당성장
  해외지수: TIGER 나스닥100, TIGER 유로스탁스50, KODEX 선진국MSCI World,
            TIGER 미국S&P500 (2020년 상장, 경계)

■ 전략
  - 매월 초 모멘텀 스코어 계산
  - 상위 N개 (기본 N=5) 동일비중 포트폴리오 구성
  - 1개월 보유 후 재평가 및 리밸런싱

■ 벤치마크
  - KODEX 200 (069500) 50% + TIGER S&P500 (360750) 50% 블렌디드

■ 출력 지표
  - 누적 수익률, 연환산 수익률 (CAGR)
  - 샤프 지수 (무위험 이자율 3.5% 가정)
  - MDD (최대 낙폭)
  - 벤치마크 초과 수익률

실행:
  python momentum_backtest.py                  # 3년 백테스트 (기본)
  python momentum_backtest.py --years 5        # 5년 백테스트
  python momentum_backtest.py --top 3          # 상위 3개 ETF 선택
  python momentum_backtest.py --html           # HTML 리포트 생성
  python momentum_backtest.py --mock           # pykrx 없이 더미 데이터로 테스트
"""

import json
import os
import sys
import math
import subprocess
from datetime import date, datetime, timedelta
from copy import deepcopy
from typing import Optional

PIPELINE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR     = os.path.join(PIPELINE_DIR, "..", "data")

os.makedirs(DATA_DIR, exist_ok=True)

try:
    from pykrx import stock as krx_stock
    PYKRX_OK = True
except ImportError:
    PYKRX_OK = False

# ══════════════════════════════════════════════════════════════════════════════
# 백테스팅 유니버스 (상장 5년↑ ETF만)
# ══════════════════════════════════════════════════════════════════════════════

BACKTEST_UNIVERSE = [
    # 국내주식 (상장일 기준)
    {"ticker": "069500", "name": "KODEX 200",            "tier": "국내주식", "listed": "2002"},
    {"ticker": "102110", "name": "TIGER 200",            "tier": "국내주식", "listed": "2008"},
    {"ticker": "229200", "name": "KODEX 코스닥150",       "tier": "국내주식", "listed": "2015"},
    {"ticker": "091160", "name": "KODEX 반도체",          "tier": "국내주식", "listed": "2006"},
    {"ticker": "266410", "name": "TIGER KRX반도체",       "tier": "국내주식", "listed": "2017"},
    {"ticker": "227540", "name": "TIGER 헬스케어",        "tier": "국내주식", "listed": "2015"},
    {"ticker": "278540", "name": "KODEX 2차전지산업",     "tier": "국내주식", "listed": "2017"},
    {"ticker": "139270", "name": "TIGER 금융",            "tier": "국내주식", "listed": "2011"},
    {"ticker": "266160", "name": "KODEX 배당성장",        "tier": "국내주식", "listed": "2017"},
    # 해외지수
    {"ticker": "133690", "name": "TIGER 나스닥100",       "tier": "해외지수", "listed": "2010"},
    {"ticker": "195930", "name": "TIGER 유로스탁스50",    "tier": "해외지수", "listed": "2013"},
    {"ticker": "251350", "name": "KODEX 선진국MSCI World","tier": "해외지수", "listed": "2016"},
    {"ticker": "360750", "name": "TIGER 미국S&P500",      "tier": "해외지수", "listed": "2020"},
]

# 벤치마크
BENCHMARKS = {
    "069500": {"name": "KODEX 200",       "weight": 0.5},
    "360750": {"name": "TIGER 미국S&P500","weight": 0.5},
}

# 백테스팅 파라미터
TOP_N        = 5    # 매월 선택할 ETF 수
RISK_FREE    = 3.5  # 무위험 이자율 (연 %)
REBAL_MONTHS = 1    # 리밸런싱 주기 (월)


# ══════════════════════════════════════════════════════════════════════════════
# 1. 시세 데이터 수집
# ══════════════════════════════════════════════════════════════════════════════

def _get_monthly_close(ticker: str, from_date: str, to_date: str) -> dict:
    """
    pykrx로 월별 마지막 영업일 종가 수집.
    반환: {"YYYY-MM": price}
    """
    if not PYKRX_OK:
        return {}
    try:
        df = krx_stock.get_market_ohlcv(from_date, to_date, ticker)
        if df is None or df.empty:
            return {}
        # 인덱스 = datetime, 월별 마지막 거래일 종가
        df.index = df.index if hasattr(df.index[0], "strftime") else [
            datetime.strptime(str(d), "%Y%m%d") for d in df.index
        ]
        monthly = {}
        for d, row in df.iterrows():
            key = d.strftime("%Y-%m") if hasattr(d, "strftime") else str(d)[:7]
            monthly[key] = float(row["종가"])
        return monthly
    except Exception as e:
        print(f"  [pykrx] {ticker} 시세 실패: {e}")
        return {}


def fetch_all_prices(years: int = 3, mock: bool = False) -> dict:
    """
    유니버스 + 벤치마크 전체 월별 시세 수집.
    반환: {ticker: {"YYYY-MM": price}}
    """
    end   = date.today()
    start = date(end.year - years, end.month, 1)
    # pykrx 날짜 형식
    from_dt = (start - timedelta(days=400)).strftime("%Y%m%d")  # 모멘텀 계산용 여유
    to_dt   = end.strftime("%Y%m%d")

    all_tickers = [e["ticker"] for e in BACKTEST_UNIVERSE] + list(BENCHMARKS.keys())

    if mock:
        # 더미 데이터 생성 (pykrx 없을 때 테스트용)
        print("  [MOCK] 더미 시세 데이터 생성 중...")
        import random
        prices = {}
        for ticker in all_tickers:
            monthly = {}
            price = 10000.0
            cur   = start
            while cur <= end:
                key    = cur.strftime("%Y-%m")
                price *= (1 + random.gauss(0.005, 0.05))  # 월 평균 0.5%, 변동성 5%
                price  = max(price, 1000.0)
                monthly[key] = round(price, 0)
                # 다음 달
                if cur.month == 12:
                    cur = date(cur.year + 1, 1, 1)
                else:
                    cur = date(cur.year, cur.month + 1, 1)
            prices[ticker] = monthly
        return prices

    print(f"  📈 시세 데이터 수집 중... ({len(all_tickers)}개, {years}년)")
    prices = {}
    for ticker in all_tickers:
        prices[ticker] = _get_monthly_close(ticker, from_dt, to_dt)
        if prices[ticker]:
            print(f"    ✅ {ticker}: {len(prices[ticker])}개월")
        else:
            print(f"    ⚠️  {ticker}: 데이터 없음")
    return prices


# ══════════════════════════════════════════════════════════════════════════════
# 2. 모멘텀 스코어 계산 (특정 월 기준)
# ══════════════════════════════════════════════════════════════════════════════

def _get_price_n_months_ago(monthly: dict, base_ym: str, n_months: int) -> Optional[float]:
    """base_ym에서 n개월 전 가격 반환."""
    y, m = map(int, base_ym.split("-"))
    target_m = m - n_months
    target_y = y
    while target_m <= 0:
        target_m += 12
        target_y -= 1
    key = f"{target_y:04d}-{target_m:02d}"
    return monthly.get(key)


def calc_momentum_score_at(ticker: str, prices: dict, base_ym: str) -> Optional[float]:
    """
    특정 월(YYYY-MM) 기준 모멘텀 복합 점수 계산.
    composite = ret_3m * 0.4 + ret_6m * 0.3 + ret_12_1m * 0.3
    """
    monthly = prices.get(ticker, {})
    cur   = monthly.get(base_ym)
    p_1m  = _get_price_n_months_ago(monthly, base_ym, 1)
    p_3m  = _get_price_n_months_ago(monthly, base_ym, 3)
    p_6m  = _get_price_n_months_ago(monthly, base_ym, 6)
    p_12m = _get_price_n_months_ago(monthly, base_ym, 12)

    if None in (cur, p_3m, p_6m, p_12m, p_1m):
        return None
    if any(p <= 0 for p in [cur, p_3m, p_6m, p_12m, p_1m]):
        return None

    ret_3m    = (cur - p_3m) / p_3m
    ret_6m    = (cur - p_6m) / p_6m
    ret_12_1m = (p_1m - p_12m) / p_12m  # 12개월 전 → 1개월 전

    return ret_3m * 0.4 + ret_6m * 0.3 + ret_12_1m * 0.3


def select_top_n(prices: dict, base_ym: str, top_n: int = TOP_N) -> list:
    """
    특정 월에 모멘텀 상위 top_n ETF 티커 리스트 반환.
    """
    scores = {}
    for etf in BACKTEST_UNIVERSE:
        sc = calc_momentum_score_at(etf["ticker"], prices, base_ym)
        if sc is not None:
            scores[etf["ticker"]] = sc

    if not scores:
        return []
    sorted_tickers = sorted(scores, key=lambda t: -scores[t])
    return sorted_tickers[:top_n]


# ══════════════════════════════════════════════════════════════════════════════
# 3. 백테스팅 실행
# ══════════════════════════════════════════════════════════════════════════════

def _next_ym(ym: str) -> str:
    y, m = map(int, ym.split("-"))
    m += 1
    if m > 12:
        m = 1
        y += 1
    return f"{y:04d}-{m:02d}"


def run_backtest(prices: dict, years: int = 3, top_n: int = TOP_N) -> dict:
    """
    월별 모멘텀 리밸런싱 백테스팅 실행.
    반환: {
        "months":          [{"ym", "portfolio", "benchmark", "selected_tickers"}],
        "cumulative_rets": {"strategy": float, "benchmark": float},
        "cagr":            {"strategy": float, "benchmark": float},
        "sharpe":          float,
        "mdd":             float,
        "benchmark_mdd":   float,
        "excess_return":   float,  # vs 블렌디드 벤치마크
        "win_months":      int,    # 전략이 벤치마크를 이긴 월수
        "total_months":    int,
    }
    """
    end   = date.today()
    start = date(end.year - years, end.month, 1)

    # 시작 월 결정 (모멘텀 계산에 최소 12개월 필요 → start + 12개월부터 전략 시작)
    strategy_start_y = start.year + 1 if start.month + 0 <= 12 else start.year + 1
    strategy_start_ym = f"{start.year + 1:04d}-{start.month:02d}"

    # 현재 월
    end_ym = end.strftime("%Y-%m")

    # 월별 포트폴리오 가치 추적
    # 전략: 동일비중, 매월 초 리밸런싱
    strategy_value  = 100.0  # 기준: 100
    benchmark_value = 100.0

    monthly_results = []
    prev_selected   = []
    portfolio_values = [100.0]
    benchmark_values = [100.0]
    monthly_rets     = []

    ym = strategy_start_ym
    while ym < end_ym:
        next_ym = _next_ym(ym)

        # 모멘텀 기반 종목 선택 (이번 달 초 기준)
        selected = select_top_n(prices, ym, top_n)
        if not selected:
            selected = prev_selected if prev_selected else [e["ticker"] for e in BACKTEST_UNIVERSE[:top_n]]

        # 전략 수익률 계산 (ym → next_ym)
        valid_rets = []
        for ticker in selected:
            monthly = prices.get(ticker, {})
            p_cur  = monthly.get(ym)
            p_next = monthly.get(next_ym)
            if p_cur and p_next and p_cur > 0:
                valid_rets.append((p_next - p_cur) / p_cur)

        strategy_ret  = sum(valid_rets) / len(valid_rets) if valid_rets else 0.0

        # 벤치마크 수익률 (블렌디드)
        bench_ret = 0.0
        bench_total_w = 0.0
        for bticker, binfo in BENCHMARKS.items():
            bmonthly = prices.get(bticker, {})
            bp_cur  = bmonthly.get(ym)
            bp_next = bmonthly.get(next_ym)
            if bp_cur and bp_next and bp_cur > 0:
                bench_ret    += ((bp_next - bp_cur) / bp_cur) * binfo["weight"]
                bench_total_w += binfo["weight"]
        if bench_total_w > 0:
            bench_ret /= bench_total_w

        strategy_value  *= (1 + strategy_ret)
        benchmark_value *= (1 + bench_ret)
        portfolio_values.append(strategy_value)
        benchmark_values.append(benchmark_value)
        monthly_rets.append(strategy_ret)

        monthly_results.append({
            "ym":                ym,
            "strategy_ret":      round(strategy_ret  * 100, 2),
            "benchmark_ret":     round(bench_ret     * 100, 2),
            "strategy_value":    round(strategy_value,  2),
            "benchmark_value":   round(benchmark_value, 2),
            "selected_tickers":  selected,
            "beat_benchmark":    strategy_ret > bench_ret,
        })

        prev_selected = selected
        ym = next_ym

    # ── 성과 지표 계산 ────────────────────────────────────────────────────────
    total_months = len(monthly_results)
    if total_months == 0:
        return {"error": "데이터 부족 — 최소 13개월 필요"}

    # 누적 수익률
    cumul_strategy  = (strategy_value  - 100.0)
    cumul_benchmark = (benchmark_value - 100.0)

    # CAGR (연환산)
    years_actual = total_months / 12.0
    cagr_strat  = ((strategy_value  / 100.0) ** (1 / years_actual) - 1) * 100 if years_actual > 0 else 0
    cagr_bench  = ((benchmark_value / 100.0) ** (1 / years_actual) - 1) * 100 if years_actual > 0 else 0

    # 샤프 지수 (월간 수익률 기준)
    if monthly_rets:
        rf_monthly = (1 + RISK_FREE / 100) ** (1/12) - 1
        excess_monthly = [r - rf_monthly for r in monthly_rets]
        avg_excess = sum(excess_monthly) / len(excess_monthly)
        std_excess = (sum((r - avg_excess) ** 2 for r in excess_monthly) / len(excess_monthly)) ** 0.5
        sharpe = (avg_excess / std_excess * math.sqrt(12)) if std_excess > 0 else 0.0
    else:
        sharpe = 0.0

    # MDD
    def calc_mdd(values: list) -> float:
        max_val = values[0]
        mdd = 0.0
        for v in values:
            max_val = max(max_val, v)
            mdd = min(mdd, (v - max_val) / max_val * 100)
        return round(mdd, 2)

    mdd_strat = calc_mdd(portfolio_values)
    mdd_bench = calc_mdd(benchmark_values)

    win_months = sum(1 for r in monthly_results if r["beat_benchmark"])

    return {
        "monthly":          monthly_results,
        "cumulative_rets":  {"strategy": round(cumul_strategy, 2),
                             "benchmark": round(cumul_benchmark, 2)},
        "cagr":             {"strategy": round(cagr_strat, 2),
                             "benchmark": round(cagr_bench, 2)},
        "sharpe":           round(sharpe, 3),
        "mdd":              mdd_strat,
        "benchmark_mdd":    mdd_bench,
        "excess_return":    round(cumul_strategy - cumul_benchmark, 2),
        "win_months":       win_months,
        "total_months":     total_months,
        "top_n":            top_n,
        "years":            years,
        "start_ym":         strategy_start_ym,
        "end_ym":           end_ym,
    }


# ══════════════════════════════════════════════════════════════════════════════
# 4. HTML 리포트
# ══════════════════════════════════════════════════════════════════════════════

def build_backtest_html(result: dict, date_str: str) -> str:
    if "error" in result:
        return f"<html><body><p>{result['error']}</p></body></html>"

    months        = result["monthly"]
    cumul         = result["cumulative_rets"]
    cagr          = result["cagr"]
    sharpe        = result["sharpe"]
    mdd           = result["mdd"]
    excess        = result["excess_return"]
    win_months    = result["win_months"]
    total_months  = result["total_months"]
    bench_mdd     = result["benchmark_mdd"]

    # 월별 데이터 JS
    labels  = [m["ym"] for m in months]
    strat_v = [m["strategy_value"] for m in months]
    bench_v = [m["benchmark_value"] for m in months]
    labels_js  = json.dumps(labels)
    strat_js   = json.dumps(strat_v)
    bench_js   = json.dumps(bench_v)

    # 성과 색상
    excess_col  = "#16a34a" if excess >= 0 else "#dc2626"
    sharpe_col  = "#16a34a" if sharpe >= 0.5 else "#d97706" if sharpe >= 0 else "#dc2626"
    mdd_col     = "#16a34a" if abs(mdd) < 15 else "#d97706" if abs(mdd) < 25 else "#dc2626"

    # 선택 빈도 집계
    freq: dict = {}
    for m in months:
        for t in m.get("selected_tickers", []):
            freq[t] = freq.get(t, 0) + 1
    top_freq = sorted(freq.items(), key=lambda x: -x[1])[:8]
    etf_name_map = {e["ticker"]: e["name"] for e in BACKTEST_UNIVERSE}
    freq_rows = "".join(
        f'<tr><td style="padding:6px 10px;color:#cbd5e1">{etf_name_map.get(t, t)}</td>'
        f'<td style="padding:6px 10px;text-align:right;color:#94a3b8">{c}회</td>'
        f'<td style="padding:6px 10px;text-align:right;color:#64748b">'
        f'{c/total_months*100:.0f}%</td></tr>'
        for t, c in top_freq
    )

    # 월별 성과 테이블 (최근 12개월)
    recent = months[-12:]
    month_rows = "".join(
        f'<tr style="background:{"#1a2035" if i%2==0 else ""};">'
        f'<td style="padding:5px 10px;color:#cbd5e1;font-size:0.82em">{m["ym"]}</td>'
        f'<td style="padding:5px 10px;text-align:right;color:{"#16a34a" if m["strategy_ret"]>=0 else "#dc2626"};font-weight:700;font-size:0.82em">{m["strategy_ret"]:+.1f}%</td>'
        f'<td style="padding:5px 10px;text-align:right;color:{"#16a34a" if m["benchmark_ret"]>=0 else "#dc2626"};font-size:0.82em">{m["benchmark_ret"]:+.1f}%</td>'
        f'<td style="padding:5px 10px;text-align:center;font-size:0.8em">{"✅" if m["beat_benchmark"] else "❌"}</td>'
        f'<td style="padding:5px 10px;color:#64748b;font-size:0.75em">'
        f'{", ".join(etf_name_map.get(t, t)[:6] for t in m.get("selected_tickers", [])[:3])}</td>'
        f'</tr>'
        for i, m in enumerate(reversed(recent))
    )

    return f"""<!DOCTYPE html>
<html lang="ko">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>모멘텀 전략 백테스팅 — {date_str}</title>
  <script src="https://cdnjs.cloudflare.com/ajax/libs/Chart.js/4.4.0/chart.umd.min.js"></script>
  <style>
    *{{box-sizing:border-box;margin:0;padding:0}}
    body{{font-family:-apple-system,'Malgun Gothic',sans-serif;background:#0f1117;color:#e2e8f0;padding:20px;font-size:14px}}
    .card{{background:#161b2e;border-radius:14px;padding:20px;border:1px solid #1e293b;margin-bottom:16px}}
    h2{{font-size:0.9em;font-weight:700;color:#94a3b8;margin-bottom:14px}}
    table{{width:100%;border-collapse:collapse}}
    th{{padding:8px 10px;font-size:0.78em;color:#475569;font-weight:600;text-align:left;border-bottom:1px solid #1e293b}}
  </style>
</head>
<body>
  <div style="max-width:1000px;margin:0 auto">
    <!-- 헤더 -->
    <div style="background:linear-gradient(135deg,#1e3a5f,#7c3aed);color:white;border-radius:16px;padding:22px 26px;margin-bottom:20px">
      <h1 style="font-size:1.25em;font-weight:800;margin-bottom:6px">📈 모멘텀 전략 백테스팅 (Phase C-3)</h1>
      <div style="font-size:0.82em;opacity:.7">{result["start_ym"]} ~ {result["end_ym"]} | 총 {total_months}개월 | 상위 {result["top_n"]}개 ETF 동일비중</div>
    </div>

    <!-- KPI 카드 -->
    <div style="display:grid;grid-template-columns:repeat(3,1fr);gap:12px;margin-bottom:16px">
      <div class="card" style="text-align:center">
        <div style="font-size:0.75em;color:#64748b;margin-bottom:6px">전략 누적 수익률</div>
        <div style="font-size:2em;font-weight:800;color:{"#16a34a" if cumul["strategy"]>=0 else "#dc2626"}">{cumul["strategy"]:+.1f}%</div>
        <div style="font-size:0.78em;color:#475569;margin-top:4px">벤치마크 {cumul["benchmark"]:+.1f}%</div>
        <div style="font-size:0.82em;font-weight:700;color:{excess_col};margin-top:4px">초과수익 {excess:+.1f}%p</div>
      </div>
      <div class="card" style="text-align:center">
        <div style="font-size:0.75em;color:#64748b;margin-bottom:6px">연환산 수익률 (CAGR)</div>
        <div style="font-size:2em;font-weight:800;color:{"#16a34a" if cagr["strategy"]>=0 else "#dc2626"}">{cagr["strategy"]:+.1f}%</div>
        <div style="font-size:0.78em;color:#475569;margin-top:4px">벤치마크 {cagr["benchmark"]:+.1f}%</div>
        <div style="font-size:0.82em;color:#60a5fa;margin-top:4px">샤프지수 <span style="color:{sharpe_col};font-weight:700">{sharpe:.3f}</span></div>
      </div>
      <div class="card" style="text-align:center">
        <div style="font-size:0.75em;color:#64748b;margin-bottom:6px">최대 낙폭 (MDD)</div>
        <div style="font-size:2em;font-weight:800;color:{mdd_col}">{mdd:.1f}%</div>
        <div style="font-size:0.78em;color:#475569;margin-top:4px">벤치마크 {bench_mdd:.1f}%</div>
        <div style="font-size:0.82em;color:#94a3b8;margin-top:4px">벤치마크 초과 {win_months}/{total_months}개월</div>
      </div>
    </div>

    <!-- 누적 수익률 차트 -->
    <div class="card">
      <h2>📊 누적 수익률 추이 (기준: 100)</h2>
      <canvas id="perf-chart" height="300"></canvas>
    </div>

    <!-- 선택 빈도 + 월별 성과 -->
    <div style="display:grid;grid-template-columns:1fr 1.5fr;gap:12px">
      <div class="card">
        <h2>🏆 ETF 선택 빈도 (상위 8개)</h2>
        <table>
          <thead><tr><th>ETF</th><th style="text-align:right">선택</th><th style="text-align:right">비율</th></tr></thead>
          <tbody>{freq_rows}</tbody>
        </table>
      </div>
      <div class="card">
        <h2>📅 최근 12개월 월별 성과</h2>
        <table>
          <thead><tr><th>월</th><th style="text-align:right">전략</th><th style="text-align:right">벤치</th><th style="text-align:center">초과</th><th>선택 ETF</th></tr></thead>
          <tbody>{month_rows}</tbody>
        </table>
      </div>
    </div>

    <!-- 주석 -->
    <div style="background:#1c1917;border:1px solid #44403c;border-radius:8px;padding:12px 16px;margin-top:12px;font-size:0.78em;color:#78716c">
      ⚙ 전략: 3M×0.4+6M×0.3+(12-1M)×0.3 복합 모멘텀 → 상위 {result["top_n"]}개 동일비중 | 매월 리밸런싱<br>
      벤치마크: KODEX 200 50% + TIGER S&P500 50% 블렌디드 | 무위험이자율 {RISK_FREE}% (샤프지수 계산)<br>
      ⚠️ 과거 성과는 미래 수익을 보장하지 않습니다. 거래비용 미포함.
    </div>

    <div style="text-align:center;color:#334155;font-size:0.75em;padding:12px 0">{date_str} | Phase C-3 Momentum Backtest</div>
  </div>

  <script>
    const ctx = document.getElementById('perf-chart').getContext('2d');
    new Chart(ctx, {{
      type: 'line',
      data: {{
        labels: {labels_js},
        datasets: [
          {{
            label: '모멘텀 전략',
            data: {strat_js},
            borderColor: '#3b82f6',
            backgroundColor: 'rgba(59,130,246,0.08)',
            borderWidth: 2.5,
            pointRadius: 0,
            fill: true,
          }},
          {{
            label: '블렌디드 벤치마크',
            data: {bench_js},
            borderColor: '#6b7280',
            borderWidth: 1.5,
            borderDash: [5,4],
            pointRadius: 0,
          }},
        ]
      }},
      options: {{
        responsive: true,
        plugins: {{
          legend: {{ labels: {{ color: '#94a3b8', font: {{ size: 12 }} }} }},
        }},
        scales: {{
          x: {{ ticks: {{ color: '#475569', maxTicksLimit: 12 }}, grid: {{ color: '#1e293b' }} }},
          y: {{ ticks: {{ color: '#475569' }}, grid: {{ color: '#1e293b' }} }},
        }},
      }}
    }});
  </script>
</body>
</html>"""


# ══════════════════════════════════════════════════════════════════════════════
# 5. 메인
# ══════════════════════════════════════════════════════════════════════════════

def main():
    args      = sys.argv[1:]
    years     = int(next((args[i+1] for i, a in enumerate(args) if a == "--years"), 3))
    top_n     = int(next((args[i+1] for i, a in enumerate(args) if a == "--top"),   TOP_N))
    open_html = "--html" in args
    mock      = "--mock" in args or not PYKRX_OK

    date_str  = datetime.now().strftime("%Y-%m-%d")

    print(f"\n{'='*60}")
    print(f"  모멘텀 전략 백테스팅 v1.0 — Phase C-3")
    print(f"  {date_str} | {years}년 | 상위 {top_n}개 ETF")
    print(f"{'='*60}")

    if not PYKRX_OK and not mock:
        print("  ⚠️  pykrx 미설치 — --mock 모드로 실행")
        mock = True

    if mock:
        print("  [MOCK] 더미 데이터로 백테스팅 실행")

    # 시세 수집
    prices = fetch_all_prices(years=years, mock=mock)

    # 백테스팅
    print(f"\n  🔄 모멘텀 전략 시뮬레이션 중...")
    result = run_backtest(prices, years=years, top_n=top_n)

    if "error" in result:
        print(f"  ❌ {result['error']}")
        return

    # 결과 출력
    cumul  = result["cumulative_rets"]
    cagr   = result["cagr"]
    print(f"\n  {'─'*45}")
    print(f"  {'전략 누적 수익률':18}: {cumul['strategy']:+.1f}% "
          f"(벤치마크 {cumul['benchmark']:+.1f}%)")
    print(f"  {'연환산 수익률 (CAGR)':18}: {cagr['strategy']:+.1f}% "
          f"(벤치마크 {cagr['benchmark']:+.1f}%)")
    print(f"  {'초과 수익률':18}: {result['excess_return']:+.1f}%p")
    print(f"  {'샤프 지수':18}: {result['sharpe']:.3f}")
    print(f"  {'최대 낙폭 (MDD)':18}: {result['mdd']:.1f}% "
          f"(벤치마크 {result['benchmark_mdd']:.1f}%)")
    print(f"  {'벤치마크 초과 월수':18}: {result['win_months']}/{result['total_months']}개월")

    # JSON 저장
    ts = datetime.now().strftime("%Y%m%d_%H%M")
    json_path = os.path.join(DATA_DIR, f"momentum_backtest_{ts}.json")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print(f"\n  📁 결과 JSON: {json_path}")

    # HTML 저장
    html_path = os.path.join(DATA_DIR, f"momentum_backtest_{ts}.html")
    with open(html_path, "w", encoding="utf-8") as f:
        f.write(build_backtest_html(result, date_str))
    print(f"  📄 결과 HTML: {html_path}")

    if open_html:
        subprocess.Popen(["open", html_path])
    print()


if __name__ == "__main__":
    main()
