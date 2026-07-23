#!/usr/bin/env python3
"""
defensive_advisor.py
====================
방어자산 자동 추천 모듈 — DC형 퇴직연금 ETF 투자 시스템

트리거 조건:
  1. SELL 또는 SELL_WATCH 신호 종목 존재
  2. VIX ≥ 20 (고위험 구간)
  3. KOSPI 5일 누적 낙폭 ≤ -5%

기능:
  - 보유 포트폴리오에서 손절 후보 금액 계산
  - 방어자산 후보 ETF 목록 + 점수 제시 (채권혼합·배당성장·원자재·달러)
  - 방어자산 편입 시나리오 테이블 생성 (위험자산 비중 유지/축소 2가지)
  - 시나리오별 HTML 리포트 + Telegram 요약 발송

실행:
  python3 defensive_advisor.py              # 현재 포트폴리오 기준 자동 실행
  python3 defensive_advisor.py --mock       # 모의 SELL 신호로 테스트
  python3 defensive_advisor.py --force      # 신호 조건 무관하게 강제 실행
"""

import json
import math
import os
import sys
from datetime import date, datetime
from typing import Optional

PIPELINE_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_DIR  = os.path.dirname(PIPELINE_DIR)
DATA_DIR     = os.path.join(PROJECT_DIR, "data")
sys.path.insert(0, PIPELINE_DIR)

# ── DC형 퇴직연금 방어자산 후보 ETF ──────────────────────────────────────
#
# 실적배당형 중 방어적 성격 ETF만 포함
# (채권혼합형은 원리금보장형에 가깝지만 낮은 공격성으로 분류)
#
DEFENSIVE_ETF_UNIVERSE = [
    # ── 채권·혼합 ──────────────────────────────────────────────────────────
    {
        "code":     "114820",
        "name":     "KODEX 단기채권",
        "category": "채권",
        "sub":      "단기채권",
        "risk_level": 1,   # 1=매우낮음 ~ 5=매우높음
        "desc":     "국내 단기국채 중심, 금리위험 최소, 원금보호 효과 높음",
        "ticker_y": "114820.KS",
    },
    {
        "code":     "152380",
        "name":     "KODEX 국채선물10년",
        "category": "채권",
        "sub":      "장기국채",
        "risk_level": 2,
        "desc":     "10년 국채 선물, 금리 하락 시 수익. 위기 시 안전자산 역할",
        "ticker_y": "152380.KS",
    },
    {
        "code":     "130680",
        "name":     "TIGER 미국채10년선물",
        "category": "채권",
        "sub":      "미국장기채",
        "risk_level": 2,
        "desc":     "미국 10년 국채 선물. 달러 강세·위험회피 시 동반 상승",
        "ticker_y": "130680.KS",
    },
    # ── 배당·가치 ──────────────────────────────────────────────────────────
    {
        "code":     "455900",
        "name":     "KODEX 배당성장",
        "category": "배당",
        "sub":      "국내배당성장",
        "risk_level": 3,
        "desc":     "국내 배당성장 우량주 집중, 하락장 방어력 우수",
        "ticker_y": "455900.KS",
    },
    {
        "code":     "438330",
        "name":     "TIGER 미국배당다우존스",
        "category": "배당",
        "sub":      "미국배당",
        "risk_level": 3,
        "desc":     "미국 배당 귀족 ETF(다우존스 배당 100), 환헤지 없음",
        "ticker_y": "438330.KS",
    },
    # ── 달러·원자재 ────────────────────────────────────────────────────────
    {
        "code":     "261240",
        "name":     "KODEX 미국달러선물",
        "category": "달러",
        "sub":      "달러선물",
        "risk_level": 2,
        "desc":     "원화 약세·위험회피 시 상승. 포트폴리오 헷지 효과",
        "ticker_y": "261240.KS",
    },
    {
        "code":     "411060",
        "name":     "ACE KRX금현물",
        "category": "원자재",
        "sub":      "금",
        "risk_level": 2,
        "desc":     "금 현물 추종. 인플레이션·지정학 리스크 헷지",
        "ticker_y": "411060.KS",
    },
]

# ── 방어자산 추천 트리거 기준 ───────────────────────────────────────────────
SELL_SIGNALS       = {"SELL", "SELL_WATCH"}
VIX_DEFENSIVE_THRESHOLD = 20.0   # VIX ≥ 20 → 방어 권고
KOSPI_5D_THRESHOLD = -0.05       # KOSPI 5일 -5% → 방어 권고


# ── 데이터 로드 헬퍼 ──────────────────────────────────────────────────────

def _load_holdings_config() -> list[dict]:
    p = os.path.join(DATA_DIR, "holdings_config.json")
    if not os.path.exists(p):
        return []
    with open(p, encoding="utf-8") as f:
        return json.load(f).get("holdings", [])


def _load_portfolio_tracker() -> dict:
    p = os.path.join(DATA_DIR, "portfolio_tracker.json")
    if not os.path.exists(p):
        return {}
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def _load_latest_agent_risk() -> dict:
    """최신 agent_risk_*.json 로드."""
    import glob
    files = sorted(glob.glob(os.path.join(DATA_DIR, "agent_risk_*.json")))
    if not files:
        return {}
    with open(files[-1], encoding="utf-8") as f:
        return json.load(f)


def _load_market_snapshot() -> dict:
    """market_snapshot.json 또는 validated_market_data.json 로드."""
    for fname in ("validated_market_data.json", "market_snapshot.json"):
        p = os.path.join(DATA_DIR, fname)
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                d = json.load(f)
            # validated는 data 필드에 실제 스냅샷
            return d.get("data", d)
    return {}


def _load_notify_cfg() -> Optional[dict]:
    p = os.path.join(PIPELINE_DIR, "notify_config.json")
    if not os.path.exists(p):
        return None
    with open(p, encoding="utf-8") as f:
        return json.load(f)


# ── 현재 ETF 가격 조회 (pykrx) ────────────────────────────────────────────

def _fetch_prices_pykrx(codes: list[str]) -> dict:
    result = {}
    try:
        import pykrx.stock as stock
        import io as _io, contextlib as _ctx
        from datetime import timedelta
        for code in codes:
            for delta in range(5):
                d = (date.today() - timedelta(days=delta)).strftime("%Y%m%d")
                try:
                    _buf = _io.StringIO()
                    with _ctx.redirect_stdout(_buf), _ctx.redirect_stderr(_buf):
                        df = stock.get_market_ohlcv_by_date(d, d, code)
                    if df is not None and not df.empty:
                        result[code] = {
                            "close": int(df["종가"].iloc[-1]),
                            "date":  d,
                        }
                        break
                except Exception:
                    continue
    except ImportError:
        pass
    return result


# ── 방어자산 ETF 기본 스코어 ──────────────────────────────────────────────

def _score_defensive_etf(etf: dict, snapshot: dict) -> float:
    """
    방어자산 ETF 점수 (0~100):
    - VIX 레짐에 따른 카테고리별 부스트
    - 위기 유형(채권선호/달러강세/금상승)에 맞춰 점수 조정
    """
    base = 50.0
    cat = etf.get("category", "")
    risk_level = etf.get("risk_level", 3)

    # VIX 수준 파악
    us = snapshot.get("us_indices", {})
    vix_d = us.get("VIX", {})
    vix = vix_d.get("price") if isinstance(vix_d, dict) else None
    if vix is None or (isinstance(vix, float) and math.isnan(vix)):
        vix = 16.0

    # 환율
    usdkrw = snapshot.get("usdkrw", {})
    usdkrw_v = usdkrw.get("price") if isinstance(usdkrw, dict) else None

    # VIX 레짐별 카테고리 가중치
    if vix >= 25:   # 극단위험
        boost = {"채권": 25, "달러": 20, "원자재": 15, "배당": 5}
    elif vix >= 20:  # 고위험
        boost = {"채권": 20, "달러": 15, "원자재": 10, "배당": 10}
    else:            # 경계
        boost = {"채권": 10, "달러": 5,  "원자재": 5,  "배당": 15}

    score = base + boost.get(cat, 0)

    # 리스크 레벨 패널티 (높을수록 방어적이지 않음)
    score -= (risk_level - 1) * 3

    # 달러 강세 확인 (환율 > 1,380원)
    if cat == "달러" and usdkrw_v and usdkrw_v > 1380:
        score += 5

    return max(0.0, min(100.0, score))


# ── 방어자산 추천 ──────────────────────────────────────────────────────────

def get_defensive_candidates(snapshot: dict, top_n: int = 4) -> list[dict]:
    """
    방어자산 후보 ETF 스코어링 후 상위 top_n 반환.
    현재 보유 종목은 제외.
    """
    held = set()
    for h in _load_holdings_config():
        code = h.get("code") or h.get("ticker", "") if isinstance(h, dict) else str(h)
        if code:
            held.add(code)

    candidates = []
    for etf in DEFENSIVE_ETF_UNIVERSE:
        if etf["code"] in held:
            continue
        score = _score_defensive_etf(etf, snapshot)
        etf_copy = dict(etf)
        etf_copy["defensive_score"] = round(score, 1)
        candidates.append(etf_copy)

    candidates.sort(key=lambda x: -x["defensive_score"])
    return candidates[:top_n]


# ── 방어자산 편입 시나리오 계산 ───────────────────────────────────────────

def calc_reallocation_scenarios(
    sell_candidates: list[dict],
    current_prices:  dict,
    total_val:       int,
    risk_pct:        float,
    defensive_etfs:  list[dict],
    defensive_prices: dict,
) -> list[dict]:
    """
    SELL 신호 종목 손절 후 방어자산 편입 시나리오 2가지:
      A. 위험자산 비중 유지 (손절금액 → 방어자산)
      B. 위험자산 비중 축소 (손절금액 → 원리금보장형 이동)

    Returns: [
      {
        "name":         "시나리오 A",
        "description":  str,
        "sell_items":   [...],
        "buy_items":    [...],
        "risk_pct_after": float,
        "risk_headroom_after": float,
      }, ...
    ]
    """
    # 손절 금액 계산
    sell_total_val = 0
    sell_items = []
    for sc in sell_candidates:
        code  = sc.get("ticker", sc.get("code", ""))
        qty   = sc.get("qty", 0)
        price = (current_prices.get(code) or {}).get("price") or \
                (current_prices.get(code) or {}).get("close")
        if price and qty:
            val = price * qty
        else:
            # holdings_config에서 직접
            for h in _load_holdings_config():
                if isinstance(h, dict) and h.get("code") == code:
                    val = h.get("total_invested", 0)
                    break
            else:
                val = 0
        sell_total_val += val
        sell_items.append({"code": code, "name": sc.get("name", code),
                            "val": val, "signal": sc.get("signal", "SELL")})

    if sell_total_val <= 0 or not defensive_etfs:
        return []

    # 시나리오 A: 방어자산 편입 (위험자산 비중 유지)
    # 방어자산은 DC에서도 '실적배당형'이므로 위험자산 비중에 포함
    buy_per_etf_A = sell_total_val // len(defensive_etfs)
    buy_items_A   = []
    for etf in defensive_etfs:
        price = (defensive_prices.get(etf["code"]) or {}).get("close")
        if price and price > 0:
            qty = buy_per_etf_A // price
        else:
            qty = 0
        buy_items_A.append({
            "code": etf["code"], "name": etf["name"],
            "val":  buy_per_etf_A, "qty": qty,
            "defensive_score": etf.get("defensive_score", 0),
        })
    # 위험자산 비중 유지 (방어자산도 실적배당형 = 위험자산)
    risk_pct_after_A = risk_pct  # 사실상 변화 없음 (종목 교체)

    # 시나리오 B: 원리금보장형 이동 (위험자산 비중 축소)
    # 손절 금액을 원리금보장형으로 이동 → 위험자산 비중 감소
    risk_val_after_B = max(0, int(total_val * risk_pct / 100) - sell_total_val)
    risk_pct_after_B = risk_val_after_B / total_val * 100 if total_val > 0 else 0

    scenarios = [
        {
            "name":        "시나리오 A — 방어자산 교체 편입",
            "description": f"SELL 신호 종목 손절 ({sell_total_val:,}원) → "
                           f"방어자산 {len(defensive_etfs)}종목 분산 편입. "
                           f"위험자산 비중 유지 ({risk_pct:.1f}%).",
            "sell_items":  sell_items,
            "buy_items":   buy_items_A,
            "risk_pct_after":    round(risk_pct_after_A, 1),
            "risk_headroom_after": round(70.0 - risk_pct_after_A, 1),
            "type": "replace",
        },
        {
            "name":        "시나리오 B — 원리금보장형 이동",
            "description": f"SELL 신호 종목 손절 ({sell_total_val:,}원) → "
                           f"원리금보장형(예금·채권형) 이동. "
                           f"위험자산 비중 {risk_pct:.1f}% → {risk_pct_after_B:.1f}%.",
            "sell_items":  sell_items,
            "buy_items":   [],  # 원리금보장형은 명시적 ETF 매수 없음
            "risk_pct_after":    round(risk_pct_after_B, 1),
            "risk_headroom_after": round(70.0 - risk_pct_after_B, 1),
            "type": "reduce",
        },
    ]
    return scenarios


# ── HTML 리포트 생성 ──────────────────────────────────────────────────────

def build_defensive_html(
    trigger_info:  dict,
    candidates:    list[dict],
    scenarios:     list[dict],
    date_str:      str,
) -> str:
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")

    # 트리거 배너
    trigger_lines = trigger_info.get("reasons", [])
    trigger_html = "".join(
        f'<div style="font-size:0.84em;color:#fbbf24;margin-top:4px">• {r}</div>'
        for r in trigger_lines
    )

    # 방어자산 후보 카드
    cat_colors = {
        "채권": "#3b82f6", "배당": "#10b981",
        "달러": "#8b5cf6", "원자재": "#f59e0b",
    }
    cand_cards = ""
    for c in candidates:
        color = cat_colors.get(c.get("category", ""), "#64748b")
        sc    = c.get("defensive_score", 0)
        w     = min(int(sc), 100)
        cand_cards += f"""
        <div style="background:#1e293b;border-radius:10px;padding:14px;
                    border:1px solid {color}33;flex:1;min-width:200px">
          <div style="display:flex;justify-content:space-between;margin-bottom:6px">
            <div>
              <div style="font-weight:700;color:#f1f5f9;font-size:0.87em">{c['name']}</div>
              <div style="font-size:0.70em;color:{color};margin-top:2px">
                {c['category']} · {c.get('sub','')}</div>
            </div>
            <div style="text-align:right">
              <div style="font-size:1.1em;font-weight:800;color:{color}">{sc:.0f}</div>
              <div style="font-size:0.64em;color:#475569">방어점수</div>
            </div>
          </div>
          <div style="background:#0f172a;border-radius:4px;height:4px;margin-bottom:8px">
            <div style="background:{color};width:{w}%;height:100%;border-radius:4px"></div>
          </div>
          <div style="font-size:0.76em;color:#64748b">{c.get('desc','')}</div>
          <div style="font-size:0.70em;color:#475569;margin-top:6px">종목코드: {c['code']}</div>
        </div>"""

    # 시나리오 테이블
    scenario_html = ""
    for i, sc in enumerate(scenarios):
        risk_after  = sc["risk_pct_after"]
        headroom    = sc["risk_headroom_after"]
        risk_color  = "#ef4444" if risk_after >= 68 else "#f59e0b" if risk_after >= 60 else "#22c55e"
        head_color  = "#22c55e" if headroom >= 5 else "#d97706" if headroom >= 2 else "#ef4444"
        sell_rows = "".join(
            f'<tr><td style="padding:6px 8px;color:#f1f5f9">{s["name"]}</td>'
            f'<td style="padding:6px 8px;color:#ef4444">{s["signal"]}</td>'
            f'<td style="padding:6px 8px;text-align:right;color:#f1f5f9">'
            f'₩{s["val"]:,}</td></tr>'
            for s in sc["sell_items"]
        )
        buy_rows = ""
        if sc["buy_items"]:
            buy_rows = "".join(
                f'<tr><td style="padding:6px 8px;color:#f1f5f9">{b["name"]}</td>'
                f'<td style="padding:6px 8px;text-align:right;color:#22c55e">'
                f'₩{b["val"]:,}</td></tr>'
                for b in sc["buy_items"]
            )
        else:
            buy_rows = '<tr><td colspan="2" style="padding:6px 8px;color:#64748b">원리금보장형 이동</td></tr>'

        scenario_html += f"""
        <div style="background:#1e293b;border-radius:10px;padding:16px;margin-bottom:16px;
                    border-left:4px solid {'#10b981' if i==0 else '#8b5cf6'}">
          <div style="font-weight:700;color:#f1f5f9;margin-bottom:8px">{sc['name']}</div>
          <div style="font-size:0.82em;color:#94a3b8;margin-bottom:12px">{sc['description']}</div>
          <div style="display:flex;gap:16px;flex-wrap:wrap">
            <div style="flex:1;min-width:200px">
              <div style="font-size:0.70em;color:#64748b;margin-bottom:6px">매도 (SELL 신호)</div>
              <table style="width:100%;border-collapse:collapse">
                {''.join(f'<tr><th style="font-size:0.68em;color:#64748b;padding:4px 8px;text-align:left">종목</th><th style="font-size:0.68em;color:#64748b;padding:4px 8px">신호</th><th style="font-size:0.68em;color:#64748b;padding:4px 8px;text-align:right">추정금액</th></tr>')}
                {sell_rows}
              </table>
            </div>
            <div style="flex:1;min-width:200px">
              <div style="font-size:0.70em;color:#64748b;margin-bottom:6px">매수 (편입 후보)</div>
              <table style="width:100%;border-collapse:collapse">
                {buy_rows}
              </table>
            </div>
          </div>
          <div style="display:flex;gap:16px;margin-top:12px">
            <div style="background:#0f172a;border-radius:8px;padding:10px 14px">
              <div style="font-size:0.68em;color:#64748b">변경 후 위험자산 비중</div>
              <div style="font-size:1.1em;font-weight:700;color:{risk_color}">{risk_after:.1f}%</div>
            </div>
            <div style="background:#0f172a;border-radius:8px;padding:10px 14px">
              <div style="font-size:0.68em;color:#64748b">70% 한도 여유</div>
              <div style="font-size:1.1em;font-weight:700;color:{head_color}">+{headroom:.1f}%p</div>
            </div>
          </div>
        </div>"""

    return f"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="UTF-8">
<title>🛡️ 방어자산 추천 — {date_str}</title>
<style>
  * {{ box-sizing:border-box; margin:0; padding:0; }}
  body {{ font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;
          background:#0f172a; color:#e2e8f0; padding:20px;
          max-width:900px; margin:0 auto; }}
</style>
</head>
<body>

<!-- 헤더 -->
<div style="margin-bottom:22px">
  <div style="font-size:1.3em;font-weight:800;color:#f8fafc">
    🛡️ 방어자산 편입 추천
  </div>
  <div style="font-size:0.80em;color:#64748b;margin-top:4px">{now_str} · 자동 생성</div>
</div>

<!-- 트리거 배너 -->
<div style="background:#1c1508;border:1px solid #d97706;border-left:4px solid #d97706;
            border-radius:10px;padding:14px 16px;margin-bottom:20px">
  <div style="font-size:0.78em;font-weight:700;color:#fbbf24;letter-spacing:.06em;
              margin-bottom:4px">⚠️ 방어자산 편입 권고 트리거 발동</div>
  {trigger_html}
</div>

<!-- 방어자산 후보 -->
<div style="font-size:0.78em;font-weight:700;color:#64748b;letter-spacing:.08em;
            margin-bottom:12px">🛡️ 방어자산 후보 ETF (방어점수 순)</div>
<div style="display:flex;flex-wrap:wrap;gap:10px;margin-bottom:24px">
  {cand_cards}
</div>

<!-- 편입 시나리오 -->
<div style="font-size:0.78em;font-weight:700;color:#64748b;letter-spacing:.08em;
            margin-bottom:14px">📋 방어자산 편입 시나리오</div>
{scenario_html}

<!-- 주의사항 -->
<div style="background:#0f172a;border:1px solid #334155;border-radius:8px;
            padding:12px 16px;margin-top:4px;font-size:0.76em;color:#64748b">
  ⚠️ 모든 매매 결정은 직접 확인 후 실행하세요.
  이 리포트는 정보 제공 목적이며 투자 권유가 아닙니다.
  DC형 퇴직연금 위험자산 70% 한도를 준수하세요.
</div>

<div style="font-size:0.70em;color:#475569;text-align:center;margin-top:16px">
  DC형 퇴직연금 ETF 투자 시스템 — defensive_advisor.py | {now_str}
</div>
</body>
</html>"""


# ── Telegram 요약 발송 ────────────────────────────────────────────────────

def send_defensive_telegram(trigger_info: dict, candidates: list[dict],
                             scenarios: list[dict]) -> None:
    p = os.path.join(PIPELINE_DIR, "notify_config.json")
    if not os.path.exists(p):
        return
    with open(p, encoding="utf-8") as f:
        cfg = json.load(f)
    tg = cfg.get("telegram", {})
    if not (tg.get("enabled") and tg.get("bot_token") and tg.get("chat_id")):
        return

    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    lines = [
        f"🛡️ <b>방어자산 편입 권고</b>",
        f"<i>{now_str}</i>",
        "",
        "📌 트리거:",
    ]
    for r in trigger_info.get("reasons", []):
        lines.append(f"  • {r}")
    lines.append("")
    lines.append("🔝 방어자산 추천 상위 3:")
    for c in candidates[:3]:
        lines.append(f"  • {c['name']} ({c['code']}) — 방어점수 {c['defensive_score']:.0f}")
    if scenarios:
        sc = scenarios[0]
        lines.append(f"\n📊 {sc['name']}")
        lines.append(f"  위험자산 비중 → {sc['risk_pct_after']:.1f}% (여유 {sc['risk_headroom_after']:.1f}%p)")

    import urllib.request
    try:
        payload = json.dumps({
            "chat_id": tg["chat_id"],
            "text":    "\n".join(lines),
            "parse_mode": "HTML",
        }).encode("utf-8")
        req = urllib.request.Request(
            f"https://api.telegram.org/bot{tg['bot_token']}/sendMessage",
            data=payload, headers={"Content-Type": "application/json"}, method="POST",
        )
        urllib.request.urlopen(req, timeout=10)
        print("  📱 방어자산 추천 Telegram 발송 완료")
    except Exception as e:
        print(f"  [TG-ERR] {e}", file=sys.stderr)


# ── 메인 실행 ─────────────────────────────────────────────────────────────

def run_defensive_advisor(mock: bool = False, force: bool = False) -> dict:
    """
    방어자산 추천 파이프라인 실행.
    Returns:
        {
          "triggered": bool,
          "trigger_info": dict,
          "candidates": list,
          "scenarios": list,
          "report_path": str | None,
        }
    """
    today_str = date.today().isoformat()
    print("\n── 방어자산 어드바이저 ─────────────────────────────")

    # 1. 데이터 로드
    snapshot      = _load_market_snapshot()
    agent_risk    = _load_latest_agent_risk()
    holdings_cfg  = _load_holdings_config()

    # 2. 트리거 조건 판별
    reasons = []
    triggered = False

    if mock:
        # 모의 SELL 신호
        reasons.append("⚠️ [MOCK] SELL WATCH 2종목 감지 (445290, 485540)")
        reasons.append("⚠️ [MOCK] VIX 26.2 — 극단위험 구간")
        triggered = True
    else:
        # 실제 SELL/SELL_WATCH 신호 확인
        sell_holdings = [
            h for h in agent_risk.get("holdings", [])
            if isinstance(h, dict) and h.get("signal") in SELL_SIGNALS
        ]
        if sell_holdings:
            names = ", ".join(h.get("name", h.get("code", "?")) for h in sell_holdings)
            reasons.append(f"🔴 SELL/SELL_WATCH 신호: {names}")
            triggered = True

        # VIX 확인
        us = snapshot.get("us_indices", {})
        vix_d = us.get("VIX", {})
        vix_v = vix_d.get("price") if isinstance(vix_d, dict) else None
        if vix_v is not None and not math.isnan(float(vix_v)) and float(vix_v) >= VIX_DEFENSIVE_THRESHOLD:
            reasons.append(f"⚠️ VIX {float(vix_v):.1f} — 고위험 구간 (임계값 {VIX_DEFENSIVE_THRESHOLD})")
            triggered = True

    if not triggered and not force:
        print("  ℹ️  방어자산 편입 트리거 미발동 — 정상")
        return {"triggered": False, "trigger_info": {}, "candidates": [], "scenarios": []}

    trigger_info = {"reasons": reasons}
    print(f"  ⚠️  트리거 발동 ({len(reasons)}개 조건)")

    # 3. 방어자산 후보 스코어링
    candidates = get_defensive_candidates(snapshot, top_n=4)
    print(f"  🛡️  방어자산 후보 {len(candidates)}종: " +
          ", ".join(f"{c['name']}({c['defensive_score']:.0f}pt)" for c in candidates))

    # 4. SELL 후보 현재가 조회
    if mock:
        sell_signal_items = [
            {"ticker": "445290", "code": "445290", "name": "KODEX 로봇액티브",
             "signal": "SELL_WATCH", "qty": 30},
            {"ticker": "485540", "code": "485540", "name": "KODEX AI테크TOP10",
             "signal": "SELL_WATCH", "qty": 50},
        ]
    else:
        sell_signal_items = [
            {"ticker": h.get("code", ""), "code": h.get("code", ""),
             "name": h.get("name", ""), "signal": h.get("signal", ""),
             "qty": next((c.get("qty", 0) for c in holdings_cfg
                          if isinstance(c, dict) and c.get("code") == h.get("code")), 0)}
            for h in agent_risk.get("holdings", [])
            if isinstance(h, dict) and h.get("signal") in SELL_SIGNALS
        ]

    sell_codes   = [s["code"] for s in sell_signal_items]
    def_codes    = [c["code"] for c in candidates]
    all_codes    = list(set(sell_codes + def_codes))
    prices       = _fetch_prices_pykrx(all_codes)

    # total_val, risk_pct 가져오기
    tracker      = _load_portfolio_tracker()
    history      = tracker.get("history", [])
    latest       = history[-1] if history else {}
    total_val    = latest.get("total_val",  300_000_000)
    risk_pct     = latest.get("risk_pct",   67.0)

    # 5. 시나리오 계산
    scenarios = calc_reallocation_scenarios(
        sell_signal_items, prices, total_val, risk_pct, candidates, prices
    )

    # 6. HTML 리포트 생성
    report_path = os.path.join(DATA_DIR, f"defensive_advisor_{today_str}.html")
    html = build_defensive_html(trigger_info, candidates, scenarios, today_str)
    with open(report_path, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"  📄 방어자산 리포트: {report_path}")

    # 7. Telegram 발송
    send_defensive_telegram(trigger_info, candidates, scenarios)

    return {
        "triggered":    True,
        "trigger_info": trigger_info,
        "candidates":   candidates,
        "scenarios":    scenarios,
        "report_path":  report_path,
    }


# ── CLI 진입점 ────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="DC 퇴직연금 방어자산 어드바이저")
    parser.add_argument("--mock",  action="store_true", help="모의 SELL 신호로 테스트")
    parser.add_argument("--force", action="store_true", help="트리거 조건 무관하게 강제 실행")
    args = parser.parse_args()

    result = run_defensive_advisor(mock=args.mock, force=args.force)
    if result.get("triggered"):
        print(f"\n  ✅ 방어자산 리포트: {result.get('report_path')}")
    else:
        print("\n  ℹ️  방어자산 편입 불필요 (정상 구간)")
