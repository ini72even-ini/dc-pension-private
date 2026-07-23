"""
주간 종합 리포트 — DC형 퇴직연금 ETF 투자 시스템
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

매주 금요일 장 마감 후 실행:
  - 이번 주 포트폴리오 성과 요약
  - 1년/3년 백테스트 결과
  - 리밸런싱 전략 비교
  - 다음 주 투자 방향
  → Gmail + Telegram 발송 + HTML 리포트 파일 저장

실행 방법:
  python weekly_report.py           # 실제 데이터 + 발송
  python weekly_report.py --mock    # 테스트 (발송 없음)
  python weekly_report.py --no-send # HTML만 생성, 발송 안 함
"""

import json
import os
import sys
import glob
from datetime import datetime, date, timedelta

PIPELINE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR     = os.path.join(PIPELINE_DIR, "..", "data")
sys.path.insert(0, PIPELINE_DIR)


# ── 1. 이번 주 포트폴리오 변화 계산 ──────────────────────────────────────────
def get_weekly_delta():
    """history.json에서 이번 주 vs 지난 주 변화 계산"""
    history_path = os.path.join(DATA_DIR, "history.json")
    if not os.path.exists(history_path):
        return None, None

    with open(history_path, encoding="utf-8") as f:
        history = json.load(f)

    if len(history) < 1:
        return None, None

    latest = history[-1]
    today  = date.today()
    week_ago = today - timedelta(days=7)

    # 지난 주 스냅샷 찾기 (7일 전에 가장 가까운 것)
    prev = None
    for h in reversed(history[:-1]):
        h_date = datetime.strptime(h["date"], "%Y-%m-%d").date()
        if h_date <= week_ago:
            prev = h
            break

    if prev is None and len(history) >= 2:
        prev = history[-2]

    return latest, prev


# ── 2. 최신 summary / committee JSON 로드 ────────────────────────────────────
def load_latest_json(pattern):
    files = sorted(glob.glob(os.path.join(DATA_DIR, pattern)), reverse=True)
    if not files:
        return {}
    with open(files[0], encoding="utf-8") as f:
        return json.load(f)


# ── 3. 백테스트 실행 (1년 + 3년) ─────────────────────────────────────────────
def run_backtests(mock=False):
    from backtest import run as bt_run
    from backtest_compare import run_all as compare_run

    results = {}
    print("  [백테스트] 1년 실행 중...")
    try:
        r1, _ = bt_run(years=1, rebalance_freq="monthly", mock=mock,
                       output_dir=DATA_DIR)
        results["1y"] = r1["metrics"]
    except Exception as e:
        print(f"  [경고] 1년 백테스트 실패: {e}")
        results["1y"] = {}

    print("  [백테스트] 3년 실행 중...")
    try:
        r3, _ = bt_run(years=3, rebalance_freq="monthly", mock=mock,
                       output_dir=DATA_DIR)
        results["3y"] = r3["metrics"]
    except Exception as e:
        print(f"  [경고] 3년 백테스트 실패: {e}")
        results["3y"] = {}

    print("  [전략 비교] 3년 5전략 실행 중...")
    try:
        compare, _ = compare_run(years=3, mock=mock)
        results["compare"] = compare
    except Exception as e:
        print(f"  [경고] 전략 비교 실패: {e}")
        results["compare"] = {}

    return results


# ── 4. 투자 방향 자동 분석 ────────────────────────────────────────────────────
def derive_next_week_outlook(summary, committee, backtest):
    """현재 데이터 기반으로 다음 주 투자 방향 텍스트 생성"""
    dc = summary.get("dc_constraint", {})
    risk_pct = dc.get("current_risk_pct", 0)
    headroom = dc.get("headroom_pct", 0)
    macro = summary.get("macro", {})
    regime = macro.get("regime", "")
    lead = committee.get("lead_decision", {})
    direction = lead.get("rebalancing_direction", "maintain")
    m1y = backtest.get("1y", {})
    m3y = backtest.get("3y", {})

    points = []

    # DC 한도
    if headroom < 1.0:
        points.append(f"⚠️ 위험자산 {risk_pct:.1f}% — 한도(70%) 임박. 신규 ETF 매수 자제 필요.")
    elif headroom < 3.0:
        points.append(f"🟠 위험자산 {risk_pct:.1f}% — 소폭 여유({headroom:.1f}%p). 소액 매수만 허용.")
    else:
        points.append(f"🟢 위험자산 {risk_pct:.1f}% — DC 한도 여유({headroom:.1f}%p). 정상 운용 가능.")

    # 매크로 국면
    if regime:
        points.append(f"📊 매크로: {regime}")

    # 위원회 방향
    dir_map = {
        "reduce_risk":   "📉 위원회 의견: 위험 축소 — 방어 포지션 강화 권장.",
        "increase_risk": "📈 위원회 의견: 위험 확대 — 성장 ETF 비중 증가 검토.",
        "maintain":      "📌 위원회 의견: 현 포지션 유지 — 시장 관망.",
    }
    points.append(dir_map.get(direction, f"📌 방향: {direction}"))

    # 백테스트 성과
    if m3y.get("cagr"):
        beat = "상회" if m3y["cagr"] > 10 else "하회"
        points.append(f"📈 3년 백테스트 CAGR {m3y['cagr']:+.1f}% — 연 10% 기준 {beat}.")

    # 샤프 지수 평가
    if m3y.get("sharpe"):
        sh = m3y["sharpe"]
        if sh >= 1.5:
            points.append("✅ 샤프 지수 1.5 이상 — 리스크 대비 우수한 수익 구조 유지.")
        elif sh >= 1.0:
            points.append("✅ 샤프 지수 1.0 이상 — 양호한 리스크 조정 수익.")
        else:
            points.append("⚠️ 샤프 지수 1.0 미만 — 변동성 대비 수익 개선 필요.")

    return points


# ── 5. 주간 리포트 HTML 생성 ──────────────────────────────────────────────────
def _dir_label(d):
    return {"reduce_risk": "📉 축소", "increase_risk": "📈 확대", "maintain": "➡️ 유지"}.get(d, "➡️ 유지")


def build_weekly_html(latest, prev, summary, committee, backtest, outlook_points):
    run_at  = datetime.now().strftime("%Y-%m-%d %H:%M")
    week_no = date.today().isocalendar()[1]
    year    = date.today().year

    total   = latest["total_value"] if latest else 0
    profit  = latest.get("profit_pct", 0) if latest else 0
    risk    = latest.get("risk_asset_ratio", 0) if latest else 0
    head    = latest.get("headroom_pct", 0) if latest else 0

    # 주간 변화
    if prev and latest:
        w_val   = latest["total_value"] - prev["total_value"]
        w_prof  = latest.get("profit_pct", 0) - prev.get("profit_pct", 0)
        w_risk  = latest.get("risk_asset_ratio", 0) - prev.get("risk_asset_ratio", 0)
        prev_date = prev.get("date", "-")
    else:
        w_val = w_prof = w_risk = 0
        prev_date = "-"

    def sign(n): return "+" if n >= 0 else ""
    def col(n):  return "color:#16a34a" if n >= 0 else "color:#dc3545"

    m1y = backtest.get("1y", {})
    m3y = backtest.get("3y", {})

    compare = backtest.get("compare", {})
    strategies   = compare.get("strategies", [])
    best_strat   = compare.get("best_strategy", "monthly")
    best_label   = next((s["label"] for s in strategies if s["freq"] == best_strat), "월간")

    # 종목 테이블
    holdings = summary.get("holdings", [])
    holding_rows = "".join(f"""
      <tr>
        <td>{h['name']}</td>
        <td><span style="font-size:10px;padding:2px 7px;border-radius:10px;font-weight:700;
                background:{'#dbeafe' if h['class']=='safe' else '#fef9c3'};
                color:{'#1d4ed8' if h['class']=='safe' else '#854d0e'}">
          {'안전' if h['class']=='safe' else '위험'}</span></td>
        <td>{h['value']:,.0f}원</td>
        <td>{h['weight']:.1f}%</td>
        <td style="{col(h.get('profit_rate',0))}">{sign(h.get('profit_rate',0))}{h.get('profit_rate',0):.1f}%</td>
      </tr>""" for h in holdings if h.get("value", 0) > 0)

    # 전략 비교 rows
    strat_rows = ""
    for s in sorted(strategies, key=lambda x: -x.get("sharpe", 0)):
        is_best = s["freq"] == best_strat
        bg = 'background:#eff6ff' if is_best else ''
        crown = "🏆 " if is_best else ""
        strat_rows += f"""<tr style="{bg}">
          <td>{crown}<strong>{s['label']}</strong></td>
          <td style="{col(s.get('cagr',0))}">{sign(s.get('cagr',0))}{s.get('cagr',0):.1f}%</td>
          <td style="color:#dc3545">{s.get('mdd',0):.1f}%</td>
          <td style="{col(s.get('sharpe',0)-0.5)}">{s.get('sharpe',0):.2f}</td>
          <td>{s.get('rebal_count',0)}회</td>
        </tr>"""

    # 전망 포인트
    outlook_html = "".join(f"<li style='margin-bottom:6px'>{p}</li>" for p in outlook_points)

    risk_color = "#dc3545" if risk >= 69 else "#ea580c" if risk >= 65 else "#16a34a"
    lead  = committee.get("lead_decision", {})
    macro = summary.get("macro", {})

    return f"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="UTF-8">
<title>DC형 퇴직연금 주간 리포트 {year}년 {week_no}주차</title>
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
         background: #f4f6f9; color: #111; padding: 20px; }}
  .page {{ max-width: 900px; margin: 0 auto; }}
  .header {{ background: linear-gradient(135deg,#1a1a2e,#16213e);
             color: #fff; border-radius: 12px; padding: 20px 24px; margin-bottom: 16px; }}
  .header h1 {{ font-size: 18px; margin-bottom: 4px; }}
  .header-sub {{ font-size: 12px; color: #8892b0; }}
  .kpi-grid {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 10px; margin-bottom: 14px; }}
  .kpi {{ background: #fff; border-radius: 10px; padding: 13px 16px;
          box-shadow: 0 1px 4px rgba(0,0,0,.06); }}
  .kpi-label {{ font-size: 10px; color: #888; text-transform: uppercase;
                letter-spacing: .05em; margin-bottom: 3px; }}
  .kpi-value {{ font-size: 21px; font-weight: 800; }}
  .kpi-sub {{ font-size: 10px; color: #888; margin-top: 2px; }}
  .kpi-delta {{ font-size: 11px; margin-top: 2px; font-weight: 600; }}
  .card {{ background: #fff; border-radius: 10px; padding: 16px;
           box-shadow: 0 1px 4px rgba(0,0,0,.06); margin-bottom: 14px; }}
  .card h3 {{ font-size: 13px; font-weight: 700; margin-bottom: 10px;
              padding-bottom: 6px; border-bottom: 1px solid #f0f0f0; }}
  .two-col {{ display: grid; grid-template-columns: 1fr 1fr; gap: 14px; margin-bottom: 14px; }}
  .bt-grid {{ display: grid; grid-template-columns: repeat(5, 1fr); gap: 8px; margin-bottom: 6px; }}
  .bt-item {{ text-align: center; padding: 8px; background: #f8f9fa; border-radius: 8px; }}
  .bt-label {{ font-size: 10px; color: #888; margin-bottom: 3px; }}
  .bt-value {{ font-size: 14px; font-weight: 700; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 12px; }}
  th {{ background: #f8f9fa; padding: 7px 10px; text-align: left; font-size: 10px;
        color: #666; text-transform: uppercase; letter-spacing: .04em; }}
  td {{ padding: 7px 10px; border-bottom: 1px solid #f0f0f0; }}
  tr:last-child td {{ border-bottom: none; }}
  .outlook {{ background: #f0fdf4; border-left: 4px solid #16a34a; border-radius: 0 10px 10px 0;
              padding: 14px 16px; margin-bottom: 14px; }}
  .outlook h3 {{ font-size: 13px; font-weight: 700; margin-bottom: 10px; color: #15803d; }}
  .outlook ul {{ padding-left: 4px; list-style: none; font-size: 12px; line-height: 1.6; }}
  .footer {{ text-align: center; font-size: 10px; color: #aaa; margin-top: 16px; }}
  .macro-row {{ display: flex; gap: 16px; font-size: 12px; flex-wrap: wrap; margin-top: 6px; }}
  .macro-item {{ background: #f8f9fa; padding: 5px 10px; border-radius: 6px; }}
  .macro-key {{ font-size: 10px; color: #888; }}
</style>
</head>
<body>
<div class="page">

  <div class="header">
    <h1>🏦 DC형 퇴직연금 주간 리포트</h1>
    <div class="header-sub">{year}년 {week_no}주차 · 기준일: {latest.get('date','-') if latest else '-'} · 분석: {run_at}</div>
  </div>

  <!-- KPI -->
  <div class="kpi-grid">
    <div class="kpi">
      <div class="kpi-label">총 평가액</div>
      <div class="kpi-value">{total/1e8:.2f}<span style="font-size:13px;font-weight:500">억원</span></div>
      <div class="kpi-delta" style="{col(w_val)}">{sign(w_val)}{w_val/1e4:,.0f}만원 (주간)</div>
    </div>
    <div class="kpi">
      <div class="kpi-label">누적 수익률</div>
      <div class="kpi-value" style="{col(profit)}">{sign(profit)}{profit:.1f}%</div>
      <div class="kpi-delta" style="{col(w_prof)}">{sign(w_prof)}{w_prof:.2f}%p (주간)</div>
    </div>
    <div class="kpi">
      <div class="kpi-label">위험자산 비중</div>
      <div class="kpi-value" style="color:{risk_color}">{risk:.1f}%</div>
      <div class="kpi-delta" style="{col(w_risk)}">{sign(w_risk)}{w_risk:.2f}%p · 여유 {head:.1f}%p</div>
    </div>
    <div class="kpi">
      <div class="kpi-label">위원회 결정</div>
      <div class="kpi-value" style="font-size:14px;line-height:1.3">
        {_dir_label(lead.get('rebalancing_direction','maintain'))}
      </div>
      <div class="kpi-sub">목표 위험자산 {lead.get('target_risk_ratio','?')}%</div>
    </div>
  </div>

  <!-- 매크로 -->
  <div class="card">
    <h3>🌐 매크로 환경</h3>
    <div style="font-size:12px;color:#555;margin-bottom:8px">{macro.get('regime','조회 중')}</div>
    <div class="macro-row">
      <div class="macro-item"><div class="macro-key">미국 기준금리</div>{macro.get('base_rate_us','?')}%</div>
      <div class="macro-item"><div class="macro-key">한국 기준금리</div>{macro.get('base_rate_kr','?')}%</div>
      <div class="macro-item"><div class="macro-key">USD/KRW</div>{macro.get('usd_krw',macro.get('usdkrw','?'))}원</div>
      <div class="macro-item"><div class="macro-key">KOSPI</div>{macro.get('kospi','?'):,.0f}</div>
      <div class="macro-item"><div class="macro-key">미국 CPI</div>{macro.get('cpi_us','?')}%</div>
    </div>
  </div>

  <!-- 백테스트 -->
  <div class="two-col">
    <div class="card">
      <h3>📊 1년 백테스트 성과</h3>
      <div class="bt-grid">
        <div class="bt-item">
          <div class="bt-label">총수익</div>
          <div class="bt-value" style="{col(m1y.get('total_return',0))}">{sign(m1y.get('total_return',0))}{m1y.get('total_return',0):.1f}%</div>
        </div>
        <div class="bt-item">
          <div class="bt-label">CAGR</div>
          <div class="bt-value" style="{col(m1y.get('cagr',0))}">{sign(m1y.get('cagr',0))}{m1y.get('cagr',0):.1f}%</div>
        </div>
        <div class="bt-item">
          <div class="bt-label">MDD</div>
          <div class="bt-value" style="color:#dc3545">{m1y.get('mdd',0):.1f}%</div>
        </div>
        <div class="bt-item">
          <div class="bt-label">샤프</div>
          <div class="bt-value" style="{col(m1y.get('sharpe',0)-0.5)}">{m1y.get('sharpe',0):.2f}</div>
        </div>
        <div class="bt-item">
          <div class="bt-label">변동성</div>
          <div class="bt-value">{m1y.get('vol_annual',0):.1f}%</div>
        </div>
      </div>
    </div>
    <div class="card">
      <h3>📊 3년 백테스트 성과</h3>
      <div class="bt-grid">
        <div class="bt-item">
          <div class="bt-label">총수익</div>
          <div class="bt-value" style="{col(m3y.get('total_return',0))}">{sign(m3y.get('total_return',0))}{m3y.get('total_return',0):.1f}%</div>
        </div>
        <div class="bt-item">
          <div class="bt-label">CAGR</div>
          <div class="bt-value" style="{col(m3y.get('cagr',0))}">{sign(m3y.get('cagr',0))}{m3y.get('cagr',0):.1f}%</div>
        </div>
        <div class="bt-item">
          <div class="bt-label">MDD</div>
          <div class="bt-value" style="color:#dc3545">{m3y.get('mdd',0):.1f}%</div>
        </div>
        <div class="bt-item">
          <div class="bt-label">샤프</div>
          <div class="bt-value" style="{col(m3y.get('sharpe',0)-0.5)}">{m3y.get('sharpe',0):.2f}</div>
        </div>
        <div class="bt-item">
          <div class="bt-label">변동성</div>
          <div class="bt-value">{m3y.get('vol_annual',0):.1f}%</div>
        </div>
      </div>
    </div>
  </div>

  <!-- 최적 전략 + 종목 -->
  <div class="two-col">
    <div class="card">
      <h3>🔬 리밸런싱 전략 비교 (3년)</h3>
      <table>
        <thead><tr><th>전략</th><th>CAGR</th><th>MDD</th><th>샤프</th><th>횟수</th></tr></thead>
        <tbody>{strat_rows}</tbody>
      </table>
    </div>
    <div class="card">
      <h3>📋 현재 보유 종목</h3>
      <table>
        <thead><tr><th>종목명</th><th>구분</th><th>평가액</th><th>비중</th><th>수익률</th></tr></thead>
        <tbody>{holding_rows}</tbody>
      </table>
    </div>
  </div>

  <!-- 다음 주 전망 -->
  <div class="outlook">
    <h3>📌 다음 주 투자 방향</h3>
    <ul>{outlook_html}</ul>
  </div>

  <div class="footer">
    DC형 퇴직연금 ETF 투자 시스템 · 주간 자동 리포트 · 과거 성과는 미래를 보장하지 않습니다.
  </div>
</div>
</body>
</html>"""


# ── 6. 이메일/텔레그램 발송 ───────────────────────────────────────────────────
def send_weekly(html_body, summary, backtest, mock=False):
    from layer5_notify import load_config, send_gmail, send_telegram

    try:
        config = load_config()
    except FileNotFoundError:
        print("  [경고] notify_config.json 없음 — 발송 스킵")
        return

    week_no = date.today().isocalendar()[1]
    subject = f"{config.get('gmail',{}).get('subject_prefix','[퇴직연금]')} {date.today().year}년 {week_no}주차 주간 리포트"

    m3y  = backtest.get("3y", {})
    lead = {}  # 텔레그램 짧은 요약용

    tg_msg = (
        f"<b>📊 {date.today().year}년 {week_no}주차 주간 리포트</b>\n"
        f"─────────────────\n"
        f"💰 총 평가액: <b>{summary.get('total_value',0)/1e8:.2f}억원</b>\n"
        f"📈 누적 수익률: {summary.get('total_profit',0)/max(summary.get('total_cost',1),1)*100:+.1f}%\n"
        f"⚖️ 위험자산: {summary.get('dc_constraint',{}).get('current_risk_pct',0):.1f}%\n"
        f"─────────────────\n"
        f"<b>[3년 백테스트]</b>\n"
        f"CAGR: {m3y.get('cagr',0):+.1f}%  MDD: {m3y.get('mdd',0):.1f}%  샤프: {m3y.get('sharpe',0):.2f}\n"
        f"─────────────────\n"
        f"📅 {date.today().strftime('%Y-%m-%d')} 기준"
    )

    if not mock:
        try:
            send_gmail(html_body, subject, config)
            print("  ✅ Gmail 발송 완료")
        except Exception as e:
            print(f"  ❌ Gmail 실패: {e}")
        try:
            send_telegram(tg_msg, config)
            print("  ✅ Telegram 발송 완료")
        except Exception as e:
            print(f"  ❌ Telegram 실패: {e}")
    else:
        print("  [Mock] 발송 미리보기:")
        print(f"  제목: {subject}")
        print(f"  텔레그램:\n{tg_msg}")


# ── 7. 메인 ──────────────────────────────────────────────────────────────────
def run(mock=False, no_send=False):
    print(f"\n{'━'*55}")
    print(f"  DC형 퇴직연금 주간 리포트 생성")
    print(f"  {datetime.now().strftime('%Y-%m-%d %H:%M')}  {'[MOCK]' if mock else '[LIVE]'}")
    print(f"{'━'*55}")

    print("\n  [1/5] 포트폴리오 히스토리 로드...")
    latest, prev = get_weekly_delta()
    if latest:
        print(f"  ✓ 최근 스냅샷: {latest['date']} / 직전: {prev['date'] if prev else '없음'}")
    else:
        print("  [경고] history.json 없음 — 파이프라인을 먼저 실행하세요.")

    print("\n  [2/5] 최신 분석 데이터 로드...")
    summary   = load_latest_json("summary_*.json")
    committee = load_latest_json("committee_*.json")
    if not summary:
        print("  [경고] summary JSON 없음. 일단 빈 데이터로 진행.")
        summary = {"holdings": [], "macro": {}, "dc_constraint": {}, "total_value": 0}
    if not committee:
        committee = {}

    print("\n  [3/5] 백테스트 실행 중 (1년 + 3년 + 전략 비교)...")
    backtest = run_backtests(mock=mock)

    print("\n  [4/5] 다음 주 전망 분석...")
    outlook = derive_next_week_outlook(summary, committee, backtest)

    print("\n  [5/5] HTML 리포트 생성 및 저장...")
    html = build_weekly_html(latest, prev, summary, committee, backtest, outlook)

    ts   = datetime.now().strftime("%Y%m%d_%H%M")
    path = os.path.join(DATA_DIR, f"weekly_{ts}.html")
    with open(path, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"  ✅ 저장: {os.path.basename(path)}")
    print(f"  open \"{path}\"")

    if not no_send:
        print("\n  발송 중...")
        send_weekly(html, summary, backtest, mock=mock)
    else:
        print("\n  [--no-send] 발송 스킵")

    return path


if __name__ == "__main__":
    args    = sys.argv[1:]
    mock    = "--mock"    in args
    no_send = "--no-send" in args
    os.makedirs(DATA_DIR, exist_ok=True)
    run(mock=mock, no_send=no_send)
