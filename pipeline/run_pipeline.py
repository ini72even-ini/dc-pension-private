"""
DC형 퇴직연금 ETF 투자 시스템 — 전체 파이프라인 통합 실행
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
레이어 1: 데이터 수집  → summary_YYYYMMDD_HHMM.json
레이어 2: 에이전트 분석 → committee_YYYYMMDD_HHMM.json
레이어 3: 퀀트 엔진   → rebalancing_YYYYMMDD_HHMM.json
                       order_sheet_YYYYMMDD_HHMM.txt
레이어 4: HTML 리포트 → report_YYYYMMDD_HHMM.html
레이어 5: 알림 발송   → Gmail + Telegram
레이어 6: 히스토리    → data/history.json (누적 스냅샷)
Phase 4: 리밸런싱 추천 → data/advisor_latest.json

실행 방법:
  python run_pipeline.py              # 전체 실행 (실시간 데이터 + 실제 발송)
  python run_pipeline.py --mock       # 테스트 (모의 데이터, 발송 없음)
  python run_pipeline.py --layer1     # 레이어 1만 실행
  python run_pipeline.py --layer3     # 기존 JSON으로 레이어 3만 재실행
  python run_pipeline.py --no-notify  # 발송 없이 분석만

지원 모듈 (단독 실행):
  python run_pipeline.py --screener   # ETF 스크리너 (etf_screener.py)
  python run_pipeline.py --backtest   # 백테스트 엔진 (backtest.py)
  python run_pipeline.py --weekly     # 주간 리포트 (weekly_report.py)
  python run_pipeline.py --simulate   # 포트폴리오 시뮬레이터 (portfolio_simulator.py)
  python run_pipeline.py --daily      # 일일 장 마감 점검 (daily_report.py)
"""

import sys
import os
import json
import glob
import time
import logging
from datetime import datetime

# 파이프라인 루트 = 이 스크립트가 있는 폴더
PIPELINE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR     = os.path.join(PIPELINE_DIR, "..", "data")
os.makedirs(DATA_DIR, exist_ok=True)

# ── 로거 설정 ─────────────────────────────────────────────────────────────
LOG_PATH = os.path.join(DATA_DIR, "pipeline.log")
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler(LOG_PATH, encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ]
)
logger = logging.getLogger("pipeline")

# ── 유틸 ─────────────────────────────────────────────────────────────────
def banner(title, width=60):
    print(f"\n{'━'*width}")
    print(f"  {title}")
    print(f"{'━'*width}")

def step(num, total, label):
    print(f"\n  [{num}/{total}] {label}")
    print(f"  {'─'*52}")

def ok(msg):   print(f"  ✅ {msg}")
def warn(msg): print(f"  ⚠️  {msg}")
def err(msg):  print(f"  ❌ {msg}")

def latest_file(pattern):
    files = sorted(glob.glob(os.path.join(DATA_DIR, pattern)), reverse=True)
    return files[0] if files else None

def load_json(path):
    if not path or not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        return json.load(f)


# ── 레이어 1: 데이터 수집 ────────────────────────────────────────────────
def run_layer1(mock=False):
    step(1, 5, "데이터 수집 (FinanceDataReader + 매크로)")
    t0 = time.time()

    sys.path.insert(0, PIPELINE_DIR)
    from layer1_data_pipeline import run as l1_run

    try:
        summary = l1_run(mock=mock, output_dir=DATA_DIR)
        elapsed = time.time() - t0

        dc = summary["dc_constraint"]
        ok(f"ETF 시세 수집 완료 ({elapsed:.1f}초)")
        print(f"\n  ┌─ 수집 결과 ───────────────────────────────────┐")
        print(f"  │  총 평가액   {summary['total_value']:>18,.0f}원  │")
        print(f"  │  총 수익금   {summary['total_profit']:>18,.0f}원  │")
        print(f"  │  위험자산    {dc['current_risk_pct']:>17.1f}%   │")
        print(f"  │  DC 경보     {dc['alert']:<25}  │")
        print(f"  │  매크로 국면  {summary['macro'].get('regime','?'):<24}  │")
        print(f"  └──────────────────────────────────────────────┘")

        if dc["headroom_pct"] < 1.0:
            warn(f"위험자산 한도 임박 ({dc['current_risk_pct']:.1f}%) — 신규 매수 자제")

        return summary
    except Exception as e:
        err(f"레이어 1 실패: {e}")
        raise


# ── 레이어 2: 에이전트 위원회 ────────────────────────────────────────────
def run_layer2(summary, mock=False):
    step(2, 5, "5인 병렬 에이전트 위원회 분석")
    t0 = time.time()

    from layer2_agents import run_committee

    try:
        committee = run_committee(summary, mock=mock, output_dir=DATA_DIR)
        elapsed = time.time() - t0

        lead = committee.get("lead_decision", {})
        ok(f"위원회 분석 완료 ({elapsed:.1f}초)")
        print(f"\n  ┌─ 위원회 결정 ──────────────────────────────────┐")
        print(f"  │  합의 수준    {lead.get('committee_consensus','?').upper():<28}│")
        print(f"  │  리밸런싱     {lead.get('rebalancing_direction','?'):<28}│")
        print(f"  │  목표 위험자산 {lead.get('target_risk_ratio','?'):<2}%                         │")
        print(f"  └──────────────────────────────────────────────┘")

        actions = lead.get("action_items", [])
        high = [a for a in actions if a.get("priority") == "high"]
        if high:
            print(f"\n  🔴 긴급 액션 ({len(high)}건):")
            for a in high:
                print(f"     {a['action']} {a['name']} — {a['reason'][:40]}...")

        return committee
    except Exception as e:
        err(f"레이어 2 실패: {e}")
        raise


# ── 레이어 3: 퀀트 엔진 ──────────────────────────────────────────────────
def run_layer3(summary, committee, mock=False):
    step(3, 5, "퀀트 엔진 — 최적 비중 계산 및 주문서 생성")
    t0 = time.time()

    from layer3_quant import run as l3_run

    try:
        result = l3_run(summary=summary, committee=committee,
                        mock=mock, output_dir=DATA_DIR)
        elapsed = time.time() - t0

        v = result["validation"]
        orders = [o for o in result["orders"] if o["action"] != "유지"]
        sell_total = sum(o["trade_value"] for o in orders if o["action"] == "매도")
        buy_total  = sum(o["trade_value"] for o in orders if o["action"] == "매수")

        ok(f"주문서 생성 완료 ({elapsed:.1f}초)")
        print(f"\n  ┌─ 주문 요약 ────────────────────────────────────┐")
        print(f"  │  주문 건수    {len(orders)}건                             │")
        print(f"  │  매도 합계    {sell_total:>14,.0f}원           │")
        print(f"  │  매수 합계    {buy_total:>14,.0f}원           │")
        print(f"  │  리밸런싱 후  위험 {v['after_risk_pct']:.1f}% / 안전 {v['after_safe_pct']:.1f}%         │")
        print(f"  │  DC 검증     {v['alert']:<28}│")
        print(f"  └──────────────────────────────────────────────┘")

        if orders:
            print(f"\n  📋 주문 내역:")
            for o in orders:
                icon = "🔴" if o["action"] == "매도" else "🟢"
                print(f"     {icon} {o['action']} {o['name']}  "
                      f"{o['order_qty']:,}주  ({o['trade_value']:,.0f}원)")

        return result
    except Exception as e:
        err(f"레이어 3 실패: {e}")
        raise


# ── 레이어 4: 투자 리포트 ────────────────────────────────────────────────
def run_layer4(summary, committee, quant):
    step(4, 5, "투자 리포트 생성 (HTML)")
    from layer4_report import run as l4_run
    try:
        path = l4_run(summary, committee, quant, output_dir=DATA_DIR)
        ok(f"리포트 생성 완료")
        print(f"\n  브라우저에서 열기:")
        print(f"  open \"{path}\"")
        return path
    except Exception as e:
        err(f"레이어 4 실패: {e}")
        return None


# ── 레이어 6: 히스토리 추적 ──────────────────────────────────────────────
def run_layer6(summary, committee, quant):
    step(5, 6, "포트폴리오 히스토리 기록")
    from layer6_history import run as l6_run
    try:
        snapshot, delta = l6_run(summary, committee, quant, output_dir=DATA_DIR)
        return snapshot, delta
    except Exception as e:
        err(f"레이어 6 실패: {e}")
        return None, None


# ── Phase 4: 리밸런싱 추천 엔진 ─────────────────────────────────────────
def _run_advisor():
    step(5, 6, "리밸런싱 추천 엔진 (Phase 4)")
    try:
        from rebalance_advisor import run as adv_run, print_summary
        result = adv_run()
        sc = result["score"]
        ok(f"추천 완료 — 점수 {sc['score']}점 (등급 {sc['grade']}) | 추천 {len(result['recommendations'])}건")
    except Exception as e:
        warn(f"리밸런싱 추천 실패: {e}")


# ── 레이어 5: 알림 발송 ──────────────────────────────────────────────────
def run_layer5(summary, committee, quant, mock=False, delta=None):
    step(6, 6, "알림 발송 (Gmail + Telegram)")
    from layer5_notify import run as l5_run, load_config

    try:
        config = load_config()
    except FileNotFoundError as e:
        warn(str(e))
        return {"gmail": None, "telegram": None}

    results = l5_run(summary, committee, quant, config=config, mock=mock, delta=delta)

    gmail_ok = results.get("gmail")
    tg_ok    = results.get("telegram")

    if mock:
        ok("발송 미리보기 완료 (Mock)")
    else:
        g_str = "✅" if gmail_ok else ("⚠️ 미설정" if gmail_ok is None else "❌")
        t_str = "✅" if tg_ok    else ("⚠️ 미설정" if tg_ok    is None else "❌")
        print(f"\n  Gmail    {g_str}  |  Telegram {t_str}")

    return results


# ── 실행 요약 ────────────────────────────────────────────────────────────
def print_final_summary(summary, committee, quant, report_path, total_elapsed, data_dir):
    lead = committee.get("lead_decision", {})
    v    = quant["validation"]

    banner("✅ 파이프라인 완료 — 최종 요약")
    print(f"  실행 시간     : {total_elapsed:.1f}초")
    print(f"  기준 시각     : {datetime.now().strftime('%Y-%m-%d %H:%M')}")
    print()
    print(f"  [포트폴리오]")
    print(f"  총 평가액     : {summary['total_value']:>15,.0f}원")
    print(f"  총 수익금     : {summary['total_profit']:>15,.0f}원")
    print(f"  현재 위험자산  : {summary['risk_asset_ratio']:.1f}%")
    print()
    print(f"  [위원회 결정]")
    print(f"  방향          : {lead.get('rebalancing_direction','?')}")
    print(f"  목표 위험자산  : {lead.get('target_risk_ratio','?')}%")
    print()
    print(f"  [리밸런싱 후]")
    print(f"  위험자산      : {v['after_risk_pct']:.1f}%   {v['alert']}")
    print()
    print(f"  [저장 파일]")
    for pattern, label in [
        ("summary_*.json",     "데이터 수집"),
        ("committee_*.json",   "위원회 분석"),
        ("rebalancing_*.json", "퀀트 결과"),
        ("order_sheet_*.txt",  "주문서"),
        ("report_*.html",      "투자 리포트"),
    ]:
        f = latest_file(pattern)
        if f:
            print(f"  {label:<10}: {os.path.basename(f)}")
    print()
    print(f"  ━━━ 리포트 열기 ━━━")
    if report_path:
        print(f"  open \"{report_path}\"")
    print()


# ── 신규: ETF 워치리스트 업데이트 ───────────────────────────────────────
def run_watchlist_update():
    """스크리너 실행 후 워치리스트 + 가상매수 가격 업데이트."""
    step("W", "W", "ETF 워치리스트 + 가상매수 성과 갱신")
    sys.path.insert(0, PIPELINE_DIR)
    try:
        from paper_trading import run_update
        result = run_update()
        stats  = result.get("stats", {})
        if stats.get("count", 0) > 0:
            ok(f"가상매수 추적 완료 — {stats['count']}종목 | 평균 {stats['avg_return']:+.1f}%")
        else:
            ok("가상매수 가격 업데이트 완료 (관찰 종목 없음)")
    except Exception as e:
        warn(f"워치리스트 업데이트 실패: {e}")


# ── 지원 모듈: ETF 스크리너 ──────────────────────────────────────────────
def run_screener():
    banner("ETF 스크리너 v2 (etf_screener.py)")
    sys.path.insert(0, PIPELINE_DIR)
    try:
        from etf_screener import main as screener_main
        screener_main()
        ok("ETF 스크리너 완료")
    except Exception as e:
        err(f"ETF 스크리너 실패: {e}")
        raise


# ── 지원 모듈: 백테스트 엔진 ──────────────────────────────────────────────
def run_backtest(mock=False):
    banner("백테스트 엔진 (backtest.py)")
    sys.path.insert(0, PIPELINE_DIR)
    try:
        from backtest import run as bt_run
        result = bt_run(mock=mock, output_dir=DATA_DIR)
        ok("백테스트 완료")
        if result and "summary" in result:
            s = result["summary"]
            print(f"\n  연평균 수익률  : {s.get('cagr', '?')}")
            print(f"  최대 낙폭(MDD) : {s.get('mdd', '?')}")
            print(f"  샤프 비율      : {s.get('sharpe', '?')}")
    except Exception as e:
        err(f"백테스트 실패: {e}")
        raise


# ── 지원 모듈: 주간 리포트 ───────────────────────────────────────────────
def run_weekly(mock=False):
    banner("주간 리포트 (weekly_report.py)")
    sys.path.insert(0, PIPELINE_DIR)
    try:
        from weekly_report import run as wr_run
        wr_run(mock=mock, no_send=mock)
        ok("주간 리포트 완료")
    except Exception as e:
        err(f"주간 리포트 실패: {e}")
        raise


# ── 지원 모듈: 포트폴리오 시뮬레이터 ────────────────────────────────────
def run_simulate():
    banner("포트폴리오 시뮬레이터 (portfolio_simulator.py)")
    sys.path.insert(0, PIPELINE_DIR)
    try:
        from portfolio_simulator import main as sim_main
        sim_main()
        ok("시뮬레이션 완료")
    except Exception as e:
        err(f"포트폴리오 시뮬레이터 실패: {e}")
        raise


# ── 신규: VaR + 스트레스 테스트 ──────────────────────────────────────────
def run_var_stress():
    banner("Monte Carlo VaR · 스트레스 테스트 (portfolio_simulator.py)")
    sys.path.insert(0, PIPELINE_DIR)
    try:
        from portfolio_simulator import run_var_stress_pipeline, load_holdings
        holdings = load_holdings()
        result   = run_var_stress_pipeline(holdings, save_html=True)
        var_pct  = result["var"]["var_pct"]
        ok(f"VaR 5일 95%: {var_pct:.2f}%  |  리포트: {result['report']}")
        return result
    except Exception as e:
        err(f"VaR · 스트레스 테스트 실패: {e}")
        import traceback; traceback.print_exc()
        return None


# ── 신규: 위기 감지 모니터 (1회 실행) ────────────────────────────────────
def run_crisis_check(mock=False):
    banner("위기 감지 모니터 (crisis_monitor.py)")
    sys.path.insert(0, PIPELINE_DIR)
    try:
        from crisis_monitor import run_crisis_check as _run
        result = _run(mock=mock)
        if result.get("is_crisis"):
            warn(f"위기 감지! 리포트: {result.get('report_path', '')}")
        else:
            ok("위기 조건 미충족 — 정상")
        return result
    except Exception as e:
        err(f"위기 감지 실패: {e}")
        return None


# ── 신규: 방어자산 추천 ───────────────────────────────────────────────────
def run_defensive(mock=False, force=False):
    banner("방어자산 추천 (defensive_advisor.py)")
    sys.path.insert(0, PIPELINE_DIR)
    try:
        from defensive_advisor import run_defensive_advisor
        result = run_defensive_advisor(mock=mock, force=force)
        if result.get("triggered"):
            ok(f"방어자산 추천 완료: {result.get('report_path', '')}")
        else:
            ok("방어자산 편입 트리거 미발동")
        return result
    except Exception as e:
        err(f"방어자산 추천 실패: {e}")
        return None


# ── 지원 모듈: 일일 장 마감 리포트 ──────────────────────────────────────
def run_daily(mock=False, no_screener=False):
    banner("일일 포트폴리오 점검 (daily_report.py)")
    sys.path.insert(0, PIPELINE_DIR)
    try:
        from daily_report import main as dr_main
        # --no-screener 플래그 전달
        if no_screener and "--no-screener" not in sys.argv:
            sys.argv.append("--no-screener")
        dr_main()
        ok("일일 점검 리포트 완료")
    except Exception as e:
        err(f"일일 점검 리포트 실패: {e}")
        raise


# ── 메인 ─────────────────────────────────────────────────────────────────
def main():
    args = sys.argv[1:]
    mock      = "--mock"      in args
    only_l1   = "--layer1"   in args
    only_l3   = "--layer3"   in args
    no_notify = "--no-notify" in args

    # ── 지원 모듈 단독 실행 플래그 ──
    if "--screener" in args:
        run_screener()
        run_watchlist_update()
        return
    if "--watchlist" in args:
        sys.path.insert(0, PIPELINE_DIR)
        try:
            from watchlist_manager import WatchlistManager
            WatchlistManager().print_status()
        except Exception as e:
            err(f"워치리스트 로드 실패: {e}")
        return
    if "--paper-trading" in args:
        sys.path.insert(0, PIPELINE_DIR)
        try:
            from paper_trading import main as pt_main
            sys.argv = [sys.argv[0], "--report"]
            pt_main()
        except Exception as e:
            err(f"성과 추적 실패: {e}")
        return
    if "--backtest" in args:
        run_backtest(mock=mock)
        return
    if "--weekly" in args:
        run_weekly(mock=mock)
        # 주간 실행 시 VaR + 스트레스 테스트 자동 추가
        print("\n  [추가] 주간 VaR · 스트레스 테스트...")
        try:
            run_var_stress()
        except Exception as _e:
            warn(f"VaR·스트레스 테스트 건너뜀: {_e}")
        return
    if "--simulate" in args:
        run_simulate()
        return
    if "--var" in args or "--stress" in args:
        run_var_stress()
        return
    if "--crisis" in args:
        run_crisis_check(mock=mock)
        return
    if "--defensive" in args:
        run_defensive(mock=mock, force="--force" in args)
        return
    if "--daily" in args:
        run_daily(mock=mock, no_screener="--no-screener" in args)
        # --daily 후 위기 감지 + 방어자산 추천 자동 실행
        print("\n  [추가] 위기 감지 + 방어자산 점검...")
        try:
            run_crisis_check(mock=mock)
        except Exception as _e:
            warn(f"위기 감지 건너뜀: {_e}")
        try:
            run_defensive(mock=mock)
        except Exception as _e:
            warn(f"방어자산 추천 건너뜀: {_e}")
        return

    mode_label = "MOCK 모드" if mock else "LIVE 모드"

    banner(f"DC형 퇴직연금 ETF 투자 시스템  [{mode_label}]")
    print(f"  실행 시각: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    if mock:
        print(f"  ℹ️  Mock 모드: API 없이 구조 테스트")
    else:
        api_key = os.getenv("ANTHROPIC_API_KEY")
        if api_key:
            print(f"  ℹ️  Claude API 연결됨 — 실제 AI 분석 실행")
        else:
            print(f"  ℹ️  API 키 없음 — 에이전트 분석은 Mock으로 대체")
            print(f"      실제 AI 분석: export ANTHROPIC_API_KEY='sk-ant-...'")

    t_start = time.time()

    try:
        # ── 레이어 1만 ──
        if only_l1:
            run_layer1(mock=mock)
            ok("레이어 1 완료")
            return

        # ── 레이어 3만 (기존 JSON 재사용) ──
        if only_l3:
            summary   = load_json(latest_file("summary_*.json"))
            committee = load_json(latest_file("committee_*.json"))
            if not summary:
                err("summary JSON 없음. 먼저 전체 파이프라인을 실행하세요.")
                sys.exit(1)
            run_layer3(summary, committee, mock=mock)
            return

        # ── 전체 파이프라인 ──
        summary              = run_layer1(mock=mock)
        committee            = run_layer2(summary, mock=mock)
        quant                = run_layer3(summary, committee, mock=mock)
        _run_advisor()        # Phase 4: 리밸런싱 추천
        run_watchlist_update()  # 워치리스트 + 가상매수 가격 갱신
        report_path          = run_layer4(summary, committee, quant)
        snapshot, delta      = run_layer6(summary, committee, quant)

        if not no_notify:
            run_layer5(summary, committee, quant, mock=mock, delta=delta)
        else:
            print("\n  ℹ️  --no-notify: 알림 발송 건너뜀")

        total_elapsed = time.time() - t_start
        print_final_summary(summary, committee, quant, report_path, total_elapsed, DATA_DIR)

    except KeyboardInterrupt:
        print("\n\n  사용자 중단 (Ctrl+C)")
        sys.exit(0)
    except Exception as e:
        logger.error(f"파이프라인 오류: {e}", exc_info=True)
        err(f"파이프라인 오류: {e}")
        # 실패 시 Telegram 경보
        try:
            from health_check import send_alert
            send_alert(f"🚨 <b>파이프라인 실패</b>\n<i>{datetime.now().strftime('%Y-%m-%d %H:%M')}</i>\n\n{type(e).__name__}: {str(e)[:200]}")
        except Exception:
            pass
        sys.exit(1)


if __name__ == "__main__":
    main()
