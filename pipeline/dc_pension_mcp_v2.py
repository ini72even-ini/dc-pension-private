#!/usr/bin/env python3
"""
dc_pension_mcp_v2.py
====================
DC형 퇴직연금 종합 MCP 서버 v2.
코워크 대화창에서 Claude가 자동으로 호출 — 터미널 수동 실행 불필요.

설치:
    pip install mcp pykrx yfinance

Claude 플러그인에서 자동 실행됨 (.mcp.json 참조).

제공 도구:
  get_market_snapshot   — 실시간 시장 데이터 (수집 → 검증 → 반환)
  get_portfolio_status  — 보유 종목 현황 + 점수 + 신호
  run_daily_report      — daily_report.py 실행 + 결과 요약
  get_watchlist_top     — 워치리스트 상위 후보 조회
"""

import json
import os
import sys
import subprocess
from datetime import date, timedelta

PIPELINE_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_DIR  = os.path.dirname(PIPELINE_DIR)
DATA_DIR     = os.path.join(PROJECT_DIR, "data")

sys.path.insert(0, PIPELINE_DIR)

from mcp.server.fastmcp import FastMCP

mcp = FastMCP("dc-pension-v2")


# ── 공통 헬퍼 ────────────────────────────────────────────────────────────

def _load_json(path: str) -> dict | None:
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return None
    return None


def _is_fresh(json_data: dict, max_age_hours: int = 6) -> bool:
    """수집 시각이 max_age_hours 이내인지 확인."""
    meta = json_data.get("_meta", {})
    collected = meta.get("collected_at", "")
    if not collected:
        return False
    today = date.today().isoformat()
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    # 당일 또는 전일(장 마감 후 저장된 데이터) 허용
    return collected in (today, yesterday)


def _run_collection() -> dict:
    """market_data_collector → data_validator 순서로 실행 후 검증 결과 반환."""
    from market_data_collector import collect_all
    from data_validator import validate
    snapshot = collect_all()
    return validate(snapshot)


def _get_validated_data(force_refresh: bool = False) -> dict:
    """
    validated_market_data.json 로드 또는 신규 수집.
    force_refresh=True 이거나 기존 데이터가 없거나 stale이면 재수집.
    """
    validated_path = os.path.join(DATA_DIR, "validated_market_data.json")
    existing = _load_json(validated_path)
    if not force_refresh and existing and _is_fresh(existing.get("data", {})):
        return existing
    return _run_collection()


# ── Tool 1: get_market_snapshot ──────────────────────────────────────────

@mcp.tool()
def get_market_snapshot(force_refresh: bool = False) -> str:
    """
    현재 시장 상황을 실시간으로 조회한다.
    KOSPI, KOSDAQ, 미국 주요 지수, 환율, 원자재, 거시 지표를 포함한다.
    장 중 또는 장 마감 직후 최신 데이터가 필요할 때 사용한다.

    Args:
        force_refresh: True면 캐시 무시하고 즉시 재수집 (기본: False — 당일 데이터 있으면 재사용)

    Returns:
        JSON 형태의 시장 스냅샷 요약 문자열
    """
    try:
        validated = _get_validated_data(force_refresh)
        data = validated.get("data", {})
        errors = validated.get("errors", [])
        warnings = validated.get("warnings", [])

        domestic = data.get("domestic_indices", {})
        us = data.get("us_indices", {})
        usdkrw = data.get("usdkrw")
        macro = data.get("macro", {})
        commodities = data.get("commodities", {})

        def _fmt_idx(info):
            if not info:
                return "—"
            price = info.get("price")
            chg = info.get("change")
            chg_pct = info.get("change_pct")
            s = f"{price:,.2f}" if price else "—"
            if chg is not None and chg_pct is not None:
                arrow = "▲" if chg >= 0 else "▼"
                s += f" {arrow}{abs(chg):,.2f} ({chg_pct:+.2f}%)"
            return s

        summary = {
            "수집일": data.get("_meta", {}).get("collected_at", "—"),
            "수집성공률": f"{data.get('_meta', {}).get('success_rate', 0):.1f}%",
            "검증상태": "✅ 정상" if validated.get("valid") else f"❌ 오류 {len(errors)}건",
            "국내지수": {
                "KOSPI":  _fmt_idx(domestic.get("KOSPI")),
                "KOSDAQ": _fmt_idx(domestic.get("KOSDAQ")),
                "KRX100": _fmt_idx(domestic.get("KRX100")),
            },
            "미국지수": {
                "S&P500": _fmt_idx(us.get("SP500")),
                "NASDAQ": _fmt_idx(us.get("NASDAQ")),
                "DOW":    _fmt_idx(us.get("DOW")),
                "VIX":    _fmt_idx(us.get("VIX")),
            },
            "환율": f"{usdkrw['price']:,.2f}원" if usdkrw else "—",
            "거시지표": {
                "한국기준금리": f"{macro['KR_BASE_RATE']['value']}%" if macro.get("KR_BASE_RATE") else "—",
                "미국10년물": f"{macro['US_10Y_YIELD']['value']}%" if macro.get("US_10Y_YIELD") else "—",
                "미국기준금리": f"{macro['US_FED_FUNDS']['value']}%" if macro.get("US_FED_FUNDS") else "—",
            },
            "원자재": {
                "WTI유가": f"${commodities['OIL_WTI']['price']:,.2f}" if commodities.get("OIL_WTI") else "—",
                "금": f"${commodities['GOLD']['price']:,.2f}" if commodities.get("GOLD") else "—",
            },
        }

        if errors:
            summary["검증_오류상세"] = [f"[{e['type']}] {e.get('label', e.get('path'))}" for e in errors]
        if warnings:
            summary["급변_경보"] = [f"{w['label']}: {w.get('change_pct', 0):+.1f}%" for w in warnings]

        return json.dumps(summary, ensure_ascii=False, indent=2)

    except Exception as e:
        return json.dumps({"error": f"시장 데이터 수집 실패: {str(e)}"}, ensure_ascii=False)


# ── Tool 2: get_portfolio_status ─────────────────────────────────────────

@mcp.tool()
def get_portfolio_status(include_prices: bool = True) -> str:
    """
    DC형 퇴직연금 보유 종목 현황, 5팩터 점수, 매매 신호를 반환한다.
    포트폴리오 전략 질문, 리밸런싱 검토, 종목 점수 확인 시 사용한다.

    Args:
        include_prices: True면 최신 종가도 포함 (pykrx 조회)

    Returns:
        JSON 형태의 포트폴리오 현황 문자열
    """
    try:
        holdings_cfg = _load_json(os.path.join(DATA_DIR, "holdings_config.json"))
        tracker      = _load_json(os.path.join(DATA_DIR, "portfolio_tracker.json"))

        if not holdings_cfg:
            return json.dumps({"error": "holdings_config.json 없음"}, ensure_ascii=False)

        total_value = holdings_cfg.get("_total_value", 0)
        holdings    = holdings_cfg.get("holdings", [])

        # 최신 종가 조회
        prices = {}
        if include_prices:
            try:
                from pykrx import stock as krx_stock
                risk_tickers = [h["ticker"] for h in holdings
                                if h.get("class") == "risk" and h.get("qty")]
                for ticker in risk_tickers:
                    for delta in range(5):
                        d = (date.today() - timedelta(days=delta)).strftime("%Y%m%d")
                        try:
                            df = krx_stock.get_market_ohlcv(d, d, ticker)
                            if df is not None and not df.empty:
                                close = int(df.iloc[0]["종가"])
                                if close > 0:
                                    prices[ticker] = close
                                    break
                        except Exception:
                            continue
            except ImportError:
                pass

        # 점수·신호 매핑
        score_map = {}
        signal_map = {}
        if tracker:
            for ticker, info in tracker.get("holdings", {}).items():
                hist = info.get("score_history", [])
                if hist:
                    score_map[ticker] = hist[-1].get("score")
                signal_map[ticker] = info.get("signal", "—")

        # 포트폴리오 요약 빌드
        risk_value = sum(h.get("value", 0) for h in holdings if h.get("class") == "risk")
        safe_value = sum(h.get("value", 0) for h in holdings if h.get("class") == "safe")
        risk_pct = risk_value / total_value * 100 if total_value else 0

        result = {
            "기준일": holdings_cfg.get("_updated", "—"),
            "총평가액": f"₩{total_value:,}",
            "위험자산": f"₩{risk_value:,} ({risk_pct:.1f}%)",
            "안전자산": f"₩{safe_value:,} ({100-risk_pct:.1f}%)",
            "보유종목": []
        }

        signal_icon = {"HOLD": "🟢", "MONITOR": "🟡", "SELL_WATCH": "🔴"}

        for h in holdings:
            ticker = h["ticker"]
            if ticker.startswith("CASH"):
                result["보유종목"].append({
                    "종목": h["name"],
                    "유형": "현금",
                    "평가액": f"₩{h['value']:,}",
                })
                continue

            score = score_map.get(ticker)
            signal = signal_map.get(ticker, "—")
            current_price = prices.get(ticker)
            qty = h.get("qty")

            # 실시간 평가액 계산
            if current_price and qty:
                current_value = current_price * qty
                profit = current_value - h.get("cost", 0)
                profit_pct = profit / h["cost"] * 100 if h.get("cost") else 0
            else:
                current_value = h.get("value")
                profit = h.get("profit")
                profit_pct = profit / h["cost"] * 100 if h.get("cost") and profit else None

            item = {
                "종목": h["name"],
                "코드": ticker,
                "유형": h.get("class", "—"),
                "보유수량": f"{qty:,}주" if qty else "—",
                "평균단가": f"₩{h['avg_price']:,}" if h.get("avg_price") else "—",
            }
            if current_price:
                item["현재가"] = f"₩{current_price:,}"
            item["평가액"] = f"₩{current_value:,}" if current_value else "—"
            if profit is not None:
                sign = "+" if profit >= 0 else ""
                item["평가손익"] = f"{sign}₩{profit:,}"
            if profit_pct is not None:
                item["수익률"] = f"{profit_pct:+.1f}%"
            if score is not None:
                item["5팩터점수"] = f"{score:.1f}점"
            item["신호"] = f"{signal_icon.get(signal, '⚪')} {signal}"

            result["보유종목"].append(item)

        return json.dumps(result, ensure_ascii=False, indent=2)

    except Exception as e:
        return json.dumps({"error": f"포트폴리오 조회 실패: {str(e)}"}, ensure_ascii=False)


# ── Tool 3: run_daily_report ─────────────────────────────────────────────

@mcp.tool()
def run_daily_report(notify: bool = False) -> str:
    """
    장 마감 후 daily_report.py를 실행하여 5팩터 스코어링 및 HTML 리포트를 생성한다.
    생성 후 요약 결과를 반환한다.

    Args:
        notify: True면 Gmail + Telegram으로 알림 발송 (기본: False)

    Returns:
        리포트 생성 결과 요약 JSON 문자열
    """
    try:
        cmd = [sys.executable, os.path.join(PIPELINE_DIR, "daily_report.py")]
        if notify:
            cmd.append("--notify")

        result = subprocess.run(
            cmd,
            capture_output=True, text=True,
            timeout=300,  # 5분 타임아웃
            cwd=PROJECT_DIR,
            env={**os.environ,
                 "FRED_API_KEY": "f2ddc539c51d5d7fc926c54854a56838",
                 "ECOS_API_KEY": "74Q40RBM07OD1GTLW8QV",
                 "NAVER_CLIENT_ID": "J6IKhTWTSDaheJlB3gN1",
                 "NAVER_CLIENT_SECRET": "QEp03d0JdZ"}
        )

        # 가장 최근 생성된 리포트 파일 찾기
        report_dir = os.path.join(DATA_DIR, "daily_reports")
        latest_report = None
        if os.path.exists(report_dir):
            reports = sorted([f for f in os.listdir(report_dir) if f.endswith(".html")])
            if reports:
                latest_report = reports[-1]

        # portfolio_tracker.json에서 최신 점수 읽기
        tracker = _load_json(os.path.join(DATA_DIR, "portfolio_tracker.json"))
        scores = {}
        if tracker:
            for ticker, info in tracker.get("holdings", {}).items():
                hist = info.get("score_history", [])
                if hist:
                    scores[ticker] = {
                        "score": hist[-1].get("score"),
                        "signal": info.get("signal"),
                    }

        status = "✅ 성공" if result.returncode == 0 else f"❌ 실패 (exit {result.returncode})"
        output = {
            "상태": status,
            "리포트파일": latest_report or "—",
            "리포트경로": os.path.join(report_dir, latest_report) if latest_report else "—",
            "종목별점수": scores,
        }
        if result.returncode != 0 and result.stderr:
            output["에러"] = result.stderr[-500:]  # 마지막 500자

        return json.dumps(output, ensure_ascii=False, indent=2)

    except subprocess.TimeoutExpired:
        return json.dumps({"error": "리포트 생성 타임아웃 (5분 초과)"}, ensure_ascii=False)
    except Exception as e:
        return json.dumps({"error": f"리포트 실행 실패: {str(e)}"}, ensure_ascii=False)


# ── Tool 4: get_watchlist_top ────────────────────────────────────────────

@mcp.tool()
def get_watchlist_top(top_n: int = 5) -> str:
    """
    워치리스트 ETF 중 매수 후보 상위 종목을 반환한다.
    신규 편입 검토, 리밸런싱 후보 선별 시 사용한다.

    Args:
        top_n: 반환할 상위 종목 수 (기본: 5)

    Returns:
        JSON 형태의 워치리스트 상위 후보 문자열
    """
    try:
        watchlist_path = os.path.join(DATA_DIR, "watchlist.json")
        tracker_path   = os.path.join(DATA_DIR, "portfolio_tracker.json")

        watchlist = _load_json(watchlist_path)
        tracker   = _load_json(tracker_path)

        if not watchlist:
            return json.dumps({
                "안내": "워치리스트(data/watchlist.json)가 없습니다.",
                "추천": "보유 중인 SELL_WATCH 종목 교체 후보를 검토하려면 get_portfolio_status를 사용하세요."
            }, ensure_ascii=False)

        candidates = watchlist.get("candidates", [])

        # 점수순 정렬
        scored = []
        for item in candidates:
            ticker = item.get("ticker", "")
            score = None
            if tracker and ticker in tracker.get("holdings", {}):
                hist = tracker["holdings"][ticker].get("score_history", [])
                if hist:
                    score = hist[-1].get("score")
            scored.append({**item, "score": score})

        # score 있는 것 우선 정렬
        scored.sort(key=lambda x: (x["score"] is None, -(x.get("score") or 0)))
        top = scored[:top_n]

        result = {
            "워치리스트_상위후보": top,
            "기준일": date.today().isoformat(),
            "안내": "score=None인 종목은 아직 5팩터 분석이 수행되지 않은 종목입니다.",
        }
        return json.dumps(result, ensure_ascii=False, indent=2)

    except Exception as e:
        return json.dumps({"error": f"워치리스트 조회 실패: {str(e)}"}, ensure_ascii=False)


# ── Tool 5: collect_and_validate (내부용 유틸) ──────────────────────────

@mcp.tool()
def collect_and_validate(force: bool = True) -> str:
    """
    시장 데이터를 즉시 수집하고 검증한다.
    보고서 작성 전 또는 데이터 의심 시 수동으로 호출한다.

    Args:
        force: True면 기존 캐시 무시하고 완전 재수집 (기본: True)

    Returns:
        수집·검증 결과 요약
    """
    try:
        validated = _run_collection()
        summary = {
            "수집일": validated.get("data", {}).get("_meta", {}).get("collected_at", "—"),
            "수집성공률": f"{validated.get('data', {}).get('_meta', {}).get('success_rate', 0):.1f}%",
            "검증결과": "✅ 통과" if validated.get("valid") else f"❌ 오류 {len(validated.get('errors', []))}건",
            "오류목록": [f"[{e['type']}] {e.get('label', e.get('path'))}" for e in validated.get("errors", [])],
            "경보목록": [f"{w['label']}: {w.get('change_pct', 0):+.1f}%" for w in validated.get("warnings", [])],
        }
        return json.dumps(summary, ensure_ascii=False, indent=2)
    except Exception as e:
        return json.dumps({"error": str(e)}, ensure_ascii=False)


# ── 서버 실행 ─────────────────────────────────────────────────────────────

if __name__ == "__main__":
    mcp.run()
