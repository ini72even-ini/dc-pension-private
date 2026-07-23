"""
레이어 5 — 알림 발송 (Gmail + Telegram)
DC형 퇴직연금 ETF 투자 시스템

pipeline 실행 결과를 Gmail HTML 이메일 + Telegram 메시지로 동시 발송.

설정 파일: pipeline/notify_config.json
실행: python3 layer5_notify.py  (기존 JSON으로 단독 발송 테스트)
     python3 layer5_notify.py --mock  (발송 없이 메시지 미리보기)
"""

import json
import os
import sys
import glob
import ssl
import smtplib
import urllib.request
import urllib.parse
import certifi
from datetime import datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

# Mac Python SSL 인증서 픽스
os.environ["SSL_CERT_FILE"] = certifi.where()
_SSL_CTX = ssl.create_default_context(cafile=certifi.where())


# ── 설정 로드 ─────────────────────────────────────────────────────────────
def load_config(config_path=None):
    if config_path is None:
        script_dir = os.path.dirname(os.path.abspath(__file__))
        config_path = os.path.join(script_dir, "notify_config.json")
    if not os.path.exists(config_path):
        raise FileNotFoundError(f"설정 파일 없음: {config_path}\n"
                                f"notify_config.json 파일에 Gmail/Telegram 정보를 입력하세요.")
    with open(config_path, encoding="utf-8") as f:
        return json.load(f)


def is_configured(value):
    """설정값이 실제로 입력됐는지 확인 (템플릿 문구 제외)"""
    return value and not value.startswith("여기에") and len(value) > 5


# ── 메시지 빌더 ──────────────────────────────────────────────────────────

def load_advisor(data_dir=None):
    """advisor_latest.json 로드 (없으면 None)"""
    if data_dir is None:
        script_dir = os.path.dirname(os.path.abspath(__file__))
        data_dir   = os.path.join(script_dir, "..", "data")
    path = os.path.join(data_dir, "advisor_latest.json")
    if not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def build_telegram_message(summary, committee, quant, label="📊", delta=None, advisor=None):
    """Telegram용 HTML 메시지 생성 (parse_mode=HTML)"""
    lead = committee.get("lead_decision", {})
    v    = quant["validation"]
    dc   = summary["dc_constraint"]
    orders = [o for o in quant["orders"] if o["action"] != "유지"]

    direction = lead.get("rebalancing_direction", "")
    dir_icon  = {"reduce_risk": "🔽", "increase_risk": "🔼", "maintain": "➡️"}.get(direction, "❓")

    risk_pct  = dc["current_risk_pct"]
    risk_icon = "🔴" if risk_pct >= 69 else ("🟠" if risk_pct >= 65 else "🟢")

    total_val  = summary["total_value"]
    total_prof = summary["total_profit"]
    profit_pct = total_prof / (total_val - total_prof) * 100 if total_val != total_prof else 0

    lines = [
        f"{label} <b>DC형 퇴직연금 리포트</b>",
        f"<i>{datetime.now().strftime('%Y-%m-%d %H:%M')} 기준</i>",
        "",
        "📊 <b>포트폴리오 현황</b>",
        f"  총 평가액: <b>{total_val:,.0f}원</b>",
        f"  누적 수익: {'+' if total_prof >= 0 else ''}{total_prof:,.0f}원 ({profit_pct:+.1f}%)",
        f"  위험자산: {risk_icon} {risk_pct:.1f}% (한도 70%)",
    ]

    # 전일 대비 추가
    if delta:
        gap_label = f"{delta['days_gap']}일 전" if delta["days_gap"] > 1 else "전일"
        v_chg = delta["value_change"]
        p_chg = delta["profit_pct_change"]
        r_chg = delta["risk_change"]
        lines += [
            "",
            f"📈 <b>전일 대비</b> ({gap_label})",
            f"  평가액  {'+' if v_chg>=0 else ''}{v_chg:,.0f}원",
            f"  수익률  {'+' if p_chg>=0 else ''}{p_chg:.2f}%p",
            f"  위험자산 {'+' if r_chg>=0 else ''}{r_chg:.2f}%p",
        ]

    lines += [
        "",
        "🤖 <b>위원회 결정</b>",
        f"  {dir_icon} {direction}  |  목표 위험자산 {lead.get('target_risk_ratio', '?')}%",
        f"  합의: {lead.get('committee_consensus', '?').upper()}",
        "",
    ]

    if orders:
        lines.append("📋 <b>주문 내역</b>")
        sell_total = sum(o["trade_value"] for o in orders if o["action"] == "매도")
        buy_total  = sum(o["trade_value"] for o in orders if o["action"] == "매수")
        for o in orders:
            icon = "🔴" if o["action"] == "매도" else "🟢"
            lines.append(f"  {icon} {o['action']} {o['name']}  {o['order_qty']:,}주")
        lines.append(f"  매도 합계: {sell_total:,.0f}원")
        lines.append(f"  매수 합계: {buy_total:,.0f}원")
    else:
        lines.append("📋 <b>주문 없음</b> — 현 비중 유지")

    lines += [
        "",
        f"✅ DC 검증: {v['alert']}",
        f"  리밸런싱 후 위험 {v['after_risk_pct']:.1f}% / 안전 {v['after_safe_pct']:.1f}%",
    ]

    action_items = lead.get("action_items", [])
    high = [a for a in action_items if a.get("priority") == "high"]
    if high:
        lines += ["", "⚠️ <b>긴급 액션</b>"]
        for a in high[:3]:
            lines.append(f"  • {a['action']} {a['name']}")

    # ── 어드바이저 섹션 ──────────────────────────────────────────────────────
    if advisor:
        sc    = advisor.get("score", {})
        score = sc.get("score", 0)
        grade = sc.get("grade", "–")
        comment = sc.get("comment", "")
        score_icon = "🟢" if score >= 80 else ("🟠" if score >= 65 else "🔴")

        issues = advisor.get("issues", [])
        warn_issues = [i for i in issues if i["severity"] in ("warning", "critical")]

        recs = advisor.get("recommendations", [])
        top_rec = recs[0] if recs else None

        lines += ["", f"💡 <b>포트폴리오 진단</b>",
                  f"  {score_icon} 건강 점수: <b>{score}점 ({grade}등급)</b> — {comment}"]

        if warn_issues:
            lines.append(f"  경고 이슈 {len(warn_issues)}건:")
            sev_icon = {"critical": "🔴", "warning": "🟠", "info": "🔵"}
            for iss in warn_issues[:2]:
                lines.append(f"    {sev_icon.get(iss['severity'],'•')} {iss['title']}")

        if top_rec and top_rec.get("orders"):
            lines.append(f"\n  📌 추천: {top_rec['title']}")
            for o in top_rec["orders"][:2]:
                icons = {"SELL": "🔻", "BUY": "🔺", "MOVE_TO_SAFE": "🔒"}
                amt = f"{o['amount']//10000}만원" if o.get("amount") else ""
                qty = f"{o['qty_est']}주 " if o.get("qty_est") else ""
                lines.append(f"    {icons.get(o['direction'],'•')} {o['name']} {qty}{amt}")

    return "\n".join(lines)


def build_email_html(summary, committee, quant, label="📊 투자 리포트", delta=None, advisor=None):
    """Gmail HTML 이메일 본문 생성"""
    lead   = committee.get("lead_decision", {})
    v      = quant["validation"]
    dc     = summary["dc_constraint"]
    orders = [o for o in quant["orders"] if o["action"] != "유지"]

    risk_pct   = dc["current_risk_pct"]
    risk_color = "#dc3545" if risk_pct >= 69 else ("#fd7e14" if risk_pct >= 65 else "#198754")

    total_val  = summary["total_value"]
    total_prof = summary["total_profit"]
    profit_pct = total_prof / (total_val - total_prof) * 100 if total_val != total_prof else 0
    profit_color = "#198754" if total_prof >= 0 else "#dc3545"

    direction = lead.get("rebalancing_direction", "")
    dir_label = {"reduce_risk": "🔽 위험 축소", "increase_risk": "🔼 위험 확대",
                 "maintain": "➡️ 현상 유지"}.get(direction, direction)

    # 주문 행 HTML
    order_rows = ""
    for o in orders:
        bg = "#fff5f5" if o["action"] == "매도" else "#f0fff4"
        badge_color = "#dc3545" if o["action"] == "매도" else "#198754"
        order_rows += f"""
        <tr style="background:{bg}">
          <td style="padding:8px 12px;border-bottom:1px solid #eee">{o['name']}</td>
          <td style="padding:8px 12px;border-bottom:1px solid #eee;text-align:center">
            <span style="background:{badge_color};color:#fff;padding:2px 8px;border-radius:10px;font-size:12px">{o['action']}</span>
          </td>
          <td style="padding:8px 12px;border-bottom:1px solid #eee;text-align:right">{o['order_qty']:,}주</td>
          <td style="padding:8px 12px;border-bottom:1px solid #eee;text-align:right">{o['trade_value']:,.0f}원</td>
        </tr>"""

    if not order_rows:
        order_rows = '<tr><td colspan="4" style="padding:12px;text-align:center;color:#888">주문 없음 — 현 비중 유지</td></tr>'

    # ── 어드바이저 섹션 HTML ───────────────────────────────────────────────
    advisor_html = ""
    if advisor:
        sc      = advisor.get("score", {})
        score   = sc.get("score", 0)
        grade   = sc.get("grade", "–")
        comment = sc.get("comment", "")
        score_color = "#16a34a" if score >= 80 else ("#d97706" if score >= 65 else "#dc2626")

        issues      = advisor.get("issues", [])
        warn_issues = [i for i in issues if i["severity"] in ("warning", "critical")]
        sev_map     = {"critical": ("#fee2e2","#991b1b","🔴 위험"),
                       "warning":  ("#fef9c3","#92400e","🟠 경고")}

        issues_html = ""
        for iss in warn_issues[:3]:
            bg, fg, lbl = sev_map.get(iss["severity"], ("#f1f5f9","#475569","🔵"))
            issues_html += f"""
            <div style="display:flex;gap:8px;padding:6px 0;border-bottom:1px solid #f1f5f9;align-items:flex-start">
              <span style="background:{bg};color:{fg};padding:1px 7px;border-radius:8px;font-size:11px;font-weight:700;white-space:nowrap">{lbl}</span>
              <div style="font-size:12px;color:#334155">{iss['title']}</div>
            </div>"""

        recs    = advisor.get("recommendations", [])
        top_rec = recs[0] if recs and recs[0].get("orders") else None
        rec_html = ""
        if top_rec:
            order_rows_adv = ""
            for o in top_rec["orders"]:
                d_icons = {"SELL":"🔻","BUY":"🔺","MOVE_TO_SAFE":"🔒"}
                d_col   = {"SELL":"#dc2626","BUY":"#16a34a","MOVE_TO_SAFE":"#2563eb"}
                qty = f"{o['qty_est']}주" if o.get("qty_est") else "–"
                amt = f"{o['amount']:,}원" if o.get("amount") else "–"
                order_rows_adv += f"""
                <tr>
                  <td style="padding:6px 10px;color:{d_col.get(o['direction'],'#334155')};font-weight:700">{d_icons.get(o['direction'],'•')} {o['direction']}</td>
                  <td style="padding:6px 10px">{o['name']}</td>
                  <td style="padding:6px 10px;text-align:right">{qty}</td>
                  <td style="padding:6px 10px;text-align:right;font-weight:600">{amt}</td>
                </tr>"""
            rec_html = f"""
            <div style="margin-top:10px">
              <div style="font-size:12px;font-weight:700;color:#0369a1;margin-bottom:6px">📌 {top_rec['title']}</div>
              <table style="width:100%;border-collapse:collapse;font-size:12px;background:#f0f9ff;border-radius:8px">
                <tbody>{order_rows_adv}</tbody>
              </table>
            </div>"""

        advisor_html = f"""
    <div style="margin-bottom:20px">
      <div style="font-size:13px;font-weight:700;margin-bottom:10px">💡 포트폴리오 진단</div>
      <div style="display:flex;gap:12px;align-items:center;background:#f8fafc;border-radius:10px;padding:14px 16px;margin-bottom:10px">
        <div style="width:56px;height:56px;border-radius:50%;border:3px solid {score_color};display:flex;flex-direction:column;align-items:center;justify-content:center;flex-shrink:0">
          <div style="font-size:16px;font-weight:800;color:{score_color};line-height:1">{score}</div>
          <div style="font-size:10px;color:{score_color}">등급 {grade}</div>
        </div>
        <div>
          <div style="font-weight:700;color:{score_color}">{comment}</div>
          <div style="font-size:12px;color:#64748b;margin-top:3px">경고/위험 이슈 {len(warn_issues)}건 | 추천 {len(recs)}건</div>
        </div>
      </div>
      {issues_html}
      {rec_html}
    </div>"""

    # 매크로 — 숫자/문자열 모두 안전하게 처리
    macro   = summary.get("macro", {})
    regime  = macro.get("regime", "-")
    dff_raw = macro.get("dff", "-")
    krw_raw = macro.get("usd_krw", "-")
    dff_str = f"{dff_raw}%" if isinstance(dff_raw, (int, float)) else str(dff_raw)
    krw_str = f"{krw_raw:,.0f}" if isinstance(krw_raw, (int, float)) else str(krw_raw)

    # 전일 대비 섹션 HTML
    if delta:
        gap_label = f"{delta['days_gap']}일 전" if delta["days_gap"] > 1 else "전일"
        v_chg = delta["value_change"]
        p_chg = delta["profit_pct_change"]
        r_chg = delta["risk_change"]
        def chg_color(v): return "#198754" if v >= 0 else "#dc3545"
        def chg_sign(v):  return "+" if v >= 0 else ""
        delta_html = f"""
    <div style="margin-bottom:20px">
      <div style="font-size:13px;font-weight:700;margin-bottom:8px">📈 전일 대비 ({gap_label})</div>
      <div style="display:flex;gap:10px;flex-wrap:wrap">
        <div style="flex:1;min-width:110px;background:#f8f9fa;border-radius:8px;padding:10px 14px">
          <div style="font-size:10px;color:#666;margin-bottom:3px">평가액 변화</div>
          <div style="font-size:15px;font-weight:700;color:{chg_color(v_chg)}">{chg_sign(v_chg)}{v_chg:,.0f}원</div>
        </div>
        <div style="flex:1;min-width:110px;background:#f8f9fa;border-radius:8px;padding:10px 14px">
          <div style="font-size:10px;color:#666;margin-bottom:3px">수익률 변화</div>
          <div style="font-size:15px;font-weight:700;color:{chg_color(p_chg)}">{chg_sign(p_chg)}{p_chg:.2f}%p</div>
        </div>
        <div style="flex:1;min-width:110px;background:#f8f9fa;border-radius:8px;padding:10px 14px">
          <div style="font-size:10px;color:#666;margin-bottom:3px">위험자산 변화</div>
          <div style="font-size:15px;font-weight:700;color:{chg_color(r_chg)}">{chg_sign(r_chg)}{r_chg:.2f}%p</div>
        </div>
      </div>
    </div>"""
    else:
        delta_html = ""

    return f"""<!DOCTYPE html>
<html>
<head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1"></head>
<body style="margin:0;padding:0;background:#f4f6f8;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif">
<div style="max-width:600px;margin:24px auto;background:#fff;border-radius:12px;overflow:hidden;box-shadow:0 2px 12px rgba(0,0,0,.08)">

  <!-- 헤더 -->
  <div style="background:#1a1a2e;padding:24px 28px;color:#fff">
    <div style="font-size:11px;letter-spacing:.1em;color:#8892b0;margin-bottom:6px">DC형 퇴직연금 ETF 투자 시스템</div>
    <div style="font-size:22px;font-weight:800">{label}</div>
    <div style="font-size:12px;color:#8892b0;margin-top:6px">{datetime.now().strftime('%Y년 %m월 %d일 %H:%M')} 기준</div>
  </div>

  <div style="padding:24px 28px">

    <!-- KPI 카드 -->
    <div style="display:flex;gap:12px;margin-bottom:24px;flex-wrap:wrap">
      <div style="flex:1;min-width:140px;background:#f8f9fa;border-radius:10px;padding:16px">
        <div style="font-size:10px;color:#666;margin-bottom:4px;text-transform:uppercase;letter-spacing:.05em">총 평가액</div>
        <div style="font-size:18px;font-weight:800">{total_val/1e8:.2f}억원</div>
      </div>
      <div style="flex:1;min-width:140px;background:#f8f9fa;border-radius:10px;padding:16px">
        <div style="font-size:10px;color:#666;margin-bottom:4px;text-transform:uppercase;letter-spacing:.05em">누적 수익</div>
        <div style="font-size:18px;font-weight:800;color:{profit_color}">{'+' if total_prof>=0 else ''}{profit_pct:.1f}%</div>
      </div>
      <div style="flex:1;min-width:140px;background:#f8f9fa;border-radius:10px;padding:16px">
        <div style="font-size:10px;color:#666;margin-bottom:4px;text-transform:uppercase;letter-spacing:.05em">위험자산</div>
        <div style="font-size:18px;font-weight:800;color:{risk_color}">{risk_pct:.1f}%</div>
        <div style="font-size:10px;color:#999">한도 70%</div>
      </div>
    </div>

    {delta_html}

    {advisor_html}

    <!-- 위원회 결정 -->
    <div style="background:#f0f7ff;border-left:4px solid #2563eb;border-radius:0 8px 8px 0;padding:14px 16px;margin-bottom:20px">
      <div style="font-size:11px;color:#2563eb;font-weight:700;margin-bottom:4px">🤖 위원회 결정</div>
      <div style="font-size:16px;font-weight:700">{dir_label}</div>
      <div style="font-size:12px;color:#555;margin-top:4px">
        목표 위험자산 {lead.get('target_risk_ratio','?')}%  |  합의 수준 {lead.get('committee_consensus','?').upper()}
      </div>
    </div>

    <!-- 주문 내역 -->
    <div style="margin-bottom:20px">
      <div style="font-size:13px;font-weight:700;margin-bottom:10px">📋 리밸런싱 주문</div>
      <table style="width:100%;border-collapse:collapse;font-size:13px">
        <thead>
          <tr style="background:#f8f9fa">
            <th style="padding:8px 12px;text-align:left;font-size:11px;color:#666">종목</th>
            <th style="padding:8px 12px;text-align:center;font-size:11px;color:#666">구분</th>
            <th style="padding:8px 12px;text-align:right;font-size:11px;color:#666">수량</th>
            <th style="padding:8px 12px;text-align:right;font-size:11px;color:#666">금액</th>
          </tr>
        </thead>
        <tbody>{order_rows}</tbody>
      </table>
    </div>

    <!-- DC 검증 -->
    <div style="background:#f0fff4;border:1px solid #bbf7d0;border-radius:8px;padding:12px 16px;margin-bottom:20px;font-size:13px">
      <span style="color:#15803d;font-weight:700">✅ DC 검증 통과</span>
      &nbsp;리밸런싱 후 위험자산 <strong>{v['after_risk_pct']:.1f}%</strong> / 안전자산 <strong>{v['after_safe_pct']:.1f}%</strong>
    </div>

    <!-- 매크로 -->
    <div style="font-size:12px;color:#888;border-top:1px solid #eee;padding-top:14px">
      📌 매크로 국면: {regime}
      &nbsp;&nbsp;|&nbsp;&nbsp;
      DFF: {dff_str}
      &nbsp;&nbsp;|&nbsp;&nbsp;
      USD/KRW: {krw_str}
    </div>
  </div>

  <!-- 푸터 -->
  <div style="background:#f8f9fa;padding:14px 28px;font-size:11px;color:#aaa;text-align:center">
    DC형 퇴직연금 ETF 투자 시스템 · 자동 생성 리포트<br>
    ※ 매매는 반드시 퇴직연금 전용 계좌에서 직접 실행하세요
  </div>
</div>
</body>
</html>"""


# ── Gmail 발송 ────────────────────────────────────────────────────────────
def send_gmail(html_body, subject, config):
    gmail_cfg = config["gmail"]

    if not is_configured(gmail_cfg.get("app_password", "")):
        print("  ⚠️  Gmail 앱 비밀번호 미설정 — 건너뜀")
        return False

    sender   = gmail_cfg["sender_email"]
    password = gmail_cfg["app_password"]
    recipients = gmail_cfg.get("recipients", [sender])

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"]    = f"퇴직연금 투자시스템 <{sender}>"
    msg["To"]      = ", ".join(recipients)
    msg.attach(MIMEText(html_body, "html", "utf-8"))

    try:
        with smtplib.SMTP("smtp.gmail.com", 587, timeout=30) as server:
            server.ehlo()
            # ✅ FIX: certifi SSL context 명시적 전달 (macOS SSL 인증서 오류 방지)
            server.starttls(context=_SSL_CTX)
            server.ehlo()
            server.login(sender, password)
            server.sendmail(sender, recipients, msg.as_string())
        print(f"  ✅ Gmail 발송 완료 → {', '.join(recipients)}")
        return True
    except smtplib.SMTPAuthenticationError as e:
        print("  ❌ Gmail 인증 실패 — 다음을 확인하세요:")
        print("     1. 일반 비밀번호가 아닌 '앱 비밀번호' 사용")
        print("     2. Google 계정 → 보안 → 2단계 인증 → 앱 비밀번호")
        print("     3. 앱 비밀번호는 16자리 (공백 없이 입력)")
        print(f"     오류 상세: {e}")
        return False
    except smtplib.SMTPException as e:
        print(f"  ❌ Gmail SMTP 오류: {e}")
        print("     Gmail SMTP가 차단됐을 수 있습니다. Google 계정 보안 설정 확인")
        return False
    except OSError as e:
        print(f"  ❌ 네트워크 연결 실패: {e}")
        print("     인터넷 연결 상태 및 방화벽 설정을 확인하세요")
        return False
    except Exception as e:
        print(f"  ❌ Gmail 발송 오류 ({type(e).__name__}): {e}")
        return False


# ── Telegram 발송 ─────────────────────────────────────────────────────────
def send_telegram(message, config):
    tg_cfg = config["telegram"]

    if not is_configured(tg_cfg.get("bot_token", "")):
        print("  ⚠️  Telegram 봇 토큰 미설정 — 건너뜀")
        return False

    bot_token = tg_cfg["bot_token"]
    chat_id   = tg_cfg["chat_id"]

    if not is_configured(str(chat_id)):
        print("  ⚠️  Telegram chat_id 미설정 — 건너뜀")
        return False

    url  = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    data = urllib.parse.urlencode({
        "chat_id":    chat_id,
        "text":       message,
        "parse_mode": "HTML",
    }).encode("utf-8")

    try:
        req  = urllib.request.Request(url, data=data, method="POST")
        with urllib.request.urlopen(req, timeout=20, context=_SSL_CTX) as resp:
            result = json.loads(resp.read())
        if result.get("ok"):
            print(f"  ✅ Telegram 발송 완료 → chat_id {chat_id}")
            return True
        else:
            desc = result.get("description","?")
            print(f"  ❌ Telegram API 오류: {desc}")
            if "bot was blocked" in desc.lower():
                print("     봇이 차단됐습니다. Telegram에서 봇과 대화 후 /start 입력")
            elif "chat not found" in desc.lower():
                print("     chat_id가 잘못됐습니다. @userinfobot 으로 chat_id 재확인")
            elif "unauthorized" in desc.lower():
                print("     bot_token이 잘못됐습니다. @BotFather에서 토큰 재발급")
            return False
    except urllib.error.HTTPError as e:
        body = e.read().decode()
        print(f"  ❌ Telegram HTTP {e.code}: {body}")
        if e.code == 401:
            print("     bot_token 인증 실패 → @BotFather에서 토큰 재발급 필요")
        elif e.code == 403:
            print("     접근 거부 — 봇이 삭제됐거나 토큰이 만료됨")
        return False
    except OSError as e:
        print(f"  ❌ 네트워크 연결 실패: {e}")
        print("     인터넷 연결 상태 및 방화벽 설정을 확인하세요")
        return False
    except Exception as e:
        print(f"  ❌ Telegram 발송 오류 ({type(e).__name__}): {e}")
        return False


# ── 메인 ─────────────────────────────────────────────────────────────────
def run(summary, committee, quant, config=None, label=None, mock=False, delta=None, advisor=None):
    """
    summary, committee, quant: 각 레이어 결과 딕셔너리
    config: notify_config.json 딕셔너리 (None이면 자동 로드)
    label: 이메일/텔레그램 제목 접두어 (None이면 시간대로 자동 결정)
    mock: True면 실제 발송 없이 미리보기만 출력
    delta: layer6_history.calc_delta() 결과 (전일 대비, 없으면 None)
    advisor: rebalance_advisor.run() 결과 (None이면 자동 로드 시도)
    """
    # advisor 자동 로드
    if advisor is None:
        advisor = load_advisor()
    if config is None:
        config = load_config()

    # 시간대별 자동 라벨
    if label is None:
        hour = datetime.now().hour
        if 6 <= hour < 12:
            label = config["notify"].get("morning_label", "🌅 장 시작 전")
        else:
            label = config["notify"].get("afternoon_label", "📈 장 마감 후")

    prefix  = config["gmail"].get("subject_prefix", "[퇴직연금]")
    subject = f"{prefix} {label} 리포트 — {datetime.now().strftime('%m/%d %H:%M')}"

    print(f"\n  레이어 5 — 알림 발송 [{label}]")
    print(f"  {'─'*50}")

    # 메시지 빌드 (delta + advisor 포함)
    tg_msg     = build_telegram_message(summary, committee, quant, label, delta=delta, advisor=advisor)
    email_html = build_email_html(summary, committee, quant, label, delta=delta, advisor=advisor)

    if mock:
        print("\n  [MOCK] Telegram 메시지 미리보기:")
        print("  " + "\n  ".join(tg_msg.split("\n")))
        print("\n  [MOCK] Gmail 제목:", subject)
        print("  [MOCK] 실제 발송은 하지 않음\n")
        return {"gmail": "mock", "telegram": "mock"}

    results = {}

    # Gmail
    if config["gmail"].get("enabled", True):
        results["gmail"] = send_gmail(email_html, subject, config)
    else:
        print("  ℹ️  Gmail 비활성화")
        results["gmail"] = None

    # Telegram
    if config["telegram"].get("enabled", True):
        results["telegram"] = send_telegram(tg_msg, config)
    else:
        print("  ℹ️  Telegram 비활성화")
        results["telegram"] = None

    return results


# ── 연결 테스트 ────────────────────────────────────────────────────────────
def test_connections(config=None):
    """Gmail SMTP + Telegram API 연결만 테스트 (발송 없음)"""
    if config is None:
        config = load_config()

    print("\n  ═══ 알림 연결 테스트 ═══")

    # Gmail SMTP 연결 테스트
    gmail_cfg = config.get("gmail", {})
    sender    = gmail_cfg.get("sender_email", "")
    password  = gmail_cfg.get("app_password", "")
    if is_configured(password):
        try:
            with smtplib.SMTP("smtp.gmail.com", 587, timeout=20) as s:
                s.ehlo()
                s.starttls(context=_SSL_CTX)
                s.ehlo()
                s.login(sender, password)
            print(f"  ✅ Gmail SMTP 연결 성공 ({sender})")
        except smtplib.SMTPAuthenticationError:
            print(f"  ❌ Gmail 인증 실패 — 앱 비밀번호 확인 필요")
        except Exception as e:
            print(f"  ❌ Gmail 연결 오류: {e}")
    else:
        print("  ⚠️  Gmail 앱 비밀번호 미설정")

    # Telegram getMe 테스트
    tg_cfg    = config.get("telegram", {})
    bot_token = tg_cfg.get("bot_token", "")
    chat_id   = tg_cfg.get("chat_id", "")
    if is_configured(bot_token):
        try:
            url = f"https://api.telegram.org/bot{bot_token}/getMe"
            with urllib.request.urlopen(
                urllib.request.Request(url), timeout=10, context=_SSL_CTX
            ) as resp:
                info = json.loads(resp.read())
            bot_name = info.get("result", {}).get("username", "?")
            print(f"  ✅ Telegram 봇 연결 성공 (@{bot_name})")
            # chat_id 확인
            if is_configured(str(chat_id)):
                print(f"     chat_id: {chat_id}")
            else:
                print(f"  ⚠️  chat_id 미설정 — @userinfobot 으로 확인하세요")
        except urllib.error.HTTPError as e:
            print(f"  ❌ Telegram HTTP {e.code} — bot_token 확인 필요")
        except Exception as e:
            print(f"  ❌ Telegram 연결 오류: {e}")
    else:
        print("  ⚠️  Telegram bot_token 미설정")


# ── 단독 실행 ─────────────────────────────────────────────────────────────
if __name__ == "__main__":
    mock = "--mock" in sys.argv
    test = "--test" in sys.argv

    # ── 연결 테스트 모드 ──────────────────────────────────────────────────
    if test:
        test_connections()
        sys.exit(0)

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
        print("   먼저 python3 run_pipeline.py --mock 을 실행하세요.")
        sys.exit(1)

    advisor = load_advisor(data_dir)
    config  = load_config()
    run(summary, committee, quant, config=config, mock=mock, advisor=advisor)
