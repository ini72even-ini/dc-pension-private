"""
일일 장 마감 리포트 — DC형 퇴직연금 ETF 투자 시스템
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

평일 15:45 KST (장 마감 15분 후) 자동 실행:
  1. 보유 종목 5팩터 스코어링 + 매도 신호 판단
  2. 워치리스트 상위 후보 스크리닝
  3. HTML 리포트 생성 → data/daily_report_YYYYMMDD.html

실행:
  python daily_report.py           # 실제 데이터
  python daily_report.py --mock    # 테스트 (KRX 없이)
  python daily_report.py --no-screener  # 포트폴리오 점검만 (빠름)
"""

import json
import math
import os
import sys
from datetime import datetime, date

PIPELINE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR     = os.path.join(PIPELINE_DIR, "..", "data")
REPORTS_DIR  = os.path.join(DATA_DIR, "daily_reports")
os.makedirs(REPORTS_DIR, exist_ok=True)
sys.path.insert(0, PIPELINE_DIR)

HOLDINGS_PATH = os.path.join(DATA_DIR, "holdings_config.json")
TRACKER_PATH  = os.path.join(DATA_DIR, "portfolio_tracker.json")


# ══════════════════════════════════════════════════════════════════════════════
# 현재가 조회 (pykrx)
# ══════════════════════════════════════════════════════════════════════════════

def fetch_current_prices(tickers: list, mock: bool = False) -> dict:
    """
    pykrx 종가 조회. 실패 시 None 반환 (임의값 절대 금지).
    반환: {ticker: {"price": int|None, "change_pct": float|None}}
    """
    result = {t: {"price": None, "change_pct": None} for t in tickers}

    if mock:
        import random
        for t in tickers:
            base = {"442580": 146480, "487240": 42960, "445290": 34960,
                    "360750": 28610,  "485540": 16250}.get(t, 10000)
            chg = random.uniform(-0.03, 0.03)
            result[t] = {"price": int(base * (1 + chg)), "change_pct": round(chg * 100, 2)}
        return result

    try:
        import pykrx.stock as stock
        import io as _io, contextlib as _ctx
        from datetime import timedelta
        # 주말·공휴일 대비 최대 5거래일 룩백
        for t in tickers:
            for delta in range(5):
                d = (date.today() - timedelta(days=delta)).strftime("%Y%m%d")
                try:
                    _buf = _io.StringIO()
                    with _ctx.redirect_stdout(_buf), _ctx.redirect_stderr(_buf):
                        df = stock.get_market_ohlcv_by_date(d, d, t)
                    if df is not None and not df.empty:
                        close  = int(df["종가"].iloc[-1])
                        open_  = int(df["시가"].iloc[-1])
                        chg    = (close - open_) / open_ * 100 if open_ else None
                        result[t] = {"price": close, "change_pct": round(chg, 2) if chg else None}
                        break  # 데이터 찾으면 다음 티커로
                except Exception:
                    continue
    except ImportError:
        pass

    return result


# ══════════════════════════════════════════════════════════════════════════════
# HTML 생성
# ══════════════════════════════════════════════════════════════════════════════

def _signal_style(sig: str) -> tuple[str, str]:
    """(배경색, 텍스트) 반환"""
    return {
        "HOLD":       ("#14532d", "✅ HOLD"),
        "MONITOR":    ("#713f12", "⚠️ MONITOR"),
        "SELL_WATCH": ("#7c2d12", "🔶 SELL WATCH"),
        "SELL":       ("#450a0a", "🔴 SELL"),
        "UNSCORED":   ("#1e293b", "⬜ 미점검"),
    }.get(sig, ("#1e293b", sig))


def _fn(v) -> str:
    """팩터 숫자 안전 포맷 — NaN/None → '—'"""
    if v is None or (isinstance(v, float) and (math.isnan(v) or math.isinf(v))):
        return "—"
    return f"{v:.0f}"


def _score_bar(score: float) -> str:
    # NaN / None 방어
    if score is None or (isinstance(score, float) and (math.isnan(score) or math.isinf(score))):
        return '<div style="background:#1e293b;border-radius:4px;height:6px;width:100%;margin-top:4px"></div>'
    color = "#16a34a" if score >= 55 else "#d97706" if score >= 48 else "#dc2626"
    w     = min(int(score), 100)
    return (f'<div style="background:#1e293b;border-radius:4px;height:6px;width:100%;margin-top:4px">'
            f'<div style="background:{color};width:{w}%;height:100%;border-radius:4px"></div></div>')


def _fmt_krw(val: int | None) -> str:
    if val is None:
        return "—"
    return f"₩{val:,.0f}"


def _chg_html(chg: float | None) -> str:
    if chg is None:
        return '<span style="color:#64748b">—</span>'
    color = "#22c55e" if chg >= 0 else "#ef4444"
    sign  = "▲" if chg >= 0 else "▼"
    return f'<span style="color:{color}">{sign}{abs(chg):.2f}%</span>'


def _profit_html(pct: float) -> str:
    color = "#22c55e" if pct >= 0 else "#ef4444"
    sign  = "+" if pct >= 0 else ""
    return f'<span style="color:{color};font-weight:700">{sign}{pct:.1f}%</span>'


def _build_market_section(market_data: dict | None) -> str:
    """
    시장 현황 카드 섹션 HTML.
    market_data = market_data_collector.collect_all() 결과 (또는 validated_market_data.json)
    데이터가 없거나 None이면 빈 문자열 반환 (보고서에서 해당 섹션 숨김).
    """
    if not market_data:
        return ""

    di   = market_data.get("domestic_indices") or {}
    usdkrw_d = market_data.get("usdkrw")            # {"price": 1370.5, "source": "naver"}
    us   = market_data.get("us_indices") or {}
    macro = market_data.get("macro") or {}
    meta  = market_data.get("_meta") or {}
    collected_at = meta.get("collected_at", "")

    def _fmt(d, key="price", fmt="{:,.2f}"):
        if d is None:
            return "—"
        v = d.get(key) if isinstance(d, dict) else d
        if v is None:
            return "—"
        try:
            return fmt.format(float(v))
        except Exception:
            return str(v)

    def _chg(d):
        if not isinstance(d, dict):
            return '<span style="color:#64748b">—</span>'
        chg = d.get("change_pct")
        if chg is None:
            return '<span style="color:#64748b">—</span>'
        color = "#22c55e" if chg >= 0 else "#ef4444"
        sign  = "▲" if chg >= 0 else "▼"
        return f'<span style="color:{color}">{sign}{abs(chg):.2f}%</span>'

    # 한국 기준금리 (ECOS macro: {"KR_BASE_RATE": {"value": 3.5, ...}})
    kr_rate = None
    kr_rate_d = macro.get("KR_BASE_RATE")
    if isinstance(kr_rate_d, dict):
        kr_rate = kr_rate_d.get("value")
    elif isinstance(kr_rate_d, (int, float)):
        kr_rate = kr_rate_d

    us_10y = None
    us_10y_d = macro.get("US_10Y_YIELD")
    if isinstance(us_10y_d, dict):
        us_10y = us_10y_d.get("value")
    elif isinstance(us_10y_d, (int, float)):
        us_10y = us_10y_d

    kospi  = di.get("KOSPI")
    kosdaq = di.get("KOSDAQ")
    sp500  = us.get("SP500")
    nasdaq = us.get("NASDAQ")
    vix    = us.get("VIX")

    cards_data = [
        ("🇰🇷 KOSPI",    _fmt(kospi),         _chg(kospi)),
        ("🇰🇷 KOSDAQ",   _fmt(kosdaq),         _chg(kosdaq)),
        ("💱 USD/KRW",   _fmt(usdkrw_d, fmt="{:,.1f}원"), "—"),
        ("🇺🇸 S&P500",   _fmt(sp500, fmt="{:,.0f}"),      _chg(sp500)),
        ("🇺🇸 NASDAQ",   _fmt(nasdaq, fmt="{:,.0f}"),      _chg(nasdaq)),
        ("📉 VIX",        _fmt(vix, fmt="{:.1f}"),          _chg(vix)),
    ]
    if kr_rate is not None:
        cards_data.append(("🏦 한국금리", f"{kr_rate:.2f}%", "—"))
    if us_10y is not None:
        cards_data.append(("📊 미국10Y", f"{us_10y:.2f}%", "—"))

    cards_html = ""
    for label, val, chg_h in cards_data:
        cards_html += (
            f'<div style="flex:1;min-width:110px;max-width:160px;background:#0f172a;'
            f'border-radius:8px;padding:10px 12px;border:1px solid #1e293b">'
            f'<div style="font-size:0.68em;color:#64748b;margin-bottom:4px">{label}</div>'
            f'<div style="font-size:1.0em;font-weight:700;color:#f1f5f9">{val}</div>'
            f'<div style="font-size:0.76em;margin-top:3px">{chg_h}</div>'
            f'</div>'
        )

    ts_note = ""
    if collected_at:
        ts_note = f' <span style="color:#475569;font-size:0.72em">{collected_at[:16]} 기준</span>'

    return (
        f'<div style="margin-bottom:20px">'
        f'<div style="font-size:0.78em;font-weight:700;color:#64748b;letter-spacing:.08em;'
        f'margin-bottom:10px">🌐 시장 현황{ts_note}</div>'
        f'<div style="display:flex;flex-wrap:wrap;gap:8px">{cards_html}</div>'
        f'</div>'
    )


def _build_vix_banner(market_data: dict | None, vix_info: dict | None = None) -> str:
    """
    VIX 레짐 배너 HTML.
    vix_info: data_validator.check_vix_regime()의 VIX_REGIME_INFO 항목
              없으면 market_data에서 직접 VIX 파싱.
    """
    # VIX 값 결정
    vix_val = None
    if vix_info and vix_info.get("vix") is not None:
        vix_val   = vix_info["vix"]
        regime    = vix_info.get("regime", "")
        color     = vix_info.get("color", "#16a34a")
        icon      = vix_info.get("icon", "🟢")
        level     = vix_info.get("level", 0)
    elif market_data:
        us = market_data.get("us_indices") or {}
        vix_d = us.get("VIX")
        if isinstance(vix_d, dict):
            vix_val = vix_d.get("price")
        elif isinstance(vix_d, (int, float)):
            vix_val = vix_d
        if vix_val is not None:
            import math as _m
            if _m.isnan(float(vix_val)):
                vix_val = None
        if vix_val is not None:
            # 레짐 계산 (data_validator 함수 재사용 안 하고 인라인)
            v = float(vix_val)
            if v < 16:
                regime, color, icon, level = "정상",    "#16a34a", "🟢", 0
            elif v < 20:
                regime, color, icon, level = "경계",    "#d97706", "🟡", 1
            elif v < 25:
                regime, color, icon, level = "고위험",  "#f97316", "🟠", 2
            else:
                regime, color, icon, level = "극단위험","#dc2626", "🔴", 3

    if vix_val is None:
        return ""

    # 레짐별 조언 문구
    advice = {
        0: "현재 변동성은 안정적입니다. 정상적인 포트폴리오 운영을 유지하세요.",
        1: "변동성 상승 경계 구간입니다. 신규 매수 비중 확대 시 주의가 필요합니다.",
        2: "고변동성 구간입니다. 추가 매수 자제, SELL WATCH 종목 점검을 권장합니다.",
        3: "극단적 공포 구간입니다. 방어자산 비중 확대 및 손절 기준 재검토를 권장합니다.",
    }.get(level, "")

    bg_color = {0: "#0d1f15", 1: "#1c1508", 2: "#1c0e03", 3: "#1c0505"}.get(level, "#0f172a")
    border   = color

    return (
        f'<div style="background:{bg_color};border:1px solid {border};border-left:4px solid {border};'
        f'border-radius:10px;padding:12px 16px;margin-bottom:18px;'
        f'display:flex;align-items:center;gap:12px">'
        f'<div style="font-size:1.6em">{icon}</div>'
        f'<div>'
        f'<div style="font-size:0.78em;font-weight:700;color:{color};letter-spacing:.06em">'
        f'VIX 레짐: {regime} ({float(vix_val):.1f})</div>'
        f'<div style="font-size:0.80em;color:#94a3b8;margin-top:2px">{advice}</div>'
        f'</div>'
        f'</div>'
    )


def build_html(
    review_result: dict,
    prices:        dict,
    screener_top:  list | None,
    date_str:      str,
    market_data:   dict | None = None,
    narratives:    dict | None = None,
    vix_info:      dict | None = None,
) -> str:
    holdings = review_result["holdings"]
    alerts   = review_result["alerts"]
    risk_pct = review_result["risk_pct"]
    total_val = review_result.get("total_val", 0)
    risk_val  = review_result.get("risk_val", 0)

    # ── narratives 기본값 ─────────────────────────────────────────────────
    if narratives is None:
        narratives = {}
    narr_market    = narratives.get("market_commentary", "")
    narr_holdings  = narratives.get("holdings_narratives", {})
    narr_gap       = narratives.get("risk_gap_narrative", "")
    narr_conclusion= narratives.get("conclusion", "")
    api_used       = narratives.get("_api_used", False)

    # ── 알림 배너 ──────────────────────────────────────────────────────────
    alert_html = ""
    if alerts:
        items = "".join(
            f'<div style="padding:8px 12px;background:#1c0f0f;border-left:3px solid #ef4444;'
            f'margin-bottom:6px;border-radius:4px;font-size:0.88em">{a}</div>'
            for a in alerts
        )
        alert_html = f"""
        <div style="margin-bottom:20px">
          <div style="font-size:0.78em;font-weight:700;color:#ef4444;
                      letter-spacing:.08em;margin-bottom:8px">🚨 오늘의 알림</div>
          {items}
        </div>"""

    # ── AI 시장 해설 박스 (API 사용 시) ───────────────────────────────────
    ai_market_html = ""
    if narr_market:
        ai_market_html = f"""
        <div style="background:#0f2027;border:1px solid #1e3a4a;border-radius:10px;
                    padding:14px 16px;margin-bottom:20px">
          <div style="font-size:0.72em;font-weight:700;color:#38bdf8;
                      letter-spacing:.08em;margin-bottom:8px">🤖 AI 시장 해설 (Claude Haiku)</div>
          <div style="font-size:0.87em;color:#cbd5e1;line-height:1.75">{narr_market}</div>
        </div>"""

    # ── 보유 종목 행 ───────────────────────────────────────────────────────
    rows = ""
    for h in sorted(holdings, key=lambda x: -(x["score"] if x.get("score") is not None and not (isinstance(x["score"], float) and math.isnan(x["score"])) else 0)):
        tk  = h["ticker"]
        p   = prices.get(tk, {})
        sig_bg, sig_label = _signal_style(h.get("signal", "UNSCORED"))
        f   = h["factors"]
        wks = h.get("consecutive_low_score_weeks", 0)
        wks_str = f'<span style="color:#ef4444">{wks}주 연속</span>' if wks > 0 else "—"

        price_html = _fmt_krw(p.get("price"))
        chg_html_  = _chg_html(p.get("change_pct"))
        cur_val    = p.get("price", 0) * h.get("qty", 0) if p.get("price") else None
        cur_val_html = _fmt_krw(cur_val)

        rows += f"""
        <tr style="border-bottom:1px solid #1e293b">
          <td style="padding:12px 8px">
            <div style="font-weight:700;color:#f1f5f9;font-size:0.88em">{h['name']}</div>
            <div style="font-size:0.72em;color:#64748b;margin-top:2px">{tk} · {h['tier']}</div>
          </td>
          <td style="padding:12px 8px;text-align:right">
            <div style="font-size:1.1em;font-weight:800;color:#f1f5f9">{"—" if h['score'] is None or (isinstance(h['score'], float) and math.isnan(h['score'])) else f"{h['score']:.1f}"}</div>
            {_score_bar(h['score'])}
          </td>
          <td style="padding:12px 8px;text-align:center">
            <span style="background:{sig_bg};padding:3px 8px;border-radius:8px;
                         font-size:0.76em;font-weight:700;color:#f1f5f9">{sig_label}</span>
          </td>
          <td style="padding:12px 8px;text-align:right;font-size:0.85em">
            <div style="color:#f1f5f9">{price_html}</div>
            <div style="margin-top:2px">{chg_html_}</div>
          </td>
          <td style="padding:12px 8px;text-align:right;font-size:0.82em;color:#94a3b8">
            {cur_val_html}
          </td>
          <td style="padding:12px 8px;text-align:right">
            {_profit_html(h.get('profit_pct', 0))}
          </td>
          <td style="padding:12px 8px;font-size:0.76em;color:#64748b">
            <div>M {_fn(f['momentum'])}pt</div>
            <div>S {_fn(f['supply'])} / F {_fn(f['fundamental'])}</div>
            <div>Ma {_fn(f['macro'])} / Se {_fn(f['sentiment'])}</div>
          </td>
          <td style="padding:12px 8px;text-align:center;font-size:0.76em;color:#94a3b8">
            {wks_str}
          </td>
        </tr>"""

    # ── 워치리스트 상위 후보 ───────────────────────────────────────────────
    watch_html = ""
    if screener_top:
        cards = ""
        for r in screener_top[:6]:
            _sc = r.get("score") if r.get("score") is not None and not (isinstance(r.get("score"), float) and math.isnan(r["score"])) else 0
            sc_col = "#16a34a" if _sc >= 58 else "#d97706" if _sc >= 50 else "#94a3b8"
            label  = r.get("domestic_sector") or r.get("region") or r.get("theme") or ""
            mom_col = "#22c55e" if r.get("mom_ret_3m", 0) >= 0 else "#ef4444"
            cards += f"""
            <div style="background:#1e293b;border-radius:10px;padding:14px;
                        border:1px solid #334155;flex:1;min-width:180px">
              <div style="display:flex;justify-content:space-between;margin-bottom:6px">
                <div>
                  <div style="font-weight:700;color:#f1f5f9;font-size:0.86em">{r['name']}</div>
                  <div style="font-size:0.72em;color:#64748b;margin-top:1px">{label}</div>
                </div>
                <div style="text-align:right">
                  <div style="font-size:1.2em;font-weight:800;color:{sc_col}">{"—" if r.get('score') is None or (isinstance(r.get('score'), float) and math.isnan(r['score'])) else f"{r['score']:.1f}"}</div>
                  <div style="font-size:0.66em;color:#475569">/ 100</div>
                </div>
              </div>
              <div style="font-size:0.76em;color:#64748b">
                <span style="color:{mom_col}">3M {r.get('mom_ret_3m', 0):+.1f}%</span>
              </div>
            </div>"""
        watch_html = f"""
        <div style="margin-top:28px">
          <div style="font-size:0.8em;font-weight:700;color:#64748b;letter-spacing:.08em;
                      margin-bottom:12px">📋 워치리스트 상위 후보 (편입 검토)</div>
          <div style="display:flex;flex-wrap:wrap;gap:8px">{cards}</div>
        </div>"""

    # ── 위험자산 비중 게이지 ───────────────────────────────────────────────
    risk_color = "#ef4444" if risk_pct >= 69 else "#f59e0b" if risk_pct >= 65 else "#22c55e"
    risk_w     = min(int(risk_pct / 70 * 100), 100)

    # ── 시장 현황 섹션 ──────────────────────────────────────────────────────
    market_section_html = _build_market_section(market_data)

    # ── VIX 레짐 배너 ──────────────────────────────────────────────────────
    vix_banner_html = _build_vix_banner(market_data, vix_info)

    html = f"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>일일 포트폴리오 점검 — {date_str}</title>
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
    background: #0f172a; color: #e2e8f0; padding: 20px;
    max-width: 1000px; margin: 0 auto;
  }}
  table {{ width: 100%; border-collapse: collapse; }}
  th {{ text-align: left; font-size: 0.72em; font-weight: 600;
        color: #64748b; letter-spacing: .06em; padding: 8px; border-bottom: 1px solid #334155; }}
  tr:hover {{ background: rgba(255,255,255,0.02); }}
</style>
</head>
<body>

<!-- 헤더 -->
<div style="display:flex;justify-content:space-between;align-items:flex-start;margin-bottom:24px">
  <div>
    <div style="font-size:1.4em;font-weight:800;color:#f8fafc">
      📊 일일 포트폴리오 점검
    </div>
    <div style="font-size:0.8em;color:#64748b;margin-top:4px">{date_str} · 장 마감 후 자동 생성</div>
  </div>
  <div style="text-align:right">
    <div style="font-size:0.72em;color:#64748b">총 적립금</div>
    <div style="font-size:1.3em;font-weight:700;color:#f1f5f9">{_fmt_krw(total_val)}</div>
  </div>
</div>

{market_section_html}

{vix_banner_html}

<!-- 위험자산 비중 -->
<div style="background:#1e293b;border-radius:12px;padding:16px;margin-bottom:20px">
  <div style="display:flex;justify-content:space-between;margin-bottom:8px">
    <div style="font-size:0.8em;font-weight:600;color:#94a3b8">위험자산 비중</div>
    <div style="font-size:1.1em;font-weight:800;color:{risk_color}">{risk_pct:.1f}% / 70% 한도</div>
  </div>
  <div style="background:#0f172a;border-radius:6px;height:10px">
    <div style="background:{risk_color};width:{risk_w}%;height:100%;border-radius:6px;
                transition:width .3s"></div>
  </div>
  <div style="display:flex;justify-content:space-between;margin-top:6px;font-size:0.72em;color:#475569">
    <span>0%</span><span style="color:#ef4444">70% 한도</span>
  </div>
</div>

{alert_html}

{ai_market_html}

<!-- 보유 종목 점검 테이블 -->
<div style="font-size:0.78em;font-weight:700;color:#64748b;letter-spacing:.08em;margin-bottom:10px">
  🏦 보유 종목 점검 (위험자산)
</div>
<div style="background:#1e293b;border-radius:12px;overflow:hidden;margin-bottom:4px">
  <table>
    <thead>
      <tr>
        <th>종목</th>
        <th style="text-align:right">종합점수</th>
        <th style="text-align:center">신호</th>
        <th style="text-align:right">현재가</th>
        <th style="text-align:right">평가금액</th>
        <th style="text-align:right">수익률</th>
        <th>팩터</th>
        <th style="text-align:center">저점수</th>
      </tr>
    </thead>
    <tbody>
      {rows}
    </tbody>
  </table>
</div>

<!-- 신호 범례 -->
<div style="display:flex;gap:12px;flex-wrap:wrap;margin:12px 0 4px;font-size:0.72em;color:#64748b">
  <span>✅ HOLD ≥ 55pt</span>
  <span>⚠️ MONITOR 48~54pt</span>
  <span>🔶 SELL WATCH &lt; 48pt (4주 미만)</span>
  <span>🔴 SELL &lt; 45pt × 4주 연속</span>
</div>

{f'''
<!-- AI 비중 괴리 서술 -->
<div style="background:#0f1f1a;border:1px solid #1a3a2a;border-radius:10px;
            padding:14px 16px;margin-top:16px">
  <div style="font-size:0.72em;font-weight:700;color:#4ade80;
              letter-spacing:.08em;margin-bottom:8px">⚖️ AI 비중 괴리 분석 (Claude Haiku)</div>
  <div style="font-size:0.87em;color:#cbd5e1;line-height:1.75">{narr_gap}</div>
</div>''' if narr_gap else ''}

{watch_html}

{f'''
<!-- AI 결론 -->
<div style="background:#14151a;border:1px solid #2d2f3e;border-radius:10px;
            padding:16px 18px;margin-top:24px">
  <div style="font-size:0.72em;font-weight:700;color:#a78bfa;
              letter-spacing:.08em;margin-bottom:10px">📌 AI 오케스트레이터 결론 (Claude Haiku)</div>
  <div style="font-size:0.9em;color:#e2e8f0;line-height:1.8">{narr_conclusion}</div>
</div>''' if narr_conclusion else ''}

<!-- 풋터 -->
<div style="margin-top:32px;padding-top:16px;border-top:1px solid #1e293b;
            font-size:0.72em;color:#334155;text-align:center">
  DC형 퇴직연금 ETF 투자 시스템 · 자동 생성 · {date_str}{'  · 🤖 AI 서술 포함' if api_used else ''}<br>
  🚨 본 리포트는 투자 참고 자료이며, 최종 의사결정은 사용자가 직접 합니다.
</div>

</body>
</html>"""
    return html


# ══════════════════════════════════════════════════════════════════════════════
# 메인 실행
# ══════════════════════════════════════════════════════════════════════════════

# ══════════════════════════════════════════════════════════════════════════════
# 알림 발송 (Gmail + Telegram)
# ══════════════════════════════════════════════════════════════════════════════

def _load_notify_config():
    cfg_path = os.path.join(PIPELINE_DIR, "notify_config.json")
    if not os.path.exists(cfg_path):
        return None
    with open(cfg_path, encoding="utf-8") as f:
        return json.load(f)


def send_notifications(review: dict, prices: dict, html: str):
    """장 마감 리포트를 Gmail HTML 이메일 + Telegram 요약으로 발송."""
    import ssl, smtplib, urllib.request, urllib.parse
    from email.mime.multipart import MIMEMultipart
    from email.mime.text import MIMEText
    try:
        import certifi
        ssl_ctx = ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        ssl_ctx = ssl.create_default_context()

    cfg = _load_notify_config()
    if not cfg:
        print("  ⚠️  notify_config.json 없음 — 알림 발송 건너뜀")
        return

    today_str = date.today().strftime("%Y-%m-%d")
    holdings  = review.get("holdings", [])

    # ── Telegram 요약 텍스트 빌드 ────────────────────────────────────────
    lines = [
        f"📊 <b>DC형 퇴직연금 장 마감 리포트</b>",
        f"<i>{today_str}</i>",
        "",
        "🗂 <b>보유 종목 점수</b>",
    ]

    signal_icon = {"HOLD": "🟢", "MONITOR": "🟡", "SELL_WATCH": "🔴"}
    for h in holdings:
        tk    = h.get("ticker", "")
        name  = h.get("name", tk)[:14]
        score = h.get("score")
        sig   = h.get("signal", "")
        price = prices.get(tk, {}).get("price")
        icon  = signal_icon.get(sig, "⚪")
        score_s = f"{score:.1f}점" if score is not None else "—"
        price_s = f"{price:,}원" if price else "—"
        lines.append(f"  {icon} {name}  {score_s}  {price_s}")

    alerts = review.get("alerts", [])
    if alerts:
        lines += ["", "⚠️ <b>알림</b>"]
        for a in alerts:
            lines.append(f"  {a}")

    risk_pct = review.get("risk_pct", 0)
    risk_icon = "🔴" if risk_pct >= 70 else ("🟠" if risk_pct >= 65 else "🟢")
    lines += [
        "",
        f"{risk_icon} 위험자산 비중: {risk_pct:.1f}%",
    ]

    tg_msg = "\n".join(lines)

    # ── Gmail 발송 ────────────────────────────────────────────────────────
    gmail_cfg = cfg.get("gmail", {})
    if gmail_cfg.get("enabled") and gmail_cfg.get("app_password"):
        try:
            sender    = gmail_cfg["sender_email"]
            password  = gmail_cfg["app_password"].replace(" ", "")
            recipients = gmail_cfg.get("recipients", [sender])
            subject   = f"{gmail_cfg.get('subject_prefix','[퇴직연금]')} 장 마감 리포트 {today_str}"

            msg = MIMEMultipart("alternative")
            msg["Subject"] = subject
            msg["From"]    = sender
            msg["To"]      = ", ".join(recipients)
            msg.attach(MIMEText(html, "html", "utf-8"))

            with smtplib.SMTP_SSL("smtp.gmail.com", 465, context=ssl_ctx) as server:
                server.login(sender, password)
                server.sendmail(sender, recipients, msg.as_string())
            print(f"  ✅ Gmail 발송 완료 → {', '.join(recipients)}")
        except Exception as e:
            print(f"  ❌ Gmail 발송 실패: {e}")
    else:
        print("  ⏭  Gmail 비활성화 또는 설정 없음")

    # ── Telegram 발송 ────────────────────────────────────────────────────
    tg_cfg = cfg.get("telegram", {})
    if tg_cfg.get("enabled") and tg_cfg.get("bot_token") and tg_cfg.get("chat_id"):
        try:
            token   = tg_cfg["bot_token"]
            chat_id = tg_cfg["chat_id"]
            url     = f"https://api.telegram.org/bot{token}/sendMessage"
            data    = urllib.parse.urlencode({
                "chat_id":    chat_id,
                "text":       tg_msg,
                "parse_mode": "HTML",
            }).encode()
            req  = urllib.request.Request(url, data=data, method="POST")
            resp = urllib.request.urlopen(req, context=ssl_ctx, timeout=10)
            result = json.loads(resp.read())
            if result.get("ok"):
                print(f"  ✅ Telegram 발송 완료 → chat_id {chat_id}")
            else:
                print(f"  ❌ Telegram 응답 오류: {result}")
        except Exception as e:
            print(f"  ❌ Telegram 발송 실패: {e}")
    else:
        print("  ⏭  Telegram 비활성화 또는 설정 없음")


def build_morning_html(macro_data: dict, portfolio: dict, watchlist_top: list, today_str: str,
                       market_data: dict | None = None) -> str:
    """
    장전 8시 모닝 브리핑 HTML 생성.
    전날 마감 데이터 + 당일 주요 일정 + 전략 요약 포함.
    market_data: market_data_collector 수집 결과 (시장 현황 카드 삽입용)
    """
    ts = datetime.now().strftime("%Y-%m-%d %H:%M")
    port_summary = ""
    if portfolio:
        hold_rows = ""
        for h in portfolio.get("holdings", []):
            ticker = h.get("ticker", "")
            name   = h.get("name", ticker)[:16]
            score  = h.get("score")
            sig    = h.get("signal", "—")
            sig_color = {"HOLD": "#2e7d32", "MONITOR": "#e65100", "SELL_WATCH": "#c62828"}.get(sig, "#666")
            sig_icon  = {"HOLD": "🟢", "MONITOR": "🟡", "SELL_WATCH": "🔴"}.get(sig, "⚪")
            score_s = f"{score:.1f}점" if score is not None else "—"
            hold_rows += f"<tr><td>{name}</td><td style='text-align:center'>{score_s}</td><td style='color:{sig_color};font-weight:700'>{sig_icon} {sig}</td></tr>"
        port_summary = f"""
        <div style='background:#f5f5f5;border-radius:10px;padding:14px;margin-bottom:14px'>
          <div style='font-weight:700;font-size:13px;color:#1a237e;margin-bottom:8px'>📊 보유 종목 최신 신호</div>
          <table style='width:100%;border-collapse:collapse;font-size:12px'>
            <tr style='background:#1a237e;color:white'>
              <th style='padding:6px 10px;text-align:left'>종목</th>
              <th style='padding:6px 10px;text-align:center'>5팩터점수</th>
              <th style='padding:6px 10px;text-align:left'>신호</th>
            </tr>
            {hold_rows}
          </table>
        </div>"""

    wl_html = ""
    if watchlist_top:
        wl_rows = "".join(
            f"<tr><td>{w.get('name', w.get('ticker',''))[:18]}</td>"
            f"<td style='text-align:center'>{w.get('score', '—')}</td>"
            f"<td style='text-align:center'>{w.get('tier', '—')}</td></tr>"
            for w in watchlist_top[:5]
        )
        wl_html = f"""
        <div style='background:#f5f5f5;border-radius:10px;padding:14px;margin-bottom:14px'>
          <div style='font-weight:700;font-size:13px;color:#1a237e;margin-bottom:8px'>🔍 워치리스트 상위 후보</div>
          <table style='width:100%;border-collapse:collapse;font-size:12px'>
            <tr style='background:#1a237e;color:white'>
              <th style='padding:6px 10px;text-align:left'>ETF</th>
              <th style='padding:6px 10px;text-align:center'>점수</th>
              <th style='padding:6px 10px;text-align:center'>분류</th>
            </tr>
            {wl_rows}
          </table>
        </div>"""

    sell_watch = [h for h in portfolio.get("holdings", []) if h.get("signal") == "SELL_WATCH"] if portfolio else []
    alert_html = ""
    if sell_watch:
        alert_html = "<div style='background:#ffebee;border:1px solid #ef9a9a;border-radius:8px;padding:12px;margin-bottom:14px'>"
        alert_html += "<div style='font-weight:700;color:#c62828;margin-bottom:6px'>🔴 SELL_WATCH 주의 종목</div>"
        for h in sell_watch:
            alert_html += f"<div style='font-size:12px;margin-bottom:3px'>• {h.get('name', h.get('ticker'))} — {h.get('score', '—'):.1f}점</div>"
        alert_html += "</div>"

    # 시장 현황 섹션 (모닝 브리핑용 — 라이트 테마)
    morning_market_html = ""
    if market_data:
        di   = market_data.get("domestic_indices") or {}
        usdkrw_m = market_data.get("usdkrw")
        us   = market_data.get("us_indices") or {}

        def _mfmt(d, key="price", fmt="{:,.2f}"):
            if d is None: return "—"
            v = d.get(key) if isinstance(d, dict) else d
            if v is None: return "—"
            try: return fmt.format(float(v))
            except: return str(v)

        def _mchg(d):
            if not isinstance(d, dict): return ""
            chg = d.get("change_pct")
            if chg is None: return ""
            color = "#2e7d32" if chg >= 0 else "#c62828"
            sign  = "▲" if chg >= 0 else "▼"
            return f' <span style="color:{color};font-size:11px">{sign}{abs(chg):.2f}%</span>'

        _mkv = [
            ("KOSPI",  _mfmt(di.get("KOSPI")),                   _mchg(di.get("KOSPI"))),
            ("KOSDAQ", _mfmt(di.get("KOSDAQ")),                  _mchg(di.get("KOSDAQ"))),
            ("USD/KRW",_mfmt(usdkrw_m, fmt="{:,.1f}원"),         ""),
            ("S&P500", _mfmt(us.get("SP500"), fmt="{:,.0f}"),    _mchg(us.get("SP500"))),
            ("VIX",    _mfmt(us.get("VIX"), fmt="{:.1f}"),       ""),
        ]
        _mcard = "".join(
            f'<div style="flex:1;min-width:90px;background:#f8faff;border:1px solid #c5cae9;'
            f'border-radius:8px;padding:8px 10px;text-align:center">'
            f'<div style="font-size:10px;color:#5c6bc0;margin-bottom:2px">{lbl}</div>'
            f'<div style="font-size:13px;font-weight:700;color:#1a237e">{val}{chg}</div>'
            f'</div>'
            for lbl, val, chg in _mkv
        )
        morning_market_html = (
            f'<div class="card" style="padding:12px">'
            f'<div style="font-size:11px;font-weight:700;color:#5c6bc0;margin-bottom:8px">'
            f'🌐 시장 현황 (전일 종가 기준)</div>'
            f'<div style="display:flex;flex-wrap:wrap;gap:6px">{_mcard}</div>'
            f'</div>'
        )

    return f"""<!DOCTYPE html><html lang='ko'><head><meta charset='UTF-8'>
<style>body{{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;max-width:680px;margin:0 auto;padding:20px;background:#f0f2f5;color:#1a1a1a}}.card{{background:white;border-radius:12px;padding:16px;margin-bottom:14px;box-shadow:0 1px 3px rgba(0,0,0,.08)}}h1{{font-size:18px;color:#1a237e;margin:0 0 4px}}td{{padding:5px 10px;border-bottom:1px solid #f0f0f0}}</style>
</head><body>
<div class='card' style='background:linear-gradient(135deg,#1a237e,#283593);color:white'>
  <h1 style='color:white'>🌅 DC 퇴직연금 모닝 브리핑</h1>
  <div style='font-size:12px;opacity:.8'>{today_str} 장 시작 전 · {ts} 발송</div>
  <div style='margin-top:10px;font-size:12px;opacity:.7'>※ 전 거래일 마감 데이터 기준 · 장 중 변동 미반영</div>
</div>
{morning_market_html}
{alert_html}
{port_summary}
{wl_html}
<div style='background:#fff8e1;border:1px solid #ffd54f;border-radius:10px;padding:14px;font-size:12px;color:#5d4037'>
  <b>📌 오늘의 전략 포인트</b><br><br>
  • SELL_WATCH 종목 동향 주시 — 추가 하락 시 매도 검토<br>
  • 장 초반 외국인 수급 방향 확인<br>
  • HOLD 종목: 이격도 과매수 구간 진입 여부 모니터링
</div>
<div style='text-align:center;font-size:10px;color:#aaa;margin-top:14px'>DC형 퇴직연금 시스템 · 자동 발송</div>
</body></html>"""


def run_morning_briefing(notify: bool = False) -> str:
    """
    장전 8시 모닝 브리핑 생성 및 발송.
    전날 포트폴리오 신호 + 워치리스트 요약을 Gmail/Telegram으로 발송.
    """
    today_str  = date.today().isoformat()
    date_label = datetime.now().strftime("%Y%m%d")

    print("\n" + "═"*62)
    print("  DC형 퇴직연금 — 장 시작 전 모닝 브리핑")
    print(f"  {today_str}")
    print("═"*62)

    # 최신 portfolio_tracker에서 신호 로드
    tracker_path = os.path.join(DATA_DIR, "portfolio_tracker.json")
    portfolio_summary = {"holdings": []}
    if os.path.exists(tracker_path):
        try:
            with open(tracker_path, encoding="utf-8") as f:
                tracker = json.load(f)
            for ticker, info in tracker.get("holdings", {}).items():
                hist  = info.get("score_history", [])
                score = hist[-1].get("score") if hist else None
                portfolio_summary["holdings"].append({
                    "ticker": ticker,
                    "name":   info.get("name", ticker),
                    "score":  score,
                    "signal": info.get("signal", "—"),
                })
            print(f"  ✅ 포트폴리오 신호 로드 ({len(portfolio_summary['holdings'])}종목)")
        except Exception as e:
            print(f"  ⚠️  tracker 로드 실패: {e}")

    # 워치리스트 상위 5개
    watchlist_top = []
    watchlist_path = os.path.join(DATA_DIR, "watchlist.json")
    if os.path.exists(watchlist_path):
        try:
            with open(watchlist_path, encoding="utf-8") as f:
                wl = json.load(f)
            watchlist_top = wl.get("candidates", [])[:5]
        except Exception:
            pass

    # 시장 데이터 수집 (캐시 우선)
    morning_market_data = None
    try:
        validated_path = os.path.join(DATA_DIR, "validated_market_data.json")
        snapshot_path  = os.path.join(DATA_DIR, "market_snapshot.json")
        _loaded = False
        for _p in (validated_path, snapshot_path):
            if os.path.exists(_p):
                with open(_p, encoding="utf-8") as _f:
                    _d = json.load(_f)
                _cat = (_d.get("_meta") or {}).get("collected_at", "")
                if _cat.startswith(today_str) or _cat.startswith(
                        (datetime.now().strftime("%Y-%m-%d"),)):
                    morning_market_data = _d
                    _loaded = True
                    print(f"  ✅ 시장 데이터 캐시 로드: {_p}")
                    break
        if not _loaded:
            from market_data_collector import collect_all
            morning_market_data = collect_all()
            print("  ✅ 시장 데이터 신규 수집")
    except Exception as _me:
        print(f"  ⚠️  시장 데이터 수집 실패: {_me}")

    html = build_morning_html({}, portfolio_summary, watchlist_top, today_str,
                               market_data=morning_market_data)

    out_path = os.path.join(REPORTS_DIR, f"morning_{date_label}.html")
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"\n  ✅ 모닝 브리핑 저장: {out_path}")

    if notify:
        print("\n  [알림] 모닝 브리핑 Gmail + Telegram 발송 중...")
        cfg = _load_notify_config()
        if not cfg:
            print("  ⚠️  notify_config.json 없음")
            return out_path

        today_s = date.today().strftime("%Y-%m-%d")
        # Telegram
        tg = cfg.get("telegram", {})
        if tg.get("enabled") and tg.get("bot_token") and tg.get("chat_id"):
            import urllib.request
            sell_watch = [h for h in portfolio_summary["holdings"] if h.get("signal") == "SELL_WATCH"]
            lines = [f"🌅 <b>DC 퇴직연금 모닝 브리핑</b>", f"<i>{today_s} 장 시작 전</i>", ""]
            if sell_watch:
                lines.append("🔴 <b>SELL_WATCH 주의:</b>")
                for h in sell_watch:
                    score_s = f"{h['score']:.1f}" if h.get("score") else "—"
                    lines.append(f"  • {h['name']} ({score_s}점)")
                lines.append("")
            lines += ["📌 오늘 체크포인트:", "  • 외국인 수급 방향 확인", "  • SELL_WATCH 종목 추가 하락 여부"]
            msg = "\n".join(lines)
            try:
                import json as _json
                payload = _json.dumps({"chat_id": tg["chat_id"], "text": msg, "parse_mode": "HTML"}).encode("utf-8")
                req = urllib.request.Request(
                    f"https://api.telegram.org/bot{tg['bot_token']}/sendMessage",
                    data=payload, headers={"Content-Type": "application/json"}, method="POST")
                urllib.request.urlopen(req, timeout=10)
                print("  📱 Telegram 모닝 브리핑 발송 완료")
            except Exception as e:
                print(f"  [TG-ERR] {e}")

        # Gmail
        import ssl, smtplib
        from email.mime.multipart import MIMEMultipart
        from email.mime.text import MIMEText
        gm = cfg.get("gmail", {})
        if gm.get("enabled") and gm.get("app_password"):
            try:
                import certifi
                ssl_ctx = ssl.create_default_context(cafile=certifi.where())
            except ImportError:
                ssl_ctx = ssl.create_default_context()
            try:
                msg_obj = MIMEMultipart("alternative")
                prefix = cfg.get("notify", {}).get("morning_label", "🌅 장 시작 전")
                msg_obj["Subject"] = f"{gm.get('subject_prefix','[퇴직연금]')} {prefix} 모닝 브리핑 {today_s}"
                msg_obj["From"]    = gm["sender_email"]
                msg_obj["To"]      = ", ".join(gm.get("recipients", [gm["sender_email"]]))
                msg_obj.attach(MIMEText(html, "html", "utf-8"))
                with smtplib.SMTP_SSL("smtp.gmail.com", 465, context=ssl_ctx) as srv:
                    srv.login(gm["sender_email"], gm["app_password"])
                    srv.sendmail(gm["sender_email"], gm.get("recipients", [gm["sender_email"]]), msg_obj.as_string())
                print("  📧 Gmail 모닝 브리핑 발송 완료")
            except Exception as e:
                print(f"  [GMAIL-ERR] {e}")

    print("\n  완료.\n")
    return out_path


def main():
    mock         = "--mock"         in sys.argv
    no_screener  = "--no-screener"  in sys.argv
    notify       = "--notify"       in sys.argv
    morning      = "--morning"      in sys.argv   # 🆕 장전 모닝 브리핑 모드

    # 장전 모닝 브리핑 모드
    if morning:
        return run_morning_briefing(notify=notify)

    today_str = date.today().isoformat()
    date_label = datetime.now().strftime("%Y%m%d")

    print("\n" + "═"*62)
    print("  DC형 퇴직연금 — 일일 포트폴리오 점검")
    print(f"  {today_str}")
    print("═"*62)

    # ── 0. 시장 데이터 수집 ──────────────────────────────────────────────
    print("\n  [0/4] 시장 데이터 수집 (market_data_collector)...")
    market_data = None
    if not mock:
        try:
            # validated_market_data.json이 오늘 날짜면 재사용, 아니면 새로 수집
            validated_path = os.path.join(DATA_DIR, "validated_market_data.json")
            _need_collect = True
            if os.path.exists(validated_path):
                with open(validated_path, encoding="utf-8") as _f:
                    _cached = json.load(_f)
                _cat = (_cached.get("_meta") or {}).get("collected_at", "")
                if _cat.startswith(date.today().isoformat()):
                    market_data = _cached
                    _need_collect = False
                    print("       캐시 사용 (오늘 수집된 데이터)")

            if _need_collect:
                from market_data_collector import collect_all
                raw = collect_all()
                # 검증 (실패해도 raw 데이터 사용)
                try:
                    from data_validator import validate
                    market_data = validate(raw)
                except Exception as _ve:
                    print(f"       검증 실패 (raw 데이터 사용): {_ve}")
                    market_data = raw

            if market_data:
                _sr = (market_data.get("_meta") or {}).get("success_rate", "—")
                print(f"       시장 데이터 준비 완료 (성공률 {_sr}%)")
        except Exception as e:
            print(f"       시장 데이터 수집 실패 — 해당 섹션 공란 처리: {e}")

    # ── 1. 보유 종목 점검 ─────────────────────────────────────────────────
    print("\n  [1/4] 보유 포트폴리오 5팩터 점검...")
    from portfolio_review import run_portfolio_review
    review = run_portfolio_review(mock=mock)

    held_tickers = [h["ticker"] for h in review["holdings"]]

    # ── 2. 현재가 조회 ────────────────────────────────────────────────────
    print("\n  [2/4] 현재가 조회 (pykrx)...")
    prices = fetch_current_prices(held_tickers, mock=mock)
    live_count = sum(1 for v in prices.values() if v["price"] is not None)
    print(f"       현재가 조회 성공: {live_count}/{len(held_tickers)}개")

    # ── 3. 워치리스트 스크리너 ────────────────────────────────────────────
    screener_top = None
    if not no_screener:
        print("\n  [3/4] 워치리스트 스크리너 실행...")
        try:
            from etf_screener import run_screener
            results, _, _ = run_screener()
            # 보유 중이 아닌 상위 6개
            screener_top = [r for r in results if not r["is_held"]][:6]
            print(f"       상위 후보: {len(screener_top)}개")

            # watchlist.json["candidates"]에 상위 후보 저장 (모닝 브리핑 캐시)
            wl_path = os.path.join(DATA_DIR, "watchlist.json")
            if os.path.exists(wl_path) and screener_top:
                try:
                    with open(wl_path, encoding="utf-8") as _f:
                        _wl = json.load(_f)
                    _wl["candidates"] = [
                        {
                            "ticker":    r.get("ticker", ""),
                            "name":      r.get("name", ""),
                            "tier":      r.get("tier", ""),
                            "score":     r.get("score"),
                            "mom_ret_3m": r.get("mom_ret_3m"),
                            "domestic_sector": r.get("domestic_sector"),
                            "region":    r.get("region"),
                            "theme":     r.get("theme"),
                        }
                        for r in screener_top
                    ]
                    _wl.setdefault("_meta", {})["candidates_updated"] = datetime.now().isoformat()
                    with open(wl_path, "w", encoding="utf-8") as _f:
                        json.dump(_wl, _f, ensure_ascii=False, indent=2)
                    print(f"       watchlist.json candidates 저장 완료")
                except Exception as _we:
                    print(f"       watchlist candidates 저장 실패 (무시): {_we}")
        except Exception as e:
            print(f"       스크리너 실패: {e}")
    else:
        print("\n  [3/4] 스크리너 건너뜀 (--no-screener)")

    # ── 3-5. AI 서술 생성 (ANTHROPIC_API_KEY 있을 때만) ─────────────────
    print("\n  [3.5/4] AI 서술 생성 (report_writer)...")
    narratives = {}
    if os.getenv("ANTHROPIC_API_KEY"):
        try:
            from report_writer import generate_narratives
            narratives = generate_narratives(review, prices, market_data)
        except Exception as e:
            print(f"       AI 서술 생성 실패 (무시): {e}")
    else:
        print("       ANTHROPIC_API_KEY 없음 — 서술 섹션 생략")

    # ── HTML 생성 ─────────────────────────────────────────────────────────
    # VIX 레짐 정보 추출 (validate() 결과에 포함된 경우)
    vix_info = None
    if isinstance(market_data, dict):
        vix_info = market_data.get("vix_info")
        # validated_market_data.json의 data 필드에 실제 스냅샷이 있는 경우
        if vix_info is None and isinstance(market_data.get("data"), dict):
            from data_validator import check_vix_regime
            vix_alerts = check_vix_regime(market_data["data"])
            vix_info = next((a for a in vix_alerts if a.get("type") == "VIX_REGIME_INFO"), None)

    html = build_html(review, prices, screener_top, today_str,
                      market_data=market_data, narratives=narratives,
                      vix_info=vix_info)

    # 오늘 날짜 파일 + latest 심볼릭 저장
    out_path    = os.path.join(REPORTS_DIR, f"daily_{date_label}.html")
    latest_path = os.path.join(DATA_DIR,    "daily_report_latest.html")

    with open(out_path,    "w", encoding="utf-8") as f:
        f.write(html)
    with open(latest_path, "w", encoding="utf-8") as f:
        f.write(html)

    print(f"\n  ✅ 리포트 저장: {out_path}")
    print(f"  ✅ 최신본 저장: {latest_path}")

    # 알림
    if review["alerts"]:
        print("\n  ─ 알림 ──────────────────────────────────────────")
        for a in review["alerts"]:
            print(f"  {a}")

    # ── Gmail + Telegram 발송 ─────────────────────────────────────────────
    if notify:
        print("\n  [4/4 알림] Gmail + Telegram 발송 중...")
        send_notifications(review, prices, html)

    print("\n  완료.\n")
    return out_path


if __name__ == "__main__":
    main()
