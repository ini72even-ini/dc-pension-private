#!/usr/bin/env python3
"""
crisis_monitor.py
=================
장 중 위기 감지 모듈 — DC형 퇴직연금 ETF 투자 시스템

실행 트리거:
  1. KOSPI 당일 낙폭 ≤ -3% → 위기 리포트 즉시 생성 + Telegram/Gmail 발송
  2. 보유 ETF 개별 종목 -5% → 즉시 스코어 재계산 + 경보
  3. VIX ≥ 25 (극단위험) → 방어 자산 점검 권고

실행 방식:
  python3 crisis_monitor.py              # 수동 1회 점검
  python3 crisis_monitor.py --watch 10  # 10분 간격 반복 감시 (장 중 데몬)
  python3 crisis_monitor.py --mock       # 모의 데이터로 테스트

출력:
  data/crisis_report_YYYYMMDD_HHMM.html  # 위기 리포트 HTML
  Telegram/Gmail 즉시 발송
"""

import json
import math
import os
import sys
import time
from datetime import datetime, date
from typing import Optional

PIPELINE_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_DIR  = os.path.dirname(PIPELINE_DIR)
DATA_DIR     = os.path.join(PROJECT_DIR, "data")

sys.path.insert(0, PIPELINE_DIR)

# ── 임계값 상수 ────────────────────────────────────────────────────────────
KOSPI_CRASH_THRESHOLD  = -0.03   # -3% KOSPI 급락 → 위기 리포트
HOLDING_DROP_THRESHOLD = -0.05   # -5% 개별 ETF → 즉시 스코어 재계산
VIX_EXTREME_THRESHOLD  = 25.0    # VIX ≥ 25 → 극단위험
WATCH_INTERVAL_SEC     = 600     # 10분 감시 기본값


# ── 보유 종목 로드 ─────────────────────────────────────────────────────────

def _load_holdings_config() -> list[dict]:
    """holdings_config.json에서 보유 종목 목록 로드."""
    cfg_path = os.path.join(DATA_DIR, "holdings_config.json")
    if not os.path.exists(cfg_path):
        return []
    try:
        with open(cfg_path, encoding="utf-8") as f:
            return json.load(f).get("holdings", [])
    except Exception:
        return []


def _get_holding_codes() -> list[str]:
    items = _load_holdings_config()
    codes = []
    for h in items:
        if isinstance(h, dict):
            code = h.get("code") or h.get("ticker", "")
        else:
            code = str(h)
        if code:
            codes.append(code)
    return codes


# ── 알림 설정 로드 ────────────────────────────────────────────────────────

def _load_notify_cfg() -> Optional[dict]:
    p = os.path.join(PIPELINE_DIR, "notify_config.json")
    if not os.path.exists(p):
        return None
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


# ── Telegram 발송 ─────────────────────────────────────────────────────────

def _send_telegram(text: str, cfg: Optional[dict] = None) -> bool:
    if cfg is None:
        cfg = _load_notify_cfg()
    if not cfg:
        print("  ⚠️  notify_config.json 없음")
        return False
    tg = cfg.get("telegram", {})
    if not (tg.get("enabled") and tg.get("bot_token") and tg.get("chat_id")):
        return False
    import urllib.request, urllib.parse
    try:
        payload = json.dumps({
            "chat_id":    tg["chat_id"],
            "text":       text,
            "parse_mode": "HTML",
        }).encode("utf-8")
        req = urllib.request.Request(
            f"https://api.telegram.org/bot{tg['bot_token']}/sendMessage",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        urllib.request.urlopen(req, timeout=10)
        return True
    except Exception as e:
        print(f"  [TG-ERR] {e}", file=sys.stderr)
        return False


def _send_gmail(subject: str, html_body: str, cfg: Optional[dict] = None) -> bool:
    if cfg is None:
        cfg = _load_notify_cfg()
    if not cfg:
        return False
    gm = cfg.get("gmail", {})
    if not (gm.get("enabled") and gm.get("app_password")):
        return False
    import ssl, smtplib
    from email.mime.multipart import MIMEMultipart
    from email.mime.text import MIMEText
    try:
        import certifi
        ssl_ctx = ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        ssl_ctx = ssl.create_default_context()
    try:
        msg = MIMEMultipart("alternative")
        msg["Subject"] = subject
        msg["From"]    = gm["sender_email"]
        msg["To"]      = ", ".join(gm.get("recipients", [gm["sender_email"]]))
        msg.attach(MIMEText(html_body, "html", "utf-8"))
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, context=ssl_ctx) as srv:
            srv.login(gm["sender_email"], gm["app_password"])
            srv.sendmail(gm["sender_email"], gm.get("recipients", [gm["sender_email"]]),
                         msg.as_string())
        return True
    except Exception as e:
        print(f"  [GMAIL-ERR] {e}", file=sys.stderr)
        return False


# ── 실시간 시장 데이터 수집 ────────────────────────────────────────────────

def fetch_market_snapshot(mock: bool = False) -> dict:
    """
    현재 시장 데이터 수집.
    mock 모드: 위기 시나리오 시뮬레이션 (KOSPI -3.5%, VIX 26)
    """
    if mock:
        return {
            "domestic_indices": {
                "KOSPI":  {"price": 2450.0, "change_pct": -3.5},
                "KOSDAQ": {"price": 720.0,  "change_pct": -4.1},
            },
            "us_indices": {
                "VIX":    {"price": 26.2, "change_pct": 12.0},
                "SP500":  {"price": 5800, "change_pct": -1.1},
                "NASDAQ": {"price": 18500, "change_pct": -1.4},
            },
            "etf_prices": {
                "442580": {"close": 112000, "change_pct": -5.8},
                "487240": {"close": 35000,  "change_pct": -2.1},
                "445290": {"close": 29000,  "change_pct": -6.2},
                "461450": {"close": 9800,   "change_pct": -4.8},
                "360750": {"close": 27000,  "change_pct": -1.2},
                "485540": {"close": 14000,  "change_pct": -7.1},
                "139220": {"close": 5800,   "change_pct": -1.8},
            },
            "_meta": {"collected_at": datetime.now().isoformat()[:16], "mock": True},
        }

    try:
        from market_data_collector import collect_all
        snap = collect_all()
        return snap if snap else {}
    except Exception as e:
        print(f"  [ERR] 시장 데이터 수집 실패: {e}", file=sys.stderr)
        return {}


def fetch_etf_prices_pykrx(tickers: list[str]) -> dict:
    """pykrx로 보유 ETF 현재가 + 등락률 수집."""
    result = {t: None for t in tickers}
    try:
        import pykrx.stock as stock
        import io as _io, contextlib as _ctx
        from datetime import timedelta
        for t in tickers:
            for delta in range(3):
                d = (date.today() - timedelta(days=delta)).strftime("%Y%m%d")
                try:
                    _buf = _io.StringIO()
                    with _ctx.redirect_stdout(_buf), _ctx.redirect_stderr(_buf):
                        df = stock.get_market_ohlcv_by_date(d, d, t)
                    if df is not None and not df.empty:
                        close = int(df["종가"].iloc[-1])
                        open_ = int(df["시가"].iloc[-1])
                        chg   = (close - open_) / open_ * 100 if open_ else 0.0
                        result[t] = {"close": close, "change_pct": round(chg, 2)}
                        break
                except Exception:
                    continue
    except ImportError:
        pass
    return result


# ── 위기 조건 판별 ─────────────────────────────────────────────────────────

def detect_crisis(snapshot: dict, etf_prices: Optional[dict] = None) -> dict:
    """
    위기 조건 감지.
    Returns:
        {
          "is_crisis": bool,
          "kospi_crash": bool,
          "kospi_chg_pct": float|None,
          "vix_extreme": bool,
          "vix_level": float|None,
          "dropped_holdings": [{"code", "name", "change_pct", "close"}, ...],
        }
    """
    di    = snapshot.get("domestic_indices", {})
    us    = snapshot.get("us_indices", {})
    kospi = di.get("KOSPI", {}) if isinstance(di.get("KOSPI"), dict) else {}
    vix_d = us.get("VIX", {})   if isinstance(us.get("VIX"), dict) else {}

    # KOSPI 급락
    kospi_chg = kospi.get("change_pct")
    kospi_crash = (kospi_chg is not None
                   and not math.isnan(float(kospi_chg))
                   and kospi_chg / 100 <= KOSPI_CRASH_THRESHOLD)

    # VIX 극단위험
    vix_val = vix_d.get("price") if isinstance(vix_d, dict) else None
    if vix_val is None and isinstance(vix_d, (int, float)):
        vix_val = float(vix_d)
    vix_extreme = (vix_val is not None
                   and not math.isnan(float(vix_val))
                   and float(vix_val) >= VIX_EXTREME_THRESHOLD)

    # 개별 ETF 급락 감지
    dropped = []
    holdings_cfg = {h.get("code"): h.get("name", h.get("code"))
                    for h in _load_holdings_config() if isinstance(h, dict)}
    holding_codes = _get_holding_codes()

    # etf_prices가 제공되지 않은 경우 snapshot에서 추출
    if etf_prices is None:
        etf_prices = snapshot.get("etf_prices", {})

    for code in holding_codes:
        info = etf_prices.get(code) if etf_prices else None
        if not info:
            continue
        chg = info.get("change_pct")
        if chg is None:
            continue
        try:
            chg_f = float(chg)
        except (TypeError, ValueError):
            continue
        if math.isnan(chg_f):
            continue
        if chg_f / 100 <= HOLDING_DROP_THRESHOLD:
            dropped.append({
                "code":       code,
                "name":       holdings_cfg.get(code, code),
                "change_pct": chg_f,
                "close":      info.get("close"),
            })

    is_crisis = kospi_crash or vix_extreme or (len(dropped) > 0)

    return {
        "is_crisis":       is_crisis,
        "kospi_crash":     kospi_crash,
        "kospi_chg_pct":   kospi_chg,
        "vix_extreme":     vix_extreme,
        "vix_level":       vix_val,
        "dropped_holdings": dropped,
    }


# ── 즉시 스코어 재계산 ─────────────────────────────────────────────────────

def rescore_holding(ticker: str) -> Optional[dict]:
    """
    단일 ETF 긴급 스코어 재계산.
    portfolio_review.run_portfolio_review()를 통해 전체 재계산 후 해당 종목 추출.
    """
    try:
        from portfolio_review import run_portfolio_review
        result = run_portfolio_review(mock=False)
        for h in result.get("holdings", []):
            if h.get("ticker") == ticker or h.get("code") == ticker:
                return {
                    "ticker": ticker,
                    "name":   h.get("name", ticker),
                    "score":  h.get("score"),
                    "signal": h.get("signal", "—"),
                }
        return None
    except Exception as e:
        print(f"  [RESCORE-ERR] {ticker}: {e}", file=sys.stderr)
        return None


# ── 위기 리포트 HTML 생성 ──────────────────────────────────────────────────

def build_crisis_html(crisis: dict, snapshot: dict, rescored: list[dict]) -> str:
    """위기 리포트 HTML 생성."""
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    di = snapshot.get("domestic_indices", {})
    us = snapshot.get("us_indices", {})

    def _fmt(d, key="price", fmt="{:,.2f}"):
        if not isinstance(d, dict):
            return "—"
        v = d.get(key)
        if v is None: return "—"
        try:
            return fmt.format(float(v))
        except Exception:
            return str(v)

    def _chg_span(chg):
        if chg is None: return '<span style="color:#64748b">—</span>'
        color = "#22c55e" if chg >= 0 else "#ef4444"
        sign  = "▲" if chg >= 0 else "▼"
        return f'<span style="color:{color}">{sign}{abs(chg):.2f}%</span>'

    # 위기 유형 배너
    crisis_type = []
    if crisis["kospi_crash"]:
        crisis_type.append(f"🔴 KOSPI 급락 ({crisis['kospi_chg_pct']:+.2f}%)")
    if crisis["vix_extreme"]:
        crisis_type.append(f"🔴 VIX 극단위험 ({crisis['vix_level']:.1f})")
    for d in crisis["dropped_holdings"]:
        crisis_type.append(f"🚨 {d['name']} 급락 ({d['change_pct']:+.2f}%)")
    crisis_banner = " &nbsp;|&nbsp; ".join(crisis_type) if crisis_type else "위기 감지"

    # KOSPI 패널
    kospi_d  = di.get("KOSPI")  if isinstance(di.get("KOSPI"), dict)  else {}
    kosdaq_d = di.get("KOSDAQ") if isinstance(di.get("KOSDAQ"), dict) else {}
    vix_d    = us.get("VIX")    if isinstance(us.get("VIX"), dict)    else {}

    # 급락 종목 행
    drop_rows = ""
    for d in crisis["dropped_holdings"]:
        drop_rows += (
            f'<tr style="border-bottom:1px solid #1e293b">'
            f'<td style="padding:10px 8px;color:#f1f5f9;font-weight:700">{d["name"]}</td>'
            f'<td style="padding:10px 8px;color:#64748b">{d["code"]}</td>'
            f'<td style="padding:10px 8px;text-align:right">'
            f'{_chg_span(d["change_pct"])}</td>'
            f'<td style="padding:10px 8px;text-align:right;color:#94a3b8">'
            f'₩{d["close"]:,}' if d.get("close") else "—"
            f'</td>'
            f'</tr>'
        )

    # 긴급 재계산 결과
    rescore_rows = ""
    for rs in rescored:
        if not rs:
            continue
        score = rs.get("score")
        sig   = rs.get("signal", "—")
        name  = rs.get("name", rs.get("ticker", ""))
        score_str = f"{score:.1f}" if score is not None and not (isinstance(score, float) and math.isnan(score)) else "—"
        sig_color = {"HOLD": "#16a34a", "MONITOR": "#d97706",
                     "SELL_WATCH": "#f97316", "SELL": "#dc2626"}.get(sig, "#64748b")
        rescore_rows += (
            f'<tr style="border-bottom:1px solid #1e293b">'
            f'<td style="padding:10px 8px;color:#f1f5f9;font-weight:700">{name}</td>'
            f'<td style="padding:10px 8px;text-align:right;font-size:1.1em;font-weight:800;color:#f1f5f9">'
            f'{score_str}</td>'
            f'<td style="padding:10px 8px;text-align:center">'
            f'<span style="background:{sig_color};padding:2px 8px;border-radius:6px;'
            f'font-size:0.76em;color:#fff;font-weight:700">{sig}</span></td>'
            f'</tr>'
        )

    return f"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="UTF-8">
<title>🚨 위기 리포트 — {now_str}</title>
<style>
  * {{ box-sizing:border-box; margin:0; padding:0; }}
  body {{ font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;
          background:#0f172a; color:#e2e8f0; padding:20px;
          max-width:800px; margin:0 auto; }}
  table {{ width:100%; border-collapse:collapse; }}
  th {{ font-size:0.72em; color:#64748b; padding:8px; border-bottom:1px solid #334155;
        text-align:left; }}
</style>
</head>
<body>

<!-- 위기 배너 -->
<div style="background:#1c0505;border:2px solid #dc2626;border-radius:12px;
            padding:16px 20px;margin-bottom:20px">
  <div style="font-size:1.1em;font-weight:800;color:#ef4444;margin-bottom:6px">
    🚨 위기 경보 — {now_str}
  </div>
  <div style="font-size:0.88em;color:#fca5a5">{crisis_banner}</div>
</div>

<!-- 시장 현황 -->
<div style="background:#1e293b;border-radius:10px;padding:14px 16px;margin-bottom:18px">
  <div style="font-size:0.76em;font-weight:700;color:#64748b;letter-spacing:.08em;
              margin-bottom:10px">🌐 현재 시장 현황</div>
  <div style="display:flex;flex-wrap:wrap;gap:8px">
    <div style="flex:1;min-width:110px;background:#0f172a;border-radius:8px;padding:10px 12px">
      <div style="font-size:0.68em;color:#64748b">KOSPI</div>
      <div style="font-weight:700;color:#f1f5f9">{_fmt(kospi_d, fmt="{:,.2f}")}</div>
      <div style="font-size:0.76em">{_chg_span(kospi_d.get("change_pct"))}</div>
    </div>
    <div style="flex:1;min-width:110px;background:#0f172a;border-radius:8px;padding:10px 12px">
      <div style="font-size:0.68em;color:#64748b">KOSDAQ</div>
      <div style="font-weight:700;color:#f1f5f9">{_fmt(kosdaq_d, fmt="{:,.2f}")}</div>
      <div style="font-size:0.76em">{_chg_span(kosdaq_d.get("change_pct"))}</div>
    </div>
    <div style="flex:1;min-width:110px;background:#0f172a;border-radius:8px;padding:10px 12px">
      <div style="font-size:0.68em;color:#64748b">VIX</div>
      <div style="font-weight:700;color:#f1f5f9">{_fmt(vix_d, fmt="{:.1f}")}</div>
      <div style="font-size:0.76em">{_chg_span(vix_d.get("change_pct"))}</div>
    </div>
  </div>
</div>

<!-- 급락 종목 -->
{f'''
<div style="background:#1c0f0f;border:1px solid #7c2d12;border-radius:10px;
            padding:14px 16px;margin-bottom:18px">
  <div style="font-size:0.76em;font-weight:700;color:#f97316;letter-spacing:.08em;
              margin-bottom:10px">🚨 보유 ETF 급락 종목</div>
  <table>
    <thead>
      <tr>
        <th>종목명</th><th>코드</th>
        <th style="text-align:right">등락률</th>
        <th style="text-align:right">현재가</th>
      </tr>
    </thead>
    <tbody>{drop_rows}</tbody>
  </table>
</div>
''' if crisis["dropped_holdings"] else ""}

<!-- 긴급 스코어 재계산 결과 -->
{f'''
<div style="background:#0f1f14;border:1px solid #14532d;border-radius:10px;
            padding:14px 16px;margin-bottom:18px">
  <div style="font-size:0.76em;font-weight:700;color:#4ade80;letter-spacing:.08em;
              margin-bottom:10px">⚡ 긴급 스코어 재계산 결과</div>
  <table>
    <thead>
      <tr><th>종목</th>
          <th style="text-align:right">스코어</th>
          <th style="text-align:center">신호</th></tr>
    </thead>
    <tbody>{rescore_rows}</tbody>
  </table>
</div>
''' if rescore_rows else ""}

<!-- 대응 가이드 -->
<div style="background:#0f172a;border:1px solid #334155;border-radius:10px;
            padding:14px 16px;margin-bottom:18px">
  <div style="font-size:0.76em;font-weight:700;color:#94a3b8;letter-spacing:.08em;
              margin-bottom:10px">📋 위기 대응 체크리스트</div>
  <div style="font-size:0.84em;color:#cbd5e1;line-height:1.9">
    {'<div>🔴 KOSPI 급락 감지 → SELL_WATCH 종목 즉시 손절 검토, 추가 매수 자제</div>' if crisis['kospi_crash'] else ''}
    {'<div>🔴 VIX 극단위험 → defensive_advisor.py 실행으로 방어자산 편입 후보 확인</div>' if crisis['vix_extreme'] else ''}
    {''.join(f"<div>🚨 {d['name']} 급락 → 스코어 재계산 결과 확인, 45점 미만 시 손절 검토</div>" for d in crisis["dropped_holdings"])}
    <div style="color:#475569;margin-top:8px;font-size:0.82em">
      * 모든 매매 결정은 daily_report.py 최종 확인 후 직접 실행하세요.
    </div>
  </div>
</div>

<div style="font-size:0.72em;color:#475569;text-align:center;margin-top:20px">
  자동 생성 — DC형 퇴직연금 ETF 투자 시스템 위기 모니터 | {now_str}
</div>
</body>
</html>"""


# ── 위기 발생 시 알림 발송 ─────────────────────────────────────────────────

def send_crisis_alert(crisis: dict, report_path: Optional[str] = None) -> None:
    """Telegram + Gmail 즉시 발송."""
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    cfg = _load_notify_cfg()

    lines = [f"🚨🚨 <b>DC퇴직연금 위기 경보</b>", f"<i>{now_str}</i>", ""]

    if crisis["kospi_crash"]:
        lines.append(f"  🔴 KOSPI 급락: {crisis['kospi_chg_pct']:+.2f}%")
    if crisis["vix_extreme"]:
        lines.append(f"  🔴 VIX 극단위험: {crisis['vix_level']:.1f}")
    for d in crisis["dropped_holdings"]:
        lines.append(f"  🚨 {d['name']}: {d['change_pct']:+.2f}%")

    lines += ["", "⚡ 즉시 포트폴리오 점검 필요"]
    if report_path:
        lines.append(f"📄 위기 리포트: {os.path.basename(report_path)}")

    tg_text = "\n".join(lines)
    _send_telegram(tg_text, cfg)

    # Gmail (HTML 리포트 발송은 파일이 있을 경우)
    if report_path and os.path.exists(report_path):
        with open(report_path, encoding="utf-8") as f:
            html_body = f.read()
        _send_gmail(f"🚨 DC퇴직연금 위기 경보 [{now_str}]", html_body, cfg)


# ── 메인 위기 점검 함수 ────────────────────────────────────────────────────

def run_crisis_check(mock: bool = False, rescore: bool = True) -> dict:
    """
    1회 위기 점검 실행.
    Returns: detect_crisis() 결과 dict + "report_path" 추가
    """
    now_str = datetime.now().strftime("%H:%M")
    print(f"\n── 위기 모니터 점검 [{now_str}] ──────────────────────")

    # 1. 시장 데이터 수집
    snapshot = fetch_market_snapshot(mock=mock)
    if not snapshot:
        print("  ⚠️  시장 데이터 없음 — 점검 건너뜀")
        return {"is_crisis": False}

    # 2. pykrx로 보유 ETF 현재가 재수집 (더 정확한 intraday 데이터)
    etf_prices = snapshot.get("etf_prices")
    if not mock:
        holding_codes = _get_holding_codes()
        fresh = fetch_etf_prices_pykrx(holding_codes)
        # None이 아닌 항목만 업데이트
        if etf_prices is None:
            etf_prices = {}
        for code, info in fresh.items():
            if info:
                etf_prices[code] = info

    # 3. 위기 감지
    crisis = detect_crisis(snapshot, etf_prices)

    # KOSPI 상황 출력
    kospi_chg = crisis.get("kospi_chg_pct")
    vix_lv    = crisis.get("vix_level")
    print(f"  KOSPI: {f'{kospi_chg:+.2f}%' if kospi_chg is not None else '—'}"
          f"  |  VIX: {f'{vix_lv:.1f}' if vix_lv is not None else '—'}"
          f"  |  급락종목: {len(crisis['dropped_holdings'])}개")

    if not crisis["is_crisis"]:
        print("  ✅ 위기 조건 미충족 — 정상")
        crisis["report_path"] = None
        return crisis

    # 4. 위기 → 긴급 스코어 재계산
    rescored = []
    if rescore and crisis["dropped_holdings"]:
        print(f"  ⚡ 긴급 스코어 재계산 중 ({len(crisis['dropped_holdings'])}종목)...")
        for d in crisis["dropped_holdings"]:
            rs = rescore_holding(d["code"])
            if rs:
                rescored.append(rs)
                sig = rs.get("signal", "—")
                sc  = rs.get("score")
                sc_str = f"{sc:.1f}" if sc is not None and not (isinstance(sc, float) and math.isnan(sc)) else "—"
                print(f"     {d['name']}: {sc_str}점 / {sig}")

    # 5. 위기 리포트 HTML 생성
    timestamp  = datetime.now().strftime("%Y%m%d_%H%M")
    report_path = os.path.join(DATA_DIR, f"crisis_report_{timestamp}.html")
    os.makedirs(DATA_DIR, exist_ok=True)
    html = build_crisis_html(crisis, snapshot, rescored)
    with open(report_path, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"  📄 위기 리포트: {report_path}")

    # 6. 알림 발송
    send_crisis_alert(crisis, report_path)

    crisis["report_path"] = report_path
    crisis["rescored"]    = rescored
    return crisis


# ── 감시 루프 (장 중 데몬) ────────────────────────────────────────────────

def watch_loop(interval_sec: int = WATCH_INTERVAL_SEC, mock: bool = False) -> None:
    """
    장 중 반복 감시. KST 09:00~15:45 사이에만 실행.
    Ctrl+C 로 종료.
    """
    import pytz
    KST = pytz.timezone("Asia/Seoul")

    print(f"\n🔍 위기 감시 루프 시작 (간격: {interval_sec}초) — Ctrl+C로 종료\n")
    while True:
        now_kst = datetime.now(KST)
        hour    = now_kst.hour
        minute  = now_kst.minute
        weekday = now_kst.weekday()  # 0=월 ~ 4=금

        # 장 시간 체크 (평일 09:00~15:45)
        is_market_hours = (
            weekday < 5
            and (hour > 9 or (hour == 9 and minute >= 0))
            and (hour < 15 or (hour == 15 and minute <= 45))
        )

        if is_market_hours or mock:
            try:
                run_crisis_check(mock=mock)
            except Exception as e:
                print(f"  [WATCH-ERR] {e}", file=sys.stderr)
        else:
            print(f"  [스킵] 장 시간 외 {now_kst.strftime('%H:%M')} (평일 09:00~15:45만 감시)")

        try:
            time.sleep(interval_sec)
        except KeyboardInterrupt:
            print("\n  감시 루프 종료")
            break


# ── CLI 진입점 ────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="DC 퇴직연금 위기 모니터")
    parser.add_argument("--mock",    action="store_true", help="모의 위기 시나리오 테스트")
    parser.add_argument("--watch",   type=int, metavar="SEC", nargs="?", const=WATCH_INTERVAL_SEC,
                        help=f"장 중 반복 감시 (기본 {WATCH_INTERVAL_SEC}초 간격)")
    parser.add_argument("--no-rescore", action="store_true", help="긴급 스코어 재계산 건너뜀")
    args = parser.parse_args()

    if args.watch is not None:
        watch_loop(interval_sec=args.watch, mock=args.mock)
    else:
        result = run_crisis_check(mock=args.mock, rescore=not args.no_rescore)
        if result.get("is_crisis"):
            print(f"\n  🚨 위기 감지! 리포트: {result.get('report_path')}")
        else:
            print("\n  ✅ 위기 없음")
        sys.exit(0 if not result.get("is_crisis") else 2)
