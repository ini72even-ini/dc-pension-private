"""
레이어 4 — 투자 리포트 생성기
DC형 퇴직연금 ETF 투자 시스템

pipeline JSON 3종 → 모바일/웹에서 열람 가능한 HTML 리포트 생성
"""

import json
import os
import sys
import glob
from datetime import datetime


def load_latest(data_dir, pattern):
    files = sorted(glob.glob(os.path.join(data_dir, pattern)), reverse=True)
    if not files:
        return None
    with open(files[0], encoding="utf-8") as f:
        return json.load(f)


def risk_color(pct):
    if pct >= 69:
        return "#dc3545"   # 빨강
    elif pct >= 65:
        return "#fd7e14"   # 주황
    else:
        return "#198754"   # 녹색


def momentum_badge(val):
    if val is None:
        return '<span style="color:#888">-</span>'
    color = "#198754" if val > 0 else "#dc3545"
    sign  = "▲" if val > 0 else "▼"
    return f'<span style="color:{color};font-weight:700">{sign}{abs(val):.1f}%</span>'


def action_badge(action):
    styles = {
        "매도": "background:#dc3545;color:#fff",
        "매수": "background:#198754;color:#fff",
        "유지": "background:#6c757d;color:#fff",
    }
    style = styles.get(action, "background:#aaa;color:#fff")
    return f'<span style="padding:2px 8px;border-radius:12px;font-size:11px;{style}">{action}</span>'


def _fmt_index(val, suffix=""):
    """지수 값 포매팅 — None·미조회 시 '실시간 조회 불가' 반환 (임의값 절대 금지)"""
    if val is None or val == "" or val == "조회 실패":
        return '<span style="color:#aaa;font-size:11px">실시간 조회 불가</span>'
    try:
        v = float(val)
        return f"{v:,.2f}{suffix}"
    except Exception:
        return '<span style="color:#aaa;font-size:11px">실시간 조회 불가</span>'

def _chg_badge(chg):
    """등락률 뱃지 HTML"""
    if chg is None:
        return '<span style="color:#aaa">-</span>'
    try:
        c = float(chg)
        color = "#198754" if c >= 0 else "#dc3545"
        sign  = "▲" if c >= 0 else "▼"
        return f'<span style="color:{color};font-weight:700">{sign}{abs(c):.2f}%</span>'
    except Exception:
        return str(chg)


def _fmt_flow_value(val):
    """투자자 수급 금액 포매팅 (백만원 → 억원 자동 변환)"""
    if val is None:
        return "—"
    try:
        v = int(val)
        # pykrx는 백만원 단위 반환 → 100으로 나누면 억원
        billions = v / 100
        if abs(billions) >= 10000:
            return f"{billions/10000:+,.0f}조"
        elif abs(billions) >= 1:
            return f"{billions:+,.0f}억"
        else:
            return f"{v:+,.0f}백만"
    except Exception:
        return str(val)


def _investor_flow_chart_html(flow_data, market_label):
    """투자자별 매매동향 바차트 HTML 생성"""
    if not flow_data:
        return '<div style="text-align:center;color:#aaa;padding:20px;font-size:13px">실시간 조회 불가 (로컬 실행 시 pykrx로 자동 수집)</div>'

    investors = ["기관합계", "외국인합계", "개인"]
    labels    = {"기관합계": "기관", "외국인합계": "외국인", "개인": "개인"}
    flow      = flow_data.get("flow", {})
    date_str  = flow_data.get("date", "")

    # 스케일 계산: 최대 절대값 기준
    all_vals = []
    for inv in investors:
        d = flow.get(inv, {})
        for k in ["매도", "매수", "순매수"]:
            all_vals.append(abs(d.get(k, 0)))
    max_val = max(all_vals) if all_vals else 1
    if max_val == 0:
        max_val = 1

    def bar_pct(v):
        return min(100, abs(v) / max_val * 100)

    def net_color(v):
        return "#198754" if v >= 0 else "#dc3545"

    rows_html = ""
    for inv in investors:
        d = flow.get(inv, {})
        sell = d.get("매도", 0)
        buy  = d.get("매수", 0)
        net  = d.get("순매수", 0)
        net_col = net_color(net)
        net_sign = "▲" if net >= 0 else "▼"
        sell_pct = bar_pct(sell)
        buy_pct  = bar_pct(buy)
        net_pct  = bar_pct(net)

        rows_html += f"""
        <div style="margin-bottom:14px">
          <div style="font-size:12px;font-weight:700;color:#333;margin-bottom:5px">{labels[inv]}</div>
          <div style="display:grid;grid-template-columns:60px 1fr 70px;gap:4px;align-items:center;font-size:11px">
            <span style="color:#666;text-align:right;padding-right:6px">매도</span>
            <div style="background:#f1f3f5;border-radius:3px;height:14px;overflow:hidden">
              <div style="background:#dc3545;width:{sell_pct:.1f}%;height:100%;border-radius:3px"></div>
            </div>
            <span style="color:#dc3545;text-align:right;font-weight:600">{_fmt_flow_value(sell)}</span>

            <span style="color:#666;text-align:right;padding-right:6px">매수</span>
            <div style="background:#f1f3f5;border-radius:3px;height:14px;overflow:hidden">
              <div style="background:#0d6efd;width:{buy_pct:.1f}%;height:100%;border-radius:3px"></div>
            </div>
            <span style="color:#0d6efd;text-align:right;font-weight:600">{_fmt_flow_value(buy)}</span>

            <span style="color:#666;text-align:right;padding-right:6px">순매수</span>
            <div style="background:#f1f3f5;border-radius:3px;height:14px;overflow:hidden">
              <div style="background:{net_col};width:{net_pct:.1f}%;height:100%;border-radius:3px"></div>
            </div>
            <span style="color:{net_col};text-align:right;font-weight:700">{net_sign} {_fmt_flow_value(abs(net))}</span>
          </div>
        </div>"""

    return f"""
    <div style="font-size:11px;color:#888;margin-bottom:10px">기준일: {date_str}</div>
    {rows_html}"""


def _flow_signal_summary(investor_flow):
    """수급 신호 요약 한 줄 텍스트 HTML"""
    if not investor_flow:
        return ""
    signals = []
    for market, key in [("KOSPI", "kospi"), ("KOSDAQ", "kosdaq")]:
        fd = investor_flow.get(key, {})
        flow = fd.get("flow", {})
        foreign = flow.get("외국인합계", {})
        inst    = flow.get("기관합계", {})
        f_net = foreign.get("순매수", 0)
        i_net = inst.get("순매수", 0)
        f_txt = ("순매수" if f_net >= 0 else "순매도") + f" {abs(f_net)/100:,.0f}억"
        i_txt = ("순매수" if i_net >= 0 else "순매도") + f" {abs(i_net)/100:,.0f}억"
        fc = "#198754" if f_net >= 0 else "#dc3545"
        ic = "#198754" if i_net >= 0 else "#dc3545"
        signals.append(
            f'<span style="font-weight:700">{market}</span> '
            f'외국인 <span style="color:{fc};font-weight:700">{f_txt}</span> / '
            f'기관 <span style="color:{ic};font-weight:700">{i_txt}</span>'
        )
    if not signals:
        return ""
    return (
        '<div style="margin-top:12px;background:#f8f9fa;border-radius:6px;padding:8px 12px;font-size:12px;color:#444">'
        + '&nbsp;&nbsp;|&nbsp;&nbsp;'.join(signals)
        + '</div>'
    )


def _rate_fmt(val):
    """금리/수익률 값 포매팅 — None이면 '실시간 조회 불가'"""
    if val is None or val == "" or val == "N/A":
        return '<span style="color:#aaa;font-size:11px">실시간 조회 불가</span>'
    try:
        return f"{float(val):.2f}%"
    except Exception:
        return '<span style="color:#aaa;font-size:11px">실시간 조회 불가</span>'


def build_html(summary, committee, quant, as_of_str):
    dc      = summary["dc_constraint"]
    macro   = summary["macro"]
    holdings = summary["holdings"]
    investor_flow = summary.get("investor_flow")   # 투자자별 매매동향 (None이면 조회 실패)
    is_mock = summary.get("_meta", {}).get("mock", False)
    lead    = committee.get("lead_decision", {}) if committee else {}
    orders  = quant["orders"] if quant else []
    val     = quant["validation"] if quant else {}

    r_color  = risk_color(dc["current_risk_pct"])
    r_pct    = dc["current_risk_pct"]
    s_pct    = summary["safe_asset_ratio"]

    # 위원회 방향 배지
    direction_map = {
        "reduce_risk": ("🔴 위험자산 축소", "#dc3545"),
        "maintain":    ("🟡 현상 유지",     "#fd7e14"),
        "increase_risk":("🟢 위험자산 확대", "#198754"),
    }
    dir_label, dir_color = direction_map.get(
        lead.get("rebalancing_direction","maintain"), ("❓", "#aaa"))

    # 매도/매수 합계
    sell_total = sum(o["trade_value"] for o in orders if o["action"] == "매도")
    buy_total  = sum(o["trade_value"] for o in orders if o["action"] == "매수")
    active_orders = [o for o in orders if o["action"] != "유지"]

    # 종목별 행 생성
    holding_rows = ""
    for h in sorted(holdings, key=lambda x: x["value"], reverse=True):
        cls_badge = (
            '<span style="background:#cfe2ff;color:#084298;padding:1px 7px;border-radius:10px;font-size:11px">안전</span>'
            if h["class"] == "safe" else
            '<span style="background:#f8d7da;color:#842029;padding:1px 7px;border-radius:10px;font-size:11px">위험</span>'
        )
        mom = h.get("momentum_3m")
        mdd = h.get("mdd_6m")
        pr  = h.get("profit_rate", 0)
        pr_color = "#198754" if pr >= 0 else "#dc3545"
        holding_rows += f"""
        <tr>
          <td style="text-align:left;padding:8px 6px">{h['name']}</td>
          <td>{cls_badge}</td>
          <td style="text-align:right">{h['weight']:.1f}%</td>
          <td style="text-align:right">{h['value']:,.0f}</td>
          <td style="text-align:right;color:{pr_color};font-weight:600">{pr:+.1f}%</td>
          <td style="text-align:right">{momentum_badge(mom)}</td>
          <td style="text-align:right;color:#dc3545">{f'{mdd:.1f}%' if mdd else '-'}</td>
        </tr>"""

    # 주문 행
    order_rows = ""
    for o in active_orders:
        sign = "-" if o["action"] == "매도" else "+"
        tv_color = "#dc3545" if o["action"] == "매도" else "#198754"
        order_rows += f"""
        <tr>
          <td style="text-align:left;padding:8px 6px">{action_badge(o['action'])} {o['name']}</td>
          <td style="text-align:right">{o['current_price']:,.0f}원</td>
          <td style="text-align:right;font-weight:700">{o['order_qty']:,}주</td>
          <td style="text-align:right;color:{tv_color};font-weight:700">{sign}{o['trade_value']:,.0f}원</td>
          <td style="text-align:right;color:#666">{o['current_pct']:.1f}% → {o['target_pct']:.1f}%</td>
        </tr>"""

    if not order_rows:
        order_rows = '<tr><td colspan="5" style="text-align:center;color:#888;padding:20px">주문 없음</td></tr>'

    # 위원회 긴급 액션
    alert_items = ""
    for item in lead.get("action_items", []):
        if item.get("priority") == "high":
            alert_items += f"""
            <div style="background:#fff3cd;border-left:4px solid #ffc107;padding:10px 14px;margin-bottom:8px;border-radius:0 6px 6px 0">
              <span style="font-weight:700">{item.get('action','')} {item.get('name','')}</span>
              <span style="color:#856404;font-size:12px;margin-left:8px">{item.get('direction','')}</span>
              <div style="color:#664d03;font-size:12px;margin-top:4px">{item.get('reason','')}</div>
            </div>"""

    # 리밸런싱 후 비중 바
    after_risk = val.get("after_risk_pct", r_pct)
    after_safe = val.get("after_safe_pct", s_pct)

    html = f"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>퇴직연금 투자 리포트 — {as_of_str}</title>
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', 'Noto Sans KR', sans-serif;
          background: #f0f2f5; color: #1a1a1a; font-size: 14px; }}
  .container {{ max-width: 860px; margin: 0 auto; padding: 16px; }}
  /* 헤더 */
  .header {{ background: linear-gradient(135deg, #1F3864 0%, #2c5282 100%);
             color: #fff; border-radius: 12px; padding: 20px 24px; margin-bottom: 16px; }}
  .header h1 {{ font-size: 20px; font-weight: 800; margin-bottom: 4px; }}
  .header .sub {{ font-size: 12px; opacity: .8; }}
  /* 카드 */
  .card {{ background: #fff; border-radius: 10px; padding: 16px; margin-bottom: 12px;
           box-shadow: 0 1px 4px rgba(0,0,0,.08); }}
  .card-title {{ font-size: 12px; font-weight: 700; color: #666; text-transform: uppercase;
                 letter-spacing: .5px; margin-bottom: 12px; }}
  /* KPI 그리드 */
  .kpi-grid {{ display: grid; grid-template-columns: repeat(2, 1fr); gap: 10px; }}
  @media(min-width:540px){{ .kpi-grid {{ grid-template-columns: repeat(4, 1fr); }} }}
  .kpi {{ background: #f8f9fa; border-radius: 8px; padding: 12px; text-align: center; }}
  .kpi-value {{ font-size: 20px; font-weight: 800; }}
  .kpi-label {{ font-size: 11px; color: #888; margin-top: 2px; }}
  /* 비중 바 */
  .ratio-bar {{ height: 22px; border-radius: 11px; overflow: hidden;
                display: flex; margin: 8px 0; }}
  .ratio-risk {{ background: #dc3545; display: flex; align-items: center;
                 justify-content: center; color: #fff; font-size: 11px; font-weight: 700; }}
  .ratio-safe {{ background: #0d6efd; display: flex; align-items: center;
                 justify-content: center; color: #fff; font-size: 11px; font-weight: 700; }}
  /* 테이블 */
  table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
  th {{ background: #f1f3f5; color: #555; font-size: 11px; font-weight: 700;
        padding: 8px 6px; text-align: right; border-bottom: 2px solid #dee2e6; }}
  th:first-child {{ text-align: left; }}
  td {{ border-bottom: 1px solid #f1f3f5; vertical-align: middle; }}
  tr:last-child td {{ border-bottom: none; }}
  /* 방향 배지 */
  .dir-badge {{ display: inline-block; padding: 4px 14px; border-radius: 20px;
                font-size: 13px; font-weight: 700; color: #fff;
                background: {dir_color}; }}
  /* DC 경보 */
  .dc-alert {{ background: {'#fff3cd' if r_pct < 70 else '#f8d7da'};
               border: 1px solid {'#ffc107' if r_pct < 70 else '#dc3545'};
               border-radius: 8px; padding: 10px 14px; }}
  /* 의견 텍스트 */
  .opinion {{ font-size: 13px; line-height: 1.7; color: #333; background: #f8f9fa;
              border-radius: 8px; padding: 12px 14px; }}
  /* 푸터 */
  .footer {{ text-align: center; color: #aaa; font-size: 11px; padding: 16px 0; }}
</style>
</head>
<body>
<div class="container">

  {f'''<div style="background:#856404;color:#fff;padding:10px 16px;border-radius:8px;margin-bottom:12px;font-size:13px;font-weight:700;text-align:center">
    ⚠️ 테스트 모드 (--mock) — 이 리포트의 가격·지수는 실제 데이터가 아닙니다. 실제 투자 판단에 사용하지 마세요.
    실제 데이터로 생성하려면: <code style="background:rgba(0,0,0,0.3);padding:2px 6px;border-radius:4px">python3 run_pipeline.py</code>
  </div>''' if is_mock else ''}

  <!-- 헤더 -->
  <div class="header">
    <h1>📊 DC형 퇴직연금 투자 리포트</h1>
    <div class="sub">기준일시: {as_of_str} &nbsp;|&nbsp; 시스템: ETF 멀티에이전트 v1.0
    {' &nbsp;|&nbsp; <span style="background:#856404;padding:2px 8px;border-radius:10px;font-size:11px">⚠️ MOCK DATA</span>' if is_mock else ''}
    </div>
  </div>

  <!-- KPI 카드 -->
  <div class="card">
    <div class="card-title">📈 포트폴리오 현황</div>
    <div class="kpi-grid">
      <div class="kpi">
        <div class="kpi-value" style="font-size:16px">{summary['total_value']/1e8:.2f}억</div>
        <div class="kpi-label">총 평가액</div>
      </div>
      <div class="kpi">
        <div class="kpi-value" style="color:#198754">{summary['total_profit']/1e8:.2f}억</div>
        <div class="kpi-label">총 수익금</div>
      </div>
      <div class="kpi">
        <div class="kpi-value" style="color:#198754">+{summary['total_profit']/summary['total_value']*100:.1f}%</div>
        <div class="kpi-label">전체 수익률</div>
      </div>
      <div class="kpi">
        <div class="kpi-value" style="color:{r_color}">{r_pct:.1f}%</div>
        <div class="kpi-label">위험자산 비중 (한도 70%)</div>
      </div>
    </div>

    <!-- 비중 바 -->
    <div style="margin-top:14px">
      <div style="display:flex;justify-content:space-between;font-size:11px;color:#666;margin-bottom:4px">
        <span>자산 배분</span>
        <span>위험 {r_pct:.1f}% / 안전 {s_pct:.1f}%</span>
      </div>
      <div class="ratio-bar">
        <div class="ratio-risk" style="width:{r_pct}%">위험 {r_pct:.1f}%</div>
        <div class="ratio-safe" style="width:{s_pct}%">안전 {s_pct:.1f}%</div>
      </div>
      <div class="dc-alert" style="margin-top:10px">
        {dc['alert']} &nbsp;|&nbsp; 한도까지 여유: <strong>{dc['headroom_pct']:.2f}%p</strong>
        &nbsp;(추가 매수 가능: 약 <strong>{dc['headroom_pct']/100*summary['total_value']:,.0f}원</strong>)
      </div>
    </div>
  </div>

  <!-- 📡 보고서 생성 시점 시장 현황 -->
  <div class="card">
    <div class="card-title">📡 시장 현황 <span style="font-weight:400;font-size:11px;color:#999">— {as_of_str} 기준</span></div>
    <div style="display:grid;grid-template-columns:1fr 1fr;gap:6px;font-size:13px">

      <!-- 국내 지수 -->
      <div style="background:#f8f9fa;border-radius:8px;padding:10px 12px">
        <div style="font-size:10px;color:#888;margin-bottom:2px">🇰🇷 KOSPI</div>
        <div style="font-weight:700;font-size:15px">{_fmt_index(macro.get('kospi'))}</div>
        <div style="font-size:11px;margin-top:2px">{_chg_badge(macro.get('kospi_chg'))}</div>
      </div>
      <div style="background:#f8f9fa;border-radius:8px;padding:10px 12px">
        <div style="font-size:10px;color:#888;margin-bottom:2px">🇰🇷 KOSDAQ</div>
        <div style="font-weight:700;font-size:15px">{_fmt_index(macro.get('kosdaq'))}</div>
        <div style="font-size:11px;margin-top:2px">{_chg_badge(macro.get('kosdaq_chg'))}</div>
      </div>

      <!-- 미국 지수 -->
      <div style="background:#f8f9fa;border-radius:8px;padding:10px 12px">
        <div style="font-size:10px;color:#888;margin-bottom:2px">🇺🇸 S&amp;P500</div>
        <div style="font-weight:700;font-size:15px">{_fmt_index(macro.get('sp500'))}</div>
        <div style="font-size:11px;margin-top:2px">{_chg_badge(macro.get('sp500_chg'))}</div>
      </div>
      <div style="background:#f8f9fa;border-radius:8px;padding:10px 12px">
        <div style="font-size:10px;color:#888;margin-bottom:2px">🇺🇸 NASDAQ</div>
        <div style="font-weight:700;font-size:15px">{_fmt_index(macro.get('nasdaq'))}</div>
        <div style="font-size:11px;margin-top:2px">{_chg_badge(macro.get('nasdaq_chg'))}</div>
      </div>
      <div style="background:#f8f9fa;border-radius:8px;padding:10px 12px">
        <div style="font-size:10px;color:#888;margin-bottom:2px">🇺🇸 NASDAQ100</div>
        <div style="font-weight:700;font-size:15px">{_fmt_index(macro.get('nasdaq100'))}</div>
        <div style="font-size:11px;margin-top:2px">{_chg_badge(macro.get('nasdaq100_chg'))}</div>
      </div>
      <div style="background:#f8f9fa;border-radius:8px;padding:10px 12px">
        <div style="font-size:10px;color:#888;margin-bottom:2px">💱 USD/KRW</div>
        <div style="font-weight:700;font-size:15px">{f"{float(macro['usdkrw']):,.1f}원" if isinstance(macro.get('usdkrw'), (int,float)) else '조회 중'}</div>
      </div>

      <!-- 금리 -->
      <div style="background:#e8f4fd;border-radius:8px;padding:10px 12px">
        <div style="font-size:10px;color:#888;margin-bottom:2px">🏦 미국 기준금리(FFR)</div>
        <div style="font-weight:700;font-size:15px">{_rate_fmt(macro.get('base_rate_us'))}</div>
      </div>
      <div style="background:#e8f4fd;border-radius:8px;padding:10px 12px">
        <div style="font-size:10px;color:#888;margin-bottom:2px">📋 미국 10Y 국채</div>
        <div style="font-weight:700;font-size:15px">{_rate_fmt(macro.get('us_10y_yield'))}</div>
      </div>
      <div style="background:#e8f4fd;border-radius:8px;padding:10px 12px">
        <div style="font-size:10px;color:#888;margin-bottom:2px">🇰🇷 한국 기준금리</div>
        <div style="font-weight:700;font-size:15px">{macro.get('base_rate_kr', 2.75):.2f}%
          <span style="font-size:10px;color:#666;font-weight:400">(한국은행 공식)</span>
        </div>
      </div>
    </div>
    <div style="margin-top:10px;font-size:12px;color:#666;background:#f1f3f5;padding:8px 10px;border-radius:6px">
      📌 매크로 국면: <strong>{macro.get('regime','분석 중')}</strong>
      {f"&nbsp;|&nbsp; {macro.get('kospi_zone','')}" if macro.get('kospi_zone') and macro.get('kospi_zone') != '조회 실패' else ''}
    </div>
  </div>

  <!-- 📊 투자자별 매매동향 -->
  <div class="card">
    <div class="card-title">👥 투자자별 매매동향 <span style="font-weight:400;font-size:11px;color:#999">— 기관·외국인·개인 (단위: 억원)</span></div>
    <!-- 탭 버튼 -->
    <div style="display:flex;gap:8px;margin-bottom:14px">
      <button id="tab-kospi-btn"
        onclick="document.getElementById('flow-kospi').style.display='block';document.getElementById('flow-kosdaq').style.display='none';this.style.background='#1F3864';this.style.color='#fff';document.getElementById('tab-kosdaq-btn').style.background='#f1f3f5';document.getElementById('tab-kosdaq-btn').style.color='#333'"
        style="padding:5px 16px;border:none;border-radius:20px;font-size:12px;font-weight:700;cursor:pointer;background:#1F3864;color:#fff">
        KOSPI
      </button>
      <button id="tab-kosdaq-btn"
        onclick="document.getElementById('flow-kosdaq').style.display='block';document.getElementById('flow-kospi').style.display='none';this.style.background='#1F3864';this.style.color='#fff';document.getElementById('tab-kospi-btn').style.background='#f1f3f5';document.getElementById('tab-kospi-btn').style.color='#333'"
        style="padding:5px 16px;border:none;border-radius:20px;font-size:12px;font-weight:700;cursor:pointer;background:#f1f3f5;color:#333">
        KOSDAQ
      </button>
    </div>
    <!-- KOSPI 탭 -->
    <div id="flow-kospi">
      {_investor_flow_chart_html(investor_flow.get('kospi') if investor_flow else None, 'KOSPI')}
    </div>
    <!-- KOSDAQ 탭 -->
    <div id="flow-kosdaq" style="display:none">
      {_investor_flow_chart_html(investor_flow.get('kosdaq') if investor_flow else None, 'KOSDAQ')}
    </div>
    <!-- 수급 신호 요약 -->
    {_flow_signal_summary(investor_flow)}
  </div>

  <!-- 매크로 환경 (간략) -->
  <div class="card" style="display:none"><!-- 구 매크로 섹션 — 시장현황으로 대체 --></div>

  <!-- 위원회 결정 -->
  <div class="card">
    <div class="card-title">🏛️ 5인 에이전트 위원회 결정</div>
    <div style="display:flex;align-items:center;gap:12px;margin-bottom:14px;flex-wrap:wrap">
      <div class="dir-badge">{dir_label}</div>
      <div style="font-size:13px">
        합의 수준: <strong>{lead.get('committee_consensus','?').upper()}</strong>
        &nbsp;|&nbsp; 목표 위험자산: <strong>{lead.get('target_risk_ratio','?')}%</strong>
      </div>
    </div>
    <div class="opinion">{lead.get('decision_summary', '분석 결과 없음')}</div>
    {f'<div style="margin-top:12px"><div class="card-title">🔴 긴급 액션</div>{alert_items}</div>' if alert_items else ''}
  </div>

  <!-- 리밸런싱 주문서 -->
  <div class="card">
    <div class="card-title">📋 리밸런싱 주문서</div>
    <div style="display:grid;grid-template-columns:1fr 1fr 1fr;gap:8px;margin-bottom:12px;text-align:center">
      <div style="background:#f8d7da;border-radius:8px;padding:10px">
        <div style="font-size:16px;font-weight:800;color:#dc3545">{sell_total:,.0f}원</div>
        <div style="font-size:11px;color:#842029">매도 합계</div>
      </div>
      <div style="background:#d1e7dd;border-radius:8px;padding:10px">
        <div style="font-size:16px;font-weight:800;color:#198754">{buy_total:,.0f}원</div>
        <div style="font-size:11px;color:#0a3622">매수 합계</div>
      </div>
      <div style="background:#cfe2ff;border-radius:8px;padding:10px">
        <div style="font-size:16px;font-weight:800;color:#084298">{after_risk:.1f}% / {after_safe:.1f}%</div>
        <div style="font-size:11px;color:#084298">리밸런싱 후 위험/안전</div>
      </div>
    </div>
    <div style="overflow-x:auto">
      <table>
        <thead>
          <tr>
            <th style="text-align:left">종목</th>
            <th>현재가</th>
            <th>수량</th>
            <th>거래금액</th>
            <th>비중 변화</th>
          </tr>
        </thead>
        <tbody>
          {order_rows}
        </tbody>
      </table>
    </div>
    <div style="margin-top:10px;font-size:12px;color:#888">
      ※ 시장가 기준. 실제 체결가에 따라 수량 조정 필요. DC형 전용 계좌에서 매매하세요.
    </div>
  </div>

  <!-- 보유 종목 상세 -->
  <div class="card">
    <div class="card-title">💼 보유 종목 상세</div>
    <div style="overflow-x:auto">
      <table>
        <thead>
          <tr>
            <th style="text-align:left">종목명</th>
            <th>구분</th>
            <th>비중</th>
            <th>평가액(원)</th>
            <th>수익률</th>
            <th>3M추세</th>
            <th>MDD</th>
          </tr>
        </thead>
        <tbody>
          {holding_rows}
        </tbody>
      </table>
    </div>
  </div>

  <!-- 전체 의견 -->
  <div class="card">
    <div class="card-title">💬 리드 에이전트 종합 의견</div>
    <div class="opinion">{lead.get('overall_opinion', '분석 결과 없음')}</div>
  </div>

  {_build_watchlist_section()}

  {_build_paper_trading_section()}

  <div class="footer">
    DC형 퇴직연금 ETF 투자 시스템 v1.0 &nbsp;|&nbsp; {as_of_str}<br>
    ⚠️ 본 리포트는 의사결정 보조 도구입니다. 실제 매매 전 퇴직연금 사업자 약관을 확인하세요.
  </div>

</div>
</body>
</html>"""
    return html


def _build_watchlist_section() -> str:
    """워치리스트 현황 HTML 섹션 생성."""
    wl_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "watchlist.json")
    if not os.path.exists(wl_path):
        return ""
    try:
        with open(wl_path, encoding="utf-8") as f:
            wl = json.load(f)
    except Exception:
        return ""

    active = [i for i in wl.get("items", []) if i.get("status") == "watching"]
    if not active:
        return """
  <div class="card">
    <div class="card-title">👀 ETF 워치리스트</div>
    <div style="color:#94a3b8;font-size:0.85em;padding:8px 0">
      등재 종목 없음 — ETF 스크리너 실행 후 자동 업데이트됩니다.
    </div>
  </div>"""

    slots  = wl.get("_meta", {}).get("slots", {"국내주식": 10, "해외지수": 3, "해외테마": 5})
    by_tier = {}
    for item in active:
        t = item.get("tier", "기타")
        by_tier.setdefault(t, []).append(item)

    tier_html = ""
    tier_colors = {
        "국내주식": ("#1e3a5f", "#93c5fd"),
        "해외지수": ("#14322a", "#86efac"),
        "해외테마": ("#2d1b69", "#c4b5fd"),
    }
    for tier, items in by_tier.items():
        used  = len(items)
        limit = slots.get(tier, 0)
        bg, fg = tier_colors.get(tier, ("#1f2937", "#9ca3af"))
        cards = ""
        for item in sorted(items, key=lambda x: -x.get("latest_score", 0)):
            ret = item.get("virtual_return_pct")
            ret_str = f"{ret:+.1f}%" if ret is not None else "—"
            ret_col = "#86efac" if (ret or 0) >= 0 else "#fca5a5"
            score = item.get("latest_score", item.get("entry_score", 0))
            cards += f"""
            <div style="display:flex;justify-content:space-between;align-items:center;
                        padding:8px 12px;background:#1e293b;border-radius:8px;margin-bottom:6px">
              <div>
                <span style="font-size:0.85em;font-weight:600;color:#e2e8f0">{item['name']}</span>
                <span style="font-size:0.74em;color:#475569;margin-left:6px">{item['ticker']}</span>
              </div>
              <div style="display:flex;gap:12px;align-items:center">
                <span style="font-size:0.82em;color:#94a3b8">{score:.1f}pt</span>
                <span style="font-size:0.82em;font-weight:700;color:{ret_col}">{ret_str}</span>
              </div>
            </div>"""
        tier_html += f"""
        <div style="margin-bottom:14px">
          <div style="display:flex;align-items:center;gap:8px;margin-bottom:8px">
            <span style="background:#{bg};color:#{fg};padding:2px 10px;border-radius:8px;
                         font-size:0.78em;font-weight:700">{tier}</span>
            <span style="font-size:0.78em;color:#64748b">{used}/{limit}개</span>
          </div>
          {cards}
        </div>"""

    total_used  = len(active)
    total_slots = sum(slots.values())
    return f"""
  <div class="card">
    <div class="card-title">👀 ETF 워치리스트 &nbsp;
      <span style="font-size:0.75em;color:#64748b;font-weight:400">{total_used}/{total_slots}개 슬롯 사용</span>
    </div>
    {tier_html}
    <div style="font-size:0.75em;color:#475569;margin-top:4px">
      가상수익률 = 등재 당일 KRX 종가 기준 / 자동 갱신: 스크리너 실행 시
    </div>
  </div>"""


def _build_paper_trading_section() -> str:
    """가상매수 성과 검증 HTML 섹션 생성."""
    wl_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "watchlist.json")
    if not os.path.exists(wl_path):
        return ""
    try:
        with open(wl_path, encoding="utf-8") as f:
            wl = json.load(f)
    except Exception:
        return ""

    perf_items = [i for i in wl.get("items", []) if i.get("virtual_return_pct") is not None]
    if len(perf_items) < 2:
        return ""  # 데이터 부족 시 섹션 숨김

    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from paper_trading import calc_performance_stats, build_performance_html
        stats = calc_performance_stats(wl.get("items", []))
        body  = build_performance_html(perf_items, stats)
    except Exception as e:
        return f"""
  <div class="card">
    <div class="card-title">📊 가상매수 성과 검증</div>
    <div style="color:#94a3b8;font-size:0.82em">로드 실패: {e}</div>
  </div>"""

    return f"""
  <div class="card">
    <div class="card-title">📊 가상매수 성과 검증
      <span style="font-size:0.75em;color:#64748b;font-weight:400"> — 스코어링 시스템 예측력 검증</span>
    </div>
    {body}
  </div>"""


def run(summary, committee, quant, output_dir="."):
    as_of = datetime.now().strftime("%Y-%m-%d %H:%M")
    timestamp = datetime.now().strftime("%Y%m%d_%H%M")

    print(f"\n  레이어 4 — 투자 리포트 생성 중...")
    html = build_html(summary, committee, quant, as_of)

    path = os.path.join(output_dir, f"report_{timestamp}.html")
    with open(path, "w", encoding="utf-8") as f:
        f.write(html)

    print(f"  ✅ 리포트 저장: {path}")
    return path


if __name__ == "__main__":
    script_dir = os.path.dirname(os.path.abspath(__file__))
    data_dir   = os.path.join(script_dir, "..", "data")

    def latest(p):
        files = sorted(glob.glob(os.path.join(data_dir, p)), reverse=True)
        if not files: return None
        with open(files[0], encoding="utf-8") as f:
            return json.load(f)

    summary   = latest("summary_*.json")
    committee = latest("committee_*.json")
    quant     = latest("rebalancing_*.json")

    if not summary:
        print("오류: 데이터 없음. 먼저 run_pipeline.py를 실행하세요.")
        sys.exit(1)

    run(summary, committee, quant, output_dir=data_dir)
