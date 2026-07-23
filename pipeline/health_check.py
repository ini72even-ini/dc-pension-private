"""
Phase 10 — 시스템 헬스체크 + 에러 경보
DC형 퇴직연금 ETF 투자 시스템

파이프라인 상태, 데이터 신선도, 설정 유효성을 점검하고
이상 발견 시 Telegram으로 경보를 보냅니다.

실행 방법:
  python health_check.py          # 전체 점검
  python health_check.py --quiet  # 이상 없으면 출력 생략
"""

import json
import os
import sys
import glob
from datetime import datetime, timedelta

PIPELINE_DIR  = os.path.dirname(os.path.abspath(__file__))
DATA_DIR      = os.path.join(PIPELINE_DIR, "..", "data")
LOG_PATH      = os.path.join(DATA_DIR, "pipeline.log")

CHECKS = []  # (status, label, detail)

def ok(label, detail=""):    CHECKS.append(("✅", label, detail))
def warn(label, detail=""):  CHECKS.append(("🟠", label, detail))
def fail(label, detail=""):  CHECKS.append(("🔴", label, detail))


# ══════════════════════════════════════════════════════════════════════════════
# 체크 항목들
# ══════════════════════════════════════════════════════════════════════════════

def check_holdings():
    path = os.path.join(DATA_DIR, "holdings_config.json")
    if not os.path.exists(path):
        fail("holdings_config.json", "파일 없음 — update_portfolio.py 실행 필요")
        return
    with open(path, encoding="utf-8") as f:
        cfg = json.load(f)
    updated = cfg.get("_updated", "")
    if updated:
        try:
            d = datetime.strptime(updated, "%Y-%m-%d")
            days = (datetime.now() - d).days
            if days > 7:
                warn("포트폴리오 데이터", f"{days}일 전 업데이트 — 스크린샷 업데이트 권장")
            else:
                ok("포트폴리오 데이터", f"{updated} 기준, {days}일 경과")
        except Exception:
            ok("포트폴리오 데이터", updated)
    else:
        warn("포트폴리오 데이터", "_updated 필드 없음")


def check_etf_constituents():
    path = os.path.join(DATA_DIR, "etf_constituents.json")
    if not os.path.exists(path):
        fail("ETF 구성종목", "etf_constituents.json 없음 — update_etf_constituents.py 실행 필요")
        return
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    updated = data.get("_updated", "")
    etf_count = len([k for k in data if not k.startswith("_")])
    if updated:
        try:
            d    = datetime.strptime(updated, "%Y-%m-%d")
            days = (datetime.now() - d).days
            if days > 35:
                warn("ETF 구성종목", f"{days}일 전 업데이트 — 월간 갱신 권장")
            else:
                ok("ETF 구성종목", f"{updated} 기준, {etf_count}개 ETF")
        except Exception:
            ok("ETF 구성종목", f"{etf_count}개 ETF")
    else:
        warn("ETF 구성종목", "_updated 없음")


def check_pipeline_data():
    """최근 파이프라인 실행 여부 확인"""
    patterns = {
        "summary_*.json":     "데이터 수집",
        "committee_*.json":   "위원회 분석",
        "rebalancing_*.json": "퀀트 엔진",
    }
    for pattern, label in patterns.items():
        files = sorted(glob.glob(os.path.join(DATA_DIR, pattern)), reverse=True)
        if not files:
            warn(label, "실행 기록 없음")
            continue
        latest = files[0]
        mtime  = datetime.fromtimestamp(os.path.getmtime(latest))
        hours  = (datetime.now() - mtime).total_seconds() / 3600
        fname  = os.path.basename(latest)
        if hours > 25:
            warn(label, f"마지막 실행 {hours:.0f}시간 전 ({fname})")
        else:
            ok(label, f"{hours:.1f}시간 전 ({fname})")


def check_advisor():
    path = os.path.join(DATA_DIR, "advisor_latest.json")
    if not os.path.exists(path):
        warn("리밸런싱 어드바이저", "advisor_latest.json 없음")
        return
    with open(path, encoding="utf-8") as f:
        adv = json.load(f)
    sc = adv.get("score", {})
    rr = adv.get("state", {}).get("risk_ratio", 0)
    score = sc.get("score", 0)
    # 보유 초과는 강제매각 의무 없음 — fail 사용 안 함
    total_val = adv.get("total_value", adv.get("state", {}).get("total", 0))
    risk_val  = adv.get("state", {}).get("risk_val", 0)
    buy_room  = max(0, int(total_val * 0.70 - risk_val))
    if rr >= 70:
        warn("위험자산 비중", f"{rr:.1f}% (70% 초과, 신규 위험ETF 매수 불가 — 보유 유지는 가능)")
    elif rr >= 68:
        warn("위험자산 비중", f"{rr:.1f}% — 신규 위험자산 매수 가능 여력 {buy_room:,}원")
    else:
        ok("위험자산 비중", f"{rr:.1f}% — 신규 매수 여력 {buy_room:,}원")

    if score < 50:
        fail("포트폴리오 점수", f"{score}점 ({sc.get('grade','?')}등급) — 분산 위험 즉시 검토")
    elif score < 70:
        warn("포트폴리오 점수", f"{score}점 ({sc.get('grade','?')}등급) — 분산 개선 여지 있음")
    else:
        ok("포트폴리오 점수", f"{score}점 ({sc.get('grade','?')}등급)")


def check_history():
    path = os.path.join(DATA_DIR, "history.json")
    if not os.path.exists(path):
        warn("히스토리", "history.json 없음")
        return
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    hist = data.get("history", data) if isinstance(data, dict) else data
    ok("히스토리", f"{len(hist)}개 스냅샷 누적")


def check_notify_config():
    path = os.path.join(PIPELINE_DIR, "notify_config.json")
    if not os.path.exists(path):
        warn("알림 설정", "notify_config.json 없음")
        return
    with open(path, encoding="utf-8") as f:
        cfg = json.load(f)

    gmail_ok = (cfg.get("gmail", {}).get("app_password", "")
                and not cfg["gmail"]["app_password"].startswith("여기에"))
    tg_ok    = (cfg.get("telegram", {}).get("bot_token", "")
                and not cfg["telegram"]["bot_token"].startswith("여기에"))

    if gmail_ok and tg_ok:
        ok("알림 설정", "Gmail + Telegram 설정됨")
    elif gmail_ok:
        warn("알림 설정", "Gmail만 설정, Telegram 미설정")
    elif tg_ok:
        warn("알림 설정", "Telegram만 설정, Gmail 미설정")
    else:
        warn("알림 설정", "Gmail + Telegram 모두 미설정")


def check_log():
    """최근 에러 로그 확인"""
    if not os.path.exists(LOG_PATH):
        ok("에러 로그", "로그 없음 (정상)")
        return
    with open(LOG_PATH, encoding="utf-8") as f:
        lines = f.readlines()
    errors = [l for l in lines[-100:] if "ERROR" in l or "CRITICAL" in l]
    if errors:
        warn("에러 로그", f"최근 100줄 중 에러 {len(errors)}건")
    else:
        ok("에러 로그", f"최근 {min(len(lines), 100)}줄 — 에러 없음")


# ══════════════════════════════════════════════════════════════════════════════
# 결과 집계 + 경보
# ══════════════════════════════════════════════════════════════════════════════

def send_alert(message):
    """이상 발견 시 Telegram 경보"""
    try:
        import urllib.request, urllib.parse, ssl, certifi
        cfg_path = os.path.join(PIPELINE_DIR, "notify_config.json")
        if not os.path.exists(cfg_path):
            return
        with open(cfg_path, encoding="utf-8") as f:
            cfg = json.load(f)
        tg = cfg.get("telegram", {})
        token = tg.get("bot_token", "")
        chat  = tg.get("chat_id", "")
        if not token or not chat or token.startswith("여기에"):
            return

        ctx  = ssl.create_default_context(cafile=certifi.where())
        url  = f"https://api.telegram.org/bot{token}/sendMessage"
        data = urllib.parse.urlencode({
            "chat_id":    chat,
            "text":       message,
            "parse_mode": "HTML",
        }).encode("utf-8")
        req = urllib.request.Request(url, data=data, method="POST")
        urllib.request.urlopen(req, timeout=10, context=ctx)
        print("  📱 Telegram 경보 발송 완료")
    except Exception as e:
        print(f"  ⚠️  Telegram 경보 실패: {e}")


def write_log(checks):
    """실행 결과를 pipeline.log에 기록"""
    os.makedirs(DATA_DIR, exist_ok=True)
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    fail_cnt  = sum(1 for s, _, _ in checks if s == "🔴")
    warn_cnt  = sum(1 for s, _, _ in checks if s == "🟠")
    with open(LOG_PATH, "a", encoding="utf-8") as f:
        f.write(f"\n[{timestamp}] 헬스체크 — 실패 {fail_cnt}건 / 경고 {warn_cnt}건\n")
        for status, label, detail in checks:
            f.write(f"  {status} {label}: {detail}\n")


def main():
    args  = sys.argv[1:]
    quiet = "--quiet" in args

    print(f"\n{'='*55}")
    print(f"  시스템 헬스체크  {datetime.now().strftime('%Y-%m-%d %H:%M')}")
    print(f"{'='*55}")

    check_holdings()
    check_etf_constituents()
    check_pipeline_data()
    check_advisor()
    check_history()
    check_notify_config()
    check_log()

    fail_list = [(l, d) for s, l, d in CHECKS if s == "🔴"]
    warn_list = [(l, d) for s, l, d in CHECKS if s == "🟠"]
    ok_count  = sum(1 for s, _, _ in CHECKS if s == "✅")

    if not quiet or fail_list or warn_list:
        print()
        for status, label, detail in CHECKS:
            print(f"  {status} {label}" + (f"  —  {detail}" if detail else ""))

        print(f"\n  결과: ✅ {ok_count}  🟠 {len(warn_list)}  🔴 {len(fail_list)}")

    # 로그 기록
    write_log(CHECKS)

    # 실패 항목 있으면 Telegram 경보
    if fail_list:
        alert_lines = ["🚨 <b>DC퇴직연금 시스템 경보</b>", f"<i>{datetime.now().strftime('%Y-%m-%d %H:%M')}</i>", ""]
        for label, detail in fail_list:
            alert_lines.append(f"🔴 <b>{label}</b>: {detail}")
        if warn_list:
            alert_lines.append("")
            for label, detail in warn_list[:3]:
                alert_lines.append(f"🟠 {label}: {detail}")
        send_alert("\n".join(alert_lines))
        sys.exit(1)

    elif warn_list and not quiet:
        print("\n  ℹ️  경고 항목을 확인하세요.")

    else:
        if not quiet:
            print("\n  ✅ 모든 시스템 정상")


if __name__ == "__main__":
    main()
