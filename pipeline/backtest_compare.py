"""
리밸런싱 전략 비교 분석기
DC형 퇴직연금 ETF 투자 시스템

월간 / 분기 / 반기 / 연간 / 리밸런싱 없음 — 5가지 전략을 동시 시뮬레이션하여
최적 리밸런싱 주기를 찾아줍니다.

실행 방법:
  python backtest_compare.py           # 3년, 5가지 전략 비교
  python backtest_compare.py --years 5
  python backtest_compare.py --mock    # 네트워크 없이 테스트
"""

import json
import os
import sys
from datetime import datetime, date

PIPELINE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR     = os.path.join(PIPELINE_DIR, "..", "data")

sys.path.insert(0, PIPELINE_DIR)
from backtest import (load_holdings, fetch_prices, run_simulation,
                      calc_metrics, calc_benchmark_metrics, BENCHMARKS)


STRATEGIES = [
    ("monthly",   "월간",   "#2563eb"),
    ("quarterly", "분기",   "#16a34a"),
    ("biannual",  "반기",   "#ea580c"),
    ("annual",    "연간",   "#7c3aed"),
    ("none",      "리밸런싱 없음", "#94a3b8"),
]


def run_all(years=3, mock=False):
    print(f"\n{'━'*55}")
    print(f"  DC형 퇴직연금 리밸런싱 전략 비교")
    print(f"  기간: {years}년 · 5가지 전략 동시 시뮬레이션")
    print(f"{'━'*55}")

    end_date   = date.today()
    start_date = date(end_date.year - years, end_date.month, end_date.day)

    holdings = load_holdings()
    etf_tickers  = [h["ticker"] for h in holdings
                    if h["ticker"] not in ("CASH", "CASH_GUARANTEED")]
    bench_list   = list(BENCHMARKS.values())
    all_tickers  = etf_tickers + bench_list

    print(f"\n  [1/3] 시세 데이터 수집 중...")
    prices = fetch_prices(all_tickers, start_date, end_date, mock=mock)

    print(f"\n  [2/3] 5가지 전략 시뮬레이션 중...")
    results = []
    for freq, label, color in STRATEGIES:
        try:
            pv, rebal_dates, init_cap, tw = run_simulation(
                holdings, prices, start_date, end_date, freq)
            m = calc_metrics(pv, init_cap)
            m["freq"]        = freq
            m["label"]       = label
            m["color"]       = color
            m["rebal_count"] = len(rebal_dates)
            m["portfolio_values"] = pv
            results.append(m)
            sign = "+" if m["cagr"] >= 0 else ""
            print(f"  ✓ {label:<10} CAGR {sign}{m['cagr']:.1f}%  MDD {m['mdd']:.1f}%  "
                  f"샤프 {m['sharpe']:.2f}  리밸런싱 {m['rebal_count']}회")
        except Exception as e:
            print(f"  [오류] {label}: {e}")

    print(f"\n  [3/3] 벤치마크 & 리포트 생성 중...")
    bench_metrics = calc_benchmark_metrics(prices, BENCHMARKS, start_date, end_date)

    # 최적 전략 (샤프 기준)
    best = max(results, key=lambda x: x["sharpe"])
    print(f"\n  🏆 최적 전략: {best['label']} (샤프 {best['sharpe']:.2f}, CAGR {best['cagr']:+.1f}%)")

    html = build_compare_html(results, bench_metrics, years, mock)

    ts = datetime.now().strftime("%Y%m%d_%H%M")
    html_path = os.path.join(DATA_DIR, f"compare_{ts}.html")
    json_path = os.path.join(DATA_DIR, f"compare_{ts}.json")

    with open(html_path, "w", encoding="utf-8") as f:
        f.write(html)

    export = {
        "generated_at": datetime.now().isoformat(),
        "params": {"years": years, "mock": mock},
        "strategies": [{k: v for k, v in r.items() if k != "portfolio_values"}
                       for r in results],
        "best_strategy": best["freq"],
        "benchmarks": {k: {kk: vv for kk, vv in v.items() if kk != "series"}
                       for k, v in bench_metrics.items()},
    }
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(export, f, ensure_ascii=False, indent=2)

    print(f"\n  ✅ HTML: {os.path.basename(html_path)}")
    print(f"  open \"{html_path}\"")
    return export, html_path


def build_compare_html(results, bench_metrics, years, mock):
    run_at = datetime.now().strftime("%Y-%m-%d %H:%M")
    best   = max(results, key=lambda x: x["sharpe"])

    # 누적 수익률 차트 데이터
    datasets_js = []
    for r in results:
        init = r["portfolio_values"][0]["value"]
        step = max(1, len(r["portfolio_values"]) // 12)
        norm = [round(p["value"] / init * 100, 2) for p in r["portfolio_values"]]
        labels = [p["date"].replace("-", ".")[2:7] if i % step == 0 else ""
                  for i, p in enumerate(r["portfolio_values"])]
        datasets_js.append({
            "label": r["label"],
            "data":  norm,
            "color": r["color"],
            "labels": labels,
        })
    # 공통 x 레이블 (가장 긴 것 사용)
    common_labels = max(datasets_js, key=lambda d: len(d["labels"]))["labels"]

    # 벤치마크 행
    bench_rows = ""
    for name, bdata in bench_metrics.items():
        best_cagr = best["cagr"]
        vs = best_cagr - bdata["cagr"]
        sign = "+" if vs >= 0 else ""
        bench_rows += f"""<tr>
          <td>📊 {name}</td>
          <td>—</td>
          <td class='{"green" if bdata["total_return"]>=0 else "red"}'>{bdata["total_return"]:+.1f}%</td>
          <td class='{"green" if bdata["cagr"]>=0 else "red"}'>{bdata["cagr"]:+.1f}%</td>
          <td class='red'>{bdata["mdd"]:.1f}%</td>
          <td>{bdata["vol_annual"]:.1f}%</td>
          <td class='{"green" if bdata["sharpe"]>0.5 else "orange"}'>{bdata["sharpe"]:.2f}</td>
          <td>—</td>
          <td class='{"green" if vs>=0 else "red"}'>{sign}{vs:.1f}%p</td>
        </tr>"""

    # 전략 테이블 행
    strategy_rows = ""
    for r in sorted(results, key=lambda x: -x["sharpe"]):
        is_best = r["freq"] == best["freq"]
        row_style = 'style="background:#eff6ff"' if is_best else ""
        crown = "🏆 " if is_best else ""
        strategy_rows += f"""<tr {row_style}>
          <td><span style="color:{r['color']};font-weight:700">●</span>
              {crown}<strong>{r['label']}</strong></td>
          <td>{r['rebal_count']}회</td>
          <td class='{"green" if r["total_return"]>=0 else "red"}'>{r['total_return']:+.1f}%</td>
          <td class='{"green" if r["cagr"]>=0 else "red"}'>{r['cagr']:+.1f}%</td>
          <td class='{"red" if r["mdd"]<-15 else "orange" if r["mdd"]<-10 else ""}'>{r['mdd']:.1f}%</td>
          <td>{r['vol_annual']:.1f}%</td>
          <td class='{"green" if r["sharpe"]>1 else "orange" if r["sharpe"]>0.5 else "red"}'>{r['sharpe']:.2f}</td>
          <td class='{"green" if r["pnl"]>=0 else "red"}'>{r["pnl"]/1e6:+.1f}백만원</td>
          <td>{'최적' if is_best else ''}</td>
        </tr>"""

    # 바 차트 (CAGR 비교)
    bar_labels = json.dumps([r["label"] for r in results], ensure_ascii=False)
    bar_cagr   = json.dumps([r["cagr"] for r in results])
    bar_mdd    = json.dumps([r["mdd"]  for r in results])
    bar_sharpe = json.dumps([r["sharpe"] for r in results])
    bar_colors = json.dumps([r["color"] for r in results])

    line_datasets_js = json.dumps([
        {"label": d["label"], "data": d["data"], "color": d["color"]}
        for d in datasets_js
    ], ensure_ascii=False)
    common_labels_js = json.dumps(common_labels)

    start_d = results[0]["start_date"] if results else ""
    end_d   = results[0]["end_date"]   if results else ""

    return f"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="UTF-8">
<title>DC형 퇴직연금 리밸런싱 전략 비교</title>
<script src="https://cdn.jsdelivr.net/npm/chart.js@4.5.0/dist/chart.umd.js"></script>
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
         background: #f4f6f9; color: #111; padding: 20px; }}
  .page {{ max-width: 980px; margin: 0 auto; }}
  h1 {{ font-size: 20px; margin-bottom: 4px; }}
  .subtitle {{ font-size: 12px; color: #888; margin-bottom: 20px; }}
  .winner {{ background: linear-gradient(135deg,#eff6ff,#dbeafe); border-radius: 12px;
             padding: 14px 20px; margin-bottom: 16px; border-left: 5px solid #2563eb; }}
  .winner-title {{ font-size: 11px; color: #1d4ed8; text-transform: uppercase;
                   letter-spacing: .1em; margin-bottom: 4px; }}
  .winner-body {{ font-size: 18px; font-weight: 800; }}
  .winner-sub {{ font-size: 12px; color: #555; margin-top: 3px; }}
  .card {{ background: #fff; border-radius: 10px; padding: 16px;
           box-shadow: 0 1px 4px rgba(0,0,0,.06); margin-bottom: 14px; }}
  .card h3 {{ font-size: 13px; font-weight: 700; margin-bottom: 12px; }}
  .chart-wrap {{ position: relative; height: 260px; }}
  .chart-wrap.sm {{ height: 180px; }}
  .three-col {{ display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 14px; margin-bottom: 14px; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 12px; }}
  th {{ background: #f8f9fa; padding: 8px 10px; text-align: left; font-size: 10px;
        color: #666; text-transform: uppercase; letter-spacing: .04em; }}
  td {{ padding: 8px 10px; border-bottom: 1px solid #f0f0f0; vertical-align: middle; }}
  tr:last-child td {{ border-bottom: none; }}
  .green {{ color: #16a34a; font-weight: 700; }}
  .red {{ color: #dc3545; }}
  .orange {{ color: #ea580c; }}
  .footer {{ text-align: center; font-size: 10px; color: #aaa; margin-top: 20px; }}
</style>
</head>
<body>
<div class="page">
  <h1>🔬 DC형 퇴직연금 리밸런싱 전략 비교</h1>
  <div class="subtitle">기간: {start_d} ~ {end_d} ({years}년) · {'MOCK 데이터' if mock else '실제 데이터'} · 분석: {run_at}</div>

  <div class="winner">
    <div class="winner-title">🏆 최적 전략 (샤프 지수 기준)</div>
    <div class="winner-body">{best['label']} 리밸런싱</div>
    <div class="winner-sub">CAGR {best['cagr']:+.1f}% · MDD {best['mdd']:.1f}% · 샤프 {best['sharpe']:.2f} · 리밸런싱 {best['rebal_count']}회/{years}년</div>
  </div>

  <!-- 누적 수익률 차트 -->
  <div class="card">
    <h3>📈 전략별 누적 수익률 (기준 = 100)</h3>
    <div class="chart-wrap"><canvas id="lineChart"></canvas></div>
  </div>

  <!-- 지표 바 차트 3개 -->
  <div class="three-col">
    <div class="card">
      <h3>CAGR (연복리 수익률)</h3>
      <div class="chart-wrap sm"><canvas id="cagrChart"></canvas></div>
    </div>
    <div class="card">
      <h3>MDD (최대 낙폭)</h3>
      <div class="chart-wrap sm"><canvas id="mddChart"></canvas></div>
    </div>
    <div class="card">
      <h3>샤프 지수</h3>
      <div class="chart-wrap sm"><canvas id="sharpeChart"></canvas></div>
    </div>
  </div>

  <!-- 전략 비교 테이블 -->
  <div class="card">
    <h3>📋 전략별 성과 상세</h3>
    <table>
      <thead><tr>
        <th>전략</th><th>리밸런싱</th><th>총수익률</th><th>CAGR</th>
        <th>MDD</th><th>변동성</th><th>샤프</th><th>손익</th><th>평가</th>
      </tr></thead>
      <tbody>
        {strategy_rows}
        {bench_rows}
      </tbody>
    </table>
  </div>

  <div class="footer">DC형 퇴직연금 ETF 투자 시스템 · 백테스트 결과는 과거 성과이며 미래를 보장하지 않습니다.</div>
</div>

<script>
const lineDs = {line_datasets_js};
const xLabels = {common_labels_js};
const barLabels = {bar_labels};
const barCAGR  = {bar_cagr};
const barMDD   = {bar_mdd};
const barSharpe= {bar_sharpe};
const barColors= {bar_colors};

// 누적 수익률 라인 차트
new Chart(document.getElementById('lineChart'), {{
  type: 'line',
  data: {{
    labels: xLabels,
    datasets: lineDs.map(d => ({{
      label: d.label, data: d.data,
      borderColor: d.color,
      backgroundColor: d.color + '18',
      fill: false, tension: 0.3, pointRadius: 0, borderWidth: 2,
    }}))
  }},
  options: {{
    responsive: true, maintainAspectRatio: false,
    plugins: {{ legend: {{ position: 'top', labels: {{ font: {{ size: 11 }} }} }} }},
    scales: {{
      x: {{ ticks: {{ font: {{ size: 10 }}, maxRotation: 0 }} }},
      y: {{ ticks: {{ callback: v => v.toFixed(0), font: {{ size: 10 }} }} }},
    }},
  }},
}});

// CAGR 바 차트
new Chart(document.getElementById('cagrChart'), {{
  type: 'bar',
  data: {{ labels: barLabels, datasets: [{{
    data: barCAGR, backgroundColor: barColors, borderRadius: 4,
  }}] }},
  options: {{
    responsive: true, maintainAspectRatio: false,
    plugins: {{ legend: {{ display: false }} }},
    scales: {{
      x: {{ ticks: {{ font: {{ size: 10 }} }} }},
      y: {{ ticks: {{ callback: v => v+'%', font: {{ size: 10 }} }} }},
    }},
  }},
}});

// MDD 바 차트
new Chart(document.getElementById('mddChart'), {{
  type: 'bar',
  data: {{ labels: barLabels, datasets: [{{
    data: barMDD, backgroundColor: barColors.map(() => '#fca5a5'), borderRadius: 4,
  }}] }},
  options: {{
    responsive: true, maintainAspectRatio: false,
    plugins: {{ legend: {{ display: false }} }},
    scales: {{
      x: {{ ticks: {{ font: {{ size: 10 }} }} }},
      y: {{ ticks: {{ callback: v => v+'%', font: {{ size: 10 }} }} }},
    }},
  }},
}});

// 샤프 바 차트
new Chart(document.getElementById('sharpeChart'), {{
  type: 'bar',
  data: {{ labels: barLabels, datasets: [{{
    data: barSharpe,
    backgroundColor: barSharpe.map(v => v >= 1 ? '#86efac' : v >= 0.5 ? '#fde68a' : '#fca5a5'),
    borderRadius: 4,
  }}] }},
  options: {{
    responsive: true, maintainAspectRatio: false,
    plugins: {{ legend: {{ display: false }} }},
    scales: {{
      x: {{ ticks: {{ font: {{ size: 10 }} }} }},
      y: {{ ticks: {{ font: {{ size: 10 }} }} }},
    }},
  }},
}});
</script>
</body>
</html>"""


if __name__ == "__main__":
    args  = sys.argv[1:]
    mock  = "--mock" in args
    years = 3
    for i, a in enumerate(args):
        if a == "--years" and i + 1 < len(args):
            years = int(args[i + 1])
    os.makedirs(DATA_DIR, exist_ok=True)
    run_all(years=years, mock=mock)
