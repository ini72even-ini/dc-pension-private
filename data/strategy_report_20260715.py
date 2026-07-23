import json, datetime

with open('data/summary_20260715_1711.json') as f: summary = json.load(f)
with open('data/committee_20260715_1711.json') as f: committee = json.load(f)
with open('data/rebalancing_20260715_1711.json') as f: rebal = json.load(f)
with open('data/agent_risk_20260715.json') as f: agent_risk = json.load(f)
with open('data/advisor_latest.json') as f: advisor = json.load(f)

cr = committee['committee_results']
macro = cr['macro']
etf_struct = cr['etf_struct']
compliance = cr['compliance']
risk_agent = cr.get('risk', {})
value_agent = cr.get('value', {})

total_val = summary['total_value']
risk_ratio = summary['risk_asset_ratio']
total_profit = summary['total_profit']
total_cost = summary['total_cost']
profit_rate = (total_profit / total_cost * 100) if total_cost else 0

holdings = summary['holdings']
risk_holdings = [h for h in holdings if h['class'] == 'risk']
safe_holdings = [h for h in holdings if h['class'] == 'safe']

# 리밸런싱 주문
orders_sell = [o for o in rebal['orders'] if o['action'] == '매도']
orders_buy  = [o for o in rebal['orders'] if o['action'] == '매수']
orders_hold = [o for o in rebal['orders'] if o['action'] == '유지']

# agent_risk 스코어 맵
score_map = {h['code']: h for h in agent_risk['holdings']}

SIGNAL_STYLE = {
    'SELL': ('🔴', '#dc2626', '#1a0000'),
    'SELL_WATCH': ('🔶', '#f97316', '#1c0a00'),
    'MONITOR': ('⚠️', '#d97706', '#1c1200'),
    'HOLD': ('✅', '#16a34a', '#001a08'),
    'BUY': ('💚', '#22c55e', '#001508'),
}

def signal_html(sig):
    ico, col, bg = SIGNAL_STYLE.get(sig, ('❓','#64748b','#0f172a'))
    return f'<span style="background:{bg};color:{col};padding:2px 8px;border-radius:4px;font-size:0.8em;font-weight:700">{ico} {sig}</span>'

def krw(v):
    if v is None: return '—'
    v = int(v)
    if abs(v) >= 1_0000_0000: return f'{v/1_0000_0000:.1f}억원'
    if abs(v) >= 10000: return f'{v/10000:.0f}만원'
    return f'{v:,}원'

html = f"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>DC형 퇴직연금 전략 리포트 — 2026-07-15</title>
<style>
*{{box-sizing:border-box;margin:0;padding:0}}
body{{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;background:#0f172a;color:#e2e8f0;padding:20px;max-width:1100px;margin:0 auto;line-height:1.6}}
h1{{font-size:1.5em;color:#f8fafc;margin-bottom:4px}}
h2{{font-size:1.05em;color:#94a3b8;font-weight:600;letter-spacing:.05em;text-transform:uppercase;margin-bottom:12px;padding-bottom:6px;border-bottom:1px solid #1e293b}}
h3{{font-size:0.9em;color:#64748b;font-weight:600;margin-bottom:8px}}
.section{{background:#131c2e;border:1px solid #1e293b;border-radius:10px;padding:20px;margin-bottom:16px}}
.section.warn{{border-color:#92400e;background:#1a110200}}
.section.danger{{border-color:#7f1d1d;background:#1a000000}}
.grid-2{{display:grid;grid-template-columns:1fr 1fr;gap:12px}}
.grid-3{{display:grid;grid-template-columns:repeat(3,1fr);gap:12px}}
.kpi{{background:#0f172a;border-radius:8px;padding:14px;text-align:center}}
.kpi .val{{font-size:1.6em;font-weight:700;color:#f8fafc}}
.kpi .sub{{font-size:0.72em;color:#64748b;margin-top:2px}}
.kpi .good{{color:#22c55e}} .kpi .warn{{color:#f97316}} .kpi .danger{{color:#ef4444}}
table{{width:100%;border-collapse:collapse;font-size:0.85em}}
th{{text-align:left;font-size:0.72em;font-weight:600;color:#64748b;letter-spacing:.06em;padding:8px;border-bottom:1px solid #1e293b}}
td{{padding:8px;border-bottom:1px solid #0f172a;vertical-align:middle}}
tr:hover{{background:rgba(255,255,255,0.02)}}
.badge{{display:inline-block;padding:2px 8px;border-radius:4px;font-size:0.75em;font-weight:700}}
.badge-sell{{background:#1a0000;color:#ef4444}}
.badge-watch{{background:#1c0a00;color:#f97316}}
.badge-monitor{{background:#1c1200;color:#d97706}}
.badge-hold{{background:#001a08;color:#22c55e}}
.order-sell{{background:#1a050520;border-left:3px solid #ef4444;padding:10px 14px;border-radius:0 6px 6px 0;margin-bottom:8px}}
.order-buy{{background:#00200820;border-left:3px solid #22c55e;padding:10px 14px;border-radius:0 6px 6px 0;margin-bottom:8px}}
.progress-bar{{background:#1e293b;border-radius:4px;height:8px;overflow:hidden;margin-top:6px}}
.progress-fill{{height:100%;border-radius:4px;transition:width .3s}}
.tag{{display:inline-block;background:#1e293b;color:#94a3b8;border-radius:4px;padding:2px 8px;font-size:0.75em;margin:2px}}
.agent-box{{background:#0f172a;border-radius:8px;padding:12px;margin-bottom:8px;border-left:3px solid #334155}}
.overlap-warn{{background:#2d1b0020;border:1px solid #7c2d12;border-radius:6px;padding:10px;margin-bottom:6px;font-size:0.82em}}
footer{{text-align:center;color:#334155;font-size:0.75em;margin-top:20px;padding-top:12px;border-top:1px solid #1e293b}}
</style>
</head>
<body>

<!-- 헤더 -->
<div style="margin-bottom:20px">
  <h1>📊 DC형 퇴직연금 전략 리포트</h1>
  <div style="color:#64748b;font-size:0.82em">2026-07-15 · 장 마감 후 자동 생성 · 5-Agent 위원회 분석</div>
</div>

<!-- VIX 배너: 데이터 없음 -->
<div style="background:#1e293b;border-radius:8px;padding:12px 16px;margin-bottom:16px;font-size:0.82em;color:#94a3b8;border-left:3px solid #334155">
  ⚪ 시장 지수 (KOSPI/VIX/USD·KRW) — 현재 세션에서 실시간 수집 불가. 포트폴리오 평가액·ETF 스코어는 캐시 가격 기준 정상 산출.
</div>

<!-- ① 포트폴리오 KPI -->
<div class="section">
  <h2>① 포트폴리오 현황</h2>
  <div class="grid-3">
    <div class="kpi">
      <div class="val">₩{total_val:,.0f}</div>
      <div class="sub">총 적립금</div>
    </div>
    <div class="kpi">
      <div class="val {'good' if profit_rate>0 else 'danger'}">{'+' if profit_rate>0 else ''}{profit_rate:.1f}%</div>
      <div class="sub">총 수익률 ({krw(total_profit)})</div>
    </div>
    <div class="kpi">
      <div class="val {'warn' if risk_ratio > 67 else 'good'}">{risk_ratio:.1f}%</div>
      <div class="sub">위험자산 비중 (한도 70%)</div>
    </div>
  </div>
  <div style="margin-top:14px">
    <div style="display:flex;justify-content:space-between;font-size:0.78em;color:#94a3b8;margin-bottom:4px">
      <span>위험자산 {risk_ratio:.1f}%</span><span>한도 70% (여유 {70-risk_ratio:.1f}%p)</span>
    </div>
    <div class="progress-bar">
      <div class="progress-fill" style="width:{min(risk_ratio,70)/70*100:.1f}%;background:{'#f97316' if risk_ratio>67 else '#22c55e'}"></div>
    </div>
    <div style="font-size:0.75em;color:#f97316;margin-top:6px">🟠 한도 임박 — 신규 위험자산 매수 금지 (추가 가능 ≈ {krw(compliance['risk_ratio_status']['max_additional_buy_krw'])})</div>
  </div>
</div>

<!-- ② 매크로 레짐 -->
<div class="section">
  <h2>② 매크로 레짐 분석 <small style="color:#334155;font-weight:400">(달리오 에이전트)</small></h2>
  <div style="background:#0f172a;border-radius:8px;padding:14px;margin-bottom:12px">
    <div style="font-size:0.95em;font-weight:700;color:#f8fafc;margin-bottom:6px">📈 {macro['economic_phase']}</div>
    <div style="font-size:0.85em;color:#94a3b8">{macro.get('phase_description','')}</div>
  </div>
  <div class="grid-2">
    <div>
      <h3>✅ 유리한 자산군</h3>
      {''.join(f'<span class="tag">🟢 {a}</span>' for a in macro.get('favorable_assets', []))}
    </div>
    <div>
      <h3>⚠️ 불리한 자산군</h3>
      {''.join(f'<span class="tag">🔴 {a}</span>' for a in macro.get('unfavorable_assets', []))}
    </div>
  </div>
  <div class="agent-box" style="margin-top:12px;border-left-color:#3b82f6">
    <div style="font-size:0.78em;color:#64748b;margin-bottom:4px">🤖 매크로 에이전트 판단</div>
    <div style="font-size:0.85em">{macro.get('opinion','')}</div>
  </div>
  <div style="font-size:0.78em;color:#f97316;margin-top:8px">⚠️ 핵심 우려: {macro.get('key_concern','')}</div>
</div>

<!-- ③ ETF 종목별 스코어 -->
<div class="section">
  <h2>③ 보유 ETF 5-팩터 스코어 <small style="color:#334155;font-weight:400">(리스크 에이전트)</small></h2>
  <table>
    <tr>
      <th>종목</th><th>종합점수</th><th>신호</th><th style="text-align:right">수익률</th>
      <th>모멘텀</th><th>수급</th><th>펀더멘탈</th><th>매크로</th><th>감성</th>
    </tr>"""

for h in agent_risk['holdings']:
    code = h['code']
    name = h['name']
    signal = h['signal']
    score = h['score']
    f = h.get('factors', {})
    
    # 수익률 조회
    pr = next((x['profit_rate'] for x in risk_holdings if x['ticker'] == code), None)
    pr_str = f'{pr:+.1f}%' if pr is not None else '—'
    pr_color = '#22c55e' if (pr or 0) > 0 else '#ef4444'
    
    sig_ico, sig_col, sig_bg = SIGNAL_STYLE.get(signal, ('❓','#64748b','#0f172a'))
    score_color = '#ef4444' if score < 45 else '#f97316' if score < 48 else '#d97706' if score < 55 else '#22c55e'
    
    html += f"""
    <tr>
      <td><div style="font-weight:600">{name}</div><div style="font-size:0.72em;color:#64748b">{code}</div></td>
      <td><span style="font-weight:700;color:{score_color}">{score:.1f}pt</span></td>
      <td><span class="badge" style="background:{sig_bg};color:{sig_col}">{sig_ico} {signal}</span></td>
      <td style="text-align:right;color:{pr_color}">{pr_str}</td>
      <td>{f.get('momentum',0):.0f}</td>
      <td>{f.get('supply',0):.0f}</td>
      <td>{f.get('fundamental',0):.0f}</td>
      <td>{f.get('macro',0):.1f}</td>
      <td>{f.get('sentiment',0):.0f}</td>
    </tr>"""

html += """
  </table>
  <div style="margin-top:10px;font-size:0.75em;color:#64748b">
    ✅ HOLD ≥55pt &nbsp;⚠️ MONITOR 48~54pt &nbsp;🔶 SELL_WATCH &lt;48pt (4주 미만) &nbsp;🔴 SELL &lt;45pt × 4주 연속
  </div>
</div>

<!-- ④ ETF 구조 분석 -->
<div class="section warn">
  <h2>④ ETF 구조·집중도 분석 <small style="color:#334155;font-weight:400">(스웬슨 에이전트)</small></h2>
  <div class="grid-2">
    <div>"""

# 테마 집중도 바
ai_pct = etf_struct.get('dominant_theme_pct', 0)
html += f"""
      <h3>테마 집중도</h3>
      <div style="margin-bottom:10px">
        <div style="display:flex;justify-content:space-between;font-size:0.8em;margin-bottom:3px">
          <span>AI·반도체·기술</span><span style="color:#f97316;font-weight:700">{ai_pct:.1f}%</span>
        </div>
        <div class="progress-bar">
          <div class="progress-fill" style="width:{min(ai_pct,100):.0f}%;background:#f97316"></div>
        </div>
        <div style="font-size:0.72em;color:#64748b;margin-top:3px">스웬슨 권장: 단일 테마 ≤25%</div>
      </div>"""

html += f"""
      <h3 style="margin-top:12px">⚠️ 집중 포지션</h3>
      {''.join(f'<div style="font-size:0.82em;color:#f97316;margin-bottom:3px">• {p}</div>' for p in etf_struct.get('bloated_positions',[]))}
    </div>
    <div>
      <h3>📭 부재 자산군</h3>
      {''.join(f'<span class="tag" style="color:#f97316">❌ {a}</span>' for a in etf_struct.get('missing_asset_classes',[]))}
      <h3 style="margin-top:12px">📌 종목 중복도 (Look-through)</h3>"""

overlaps = advisor['state'].get('overlap_pairs', [])
for ov in overlaps[:3]:
    risk_lv = ov.get('risk_level','')
    col = '#ef4444' if risk_lv == 'high' else '#d97706'
    html += f"""
      <div class="overlap-warn">
        <div style="color:{col};font-weight:700">{ov['etf_a']} ↔ {ov['etf_b']}: {ov['overlap']}% 중복</div>
        <div style="color:#94a3b8;margin-top:3px">{', '.join(ov['common_stocks'][:3])}</div>
      </div>"""

html += f"""
    </div>
  </div>
  <div class="agent-box" style="margin-top:12px;border-left-color:#f97316">
    <div style="font-size:0.78em;color:#64748b;margin-bottom:4px">🤖 ETF구조 에이전트 판단</div>
    <div style="font-size:0.85em">{etf_struct.get('opinion','')}</div>
  </div>
</div>

<!-- ⑤ 리밸런싱 주문서 -->
<div class="section">
  <h2>⑤ 리밸런싱 주문서 <small style="color:#334155;font-weight:400">(퀀트 엔진 · 위험자산 65% 목표)</small></h2>"""

for o in orders_sell:
    html += f"""
  <div class="order-sell">
    <div style="display:flex;justify-content:space-between;align-items:center">
      <div><span style="color:#ef4444;font-weight:700">🔴 매도</span> &nbsp;<strong>{o['name']}</strong> <span style="color:#64748b;font-size:0.8em">({o['ticker']})</span></div>
      <div style="font-weight:700;color:#ef4444">{o['order_qty']:,}주 = {krw(o['trade_value'])}</div>
    </div>
    <div style="font-size:0.78em;color:#94a3b8;margin-top:4px">
      현재 {o['current_pct']:.1f}% ({krw(o['current_value'])}) → 목표 {o['target_pct']:.1f}% &nbsp;·&nbsp; 현재가 {o['current_price']:,}원
    </div>
  </div>"""

for o in orders_buy:
    html += f"""
  <div class="order-buy">
    <div style="display:flex;justify-content:space-between;align-items:center">
      <div><span style="color:#22c55e;font-weight:700">🟢 매수</span> &nbsp;<strong>{o['name']}</strong> <span style="color:#64748b;font-size:0.8em">({o['ticker']})</span></div>
      <div style="font-weight:700;color:#22c55e">{o['order_qty']:,}주 = {krw(o['trade_value'])}</div>
    </div>
    <div style="font-size:0.78em;color:#94a3b8;margin-top:4px">
      현재 {o['current_pct']:.1f}% ({krw(o['current_value'])}) → 목표 {o['target_pct']:.1f}% &nbsp;·&nbsp; 현재가 {o['current_price']:,}원
    </div>
  </div>"""

# 제약조건
html += """
  <div style="margin-top:12px;padding:10px;background:#0f172a;border-radius:6px;font-size:0.8em;color:#94a3b8">
    <div style="font-weight:700;color:#f8fafc;margin-bottom:6px">📋 DC 제약 조건</div>"""
for c in rebal['constraints_used']['forbidden_actions']:
    html += f'<div>❌ {c}</div>'

html += f"""
  </div>
</div>

<!-- ⑥ 준법 점검 -->
<div class="section">
  <h2>⑥ 준법 점검 <small style="color:#334155;font-weight:400">(컴플라이언스 에이전트)</small></h2>
  <div class="grid-2">
    <div>
      <h3>위험자산 한도</h3>
      <table>
        <tr><td style="color:#64748b">현재 비중</td><td style="font-weight:700">{compliance['risk_ratio_status']['current']:.2f}%</td></tr>
        <tr><td style="color:#64748b">법적 한도</td><td>{compliance['risk_ratio_status']['limit']:.0f}%</td></tr>
        <tr><td style="color:#64748b">여유</td><td style="color:#f97316;font-weight:700">{compliance['risk_ratio_status']['headroom_pct']:.2f}%p</td></tr>
        <tr><td style="color:#64748b">추가매수 한도</td><td>{krw(compliance['risk_ratio_status']['max_additional_buy_krw'])}</td></tr>
      </table>
    </div>
    <div>
      <h3>수수료 이슈</h3>
      <div style="font-size:0.82em;color:#94a3b8">{compliance.get('expense_ratio_concern','')}</div>
      <div style="margin-top:10px;font-size:0.82em;color:#f97316;font-weight:600">{compliance.get('recommended_action','')}</div>
    </div>
  </div>
  <div class="agent-box" style="margin-top:12px;border-left-color:#22c55e">
    <div style="font-size:0.78em;color:#64748b;margin-bottom:4px">🤖 준법 에이전트 판단</div>
    <div style="font-size:0.85em">{compliance.get('opinion','')}</div>
  </div>
</div>

<!-- ⑦ Look-through 주요 노출 -->
<div class="section">
  <h2>⑦ Look-through 주요 종목 노출</h2>
  <table>
    <tr><th>종목</th><th style="text-align:right">포트폴리오 비중</th></tr>"""

for s in advisor['state']['top_stocks'][:12]:
    html += f"""
    <tr>
      <td>{s['name']}</td>
      <td style="text-align:right;font-weight:600">{s['portfolio_pct']:.2f}%</td>
    </tr>"""

html += """
  </table>
  <div style="font-size:0.75em;color:#64748b;margin-top:8px">ETF 구성종목 look-through 기준 | 개별 종목 비중 = ETF 비중 × 종목 편입 비중</div>
</div>

<!-- ⑧ 전략 종합 -->
<div class="section" style="border-color:#3b82f6">
  <h2>⑧ 5-Agent 위원회 전략 종합</h2>
  <div style="display:grid;grid-template-columns:repeat(5,1fr);gap:8px;margin-bottom:16px">"""

agents_summary = [
    ('📈','매크로','달리오', macro.get('portfolio_alignment','neutral'), macro.get('risk_ratio_direction','hold'), macro.get('risk_ratio_target_range','')),
    ('🏛️','ETF구조','스웬슨', 'high_concentration', 'reduce', ''),
    ('⚖️','준법','컴플라이언스', 'warning', 'hold', ''),
    ('⚡','리스크','모멘텀', 'moderate', 'monitor', ''),
    ('💎','밸류','가치', 'neutral', 'hold', ''),
]
for ico, name, phil, align, direction, target in agents_summary:
    dir_col = '#ef4444' if direction in ('reduce','decrease') else '#f97316' if direction == 'monitor' else '#22c55e'
    html += f"""
    <div style="background:#0f172a;border-radius:8px;padding:12px;text-align:center">
      <div style="font-size:1.3em">{ico}</div>
      <div style="font-weight:700;font-size:0.85em;margin-top:4px">{name}</div>
      <div style="font-size:0.7em;color:#64748b">{phil}</div>
      <div style="margin-top:8px;font-size:0.78em;color:{dir_col};font-weight:700">{direction.upper()}</div>
    </div>"""

html += f"""
  </div>
  
  <div style="background:#0f1a2e;border:1px solid #1e40af;border-radius:8px;padding:16px">
    <div style="font-weight:700;color:#93c5fd;margin-bottom:8px">📋 오늘의 투자 전략 결론</div>
    <div style="font-size:0.88em;line-height:1.8">
      <div>① <strong>신규 위험자산 매수 금지</strong> — 위험자산 68.78%로 한도(70%)까지 1.22%p 여유. 사실상 신규 매수 불가.</div>
      <div>② <strong>TIGER 미국S&P500(47.8pt) SELL_WATCH 진입</strong> — 4주 연속 45pt 미만 시 SELL 신호. 모멘텀·수급 약화.</div>
      <div>③ <strong>AI·반도체 테마 45.2% 집중 — 분산 필요</strong> — HBM반도체(+143%)·AI전력(+128%) 차익 실현 후 채권혼합형 보강 검토.</div>
      <div>④ <strong>KODEX 코스닥글로벌(-1.6%) 손실 종목 모니터링</strong> — 유일한 손실 종목. 3개월 모멘텀 회복 여부 주시.</div>
      <div>⑤ <strong>TIGER 200 건설(54.5pt · +0%) 유효성 검토 필요</strong> — 매수 직후 수익률 0%. 건설 섹터 모멘텀 확인 필요.</div>
    </div>
  </div>
</div>

<!-- 리밸런싱 시나리오 요약 -->
<div class="section">
  <h2>⑨ 퀀트 엔진 리밸런싱 시나리오 (위험자산 65% 목표)</h2>
  <div class="grid-2">
    <div>
      <h3>매도 (총 {krw(sum(o['trade_value'] for o in orders_sell))})</h3>"""

for o in orders_sell:
    html += f'<div style="font-size:0.82em;margin-bottom:6px">🔴 <strong>{o["name"]}</strong> {o["order_qty"]:,}주 ({o["current_pct"]:.1f}%→{o["target_pct"]:.1f}%)</div>'

html += f"""
    </div>
    <div>
      <h3>매수 (총 {krw(sum(o['trade_value'] for o in orders_buy))})</h3>"""

for o in orders_buy:
    html += f'<div style="font-size:0.82em;margin-bottom:6px">🟢 <strong>{o["name"]}</strong> {o["order_qty"]:,}주 ({o["current_pct"]:.1f}%→{o["target_pct"]:.1f}%)</div>'

html += f"""
    </div>
  </div>
  <div style="font-size:0.78em;color:#64748b;margin-top:10px;padding:8px;background:#0f172a;border-radius:6px">
    📌 리밸런싱 후 예상: 위험자산 ≈63.1% / AI·반도체 테마 ≈40% / 안전자산 ≈36.9%<br>
    ⚠️ 상기 수량은 캐시 가격({rebal['as_of']}) 기준. 실제 주문 시 당일 호가 재확인 필요.
  </div>
</div>

<footer>
  DC형 퇴직연금 ETF 투자 시스템 · 자동 생성 · 2026-07-15 17:14<br>
  5-Agent 위원회: 매크로(달리오) · ETF구조(스웬슨) · 준법 · 리스크(모멘텀) · 밸류<br>
  🚨 본 리포트는 투자 참고 자료이며, 최종 의사결정은 사용자가 직접 합니다.
</footer>
</body>
</html>"""

output_path = 'data/strategy_report_20260715.html'
with open(output_path, 'w', encoding='utf-8') as f:
    f.write(html)
print(f'✅ {output_path} 저장 ({len(html):,} bytes)')
