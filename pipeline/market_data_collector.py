#!/usr/bin/env python3
"""
market_data_collector.py
========================
멀티소스 시장 데이터 수집기. 각 지표를 다음 우선순위로 수집한다:
  1순위: Naver Finance 내부 API (인증 불필요, JSON)
  2순위: pykrx (KRX 공식 데이터)
  3순위: yfinance (야후 파이낸스)
  폴백: 수집 실패 → None (하드코딩 절대 금지)

출력: data/market_snapshot.json
"""

import json
import os
import sys
import time
import urllib.request
from datetime import date, timedelta

PIPELINE_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_DIR  = os.path.dirname(PIPELINE_DIR)
DATA_DIR     = os.path.join(PROJECT_DIR, "data")
SNAPSHOT_PATH = os.path.join(DATA_DIR, "market_snapshot.json")

FRED_API_KEY = os.environ.get("FRED_API_KEY", "f2ddc539c51d5d7fc926c54854a56838")
ECOS_API_KEY = os.environ.get("ECOS_API_KEY", "74Q40RBM07OD1GTLW8QV")

# ── 공통 헬퍼 ──────────────────────────────────────────────────────────────

def _make_ssl_context():
    """certifi 인증서를 사용하는 SSL 컨텍스트 생성.
    Mac Python 3.x는 urllib이 시스템 SSL을 쓰므로 certifi를 명시해야
    Naver·FRED·ECOS HTTPS 요청 시 SSL: CERTIFICATE_VERIFY_FAILED 방지."""
    import ssl
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()

_SSL_CTX = _make_ssl_context()


def _http_get_json(url: str, timeout: int = 8) -> dict | None:
    """단순 JSON GET (certifi SSL context 사용). 실패 시 None 반환."""
    try:
        req = urllib.request.Request(url, headers={
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                          "AppleWebKit/537.36 (KHTML, like Gecko) "
                          "Chrome/124.0.0.0 Safari/537.36",
            "Accept": "application/json, */*",
            "Referer": "https://finance.naver.com/",
        })
        with urllib.request.urlopen(req, timeout=timeout, context=_SSL_CTX) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        print(f"  [HTTP-ERR] {url[:60]}... → {e}", file=sys.stderr)
        return None


def _today_str() -> str:
    return date.today().strftime("%Y%m%d")


def _prev_trading_day(n: int = 5) -> list[str]:
    """오늘 포함 최근 n 거래일 후보 (주말 포함하여 단순 역산)."""
    today = date.today()
    return [(today - timedelta(days=i)).strftime("%Y%m%d") for i in range(n)]


# ── 1. 국내 지수 (Naver Finance 내부 API) ─────────────────────────────────

NAVER_INDEX_CODES = {
    "KOSPI":  "KOSPI",
    "KOSDAQ": "KOSDAQ",
    "KRX100": "KRX100",
}

def _fetch_naver_index(symbol: str) -> dict | None:
    """Naver Finance 모바일 API에서 지수 정보 수집."""
    url = f"https://m.stock.naver.com/api/index/{symbol}/basic"
    data = _http_get_json(url)
    if not data:
        return None
    try:
        # API 응답 예시: {"indexName":"코스피", "closePrice":"7648.09", ...}
        close_str = data.get("closePrice") or data.get("lastPrice") or data.get("price")
        change_str = data.get("fluctuations") or data.get("change") or "0"
        change_pct = data.get("fluctuationsRatio") or data.get("changeRate") or "0"
        if close_str is None:
            return None
        return {
            "price":      float(str(close_str).replace(",", "")),
            "change":     float(str(change_str).replace(",", "")),
            "change_pct": float(str(change_pct).replace(",", "").replace("%", "")),
            "source":     "naver",
        }
    except (ValueError, TypeError, KeyError) as e:
        print(f"  [NAVER-PARSE-ERR] {symbol}: {e}", file=sys.stderr)
        return None


def collect_domestic_indices() -> dict:
    """KOSPI / KOSDAQ / KRX100 지수 수집. 실패 시 None 값 유지."""
    result = {}

    # 1순위: Naver Finance
    for key, code in NAVER_INDEX_CODES.items():
        d = _fetch_naver_index(code)
        if d:
            result[key] = d
            print(f"  ✅ {key}: {d['price']:,.2f} (Naver)")
        else:
            result[key] = None
            print(f"  ⚠️  {key}: Naver 수집 실패 → pykrx 시도")

    # 2순위: pykrx (Naver 실패 항목만)
    # KRX100(5003)은 anonymous 세션으로 빈 JSON 반환 → @krx_error 데코레이터가
    # stdout에 "Error occurred in ..." 출력 + root logger INFO 기록.
    # redirect_stdout/stderr + root logger WARNING 격상으로 완전 억제.
    failed = [k for k, v in result.items() if v is None]
    if failed:
        try:
            from pykrx import stock as krx_stock
            import io as _idx_io, contextlib as _idx_ctx, logging as _idx_log
            _idx_root = _idx_log.getLogger()
            _idx_prev_level = _idx_root.level
            _idx_root.setLevel(_idx_log.WARNING)
            for delta in range(5):
                d = (date.today() - timedelta(days=delta)).strftime("%Y%m%d")
                for key in list(failed):
                    try:
                        ticker_map = {"KOSPI": "1001", "KOSDAQ": "2001", "KRX100": "5003"}
                        _idx_buf = _idx_io.StringIO()
                        with _idx_ctx.redirect_stdout(_idx_buf), _idx_ctx.redirect_stderr(_idx_buf):
                            df = krx_stock.get_index_ohlcv(d, d, ticker_map.get(key, "1001"))
                        if df is not None and not df.empty:
                            close = float(df.iloc[0]["종가"])
                            result[key] = {"price": close, "change": None, "change_pct": None, "source": "pykrx"}
                            failed.remove(key)
                            print(f"  ✅ {key}: {close:,.2f} (pykrx)")
                    except Exception:
                        pass
                if not failed:
                    break
            _idx_root.setLevel(_idx_prev_level)
        except ImportError:
            print("  [WARN] pykrx 미설치", file=sys.stderr)

    # 3순위: yfinance (여전히 실패한 항목)
    # KRX100(^KRX100)은 yfinance에서도 지원 안 됨 → yfinance 로거 억제 후 조용히 넘김.
    still_failed = [k for k, v in result.items() if v is None]
    if still_failed:
        try:
            import yfinance as yf, logging as _yf_log, io as _yf_io, contextlib as _yf_ctx
            # yfinance 관련 로거 일시 억제
            _yf_loggers = [_yf_log.getLogger(n) for n in ("yfinance", "yfinance.base",
                           "yfinance.utils", "peewee", "urllib3")]
            _yf_prev = [(lg, lg.level) for lg in _yf_loggers]
            for lg in _yf_loggers:
                lg.setLevel(_yf_log.CRITICAL)
            yf_map = {"KOSPI": "^KS11", "KOSDAQ": "^KQ11", "KRX100": "^KRX100"}
            for key in still_failed:
                sym = yf_map.get(key)
                if not sym:
                    continue
                try:
                    _yf_buf = _yf_io.StringIO()
                    with _yf_ctx.redirect_stdout(_yf_buf), _yf_ctx.redirect_stderr(_yf_buf):
                        ticker = yf.Ticker(sym)
                        hist = ticker.history(period="3d")
                    if not hist.empty:
                        close = float(hist["Close"].iloc[-1])
                        result[key] = {"price": close, "change": None, "change_pct": None, "source": "yfinance"}
                        print(f"  ✅ {key}: {close:,.2f} (yfinance)")
                except Exception:
                    pass  # KRX100 등 yfinance 미지원 종목은 조용히 None 유지
            for lg, lv in _yf_prev:
                lg.setLevel(lv)
        except ImportError:
            print("  [WARN] yfinance 미설치", file=sys.stderr)

    return result


# ── 2. 환율 (USD/KRW) ─────────────────────────────────────────────────────

def collect_usdkrw() -> dict | None:
    """USD/KRW 환율. Naver → yfinance 순."""
    # Naver Finance 환율 API
    url = "https://m.stock.naver.com/api/forex/FX_USDKRW/basic"
    data = _http_get_json(url)
    if data:
        try:
            price_str = data.get("closePrice") or data.get("lastPrice") or data.get("price")
            if price_str:
                price = float(str(price_str).replace(",", ""))
                print(f"  ✅ USD/KRW: {price:,.2f} (Naver)")
                return {"price": price, "source": "naver"}
        except Exception:
            pass

    # yfinance 폴백
    try:
        import yfinance as yf
        ticker = yf.Ticker("KRW=X")
        hist = ticker.history(period="3d")
        if not hist.empty:
            price = float(hist["Close"].iloc[-1])
            print(f"  ✅ USD/KRW: {price:,.2f} (yfinance)")
            return {"price": price, "source": "yfinance"}
    except Exception as e:
        print(f"  [YF-ERR] USD/KRW: {e}", file=sys.stderr)

    print("  ❌ USD/KRW: 모든 소스 실패")
    return None


# ── 3. 미국 지수 (yfinance) ────────────────────────────────────────────────

US_INDICES = {
    "SP500":  "^GSPC",
    "NASDAQ": "^IXIC",
    "DOW":    "^DJI",
    "VIX":    "^VIX",
}

def collect_us_indices() -> dict:
    import math as _math
    result = {}
    try:
        import yfinance as yf
        for key, sym in US_INDICES.items():
            try:
                ticker = yf.Ticker(sym)
                hist = ticker.history(period="5d")   # 3d → 5d: 주말·휴장 포함 여유
                if not hist.empty:
                    hist_c = hist.dropna(subset=["Close"])   # NaN Close 행 제거
                    if hist_c.empty:
                        print(f"  ⚠️  {key}: Close 데이터 전부 NaN → None", file=sys.stderr)
                        result[key] = None
                        continue
                    close = float(hist_c["Close"].iloc[-1])
                    prev  = float(hist_c["Close"].iloc[-2]) if len(hist_c) > 1 else close
                    # 혹시라도 NaN/Inf가 남아 있으면 None 처리
                    if _math.isnan(close) or _math.isinf(close):
                        print(f"  ⚠️  {key}: close={close} 비정상 → None", file=sys.stderr)
                        result[key] = None
                        continue
                    chg     = close - prev
                    chg_pct = (chg / prev * 100) if prev else 0
                    result[key] = {"price": close, "change": round(chg, 2), "change_pct": round(chg_pct, 2), "source": "yfinance"}
                    print(f"  ✅ {key}: {close:,.2f} (yfinance)")
                else:
                    print(f"  ⚠️  {key}: hist 비어있음 → None", file=sys.stderr)
                    result[key] = None
            except Exception as e:
                print(f"  [YF-ERR] {key}: {e}", file=sys.stderr)
                result[key] = None
    except ImportError:
        print("  [WARN] yfinance 미설치", file=sys.stderr)
        result = {k: None for k in US_INDICES}
    return result


# ── 4. 글로벌 원자재 (yfinance) ────────────────────────────────────────────

COMMODITIES = {
    "OIL_WTI": "CL=F",
    "GOLD":    "GC=F",
}

def collect_commodities() -> dict:
    result = {}
    try:
        import yfinance as yf
        for key, sym in COMMODITIES.items():
            try:
                ticker = yf.Ticker(sym)
                hist = ticker.history(period="3d")
                if not hist.empty:
                    close = float(hist["Close"].iloc[-1])
                    result[key] = {"price": close, "source": "yfinance"}
                    print(f"  ✅ {key}: {close:,.2f} (yfinance)")
                else:
                    result[key] = None
            except Exception as e:
                print(f"  [YF-ERR] {key}: {e}", file=sys.stderr)
                result[key] = None
    except ImportError:
        result = {k: None for k in COMMODITIES}
    return result


# ── 5. 한국 ETF 종가 (pykrx) ──────────────────────────────────────────────

DEFAULT_TICKERS = ["442580", "487240", "445290", "360750", "485540", "461450", "0177N0"]

def collect_etf_prices(tickers: list[str] | None = None) -> dict:
    """보유 ETF 종가 수집. pykrx 단일소스 (규칙: KRX 가격 단일 출처)."""
    if tickers is None:
        tickers = DEFAULT_TICKERS

    result = {}
    try:
        from pykrx import stock as krx_stock
        for delta in range(5):
            d = (date.today() - timedelta(days=delta)).strftime("%Y%m%d")
            remaining = [t for t in tickers if t not in result]
            if not remaining:
                break
            for ticker in remaining:
                try:
                    df = krx_stock.get_market_ohlcv(d, d, ticker)
                    if df is not None and not df.empty:
                        close = int(df.iloc[0]["종가"])
                        if close > 0:
                            result[ticker] = {"close": close, "date": d, "source": "pykrx"}
                            print(f"  ✅ ETF {ticker}: {close:,}원 ({d})")
                except Exception as e:
                    print(f"  [PYKRX-ERR] {ticker}: {e}", file=sys.stderr)
            time.sleep(0.1)  # KRX 레이트 리밋 방지
    except ImportError:
        print("  [WARN] pykrx 미설치", file=sys.stderr)

    # 수집 실패 종목
    for t in tickers:
        if t not in result:
            result[t] = None
            print(f"  ❌ ETF {t}: 수집 실패")

    return result


# ── 6. FRED 미국 거시 지표 ────────────────────────────────────────────────

FRED_SERIES = {
    "US_10Y_YIELD": "DGS10",   # 미국 10년물 국채금리
    "US_FED_FUNDS":  "FEDFUNDS", # 연방기금금리
    "US_CPI_YOY":   "CPIAUCSL", # 미국 CPI
}

def collect_fred_macro() -> dict:
    result = {}
    for key, series_id in FRED_SERIES.items():
        url = (f"https://api.stlouisfed.org/fred/series/observations"
               f"?series_id={series_id}&api_key={FRED_API_KEY}"
               f"&sort_order=desc&limit=1&file_type=json")
        data = _http_get_json(url)
        if data and data.get("observations"):
            obs = data["observations"][0]
            try:
                val = float(obs["value"])
                result[key] = {"value": val, "date": obs["date"], "source": "fred"}
                print(f"  ✅ {key}: {val} ({obs['date']}, FRED)")
            except (ValueError, TypeError):
                result[key] = None
        else:
            result[key] = None
            print(f"  ⚠️  {key}: FRED 수집 실패")
    return result


# ── 7. ECOS 한국 거시 지표 ────────────────────────────────────────────────

def collect_ecos_macro() -> dict:
    """ECOS API로 기준금리 조회."""
    result = {}
    # 기준금리: 722Y001 / 0101000
    today = date.today()
    ym = today.strftime("%Y%m")
    prev_ym = (today.replace(day=1) - timedelta(days=1)).strftime("%Y%m")
    url = (f"https://ecos.bok.or.kr/api/StatisticSearch/{ECOS_API_KEY}/json/kr"
           f"/1/1/722Y001/M/{prev_ym}/{ym}/0101000")
    data = _http_get_json(url)
    if data and data.get("StatisticSearch", {}).get("row"):
        row = data["StatisticSearch"]["row"][-1]
        try:
            val = float(row["DATA_VALUE"])
            result["KR_BASE_RATE"] = {"value": val, "date": row["TIME"], "source": "ecos"}
            print(f"  ✅ KR_BASE_RATE: {val}% ({row['TIME']}, ECOS)")
        except (ValueError, TypeError, KeyError):
            result["KR_BASE_RATE"] = None
    else:
        result["KR_BASE_RATE"] = None
        print("  ⚠️  KR_BASE_RATE: ECOS 수집 실패")
    return result


# ── 메인 수집 함수 ────────────────────────────────────────────────────────

def collect_all(tickers: list[str] | None = None) -> dict:
    """전체 시장 데이터 수집 후 market_snapshot.json 저장."""

    # ── pykrx 스팸 완전 차단 (3중 대책) ──────────────────────────────────────
    # ① env 임시 제거: webio.py import-time build_krx_session() 시 자격증명 없음
    # ② stdout/stderr redirect: webio.py의 "KRX 로그인 실패" 출력 억제
    # ③ get_auth_session 패치: 이후 모든 pykrx API 호출에서 재시도 완전 차단
    # ④ logging.raiseExceptions=False: pykrx 내부 logging 포맷 버그 "--- Logging error ---" 억제
    import io as _mdc_io, contextlib as _mdc_ctx, logging as _mdc_log
    _krx_id_bak = os.environ.pop("KRX_ID", None)
    _krx_pw_bak = os.environ.pop("KRX_PW", None)
    _prev_raise = _mdc_log.raiseExceptions
    _mdc_log.raiseExceptions = False   # pykrx logging 포맷 버그 stderr 출력 억제
    try:
        _mdc_buf = _mdc_io.StringIO()
        with _mdc_ctx.redirect_stdout(_mdc_buf), _mdc_ctx.redirect_stderr(_mdc_buf):
            from pykrx.website.comm import auth as _mdc_auth
        _mdc_auth.get_auth_session = lambda: None
    except Exception:
        pass
    # ──────────────────────────────────────────────────────────────────────

    collected_at = date.today().isoformat()
    snapshot = {
        "_meta": {
            "collected_at": collected_at,
            "version": "2.0",
            "note": "실시간 수집 데이터. 하드코딩 없음."
        }
    }

    print("\n[1/6] 국내 지수 수집 중...")
    snapshot["domestic_indices"] = collect_domestic_indices()

    print("\n[2/6] 환율 수집 중...")
    snapshot["usdkrw"] = collect_usdkrw()

    print("\n[3/6] 미국 지수 수집 중...")
    snapshot["us_indices"] = collect_us_indices()

    print("\n[4/6] 원자재 수집 중...")
    snapshot["commodities"] = collect_commodities()

    print("\n[5/6] ETF 종가 수집 중...")
    snapshot["etf_prices"] = collect_etf_prices(tickers)

    print("\n[6/6] 거시 지표 수집 중...")
    fred = collect_fred_macro()
    ecos = collect_ecos_macro()
    snapshot["macro"] = {**fred, **ecos}

    # 수집 성공률 계산
    all_values = []
    def _flatten(obj):
        if isinstance(obj, dict):
            for v in obj.values():
                _flatten(v)
        elif obj is not None:
            all_values.append(True)
        else:
            all_values.append(False)

    _flatten({k: v for k, v in snapshot.items() if k != "_meta"})
    success = sum(1 for v in all_values if v) / max(len(all_values), 1) * 100
    snapshot["_meta"]["success_rate"] = round(success, 1)

    # 저장
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(SNAPSHOT_PATH, "w", encoding="utf-8") as f:
        json.dump(snapshot, f, ensure_ascii=False, indent=2)

    print(f"\n✅ market_snapshot.json 저장 완료 (성공률 {success:.1f}%)")
    print(f"   경로: {SNAPSHOT_PATH}")

    # ── 환경변수 및 로깅 설정 복원 ────────────────────────────────────────
    if _krx_id_bak: os.environ["KRX_ID"] = _krx_id_bak
    if _krx_pw_bak: os.environ["KRX_PW"] = _krx_pw_bak
    _mdc_log.raiseExceptions = _prev_raise

    return snapshot


# ── CLI 진입점 ────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="시장 데이터 수집기")
    parser.add_argument("--tickers", nargs="*", help="ETF 종목코드 목록 (기본: 보유 종목)")
    parser.add_argument("--print", action="store_true", help="결과 출력")
    args = parser.parse_args()

    result = collect_all(args.tickers)
    if args.print:
        print(json.dumps(result, ensure_ascii=False, indent=2))
