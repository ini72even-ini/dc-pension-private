"""
가상매수 성과 추적기 (Paper Trading Tracker) v1.0
DC형 퇴직연금 ETF 투자 시스템

■ 역할
  - 워치리스트 등재 당일 KRX 종가로 가상 매수 기록 (100단위)
  - 매주 현재가 조회 → 가상 수익률 업데이트
  - 벤치마크 비교: KODEX 200 (069500), TIGER S&P500 (360750)
  - 스코어 예측력 검증: 등재 당시 점수 vs 실현 수익률 상관

■ 실행
  python paper_trading.py            # 전체 업데이트 (워치리스트 가격 + 벤치마크)
  python paper_trading.py --report   # 성과 리포트 HTML 생성 + 열기
  python paper_trading.py --summary  # 터미널 요약 출력
"""

import json
import os
import sys
from datetime import date, datetime, timedelta

PIPELINE_DIR    = os.path.dirname(os.path.abspath(__file__))
DATA_DIR        = os.path.join(PIPELINE_DIR, "..", "data")
WATCHLIST_PATH  = os.path.join(DATA_DIR, "watchlist.json")
BENCHMARK_PATH  = os.path.join(DATA_DIR, "paper_trading_benchmark.json")

os.makedirs(DATA_DIR, exist_ok=True)

# 벤치마크 구성 (블렌디드: 국내 50% + 글로벌 50%)
BENCHMARKS = {
    "069500": {"name": "KODEX 200",       "weight": 0.5},
    "360750": {"name": "TIGER 미국S&P500", "weight": 0.5},
}

try:
    from pykrx import stock as krx_stock
    PYKRX_OK = True
except ImportError:
    PYKRX_OK = False


def _today_str() -> str:
    return date.today().isoformat()


def _get_krx_price(ticker: str) -> float | None:
    """KRX 최근 거래일 종가 조회. 실패 시 None 반환."""
    if not PYKRX_OK:
        return None
    today = date.today()
    for delta in range(5):
        d = (today - timedelta(days=delta)).strftime("%Y%m%d")
        try:
            df = krx_stock.get_market_ohlcv(d, d, ticker)
            if df is not None and not df.empty:
                close = float(df.iloc[0]["종가"])
                if close > 0:
                    return close
        except Exception:
            continue
    return None


def _get_krx_price_on(ticker: str, date_str: str) -> float | None:
    """특정 날짜(YYYYMMDD 또는 YYYY-MM-DD) 종가 조회."""
    if not PYKRX_OK:
        return None
    d = date_str.replace("-", "")
    # 해당일 포함 이후 3영업일 내 첫 거래일 시도
    base = datetime.strptime(d, "%Y%m%d").date()
    for delta in range(5):
        target = (base + timedelta(days=delta)).strftime("%Y%m%d")
        try:
            df = krx_stock.get_market_ohlcv(target, target, ticker)
            if df is not None and not df.empty:
                close = float(df.iloc[0]["종가"])
                if close > 0:
                    return close
        except Exception:
            continue
    return None


# ══════════════════════════════════════════════════════════════════════════════
# 벤치마크 관리
# ══════════════════════════════════════════════════════════════════════════════

def _load_benchmark() -> dict:
    if os.path.exists(BENCHMARK_PATH):
        with open(BENCHMARK_PATH, encoding="utf-8") as f:
            return json.load(f)
    return {"price_history": {t: [] for t in BENCHMARKS}}


def _save_benchmark(data: dict):
    with open(BENCHMARK_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def update_benchmark_prices():
    """오늘 벤치마크 종가 기록."""
    bm = _load_benchmark()
    today = _today_str()
    for ticker in BENCHMARKS:
        price = _get_krx_price(ticker)
        if price:
            hist = bm["price_history"].setdefault(ticker, [])
            # 중복 날짜 방지
            if not hist or hist[-1]["date"] != today:
                hist.append({"date": today, "price": price})
    _save_benchmark(bm)
    return bm


def get_benchmark_return_since(start_date: str) -> float | None:
    """
    start_date 이후 블렌디드 벤치마크 수익률 (%) 반환.
    블렌디드 = KODEX 200 50% + TIGER S&P500 50%
    """
    bm = _load_benchmark()
    returns = []
    for ticker, meta in BENCHMARKS.items():
        hist = bm["price_history"].get(ticker, [])
        # start_date 이후 첫 기록 찾기
        start_entry = next((h for h in hist if h["date"] >= start_date), None)
        if not start_entry or not hist:
            continue
        latest = hist[-1]
        if latest["price"] > 0 and start_entry["price"] > 0:
            ret = (latest["price"] - start_entry["price"]) / start_entry["price"] * 100
            returns.append(ret * meta["weight"])
    if not returns:
        return None
    return round(sum(returns), 2)


# ══════════════════════════════════════════════════════════════════════════════
# 워치리스트 가격 업데이트
# ══════════════════════════════════════════════════════════════════════════════

def update_watchlist_prices():
    """
    워치리스트의 모든 활성 항목 가격 업데이트.
    - entry_price가 없으면 오늘 종가로 설정 (최초 등재)
    - price_history에 오늘 종가 추가
    - virtual_return_pct 재계산
    """
    if not os.path.exists(WATCHLIST_PATH):
        print("  워치리스트 없음. etf_screener.py 먼저 실행하세요.")
        return {}

    with open(WATCHLIST_PATH, encoding="utf-8") as f:
        wl = json.load(f)

    today   = _today_str()
    updated = {}

    for item in wl.get("items", []):
        if item.get("status") != "watching":
            continue
        ticker = item["ticker"]
        price  = _get_krx_price(ticker)
        if price is None:
            print(f"  ⚠️  {item['name']} ({ticker}): 가격 조회 실패")
            continue

        # 최초 등재가 설정
        if not item.get("entry_price"):
            # 등재일 종가 시도
            entry_date = item.get("entry_date", today)
            ep = _get_krx_price_on(ticker, entry_date)
            item["entry_price"] = ep if ep else price
            item["price_history"] = [{"date": entry_date, "price": item["entry_price"]}]
            print(f"  📌 {item['name']}: 등재가 {item['entry_price']:,}원 설정")

        # 오늘 가격 추가 (중복 방지)
        hist = item.setdefault("price_history", [])
        if not hist or hist[-1]["date"] != today:
            hist.append({"date": today, "price": price})

        # 가상 수익률 계산
        if item["entry_price"] and item["entry_price"] > 0:
            ret = (price - item["entry_price"]) / item["entry_price"] * 100
            item["virtual_return_pct"] = round(ret, 2)

        updated[ticker] = {"name": item["name"], "price": price,
                           "return_pct": item.get("virtual_return_pct")}

    wl["_meta"]["last_updated"] = today
    with open(WATCHLIST_PATH, "w", encoding="utf-8") as f:
        json.dump(wl, f, ensure_ascii=False, indent=2)

    return updated


# ══════════════════════════════════════════════════════════════════════════════
# 성과 분석
# ══════════════════════════════════════════════════════════════════════════════

def calc_performance_stats(items: list) -> dict:
    """
    워치리스트 전체 성과 통계 계산.
    - 평균 가상 수익률
    - 스코어 vs 수익률 상관 (간이)
    - 벤치마크 초과 수익률
    - 성과 등급 분포
    """
    perf_items = [i for i in items if i.get("virtual_return_pct") is not None]
    if not perf_items:
        return {"count": 0}

    returns = [i["virtual_return_pct"] for i in perf_items]
    scores  = [i.get("entry_score", i.get("latest_score", 50)) for i in perf_items]

    avg_ret = sum(returns) / len(returns)

    # 간이 상관계수 (Pearson)
    n = len(returns)
    corr = None
    if n >= 3:
        mean_r = avg_ret
        mean_s = sum(scores) / n
        num    = sum((s - mean_s) * (r - mean_r) for s, r in zip(scores, returns))
        den_s  = (sum((s - mean_s) ** 2 for s in scores)) ** 0.5
        den_r  = (sum((r - mean_r) ** 2 for r in returns)) ** 0.5
        corr   = round(num / (den_s * den_r), 3) if den_s * den_r > 0 else None

    # 성과 등급 (벤치마크 초과 기준)
    grade_counts = {"A": 0, "B": 0, "C": 0, "D": 0}
    for item in perf_items:
        bm_ret = get_benchmark_return_since(item.get("entry_date", _today_str()))
        if bm_ret is None:
            bm_ret = 0.0
        excess = item["virtual_return_pct"] - bm_ret
        if excess >= 5:
            grade_counts["A"] += 1
        elif excess >= 0:
            grade_counts["B"] += 1
        elif excess >= -5:
            grade_counts["C"] += 1
        else:
            grade_counts["D"] += 1

    positive = sum(1 for r in returns if r > 0)

    return {
        "count":        len(perf_items),
        "avg_return":   round(avg_ret, 2),
        "max_return":   round(max(returns), 2),
        "min_return":   round(min(returns), 2),
        "positive_pct": round(positive / len(returns) * 100, 1),
        "score_return_corr": corr,
        "grade_counts": grade_counts,
    }


# ══════════════════════════════════════════════════════════════════════════════
# 성과 검증 HTML
# ══════════════════════════════════════════════════════════════════════════════

def _grade_badges(grade: dict) -> str:
    """성과 등급 배지 HTML 생성 (중첩 f-string 회피)."""
    grade_cfg = {
        "A": ("14322a", "86efac"),
        "B": ("1e3a5f", "93c5fd"),
        "C": ("2d1b69", "c4b5fd"),
        "D": ("3b0f0f", "fca5a5"),
    }
    parts = []
    for g, cnt in grade.items():
        bg, fg = grade_cfg.get(g, ("1f2937", "9ca3af"))
        parts.append(
            f'<span style="background:#{bg};color:#{fg};padding:4px 12px;'
            f'border-radius:6px;font-size:0.82em;font-weight:700">{g} {cnt}개</span>'
        )
    return "".join(parts)


def build_performance_html(items: list, stats: dict) -> str:
    if not items:
        return "<div style='color:#64748b;font-size:0.85em;padding:20px'>데이터 부족 (4주 이상 필요)</div>"

    rows = ""
    for item in sorted(items, key=lambda x: -(x.get("virtual_return_pct") or -999)):
        ret   = item.get("virtual_return_pct")
        score = item.get("entry_score", item.get("latest_score", 0))
        bm    = get_benchmark_return_since(item.get("entry_date", _today_str()))
        excess = round(ret - (bm or 0), 2) if ret is not None else None

        from datetime import datetime as dt
        try:
            weeks = (dt.today() - dt.strptime(item["entry_date"], "%Y-%m-%d")).days / 7
            weeks_str = f"{weeks:.1f}주"
        except Exception:
            weeks_str = "-"

        ret_col    = "#16a34a" if (ret or 0) >= 0  else "#dc2626"
        excess_col = "#16a34a" if (excess or 0) >= 0 else "#dc2626"
        tier_colors = {"국내주식": "#1e3a5f", "해외지수": "#14322a", "해외테마": "#2d1b69"}
        tier_bg    = tier_colors.get(item.get("tier", ""), "#1f2937")

        rows += f"""<tr>
          <td style="padding:9px 12px">
            <div style="font-weight:600;color:#e2e8f0;font-size:0.87em">{item['name']}</div>
            <div style="font-size:0.73em;color:#475569">{item['ticker']} | 등재 {item.get('entry_date','')}</div>
          </td>
          <td style="padding:9px 12px;text-align:center">
            <span style="background:{tier_bg};color:#93c5fd;padding:2px 7px;border-radius:6px;font-size:0.78em">{item.get('tier','')}</span>
          </td>
          <td style="padding:9px 12px;text-align:center;color:#94a3b8">{score:.1f}pt</td>
          <td style="padding:9px 12px;text-align:center;font-weight:700;color:{ret_col}">
            {f'{ret:+.1f}%' if ret is not None else '—'}
          </td>
          <td style="padding:9px 12px;text-align:center;color:#64748b">
            {f'{bm:+.1f}%' if bm is not None else '—'}
          </td>
          <td style="padding:9px 12px;text-align:center;font-weight:700;color:{excess_col}">
            {f'{excess:+.1f}%' if excess is not None else '—'}
          </td>
          <td style="padding:9px 12px;text-align:center;color:#64748b">{weeks_str}</td>
          <td style="padding:9px 12px;text-align:center">
            <span style="color:{'#16a34a' if item.get('status')=='watching' else '#64748b'};font-size:0.82em">
              {'관찰중' if item.get('status')=='watching' else item.get('status','')}
            </span>
          </td>
        </tr>"""

    corr_str = f"{stats['score_return_corr']:.3f}" if stats.get("score_return_corr") is not None else "—"
    grade = stats.get("grade_counts", {})

    return f"""
    <div style="display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin-bottom:20px">
      <div style="background:#14322a;border-radius:10px;padding:14px;border:1px solid #16a34a;text-align:center">
        <div style="font-size:0.75em;color:#6ee7b7">평균 가상 수익률</div>
        <div style="font-size:1.4em;font-weight:800;color:{'#86efac' if stats['avg_return']>=0 else '#fca5a5'}">
          {stats['avg_return']:+.1f}%
        </div>
      </div>
      <div style="background:#1e293b;border-radius:10px;padding:14px;border:1px solid #334155;text-align:center">
        <div style="font-size:0.75em;color:#94a3b8">수익률 양수 비율</div>
        <div style="font-size:1.4em;font-weight:800;color:#f1f5f9">{stats['positive_pct']:.0f}%</div>
      </div>
      <div style="background:#1e293b;border-radius:10px;padding:14px;border:1px solid #334155;text-align:center">
        <div style="font-size:0.75em;color:#94a3b8">스코어↔수익률 상관</div>
        <div style="font-size:1.4em;font-weight:800;color:#f1f5f9">{corr_str}</div>
      </div>
      <div style="background:#1e293b;border-radius:10px;padding:14px;border:1px solid #334155;text-align:center">
        <div style="font-size:0.75em;color:#94a3b8">관찰 종목수</div>
        <div style="font-size:1.4em;font-weight:800;color:#f1f5f9">{stats['count']}</div>
      </div>
    </div>

    <div style="display:flex;gap:8px;margin-bottom:16px">
      <div style="font-size:0.8em;color:#64748b;margin-right:4px;display:flex;align-items:center">벤치마크 초과성과 등급:</div>
      {_grade_badges(grade)}
    </div>

    <table style="width:100%;border-collapse:collapse">
      <thead><tr style="background:#0f172a">
        <th style="padding:8px 12px;font-size:0.78em;color:#475569;text-align:left">ETF</th>
        <th style="padding:8px 12px;font-size:0.78em;color:#475569;text-align:center">분류</th>
        <th style="padding:8px 12px;font-size:0.78em;color:#475569;text-align:center">등재점수</th>
        <th style="padding:8px 12px;font-size:0.78em;color:#475569;text-align:center">가상수익률</th>
        <th style="padding:8px 12px;font-size:0.78em;color:#475569;text-align:center">벤치마크</th>
        <th style="padding:8px 12px;font-size:0.78em;color:#475569;text-align:center">초과수익</th>
        <th style="padding:8px 12px;font-size:0.78em;color:#475569;text-align:center">관찰기간</th>
        <th style="padding:8px 12px;font-size:0.78em;color:#475569;text-align:center">상태</th>
      </tr></thead>
      <tbody>{rows}</tbody>
    </table>"""


# ══════════════════════════════════════════════════════════════════════════════
# 성과 리포트 독립 HTML
# ══════════════════════════════════════════════════════════════════════════════

def build_full_report_html(items: list, stats: dict, date_str: str) -> str:
    body = build_performance_html(items, stats)
    note = "" if stats.get("count", 0) >= 3 else """
    <div style="background:#2d2200;border:1px solid #ca8a04;border-radius:8px;padding:12px 16px;
                margin-bottom:16px;font-size:0.82em;color:#fde047">
      ⚠️ 데이터가 충분하지 않습니다. 4주 이상 관찰 후 통계의 신뢰도가 높아집니다.
    </div>"""
    return f"""<!DOCTYPE html>
<html lang="ko"><head>
  <meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
  <title>가상매수 성과 검증 — {date_str}</title>
  <style>
    * {{ box-sizing:border-box; margin:0; padding:0; }}
    body {{ font-family:-apple-system,'Malgun Gothic',sans-serif; background:#0f1117; color:#e2e8f0; padding:20px; font-size:14px; }}
  </style>
</head><body>
  <div style="max-width:1100px;margin:0 auto">
    <div style="background:linear-gradient(135deg,#1e3a5f,#7c3aed);color:white;border-radius:16px;padding:22px 26px;margin-bottom:20px">
      <h1 style="font-size:1.2em;font-weight:800;margin-bottom:4px">📊 가상매수 성과 검증</h1>
      <div style="font-size:0.82em;opacity:.7">{date_str} | 워치리스트 스코어링 시스템 예측력 검증</div>
    </div>
    <div style="background:#161b2e;border-radius:14px;padding:20px;border:1px solid #1e293b">
      {note}
      {body}
    </div>
    <div style="text-align:center;color:#334155;font-size:0.75em;padding:12px 0">
      가상 수익률 = 등재 당일 KRX 종가 기준 | 벤치마크 = KODEX200 50% + TIGER S&P500 50%
    </div>
  </div>
</body></html>"""


# ══════════════════════════════════════════════════════════════════════════════
# 메인
# ══════════════════════════════════════════════════════════════════════════════

def run_update() -> dict:
    """가격 업데이트 + 성과 계산. 성과 딕셔너리 반환."""
    print("  💹 벤치마크 가격 업데이트...")
    update_benchmark_prices()

    print("  📈 워치리스트 가격 업데이트...")
    updated = update_watchlist_prices()
    for ticker, info in updated.items():
        ret_str = (f"  {info['return_pct']:+.1f}%"
                   if info.get("return_pct") is not None else "")
        print(f"    {info['name']}: {info['price']:,}원{ret_str}")

    # 성과 통계
    if os.path.exists(WATCHLIST_PATH):
        with open(WATCHLIST_PATH, encoding="utf-8") as f:
            wl = json.load(f)
        all_items = wl.get("items", [])
        perf_items = [i for i in all_items if i.get("virtual_return_pct") is not None]
        stats = calc_performance_stats(all_items)
        return {"items": all_items, "perf_items": perf_items, "stats": stats}
    return {"items": [], "perf_items": [], "stats": {"count": 0}}


def main():
    import subprocess
    args      = sys.argv[1:]
    gen_report = "--report"  in args
    summary    = "--summary" in args

    date_str = date.today().isoformat()
    print(f"\n{'='*60}")
    print(f"  가상매수 성과 추적기  [{date_str}]")
    print(f"{'='*60}\n")

    result = run_update()
    stats  = result["stats"]

    if stats.get("count", 0) > 0:
        print(f"\n  📊 성과 요약:")
        print(f"     관찰 종목: {stats['count']}개")
        print(f"     평균 가상수익: {stats['avg_return']:+.1f}%")
        print(f"     양수 비율: {stats['positive_pct']:.0f}%")
        if stats.get("score_return_corr") is not None:
            print(f"     스코어↔수익률 상관: {stats['score_return_corr']:.3f}")
    else:
        print("  ℹ️  성과 데이터 없음 (워치리스트 등재 후 가격 기록 필요)")

    if gen_report:
        html_path = os.path.join(DATA_DIR, f"paper_trading_{date_str}.html")
        html = build_full_report_html(result["items"], stats, date_str)
        with open(html_path, "w", encoding="utf-8") as f:
            f.write(html)
        print(f"\n  📄 리포트: {html_path}")
        subprocess.Popen(["open", html_path])


if __name__ == "__main__":
    main()
