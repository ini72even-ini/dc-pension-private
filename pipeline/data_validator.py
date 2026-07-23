#!/usr/bin/env python3
"""
data_validator.py
=================
market_snapshot.json 데이터를 4중 검증 후 validated_market_data.json으로 저장.

검증 항목:
  1. 범위 검증  — KOSPI 1000~20000, KOSDAQ 200~5000, USD/KRW 900~2000 등
  2. 교차 검증  — 복수 소스 존재 시 ±3% 이내
  3. 신선도 검증 — 수집일 = 오늘 (장 마감 전 실행 시 전일 허용)
  4. 급변 감지  — 전일 대비 ±15% 초과 시 경보

검증 실패 시 → Gmail + Telegram 알림 발송
"""

import json
import os
import sys
from datetime import date, timedelta

PIPELINE_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_DIR  = os.path.dirname(PIPELINE_DIR)
DATA_DIR     = os.path.join(PROJECT_DIR, "data")
SNAPSHOT_PATH   = os.path.join(DATA_DIR, "market_snapshot.json")
VALIDATED_PATH  = os.path.join(DATA_DIR, "validated_market_data.json")
PREV_VALID_PATH = os.path.join(DATA_DIR, "validated_market_data_prev.json")


# ── 검증 기준 ────────────────────────────────────────────────────────────

RANGE_RULES = {
    # key: (min, max, 설명)
    "domestic_indices.KOSPI.price":   (1_000,  20_000, "KOSPI 지수"),
    "domestic_indices.KOSDAQ.price":  (  200,   5_000, "KOSDAQ 지수"),
    # KRX100: Naver 409·pykrx anonymous 미지원·yfinance 미지원으로 상시 수집 불가.
    # RANGE_RULES 제외 → MISSING 오류/Telegram·Gmail 알림 발생 안 함.
    "usdkrw.price":                   (  900,   2_000, "USD/KRW 환율"),
    "us_indices.SP500.price":         (1_000,  15_000, "S&P500"),
    "us_indices.NASDAQ.price":        (2_000,  35_000, "NASDAQ"),
    "us_indices.VIX.price":           (    5,     100, "VIX"),
    "macro.KR_BASE_RATE.value":       (  0.1,      10, "한국 기준금리(%)"),
    "macro.US_10Y_YIELD.value":       (  0.1,      15, "미국 10년물 금리(%)"),
}

CROSS_TOLERANCE = 0.03   # ±3%
SPIKE_THRESHOLD = 0.15   # ±15% 급변 경보 (장 중 급등락 제외 위해 넉넉하게)

# ── 보유 ETF 급락 임계값 ──────────────────────────────────────────────────
HOLDINGS_DROP_THRESHOLD = -0.05   # -5% 이하 → 즉시 Telegram 경보

# VIX 레짐 구간 정의 (level 높을수록 위험)
VIX_REGIMES = [
    (16,  "정상",       "#16a34a", "🟢"),  # VIX < 16
    (20,  "경계",       "#d97706", "🟡"),  # 16 ≤ VIX < 20
    (25,  "고위험",     "#f97316", "🟠"),  # 20 ≤ VIX < 25
    (999, "극단위험",   "#dc2626", "🔴"),  # VIX ≥ 25
]


def _vix_regime(vix: float) -> tuple[str, str, str, int]:
    """VIX 값 → (label, color, icon, level_idx)"""
    for i, (threshold, label, color, icon) in enumerate(VIX_REGIMES):
        if vix < threshold:
            return (label, color, icon, i)
    return ("극단위험", "#dc2626", "🔴", 3)


# ── 중첩 딕셔너리 접근 헬퍼 ───────────────────────────────────────────────

def _get_nested(d: dict, dotpath: str):
    """'a.b.c' 형태 경로로 중첩 딕셔너리 값 반환. 없으면 None."""
    parts = dotpath.split(".")
    cur = d
    for p in parts:
        if not isinstance(cur, dict):
            return None
        cur = cur.get(p)
    return cur


# ── 0. 포트폴리오 보유 종목 로드 ─────────────────────────────────────────

def _load_holdings() -> list[str]:
    """
    보유 종목 코드 목록 반환.
    우선순위: holdings_config.json → 최신 agent_risk_*.json → 하드코딩 폴백
    """
    # 1순위: holdings_config.json
    cfg_path = os.path.join(DATA_DIR, "holdings_config.json")
    if os.path.exists(cfg_path):
        try:
            with open(cfg_path, encoding="utf-8") as f:
                cfg = json.load(f)
            codes = cfg.get("holdings", [])
            if codes:
                return [c if isinstance(c, str) else c.get("code", "") for c in codes]
        except Exception:
            pass

    # 2순위: 최신 agent_risk_*.json
    import glob
    files = sorted(glob.glob(os.path.join(DATA_DIR, "agent_risk_*.json")))
    if files:
        try:
            with open(files[-1], encoding="utf-8") as f:
                data = json.load(f)
            holdings = data.get("holdings", [])
            if holdings:
                return [h["code"] if isinstance(h, dict) else h for h in holdings]
        except Exception:
            pass

    # 3순위: 하드코딩 폴백
    return ["442580", "487240", "445290", "461450", "360750", "485540", "139220"]


# ── 1. 범위 검증 ─────────────────────────────────────────────────────────

def validate_ranges(snapshot: dict) -> list[dict]:
    """범위 규칙 위반 항목 목록 반환."""
    errors = []
    for path, (lo, hi, label) in RANGE_RULES.items():
        val = _get_nested(snapshot, path)
        if val is None:
            errors.append({"type": "MISSING", "path": path, "label": label, "value": None})
        elif not (lo <= val <= hi):
            errors.append({
                "type": "OUT_OF_RANGE", "path": path, "label": label,
                "value": val, "expected": f"{lo:,} ~ {hi:,}"
            })
    return errors


# ── 2. 신선도 검증 ────────────────────────────────────────────────────────

def validate_freshness(snapshot: dict) -> list[dict]:
    """수집일이 오늘 또는 가장 최근 영업일인지 확인."""
    errors = []
    meta = snapshot.get("_meta", {})
    collected = meta.get("collected_at", "")
    today = date.today().isoformat()
    yesterday = (date.today() - timedelta(days=1)).isoformat()

    if collected not in (today, yesterday):
        errors.append({
            "type": "STALE", "label": "수집 날짜",
            "value": collected, "expected": f"{today} 또는 {yesterday}"
        })

    # ETF 데이터 신선도
    etf_prices = snapshot.get("etf_prices", {})
    for ticker, info in etf_prices.items():
        if not info:
            continue
        d = info.get("date", "")
        # YYYYMMDD → YYYY-MM-DD
        if len(d) == 8:
            d_iso = f"{d[:4]}-{d[4:6]}-{d[6:]}"
        else:
            d_iso = d
        if d_iso < yesterday:
            errors.append({
                "type": "STALE_ETF", "label": f"ETF {ticker}",
                "value": d_iso, "expected": f"{today} 또는 {yesterday}"
            })
    return errors


# ── 3. 교차 검증 ─────────────────────────────────────────────────────────

def validate_cross_sources(snapshot: dict) -> list[dict]:
    """복수 소스 데이터 간 ±3% 이내인지 확인 (현재는 단일 소스 구조이므로 확장용)."""
    # 향후 복수 소스 추가 시 여기서 비교
    return []


# ── 4. 급변 감지 ─────────────────────────────────────────────────────────

def _get_prev_snapshot() -> dict | None:
    """validated_market_data_prev.json 로드 (없으면 None)."""
    if not os.path.exists(PREV_VALID_PATH):
        return None
    try:
        with open(PREV_VALID_PATH, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def validate_spikes(snapshot: dict) -> list[dict]:
    """이전 검증 데이터와 비교하여 급격한 변화 감지."""
    warnings = []
    prev = _get_prev_snapshot()
    if prev is None:
        return warnings

    for path, (_, _, label) in RANGE_RULES.items():
        cur_val  = _get_nested(snapshot, path)
        prev_val = _get_nested(prev.get("data", {}), path)
        if cur_val is None or prev_val is None or prev_val == 0:
            continue
        change = abs(cur_val - prev_val) / abs(prev_val)
        if change > SPIKE_THRESHOLD:
            warnings.append({
                "type": "SPIKE", "label": label, "path": path,
                "prev": prev_val, "current": cur_val,
                "change_pct": round(change * 100, 1)
            })
    return warnings


# ── 5. 보유 ETF 급락 감지 ────────────────────────────────────────────────

def validate_holdings_drop(snapshot: dict, prev_snapshot: dict | None = None) -> list[dict]:
    """
    보유 ETF 당일 등락률 계산 → HOLDINGS_DROP_THRESHOLD(-5%) 이하 종목 즉시 경보.
    market_snapshot의 etf_prices: {ticker: {"close": int, "date": "YYYYMMDD", ...}}
    등락률 = (오늘close - 전일close) / 전일close
    """
    alerts = []
    holdings = _load_holdings()
    etf_prices = snapshot.get("etf_prices", {})

    # 이전 ETF 가격 (validated_market_data_prev.json 의 data.etf_prices)
    prev_etf: dict = {}
    if prev_snapshot and isinstance(prev_snapshot.get("data"), dict):
        prev_etf = prev_snapshot["data"].get("etf_prices", {}) or {}

    holdings_cfg: dict = {}  # 종목 이름 참조용
    cfg_path = os.path.join(DATA_DIR, "holdings_config.json")
    if os.path.exists(cfg_path):
        try:
            with open(cfg_path, encoding="utf-8") as f:
                cfg_data = json.load(f)
            for item in cfg_data.get("holdings", []):
                if isinstance(item, dict):
                    holdings_cfg[item.get("code", "")] = item.get("name", "")
        except Exception:
            pass

    for ticker in holdings:
        info = etf_prices.get(ticker)
        if not info:
            continue

        close = info.get("close") or info.get("price")
        if close is None:
            continue

        # 이전 종가와 비교
        prev_info = prev_etf.get(ticker)
        prev_close = None
        if prev_info:
            prev_close = prev_info.get("close") or prev_info.get("price")

        if prev_close is None or prev_close <= 0:
            continue

        change_pct = (close - prev_close) / prev_close

        if change_pct <= HOLDINGS_DROP_THRESHOLD:
            name = holdings_cfg.get(ticker, ticker)
            alerts.append({
                "type":        "HOLDINGS_DROP",
                "label":       f"보유종목 급락 [{name}({ticker})]",
                "ticker":      ticker,
                "name":        name,
                "close":       close,
                "prev_close":  prev_close,
                "change_pct":  round(change_pct * 100, 2),
            })
            print(f"  🚨 급락 경보: {name}({ticker}) {change_pct*100:+.2f}% "
                  f"({prev_close:,} → {close:,})")

    return alerts


# ── 6. VIX 레짐 경보 ──────────────────────────────────────────────────────

def check_vix_regime(snapshot: dict, prev_snapshot: dict | None = None) -> list[dict]:
    """
    VIX 구간 변경 또는 극단위험(≥25) 진입 시 경보 반환.
    항상 현재 레짐 정보를 포함하여 일일 배너용으로도 활용.
    """
    alerts = []
    vix = _get_nested(snapshot, "us_indices.VIX.price")
    if vix is None:
        return alerts

    label, color, icon, level = _vix_regime(vix)

    # 이전 VIX 레짐 비교
    prev_vix = None
    if prev_snapshot and isinstance(prev_snapshot.get("data"), dict):
        prev_vix = _get_nested(prev_snapshot["data"], "us_indices.VIX.price")

    regime_changed_up = False
    if prev_vix is not None:
        _, _, _, prev_level = _vix_regime(prev_vix)
        if level > prev_level:
            regime_changed_up = True
            alerts.append({
                "type":       "VIX_REGIME_UP",
                "label":      f"VIX 레짐 상승: {label}",
                "vix":        vix,
                "regime":     label,
                "color":      color,
                "icon":       icon,
                "prev_vix":   prev_vix,
                "level":      level,
            })
            print(f"  ⚡ VIX 레짐 상승: {prev_vix:.1f} → {vix:.1f} ({label})")

    # 극단위험(≥25) → 레짐 변경 여부와 무관하게 매일 경보
    if level >= 3:
        alerts.append({
            "type":   "VIX_EXTREME",
            "label":  f"VIX 극단위험 구간 ({vix:.1f})",
            "vix":    vix,
            "regime": label,
            "color":  color,
            "icon":   icon,
            "level":  level,
        })
        print(f"  🔴 VIX 극단위험: {vix:.1f} (임계값 25)")

    # 레짐 정보는 warning으로도 항상 포함 (daily_report 배너용)
    alerts.append({
        "type":   "VIX_REGIME_INFO",
        "label":  f"VIX 현황: {vix:.1f} → {label}",
        "vix":    vix,
        "regime": label,
        "color":  color,
        "icon":   icon,
        "level":  level,
    })

    return alerts


# ── 알림 발송 ─────────────────────────────────────────────────────────────

def _load_notify_config():
    cfg_path = os.path.join(PIPELINE_DIR, "notify_config.json")
    if not os.path.exists(cfg_path):
        return None
    with open(cfg_path, encoding="utf-8") as f:
        return json.load(f)


def _send_alert(issues: list[dict], severity: str = "ERROR"):
    """검증 실패/경보 시 Gmail + Telegram 알림."""
    # VIX_REGIME_INFO 타입은 알림 제외 (배너 전용)
    issues = [i for i in issues if i.get("type") != "VIX_REGIME_INFO"]
    if not issues:
        return
    cfg = _load_notify_config()
    if not cfg:
        print("  ⚠️  notify_config.json 없음 — 알림 발송 건너뜀")
        return

    today_str = date.today().strftime("%Y-%m-%d")
    if severity == "CRITICAL":
        icon = "🚨🚨"
    elif severity == "ERROR":
        icon = "🚨"
    else:
        icon = "⚠️"
    subject = f"{icon} [{today_str}] DC퇴직연금 {severity} 경보"

    # 메시지 본문 빌드
    lines = [f"{icon} <b>DC 퇴직연금 데이터 검증 {severity}</b>", f"<i>{today_str}</i>", ""]
    for issue in issues:
        t = issue.get("type", "")
        label = issue.get("label", issue.get("path", ""))
        val = issue.get("value")
        expected = issue.get("expected", "")
        chg = issue.get("change_pct")

        if t == "MISSING":
            lines.append(f"  ❌ {label}: 데이터 없음")
        elif t == "OUT_OF_RANGE":
            lines.append(f"  ❌ {label}: {val:,} (허용범위: {expected})")
        elif t in ("STALE", "STALE_ETF"):
            lines.append(f"  🕐 {label}: {val} (예상: {expected})")
        elif t == "SPIKE":
            lines.append(f"  ⚡ {label}: {issue.get('prev')} → {val} ({chg:+.1f}%)")
        elif t == "HOLDINGS_DROP":
            chg_p = issue.get("change_pct", 0)
            lines.append(
                f"  🚨 {label}: {issue.get('prev_close'):,} → {issue.get('close'):,} "
                f"({chg_p:+.2f}%)"
            )
        elif t == "VIX_REGIME_UP":
            vix_v = issue.get("vix", 0)
            pvix  = issue.get("prev_vix", 0)
            lines.append(
                f"  {issue.get('icon','⚡')} {label}: VIX {pvix:.1f} → {vix_v:.1f}"
            )
        elif t == "VIX_EXTREME":
            vix_v = issue.get("vix", 0)
            lines.append(f"  🔴 {label}: VIX={vix_v:.1f} (방어 자산 점검 권고)")
        elif t == "VIX_REGIME_INFO":
            pass  # 배너 전용, 알림 메시지에서 스킵

    text_body = "\n".join(lines)
    html_body = text_body.replace("\n", "<br>")

    # Telegram
    tg = cfg.get("telegram", {})
    if tg.get("enabled") and tg.get("bot_token") and tg.get("chat_id"):
        import urllib.request, urllib.parse
        try:
            payload = json.dumps({
                "chat_id": tg["chat_id"],
                "text": text_body.replace("<b>", "").replace("</b>", "")
                                 .replace("<i>", "").replace("</i>", ""),
                "parse_mode": "HTML",
            }).encode("utf-8")
            req = urllib.request.Request(
                f"https://api.telegram.org/bot{tg['bot_token']}/sendMessage",
                data=payload,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            urllib.request.urlopen(req, timeout=10)
            print("  📱 Telegram 경보 발송 완료")
        except Exception as e:
            print(f"  [TG-ERR] {e}", file=sys.stderr)

    # Gmail
    gm = cfg.get("gmail", {})
    if gm.get("enabled") and gm.get("app_password"):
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
                srv.sendmail(gm["sender_email"], gm.get("recipients", [gm["sender_email"]]), msg.as_string())
            print("  📧 Gmail 경보 발송 완료")
        except Exception as e:
            print(f"  [GMAIL-ERR] {e}", file=sys.stderr)


# ── 메인 검증 함수 ────────────────────────────────────────────────────────

def validate(snapshot: dict | None = None) -> dict:
    """
    market_snapshot.json을 검증하고 validated_market_data.json 저장.

    Returns:
        {
          "valid": bool,
          "errors": [...],    # 범위·신선도 오류 (CRITICAL)
          "warnings": [...],  # 급변 경보 (WARNING)
          "data": snapshot,   # 원본 스냅샷
        }
    """
    if snapshot is None:
        if not os.path.exists(SNAPSHOT_PATH):
            raise FileNotFoundError(f"market_snapshot.json 없음: {SNAPSHOT_PATH}")
        with open(SNAPSHOT_PATH, encoding="utf-8") as f:
            snapshot = json.load(f)

    print("\n── 데이터 검증 시작 ──────────────────────────────")

    # 이전 스냅샷 로드 (급락·VIX 레짐 비교용)
    prev_snapshot = _get_prev_snapshot()

    errors   = validate_ranges(snapshot)
    errors  += validate_freshness(snapshot)
    errors  += validate_cross_sources(snapshot)
    warnings = validate_spikes(snapshot)

    # ── 신규: 보유 ETF 급락 감지 ─────────────────────────────────────────
    holdings_drops = validate_holdings_drop(snapshot, prev_snapshot)

    # ── 신규: VIX 레짐 감지 ──────────────────────────────────────────────
    vix_alerts = check_vix_regime(snapshot, prev_snapshot)
    # VIX_REGIME_INFO는 배너 전용 — 별도 보관 (알림 발송 제외)
    vix_notify  = [a for a in vix_alerts if a["type"] != "VIX_REGIME_INFO"]
    vix_info    = next((a for a in vix_alerts if a["type"] == "VIX_REGIME_INFO"), None)

    is_valid = (len(errors) == 0)

    # 결과 출력
    if errors:
        print(f"  ❌ 검증 오류 {len(errors)}건:")
        for e in errors:
            print(f"     [{e['type']}] {e.get('label', e.get('path'))} = {e.get('value')}")
    else:
        print("  ✅ 범위·신선도 검증 통과")

    if warnings:
        print(f"  ⚡ 급변 경보 {len(warnings)}건:")
        for w in warnings:
            chg = w.get("change_pct")
            chg_str = f"({chg:+.1f}%)" if chg is not None else ""
            print(f"     [{w['type']}] {w['label']}: {w.get('prev')} → {w.get('current')} {chg_str}")

    if vix_info:
        print(f"  {vix_info['icon']} VIX 레짐: {vix_info['regime']} ({vix_info['vix']:.1f})")

    result = {
        "valid":          is_valid,
        "errors":         errors,
        "warnings":       warnings,
        "holdings_drops": holdings_drops,
        "vix_info":       vix_info,
        "data":           snapshot,
        "validated_at":   date.today().isoformat(),
    }

    # 이전 validated 백업
    if os.path.exists(VALIDATED_PATH):
        import shutil
        shutil.copy2(VALIDATED_PATH, PREV_VALID_PATH)

    # 저장 (오류가 있어도 저장 — 알림 후 판단은 호출자에게)
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(VALIDATED_PATH, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print(f"  💾 validated_market_data.json 저장 완료 (valid={is_valid})")

    # 알림 발송
    if errors:
        _send_alert(errors, severity="ERROR")
    if warnings:
        _send_alert(warnings, severity="WARNING")
    if holdings_drops:
        # 급락 경보는 별도 즉시 발송 (심각도 CRITICAL)
        _send_alert(holdings_drops, severity="CRITICAL")
    if vix_notify:
        _send_alert(vix_notify, severity="WARNING")

    return result


# ── CLI 진입점 ────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="시장 데이터 검증기")
    parser.add_argument("--collect-first", action="store_true",
                        help="검증 전 market_data_collector.py로 데이터 수집")
    parser.add_argument("--print", action="store_true", help="결과 출력")
    args = parser.parse_args()

    if args.collect_first:
        sys.path.insert(0, PIPELINE_DIR)
        from market_data_collector import collect_all
        snapshot = collect_all()
    else:
        snapshot = None  # SNAPSHOT_PATH에서 로드

    result = validate(snapshot)

    if args.print:
        print(json.dumps({k: v for k, v in result.items() if k != "data"},
                         ensure_ascii=False, indent=2))

    sys.exit(0 if result["valid"] else 1)
