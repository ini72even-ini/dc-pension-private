"""
ETF 구성종목 갱신 스크립트 — 갱신 주기 분리 v2.0
DC형 퇴직연금 ETF 투자 시스템

[갱신 주기 분리]
  주 1회 갱신: PLUS HBM(442580), KODEX 로봇액티브(489250)
    → 액티브 펀드 또는 고변동성 테마 ETF — 구성종목 교체 빠름
  월 1회 갱신: 나머지 ETF (패시브 지수 추종 중심)
    → 구성종목 안정적, 월 1회로 충분

[데이터 소스 전략 — 하이브리드]
  한국 상장 종목 위주 ETF  → pykrx (KRX 공식 API)
  미국/글로벌 종목 위주 ETF → yfinance (Yahoo Finance, 미국 ETF 프록시)
  폴백 1: 네이버 모바일 JSON API
  폴백 2: 네이버금융 AJAX
  폴백 3: 네이버금융 HTML

yfinance 프록시 매핑 (YFINANCE_PROXY_MAP):
  442580 PLUS 글로벌HBM반도체 → SMH  (VanEck Semiconductor ETF)
  360750 TIGER 미국S&P500     → SPY  (SPDR S&P500 ETF Trust)
  485540 KODEX 미국AI테크TOP10 → SOXX (iShares Semiconductor ETF, 또는 QQQ 참고)

실행 방법:
  python update_etf_constituents.py          # 갱신 주기 기반 스마트 업데이트
  python update_etf_constituents.py --force  # 갱신 주기 무시, 전체 강제 갱신
  python update_etf_constituents.py --show   # 현재 데이터만 출력

설치 필요:
  pip install pykrx yfinance requests beautifulsoup4
"""

import json
import os
import sys
from datetime import datetime, timedelta, date as date_cls

PIPELINE_DIR      = os.path.dirname(os.path.abspath(__file__))
CONSTITUENTS_PATH = os.path.join(PIPELINE_DIR, "..", "data", "etf_constituents.json")
HOLDINGS_CFG_PATH = os.path.join(PIPELINE_DIR, "..", "data", "holdings_config.json")

# 비ETF 티커 (구성종목 조회 불필요)
_NON_ETF_TICKERS = {"CASH_GUARANTEED", "CASH"}

# ══════════════════════════════════════════════════════════════════════════════
# 갱신 주기 설정
# ══════════════════════════════════════════════════════════════════════════════

# 주 1회 갱신 대상 (액티브 펀드 / 고변동성 테마 ETF)
WEEKLY_UPDATE_TICKERS = {
    "442580",  # PLUS 글로벌AI반도체(HBM) — 구성종목 교체 잦음
    "489250",  # KODEX 로봇액티브 — 액티브 펀드, 매주 리밸런싱 가능
}

# 기본 갱신 주기 (일 단위)
UPDATE_INTERVAL_DAYS = {
    "weekly":  7,   # 주 1회
    "monthly": 28,  # 월 1회 (4주)
}


def _get_freq(ticker: str) -> str:
    """ticker의 갱신 주기 반환 ('weekly' or 'monthly')"""
    return "weekly" if ticker in WEEKLY_UPDATE_TICKERS else "monthly"


def should_update(ticker: str, existing: dict, force: bool = False) -> bool:
    """
    갱신 주기 기반 업데이트 필요 여부 판단.
    force=True이면 항상 True 반환.
    """
    if force:
        return True

    ticker_data = existing.get(ticker, {})
    last_updated_str = ticker_data.get("_last_updated")

    if not last_updated_str:
        return True  # 한 번도 갱신 안됨 → 항상 갱신

    try:
        last_dt = datetime.strptime(last_updated_str, "%Y-%m-%d").date()
        today   = date_cls.today()
        delta   = (today - last_dt).days
        freq    = _get_freq(ticker)
        interval = UPDATE_INTERVAL_DAYS[freq]
        return delta >= interval
    except Exception:
        return True  # 날짜 파싱 실패 → 갱신


def _print_freq_plan(target_etfs: dict, existing: dict, force: bool):
    """갱신 계획을 터미널에 출력"""
    weekly = {t: n for t, n in target_etfs.items() if _get_freq(t) == "weekly"}
    monthly = {t: n for t, n in target_etfs.items() if _get_freq(t) == "monthly"}

    print(f"\n  📅 갱신 주기 설정:")
    print(f"  ┌─ 주 1회: {', '.join(weekly.values()) if weekly else '없음'}")
    print(f"  └─ 월 1회: {', '.join(monthly.values()) if monthly else '없음'}")

    if not force:
        to_skip = [n for t, n in target_etfs.items() if not should_update(t, existing, force)]
        to_run  = [n for t, n in target_etfs.items() if should_update(t, existing, force)]
        if to_skip:
            print(f"\n  ⏭  갱신 주기 미도래 (건너뜀): {', '.join(to_skip)}")
        if to_run:
            print(f"  🔄 갱신 대상: {', '.join(to_run)}")


# ── yfinance 프록시 매핑 ───────────────────────────────────────────────────────
# pykrx로 외국주 비중을 얻을 수 없는 ETF에 대해 유사 미국 ETF를 프록시로 사용.
# 한국 ETF가 추종하는 지수와 가장 유사한 미국 ETF로 매핑.
YFINANCE_PROXY_MAP = {
    "442580": "SMH",    # PLUS 글로벌HBM반도체  → VanEck Semiconductor ETF
                        #   (Solactive Global HBM Semiconductor Index 유사)
    "360750": "SPY",    # TIGER 미국S&P500       → SPDR S&P500 ETF Trust
                        #   (S&P500 지수 직접 추종, 가장 정확한 프록시)
    "485540": "SOXX",   # KODEX 미국AI테크TOP10  → iShares Semiconductor ETF
                        #   (Solactive US AI Technology TOP10 → SOXX/QQQ 근사치)
}


def load_target_etfs():
    """
    holdings_config.json에서 실제 보유 ETF 목록을 동적 로드 (SSOT).
    개선 2026-06-30: TARGET_ETFS 하드코딩 제거 — holdings_config.json이 유일한 기준.
    """
    if not os.path.exists(HOLDINGS_CFG_PATH):
        # 폴백: 파일 없으면 빈 dict 반환 (에러 대신)
        print(f"  [경고] holdings_config.json 없음: {HOLDINGS_CFG_PATH}")
        return {}

    with open(HOLDINGS_CFG_PATH, encoding="utf-8") as f:
        cfg = json.load(f)

    target = {}
    for h in cfg.get("holdings", []):
        ticker = h["ticker"]
        if ticker not in _NON_ETF_TICKERS:
            target[ticker] = h["name"]

    print(f"  [SSOT] holdings_config.json에서 {len(target)}개 ETF 로드 (기준일: {cfg.get('_updated','?')})")
    return target


# ── pykrx (KRX 공식 API) ──────────────────────────────────────────────────────
def fetch_via_pykrx(ticker):
    """pykrx를 이용한 ETF 포트폴리오 구성종목 조회 (KRX_ID/KRX_PW 필요)"""
    try:
        from pykrx import stock
        from datetime import date, timedelta

        # 최근 영업일 탐색 (오늘부터 최대 10일 전까지)
        today = date.today()
        df = None
        for delta in range(0, 10):
            d = (today - timedelta(days=delta)).strftime("%Y%m%d")
            try:
                df = stock.get_etf_portfolio_deposit_file(ticker, d)
                if df is not None and len(df) > 0:
                    break
            except Exception:
                continue

        if df is None or len(df) == 0:
            print(f"  [pykrx] {ticker} — 데이터 없음")
            return None

        # 컬럼명 탐색 (버전별 차이)
        name_col   = next((c for c in df.columns if "종목명" in c or "name" in c.lower()), None)
        weight_col = next((c for c in df.columns if "비중" in c or "weight" in c.lower() or "비율" in c), None)

        if name_col is None:
            print(f"  [pykrx] {ticker} — 컬럼 인식 실패: {list(df.columns)}")
            return None

        holdings = []
        for _, row in df.iterrows():
            name = str(row[name_col]).strip()
            if not name or name in ("nan", "-", "합계", "현금"):
                continue
            weight = 0.0
            if weight_col:
                try:
                    weight = float(str(row[weight_col]).replace("%", "").replace(",", "").strip() or 0)
                except Exception:
                    pass
            # 비중 없으면 평가금액 기반 상대 비중 추정
            if weight == 0:
                val_col = next((c for c in df.columns if "평가금액" in c or "금액" in c), None)
                if val_col:
                    try:
                        weight = float(str(row[val_col]).replace(",", "") or 0)
                    except Exception:
                        pass

            if name:
                holdings.append({"name": name, "weight": round(weight, 2)})

        if not holdings:
            return None

        # 비중이 금액인 경우 → 정규화
        total = sum(h["weight"] for h in holdings)
        if total > 200:  # 비중%가 아니라 금액으로 들어온 경우
            for h in holdings:
                h["weight"] = round(h["weight"] / total * 100, 2)

        holdings.sort(key=lambda x: -x["weight"])
        holdings = holdings[:15]
        print(f"  ✅ pykrx [{ticker}] {len(holdings)}개 종목")
        return holdings

    except ImportError:
        print(f"  [pykrx] pykrx 미설치 — pip install pykrx")
        return None
    except Exception as e:
        print(f"  [pykrx 실패] {e}")
        return None


# ── yfinance (Yahoo Finance 미국 ETF 프록시) ─────────────────────────────────
def fetch_via_yfinance(ticker):
    """
    yfinance funds_data.top_holdings 를 이용한 미국 ETF 프록시 구성종목 조회.
    YFINANCE_PROXY_MAP에 매핑된 ticker만 처리.

    반환 형식: [{"name": str, "weight": float(%)}]  또는 None
    """
    proxy = YFINANCE_PROXY_MAP.get(ticker)
    if not proxy:
        return None

    try:
        import yfinance as yf

        t  = yf.Ticker(proxy)
        fd = t.funds_data
        th = fd.top_holdings          # pd.DataFrame: index=Symbol, col=[Name, Holding Percent]

        if th is None or th.empty:
            print(f"  [yfinance] {ticker} → {proxy}: 데이터 없음")
            return None

        holdings = []
        for symbol, row in th.iterrows():
            name       = str(row.get("Name", symbol)).strip()
            # holdingPercent는 0.0~1.0 소수 (예: 0.2130 = 21.30%)
            weight_pct = round(float(row.get("Holding Percent", 0)) * 100, 2)
            if weight_pct > 0 and name:
                holdings.append({"name": name, "weight": weight_pct})

        if not holdings:
            print(f"  [yfinance] {ticker} → {proxy}: 유효 종목 없음")
            return None

        holdings.sort(key=lambda x: -x["weight"])
        holdings = holdings[:15]
        print(f"  ✅ yfinance [{ticker}] → {proxy} 프록시 {len(holdings)}개 종목")
        return holdings

    except ImportError:
        print(f"  [yfinance] yfinance 미설치 — pip install yfinance")
        return None
    except Exception as e:
        print(f"  [yfinance 실패] {ticker} → {proxy}: {e}")
        return None


# ── 네이버 모바일 JSON API ────────────────────────────────────────────────────
def fetch_via_naver_mobile(ticker):
    """네이버 모바일 ETF 구성종목 JSON API"""
    try:
        import urllib.request, ssl, certifi, json as _json
        ctx = ssl.create_default_context(cafile=certifi.where())
        url = f"https://m.stock.naver.com/api/stock/{ticker}/etfPortfolio"
        req = urllib.request.Request(url, headers={
            "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15",
            "Accept": "application/json, text/plain, */*",
            "Referer": f"https://m.stock.naver.com/domestic/stock/{ticker}/total",
        })
        with urllib.request.urlopen(req, context=ctx, timeout=10) as r:
            data = _json.loads(r.read())

        # 응답 구조: {"etfPortfolioList": [...]} 또는 직접 리스트
        items = data.get("etfPortfolioList", data if isinstance(data, list) else [])
        holdings = []
        for item in items[:15]:
            name   = item.get("stockName", item.get("name", ""))
            weight = float(item.get("weight", item.get("holdingWeight", 0)) or 0)
            if name and weight > 0:
                holdings.append({"name": name, "weight": round(weight, 2)})
        if holdings:
            print(f"  ✅ naver-mobile [{ticker}] {len(holdings)}개 종목")
            return holdings
        return None
    except Exception as e:
        print(f"  [시도1 실패] {e}")
        return None


# ── 네이버금융 AJAX API ───────────────────────────────────────────────────────
def fetch_via_naver_ajax(ticker):
    """네이버금융 ETF 구성종목 AJAX 엔드포인트"""
    try:
        import urllib.request, ssl, certifi, json as _json
        ctx = ssl.create_default_context(cafile=certifi.where())

        for pageno in [1, 2]:
            url = (f"https://finance.naver.com/fund/etfPortfolioList.nhn"
                   f"?etfItemId={ticker}&pageno={pageno}")
            req = urllib.request.Request(url, headers={
                "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)",
                "Accept": "application/json, text/javascript, */*",
                "Referer": f"https://finance.naver.com/fund/etfItemDetail.naver?etfItemId={ticker}",
                "X-Requested-With": "XMLHttpRequest",
            })
            with urllib.request.urlopen(req, context=ctx, timeout=10) as r:
                raw = r.read()
                # CP949 인코딩
                try:
                    data = _json.loads(raw.decode("utf-8"))
                except Exception:
                    data = _json.loads(raw.decode("cp949", errors="ignore"))

            items = data if isinstance(data, list) else data.get("list", data.get("data", []))
            holdings = []
            for item in items:
                name   = item.get("stockName", item.get("종목명", ""))
                weight = float(item.get("weight", item.get("비중", 0)) or 0)
                if name and weight > 0:
                    holdings.append({"name": name, "weight": round(weight, 2)})

            if holdings:
                print(f"  ✅ naver-ajax [{ticker}] {len(holdings)}개 종목")
                return holdings

        return None
    except Exception as e:
        print(f"  [시도2 실패] {e}")
        return None


# ── 네이버금융 HTML 스크래핑 ──────────────────────────────────────────────────
def fetch_via_naver_html(ticker):
    """네이버금융 ETF 상세 HTML 파싱"""
    try:
        import urllib.request, ssl, certifi
        try:
            from bs4 import BeautifulSoup
        except ImportError:
            return None

        ctx = ssl.create_default_context(cafile=certifi.where())
        url = f"https://finance.naver.com/fund/etfItemDetail.naver?etfItemId={ticker}"
        req = urllib.request.Request(url, headers={
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"
        })
        with urllib.request.urlopen(req, context=ctx, timeout=10) as r:
            html = r.read().decode("cp949", errors="ignore")

        soup = BeautifulSoup(html, "html.parser")
        holdings = []

        # 구성종목 테이블 탐색
        for table in soup.find_all("table"):
            rows = table.find_all("tr")[1:]
            candidates = []
            for row in rows:
                cols = row.find_all("td")
                if len(cols) < 2:
                    continue
                name = cols[0].get_text(strip=True)
                # 마지막 또는 두 번째 컬럼에서 비중 추출
                for col in reversed(cols):
                    txt = col.get_text(strip=True).replace("%", "").replace(",", "")
                    try:
                        w = float(txt)
                        if 0 < w <= 100 and name:
                            candidates.append({"name": name, "weight": round(w, 2)})
                            break
                    except ValueError:
                        continue
            if len(candidates) >= 3:
                holdings = candidates[:15]
                break

        if holdings:
            print(f"  ✅ naver-html [{ticker}] {len(holdings)}개 종목")
            return holdings
        return None
    except Exception as e:
        print(f"  [시도3 실패] {e}")
        return None


# ── 통합 조회 ──────────────────────────────────────────────────────────────────
def _has_valid_weights(holdings):
    """
    구성종목 리스트에 실제 비중이 있는지 확인.
    pykrx가 외국주를 모두 0%로 반환하는 경우를 감지.
    비중이 있는 실질 종목(현금·설정현금 제외)이 없으면 False.
    """
    if not holdings:
        return False
    skip_names = {"원화현금", "설정현금액", "현금"}
    real_items  = [h for h in holdings if h["name"] not in skip_names]
    has_weight  = [h for h in real_items if h["weight"] > 0]
    # 실질 종목의 80% 이상이 0%이면 데이터 품질 불량으로 판단
    if not real_items:
        return False
    return (len(has_weight) / len(real_items)) >= 0.5


def fetch_holdings(ticker, etf_name):
    """
    여러 소스 순서대로 시도.

    우선 순위:
      1. yfinance 프록시 (YFINANCE_PROXY_MAP 매핑 ETF만) — 외국주 비중 정확
      2. pykrx — KRX 공식 API, 한국 종목 비중 정확
      3. 네이버 모바일 → AJAX → HTML 순 폴백
    """
    print(f"\n  [{ticker}] {etf_name}")

    # ── 1. yfinance 프록시 우선 (글로벌/미국 ETF) ────────────────────────────
    if ticker in YFINANCE_PROXY_MAP:
        h = fetch_via_yfinance(ticker)
        if h:
            return h
        print(f"  [yfinance 실패] → pykrx / 네이버 폴백 시도")

    # ── 2. pykrx ────────────────────────────────────────────────────────────
    h = fetch_via_pykrx(ticker)
    if h:
        if _has_valid_weights(h):
            return h
        else:
            print(f"  [pykrx] {ticker} — 외국주 비중 0% 감지 (데이터 품질 불량), 폴백 시도")

    # ── 3. 네이버 폴백 ───────────────────────────────────────────────────────
    h = fetch_via_naver_mobile(ticker)
    if h and _has_valid_weights(h):
        return h

    h = fetch_via_naver_ajax(ticker)
    if h and _has_valid_weights(h):
        return h

    h = fetch_via_naver_html(ticker)
    if h and _has_valid_weights(h):
        return h

    print(f"  ⚠️  [{ticker}] 자동 조회 실패 — 기존 데이터 유지")
    return None


# ── 메인 ──────────────────────────────────────────────────────────────────────
def main():
    args = sys.argv[1:]

    # 현재 데이터 출력만
    if "--help" in args:
        print(__doc__)
        return

    if "--show" in args:
        if os.path.exists(CONSTITUENTS_PATH):
            with open(CONSTITUENTS_PATH, encoding="utf-8") as f:
                data = json.load(f)
            print(f"\n  기준일: {data.get('_updated', '?')}")
            for ticker, info in data.items():
                if ticker.startswith("_"):
                    continue
                print(f"\n  [{ticker}] {info['name']}")
                for h in info.get("top_holdings", [])[:5]:
                    print(f"    {h['name']:<25} {h['weight']}%")
        else:
            print("  etf_constituents.json 없음")
        return

    force = "--force" in args

    print(f"\n{'='*55}")
    print(f"  ETF 구성종목 갱신 (v2.0 — 주기 분리)")
    print(f"  {datetime.now().strftime('%Y-%m-%d %H:%M')}")
    if force:
        print(f"  ⚡ --force: 갱신 주기 무시, 전체 강제 갱신")
    print(f"{'='*55}")

    # 보유 ETF 목록 동적 로드 (SSOT)
    TARGET_ETFS = load_target_etfs()
    if not TARGET_ETFS:
        print("  ⚠️  갱신 대상 ETF 없음 — holdings_config.json을 확인하세요.")
        return

    # 기존 데이터 로드
    if os.path.exists(CONSTITUENTS_PATH):
        with open(CONSTITUENTS_PATH, encoding="utf-8") as f:
            existing = json.load(f)
    else:
        existing = {}

    # 갱신 주기 계획 출력
    _print_freq_plan(TARGET_ETFS, existing, force)

    # 매도된 ETF 정리 (현재 보유 목록에 없는 티커 제거)
    stale = [k for k in list(existing.keys())
             if not k.startswith("_") and k not in TARGET_ETFS]
    for k in stale:
        del existing[k]
        print(f"  [정리] {k} — 더 이상 보유하지 않아 구성종목 데이터 제거")

    updated_count = 0
    skipped_count = 0
    today_str = datetime.now().strftime("%Y-%m-%d")

    for ticker, etf_name in TARGET_ETFS.items():
        # 갱신 주기 체크
        if not should_update(ticker, existing, force):
            freq = _get_freq(ticker)
            last = existing.get(ticker, {}).get("_last_updated", "?")
            print(f"\n  ⏭  [{ticker}] {etf_name} — 주기 미도래 ({freq}, 마지막: {last})")
            skipped_count += 1
            continue

        holdings = fetch_holdings(ticker, etf_name)
        if holdings:
            existing[ticker] = {
                "name":          etf_name,
                "top_holdings":  holdings,
                "_last_updated": today_str,
                "_freq":         _get_freq(ticker),
            }
            updated_count += 1

    existing["_updated"]   = today_str
    existing["_source"]    = "pykrx(한국ETF) + yfinance프록시(글로벌ETF) / 네이버금융 폴백"
    existing["_comment"]   = ("ETF 구성종목 데이터. "
                               "주1회: PLUS HBM(442580), KODEX로봇(489250). "
                               "월1회: 나머지.")
    existing["_proxy_map"] = {k: v for k, v in YFINANCE_PROXY_MAP.items()}
    existing["_freq_plan"] = {
        "weekly":  sorted(WEEKLY_UPDATE_TICKERS),
        "monthly": "나머지 ETF",
    }

    with open(CONSTITUENTS_PATH, "w", encoding="utf-8") as f:
        json.dump(existing, f, ensure_ascii=False, indent=2)

    print(f"\n  ✅ {updated_count}개 갱신 / {skipped_count}개 건너뜀 (총 {len(TARGET_ETFS)}개)")
    print(f"  📁 {CONSTITUENTS_PATH}")

    # 중복도 미리보기
    if updated_count > 0:
        sys.path.insert(0, PIPELINE_DIR)
        from layer1_overlap import analyze_portfolio_overlap, print_overlap_report

        config_path = os.path.join(PIPELINE_DIR, "..", "data", "holdings_config.json")
        if os.path.exists(config_path):
            with open(config_path, encoding="utf-8") as f:
                cfg = json.load(f)
            overlap = analyze_portfolio_overlap(cfg["holdings"])
            print_overlap_report(overlap)


if __name__ == "__main__":
    main()
