"""
백테스팅 엔진 — DC형 퇴직연금 ETF 투자 시스템
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

과거 시세 데이터로 현재 포트폴리오 전략의 성과를 시뮬레이션합니다.

실행 방법:
  python backtest.py                        # 3년 백테스트 (기본)
  python backtest.py --years 5              # 5년 백테스트
  python backtest.py --rebalance quarterly  # 분기 리밸런싱
  python backtest.py --mock                 # 네트워크 없이 테스트

출력:
  data/backtest_YYYYMMDD_HHMM.json   결과 JSON
  data/backtest_YYYYMMDD_HHMM.html   시각화 리포트
"""

import json
import os
import sys
import math
from datetime import datetime, timedelta, date

PIPELINE_DIR  = os.path.dirname(os.path.abspath(__file__))
DATA_DIR      = os.path.join(PIPELINE_DIR, "..", "data")


# ── 포트폴리오 정의 ───────────────────────────────────────────────────────────
def load_holdings():
    """holdings_config.json 또는 기본값 로드"""
    path = os.path.join(DATA_DIR, "holdings_config.json")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            cfg = json.load(f)
        return cfg["holdings"]
    # 폴백 기본 포트폴리오
    return [
        {"ticker": "442580", "name": "PLUS 글로벌HBM반도체",   "class": "risk",  "value": 85_971_375},
        {"ticker": "487240", "name": "KODEX AI전력핵심설비",    "class": "risk",  "value": 43_769_445},
        {"ticker": "102970", "name": "KODEX 증권",              "class": "risk",  "value": 25_856_250},
        {"ticker": "445290", "name": "KODEX 로봇액티브",        "class": "risk",  "value": 22_147_650},
        {"ticker": "360750", "name": "TIGER 미국S&P500",        "class": "risk",  "value": 28_111_050},
        {"ticker": "485540", "name": "KODEX 미국AI테크TOP10",   "class": "risk",  "value": 23_307_165},
        {"ticker": "0177N0", "name": "KODEX 삼성전자SK하이닉스채권혼합50", "class": "safe", "value": 37_477_440},
    ]


# 비교 벤치마크
BENCHMARKS = {
    "KOSPI": "KS11",
    "S&P500": "S&P500",
    "KOSDAQ": "KQ11",
}


# ── 1. 시세 데이터 수집 ───────────────────────────────────────────────────────
def fetch_prices(tickers, start_date, end_date, mock=False):
    """
    {ticker: pd.Series(날짜→종가)} 반환
    ETF가 상장 이전이면 가능한 최대 기간 사용
    """
    if mock:
        return _mock_prices(tickers, start_date, end_date)

    try:
        import FinanceDataReader as fdr
        import pandas as pd
    except ImportError:
        raise ImportError("pip install finance-datareader --break-system-packages")

    prices = {}
    for ticker in tickers:
        try:
            df = fdr.DataReader(ticker, start_date.strftime("%Y-%m-%d"),
                                end_date.strftime("%Y-%m-%d"))
            if df.empty:
                print(f"  [경고] {ticker} 데이터 없음")
                continue
            close_col = next((c for c in df.columns
                              if c.lower() in ("close", "종가")), df.columns[0])
            s = df[close_col].dropna()
            s.index = pd.to_datetime(s.index)
            prices[ticker] = s
            avail_start = s.index[0].strftime("%Y-%m-%d")
            print(f"  ✓ {ticker}  {avail_start} ~ {s.index[-1].strftime('%Y-%m-%d')}  {len(s)}일")
        except Exception as e:
            print(f"  [오류] {ticker}: {e}")

    return prices


def _mock_prices(tickers, start_date, end_date):
    """네트워크 없이 랜덤워크 가격 생성 (테스트용)"""
    import random
    random.seed(42)
    prices = {}
    days = (end_date - start_date).days

    # ETF별 연간 수익률 가정 (mock)
    annualized = {
        "442580": 0.28, "487240": 0.22, "102970": 0.12,
        "445290": 0.15, "360750": 0.14, "485540": 0.18,
        "0177N0": 0.07, "KS11": 0.08, "S&P500": 0.13, "KQ11": 0.06,
    }

    for ticker in tickers:
        mu = annualized.get(ticker, 0.10) / 252
        sigma = 0.22 / math.sqrt(252)
        base = 10000
        series = {}
        price = base
        for i in range(days + 1):
            d = start_date + timedelta(days=i)
            if d.weekday() < 5:  # 평일만
                price *= math.exp(mu + sigma * (random.gauss(0, 1)))
                series[d] = round(price, 0)
        if series:
            prices[ticker] = series
    return prices


# ── 2. 백테스트 시뮬레이션 ────────────────────────────────────────────────────
def run_simulation(holdings, prices, start_date, end_date, rebalance_freq="monthly"):
    """
    초기 투자금을 현재 비중대로 배분 후 주기적 리밸런싱 시뮬레이션

    rebalance_freq: "monthly" | "quarterly" | "biannual" | "annual" | "none"
    """
    # ETF만 추출 (현금, 이율보증형 제외)
    etf_holdings = [h for h in holdings
                    if h["ticker"] not in ("CASH", "CASH_GUARANTEED")
                    and h["ticker"] in prices]

    if not etf_holdings:
        raise ValueError("유효한 ETF 시세 데이터가 없습니다.")

    total_current = sum(h["value"] for h in etf_holdings)
    target_weights = {h["ticker"]: h["value"] / total_current
                      for h in etf_holdings}

    # 초기 투자금 — 현재 포트폴리오 총액 기준 (시뮬레이션용으로 정규화)
    initial_capital = total_current

    # 공통 날짜 생성 (모든 ETF 데이터가 존재하는 날짜)
    all_dates = sorted(set.intersection(
        *[set(prices[h["ticker"]].keys()) for h in etf_holdings]
    ))
    # 기간 필터
    def in_range(d):
        dd = d.date() if hasattr(d, "date") else d
        return start_date <= dd <= end_date
    all_dates = [d for d in all_dates if in_range(d)]

    if len(all_dates) < 20:
        raise ValueError(f"공통 데이터 일수 부족: {len(all_dates)}일 (최소 20일 필요)")

    # 날짜를 date 타입으로 통일
    def to_date(x):
        return x.date() if hasattr(x, "date") else x

    all_dates = [to_date(d) for d in all_dates]
    all_dates = sorted(set(all_dates))

    # 가격 딕셔너리 date 키로 통일
    price_map = {}
    for ticker in [h["ticker"] for h in etf_holdings]:
        price_map[ticker] = {to_date(k): v for k, v in prices[ticker].items()}

    # 리밸런싱 날짜 계산
    rebal_months = {"monthly": 1, "quarterly": 3, "biannual": 6, "annual": 12, "none": 999}
    freq_months = rebal_months.get(rebalance_freq, 1)

    def should_rebalance(d, last_rebal):
        if last_rebal is None:
            return True
        months_diff = (d.year - last_rebal.year) * 12 + d.month - last_rebal.month
        return months_diff >= freq_months

    # 시뮬레이션
    first_date = all_dates[0]
    init_prices = {h["ticker"]: price_map[h["ticker"]][first_date]
                   for h in etf_holdings}

    # 초기 수량 배분
    shares = {}
    for h in etf_holdings:
        alloc = initial_capital * target_weights[h["ticker"]]
        shares[h["ticker"]] = alloc / init_prices[h["ticker"]]

    portfolio_values = []
    rebal_dates = []
    last_rebal = None

    for d in all_dates:
        # 현재 포트폴리오 가치
        val = sum(shares[h["ticker"]] * price_map[h["ticker"]][d]
                  for h in etf_holdings)

        # 리밸런싱
        if should_rebalance(d, last_rebal) and rebalance_freq != "none":
            cur_prices = {h["ticker"]: price_map[h["ticker"]][d] for h in etf_holdings}
            for h in etf_holdings:
                alloc = val * target_weights[h["ticker"]]
                shares[h["ticker"]] = alloc / cur_prices[h["ticker"]]
            last_rebal = d
            rebal_dates.append(d.isoformat())

        portfolio_values.append({"date": d.isoformat(), "value": round(val, 0)})

    return portfolio_values, rebal_dates, initial_capital, target_weights


# ── 3. 성과 지표 계산 ─────────────────────────────────────────────────────────
def calc_metrics(portfolio_values, initial_capital):
    vals = [p["value"] for p in portfolio_values]
    dates = [datetime.strptime(p["date"], "%Y-%m-%d").date() for p in portfolio_values]

    final_val  = vals[-1]
    total_days = (dates[-1] - dates[0]).days

    # CAGR
    years = total_days / 365.25
    cagr  = ((final_val / initial_capital) ** (1 / years) - 1) * 100 if years > 0 else 0

    # MDD
    peak = vals[0]
    mdd  = 0.0
    for v in vals:
        if v > peak:
            peak = v
        dd = (v - peak) / peak * 100
        if dd < mdd:
            mdd = dd

    # 일간 수익률 → 변동성·샤프
    daily_rets = [(vals[i] - vals[i-1]) / vals[i-1]
                  for i in range(1, len(vals)) if vals[i-1] > 0]

    if daily_rets:
        avg_daily  = sum(daily_rets) / len(daily_rets)
        variance   = sum((r - avg_daily) ** 2 for r in daily_rets) / len(daily_rets)
        vol_annual = (variance ** 0.5) * (252 ** 0.5) * 100
        risk_free  = 0.035  # 연 3.5% 가정
        sharpe     = ((avg_daily * 252 - risk_free) / (vol_annual / 100)) if vol_annual > 0 else 0
    else:
        vol_annual = 0
        sharpe     = 0

    # 총 수익률
    total_return = (final_val / initial_capital - 1) * 100
    # 손익 금액
    pnl = final_val - initial_capital

    return {
        "start_date":    dates[0].isoformat(),
        "end_date":      dates[-1].isoformat(),
        "total_days":    total_days,
        "years":         round(years, 2),
        "initial_value": round(initial_capital, 0),
        "final_value":   round(final_val, 0),
        "total_return":  round(total_return, 2),
        "pnl":           round(pnl, 0),
        "cagr":          round(cagr, 2),
        "mdd":           round(mdd, 2),
        "vol_annual":    round(vol_annual, 2),
        "sharpe":        round(sharpe, 3),
    }


# ── 4. 벤치마크 비교 ──────────────────────────────────────────────────────────
def calc_benchmark_metrics(prices, bench_tickers, start_date, end_date):
    results = {}
    for name, ticker in bench_tickers.items():
        if ticker not in prices:
            continue
        p = {k.date() if hasattr(k, "date") else k: v
             for k, v in prices[ticker].items()}
        p_sorted = sorted(p.items())
        p_sorted = [(d, v) for d, v in p_sorted
                    if start_date <= d <= end_date]
        if len(p_sorted) < 2:
            continue
        init_v, final_v = p_sorted[0][1], p_sorted[-1][1]
        days   = (p_sorted[-1][0] - p_sorted[0][0]).days
        years  = days / 365.25
        cagr   = ((final_v / init_v) ** (1 / years) - 1) * 100 if years > 0 else 0

        # MDD
        peak = init_v; mdd = 0.0
        for _, v in p_sorted:
            if v > peak: peak = v
            dd = (v - peak) / peak * 100
            if dd < mdd: mdd = dd

        daily_vals = [v for _, v in p_sorted]
        daily_rets = [(daily_vals[i] - daily_vals[i-1]) / daily_vals[i-1]
                      for i in range(1, len(daily_vals))]
        if daily_rets:
            avg = sum(daily_rets) / len(daily_rets)
            var = sum((r - avg) ** 2 for r in daily_rets) / len(daily_rets)
            vol = (var ** 0.5) * (252 ** 0.5) * 100
            sharpe = ((avg * 252 - 0.035) / (vol / 100)) if vol > 0 else 0
        else:
            vol = 0; sharpe = 0

        results[name] = {
            "total_return": round((final_v / init_v - 1) * 100, 2),
            "cagr":         round(cagr, 2),
            "mdd":          round(mdd, 2),
            "vol_annual":   round(vol, 2),
            "sharpe":       round(sharpe, 3),
            "series":       [{"date": d.isoformat(), "value": round(v / init_v * 100, 2)}
                             for d, v in p_sorted],
        }
    return results


# ── 5. HTML 리포트 생성 ───────────────────────────────────────────────────────
def build_html_report(metrics, portfolio_values, benchmarks, rebal_dates,
                      target_weights, holdings, rebalance_freq, years):
    initial = metrics["initial_value"]
    # 정규화 (100 기준)
    norm_portfolio = [{"date": p["date"], "value": round(p["value"] / initial * 100, 2)}
                      for p in portfolio_values]

    mdd_color   = "#dc3545" if metrics["mdd"] < -20 else "#ea580c" if metrics["mdd"] < -10 else "#16a34a"
    cagr_color  = "#16a34a" if metrics["cagr"] > 10 else "#ea580c" if metrics["cagr"] > 5 else "#dc3545"
    sharpe_color= "#16a34a" if metrics["sharpe"] > 1 else "#ea580c" if metrics["sharpe"] > 0.5 else "#dc3545"

    # 종목별 비중 (도넛 차트용)
    etf_list = [h for h in holdings if h["ticker"] in target_weights]
    donut_labels = json.dumps([h["name"].replace("KODEX ", "K.").replace("TIGER ", "T.").replace("PLUS ", "P.")
                                for h in etf_list], ensure_ascii=False)
    donut_data   = json.dumps([round(target_weights[h["ticker"]] * 100, 1)
                               for h in etf_list])

    bench_datasets = []
    colors = ["#ea580c", "#7c3aed", "#0891b2"]
    for i, (name, bdata) in enumerate(benchmarks.items()):
        bench_datasets.append({
            "label": f"벤치마크({name})",
            "data": bdata["series"],
            "color": colors[i % len(colors)],
        })

    bench_rows = ""
    for name, bdata in benchmarks.items():
        vs_cagr = metrics["cagr"] - bdata["cagr"]
        sign = "+" if vs_cagr >= 0 else ""
        bench_rows += f"""<tr>
          <td>{name}</td>
          <td class='{"green" if bdata["total_return"]>=0 else "red"}'>{bdata["total_return"]:+.1f}%</td>
          <td class='{"green" if bdata["cagr"]>=0 else "red"}'>{bdata["cagr"]:+.1f}%</td>
          <td class='red'>{bdata["mdd"]:.1f}%</td>
          <td>{bdata["vol_annual"]:.1f}%</td>
          <td class='{"green" if bdata["sharpe"]>0.5 else "red"}'>{bdata["sharpe"]:.2f}</td>
          <td class='{"green" if vs_cagr>=0 else "red"}'>{sign}{vs_cagr:.1f}%p</td>
        </tr>"""

    series_js = json.dumps(norm_portfolio)
    bench_js  = json.dumps(bench_datasets, ensure_ascii=False)
    run_at    = datetime.now().strftime("%Y-%m-%d %H:%M")
    freq_label = {"monthly": "월간", "quarterly": "분기", "biannual": "반기",
                  "annual": "연간", "none": "없음"}.get(rebalance_freq, rebalance_freq)

    html = f"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="UTF-8">
<title>DC형 퇴직연금 백테스트 리포트 ({metrics["start_date"]} ~ {metrics["end_date"]})</title>
<script src="https://cdn.jsdelivr.net/npm/chart.js@4.5.0/dist/chart.umd.js"></script>
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
         background: #f4f6f9; color: #111; padding: 20px; }}
  .page {{ max-width: 960px; margin: 0 auto; }}
  h1 {{ font-size: 20px; margin-bottom: 4px; }}
  .subtitle {{ font-size: 12px; color: #888; margin-bottom: 20px; }}
  .kpi-grid {{ display: grid; grid-template-columns: repeat(6, 1fr); gap: 8px; margin-bottom: 16px; }}
  .kpi {{ background: #fff; border-radius: 10px; padding: 12px 14px; box-shadow: 0 1px 4px rgba(0,0,0,.06); }}
  .kpi-label {{ font-size: 10px; color: #888; text-transform: uppercase; letter-spacing: .05em; margin-bottom: 3px; }}
  .kpi-value {{ font-size: 20px; font-weight: 800; }}
  .kpi-sub {{ font-size: 10px; color: #888; margin-top: 2px; }}
  .card {{ background: #fff; border-radius: 10px; padding: 16px; box-shadow: 0 1px 4px rgba(0,0,0,.06); margin-bottom: 14px; }}
  .card h3 {{ font-size: 13px; font-weight: 700; margin-bottom: 12px; }}
  .chart-wrap {{ position: relative; height: 260px; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 12px; }}
  th {{ background: #f8f9fa; padding: 8px 10px; text-align: left; font-size: 10px;
        color: #666; text-transform: uppercase; letter-spacing: .04em; }}
  td {{ padding: 8px 10px; border-bottom: 1px solid #f0f0f0; }}
  tr:last-child td {{ border-bottom: none; }}
  .green {{ color: #16a34a; font-weight: 700; }}
  .red {{ color: #dc3545; }}
  .orange {{ color: #ea580c; }}
  .footer {{ text-align: center; font-size: 10px; color: #aaa; margin-top: 20px; }}
  .two-col {{ display: grid; grid-template-columns: 1fr 1fr; gap: 14px; }}
  .badge {{ display: inline-block; font-size: 10px; padding: 2px 8px;
            border-radius: 10px; font-weight: 700; background:#dbeafe; color:#1d4ed8; }}
  .warn {{ background: #fffbeb; border-left: 4px solid #f59e0b; border-radius: 0 8px 8px 0;
           padding: 10px 14px; margin-bottom: 14px; font-size: 12px; color: #78350f; }}
</style>
</head>
<body>
<div class="page">
  <h1>📊 DC형 퇴직연금 백테스트 리포트</h1>
  <div class="subtitle">기간: {metrics["start_date"]} ~ {metrics["end_date"]} ({metrics["years"]}년) · 리밸런싱: {freq_label} · 분석: {run_at}</div>

  <div class="kpi-grid">
    <div class="kpi">
      <div class="kpi-label">총 수익률</div>
      <div class="kpi-value" style="color:{'#16a34a' if metrics['total_return']>=0 else '#dc3545'}">{metrics['total_return']:+.1f}%</div>
      <div class="kpi-sub">{metrics['years']}년간</div>
    </div>
    <div class="kpi">
      <div class="kpi-label">CAGR (연복리)</div>
      <div class="kpi-value" style="color:{cagr_color}">{metrics['cagr']:+.1f}%</div>
      <div class="kpi-sub">연환산</div>
    </div>
    <div class="kpi">
      <div class="kpi-label">MDD (최대손실)</div>
      <div class="kpi-value" style="color:{mdd_color}">{metrics['mdd']:.1f}%</div>
      <div class="kpi-sub">낙폭 최대치</div>
    </div>
    <div class="kpi">
      <div class="kpi-label">샤프 지수</div>
      <div class="kpi-value" style="color:{sharpe_color}">{metrics['sharpe']:.2f}</div>
      <div class="kpi-sub">리스크 조정 수익</div>
    </div>
    <div class="kpi">
      <div class="kpi-label">연간 변동성</div>
      <div class="kpi-value">{metrics['vol_annual']:.1f}%</div>
      <div class="kpi-sub">표준편차</div>
    </div>
    <div class="kpi">
      <div class="kpi-label">리밸런싱 횟수</div>
      <div class="kpi-value">{len(rebal_dates)}회</div>
      <div class="kpi-sub">{freq_label} 기준</div>
    </div>
  </div>

  {'<div class="warn">⚠️ ETF 일부 상장 이전 기간 포함 — 해당 구간은 실제 수익률과 다를 수 있습니다.</div>' if metrics["years"] > 3 else ""}

  <!-- 누적 수익률 차트 -->
  <div class="card">
    <h3>📈 누적 수익률 비교 (기준 = 100)</h3>
    <div class="chart-wrap"><canvas id="lineChart"></canvas></div>
  </div>

  <div class="two-col">
    <!-- 종목 비중 -->
    <div class="card">
      <h3>🥧 포트폴리오 구성 (시뮬레이션 기준)</h3>
      <div class="chart-wrap" style="height:200px"><canvas id="donutChart"></canvas></div>
    </div>

    <!-- 벤치마크 비교 -->
    <div class="card">
      <h3>⚖️ 벤치마크 비교</h3>
      <table>
        <thead><tr>
          <th>지수</th><th>수익률</th><th>CAGR</th><th>MDD</th><th>변동성</th><th>샤프</th><th>전략 대비</th>
        </tr></thead>
        <tbody>
          <tr style="background:#eff6ff">
            <td><strong>📌 전략</strong></td>
            <td class="{'green' if metrics['total_return']>=0 else 'red'}">{metrics['total_return']:+.1f}%</td>
            <td class="{'green' if metrics['cagr']>=0 else 'red'}">{metrics['cagr']:+.1f}%</td>
            <td class="red">{metrics['mdd']:.1f}%</td>
            <td>{metrics['vol_annual']:.1f}%</td>
            <td class="{'green' if metrics['sharpe']>0.5 else 'red'}">{metrics['sharpe']:.2f}</td>
            <td>—</td>
          </tr>
          {bench_rows}
        </tbody>
      </table>
    </div>
  </div>

  <!-- 종목별 비중 테이블 -->
  <div class="card">
    <h3>📋 종목별 목표 비중 (백테스트 적용)</h3>
    <table>
      <thead><tr><th>종목명</th><th>구분</th><th>목표 비중</th></tr></thead>
      <tbody>
        {"".join(f'''<tr>
          <td>{h["name"]}</td>
          <td><span class="badge" style="background:{'#dbeafe' if h['class']=='safe' else '#fef9c3'};color:{'#1d4ed8' if h['class']=='safe' else '#854d0e'}">
            {'안전' if h['class']=='safe' else '위험'}</span></td>
          <td><strong>{target_weights[h["ticker"]]*100:.1f}%</strong></td>
        </tr>''' for h in etf_list)}
      </tbody>
    </table>
  </div>

  <div class="footer">DC형 퇴직연금 ETF 투자 시스템 · 백테스트 결과는 과거 성과이며 미래를 보장하지 않습니다.</div>
</div>

<script>
const series   = {series_js};
const benches  = {bench_js};

// 누적 수익률 차트
const allDates = series.map(d => d.date);
const allLabels = allDates.filter((_, i) => i % Math.max(1, Math.floor(allDates.length/12)) === 0);

const datasets = [{{
  label: '📌 전략 포트폴리오',
  data: series.map(d => ({{ x: d.date, y: d.value }})),
  borderColor: '#2563eb', backgroundColor: 'rgba(37,99,235,.08)',
  fill: true, tension: 0.3, pointRadius: 0, borderWidth: 2.5,
}}];
benches.forEach(b => {{
  datasets.push({{
    label: b.label,
    data: b.data.map(d => ({{ x: d.date, y: d.value }})),
    borderColor: b.color, backgroundColor: 'transparent',
    fill: false, tension: 0.3, pointRadius: 0, borderWidth: 1.5,
    borderDash: [5, 3],
  }});
}});

// x축: 카테고리 방식 (date adapter 불필요), 12개 간격으로 레이블
const step = Math.max(1, Math.floor(series.length / 12));
const catLabels = series.map((d, i) => i % step === 0 ? d.date.slice(2, 7) : '');
const lineDatasets = [{{
  label: '📌 전략 포트폴리오',
  data: series.map(d => d.value),
  borderColor: '#2563eb', backgroundColor: 'rgba(37,99,235,.08)',
  fill: true, tension: 0.3, pointRadius: 0, borderWidth: 2.5,
}}];
benches.forEach((b, i) => {{
  const colors = ['#ea580c','#7c3aed','#0891b2'];
  lineDatasets.push({{
    label: b.label,
    data: b.data.map(d => d.value),
    borderColor: colors[i % colors.length],
    backgroundColor: 'transparent',
    fill: false, tension: 0.3, pointRadius: 0, borderWidth: 1.5,
    borderDash: [5, 3],
  }});
}});
new Chart(document.getElementById('lineChart'), {{
  type: 'line',
  data: {{ labels: catLabels, datasets: lineDatasets }},
  options: {{
    responsive: true, maintainAspectRatio: false,
    plugins: {{ legend: {{ position: 'top', labels: {{ font: {{ size: 11 }} }} }} }},
    scales: {{
      x: {{ ticks: {{ font: {{ size: 10 }}, maxRotation: 0 }} }},
      y: {{ ticks: {{ callback: v => v.toFixed(0), font: {{ size: 10 }} }} }},
    }},
  }},
}});

// 도넛 차트
const COLORS = ['#2563eb','#16a34a','#dc3545','#ea580c','#7c3aed','#0891b2','#d97706','#db2777','#4d7c0f'];
new Chart(document.getElementById('donutChart'), {{
  type: 'doughnut',
  data: {{
    labels: {donut_labels},
    datasets: [{{ data: {donut_data}, backgroundColor: COLORS, borderWidth: 2, borderColor: '#fff' }}]
  }},
  options: {{
    responsive: true, maintainAspectRatio: false,
    plugins: {{ legend: {{ position: 'right', labels: {{ font: {{ size: 10 }}, boxWidth: 12 }} }} }},
  }},
}});
</script>
</body>
</html>"""
    return html


# ── 6. 메인 ──────────────────────────────────────────────────────────────────
def run(years=3, rebalance_freq="monthly", mock=False, output_dir=DATA_DIR):
    print(f"\n{'━'*55}")
    print(f"  DC형 퇴직연금 백테스팅 엔진")
    print(f"  기간: {years}년  리밸런싱: {rebalance_freq}  {'[MOCK]' if mock else '[LIVE]'}")
    print(f"{'━'*55}")

    end_date   = date.today()
    start_date = date(end_date.year - years, end_date.month, end_date.day)

    holdings = load_holdings()
    etf_tickers = [h["ticker"] for h in holdings
                   if h["ticker"] not in ("CASH", "CASH_GUARANTEED")]
    bench_tickers_all = list(BENCHMARKS.values())
    all_tickers = etf_tickers + bench_tickers_all

    print(f"\n  [1/4] 시세 데이터 수집 중... ({len(all_tickers)}개)")
    prices = fetch_prices(all_tickers, start_date, end_date, mock=mock)

    print(f"\n  [2/4] 리밸런싱 시뮬레이션 ({rebalance_freq}) ...")
    portfolio_values, rebal_dates, initial_capital, target_weights = run_simulation(
        holdings, prices, start_date, end_date, rebalance_freq
    )
    print(f"  ✅ 시뮬레이션 완료 ({len(portfolio_values)}거래일, 리밸런싱 {len(rebal_dates)}회)")

    print(f"\n  [3/4] 성과 지표 계산 중...")
    metrics = calc_metrics(portfolio_values, initial_capital)
    bench_metrics = calc_benchmark_metrics(prices, BENCHMARKS, start_date, end_date)

    # 결과 출력
    print(f"\n  ┌─ 백테스트 결과 ({'MOCK' if mock else 'LIVE'}) ─────────────────────────────────┐")
    print(f"  │  기간        {metrics['start_date']} ~ {metrics['end_date']}       │")
    print(f"  │  총 수익률   {metrics['total_return']:>+8.1f}%                         │")
    print(f"  │  CAGR        {metrics['cagr']:>+8.1f}%  (연복리)                   │")
    print(f"  │  MDD         {metrics['mdd']:>8.1f}%  (최대 낙폭)                 │")
    print(f"  │  샤프 지수   {metrics['sharpe']:>8.3f}                             │")
    print(f"  │  연간 변동성 {metrics['vol_annual']:>8.1f}%                             │")
    print(f"  └──────────────────────────────────────────────────────┘")

    if bench_metrics:
        print(f"\n  벤치마크 비교:")
        for name, bm in bench_metrics.items():
            vs = metrics["cagr"] - bm["cagr"]
            sign = "+" if vs >= 0 else ""
            print(f"  {name:<10} CAGR {bm['cagr']:+.1f}%  MDD {bm['mdd']:.1f}%  "
                  f"→ 전략 우위 {sign}{vs:.1f}%p")

    print(f"\n  [4/4] 리포트 생성 중...")
    html = build_html_report(metrics, portfolio_values, bench_metrics,
                             rebal_dates, target_weights, holdings,
                             rebalance_freq, years)

    ts = datetime.now().strftime("%Y%m%d_%H%M")
    json_path = os.path.join(output_dir, f"backtest_{ts}.json")
    html_path = os.path.join(output_dir, f"backtest_{ts}.html")

    result = {
        "generated_at": datetime.now().isoformat(),
        "params": {"years": years, "rebalance_freq": rebalance_freq, "mock": mock},
        "metrics": metrics,
        "benchmarks": {k: {kk: vv for kk, vv in v.items() if kk != "series"}
                       for k, v in bench_metrics.items()},
        "rebal_dates": rebal_dates,
    }
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    with open(html_path, "w", encoding="utf-8") as f:
        f.write(html)

    print(f"  ✅ JSON: {os.path.basename(json_path)}")
    print(f"  ✅ HTML: {os.path.basename(html_path)}")
    print(f"\n  브라우저에서 열기:")
    print(f"  open \"{html_path}\"")

    return result, html_path


# ── CLI ──────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    args = sys.argv[1:]
    mock  = "--mock" in args
    years = 3
    rebal = "monthly"

    for i, a in enumerate(args):
        if a == "--years" and i + 1 < len(args):
            years = int(args[i + 1])
        if a == "--rebalance" and i + 1 < len(args):
            rebal = args[i + 1]

    os.makedirs(DATA_DIR, exist_ok=True)
    run(years=years, rebalance_freq=rebal, mock=mock)
