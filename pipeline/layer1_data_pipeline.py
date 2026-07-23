"""
레이어 1 — 데이터 수집·정제 파이프라인
DC형 퇴직연금 ETF 투자 시스템

실행 방법:
  python layer1_data_pipeline.py          # 실제 데이터 수집
  python layer1_data_pipeline.py --mock   # 모의 데이터로 구조 테스트

출력: summary_YYYYMMDD_HHMM.json (에이전트 입력용 요약 JSON)
"""

import json
import sys
import os
from datetime import datetime, timedelta

# ── 보유 포트폴리오 로드 (data/holdings_config.json) ─────────────────────────
def _load_holdings():
    """data/holdings_config.json에서 보유 종목 로드. 파일 없으면 예외."""
    script_dir   = os.path.dirname(os.path.abspath(__file__))
    config_path  = os.path.join(script_dir, "..", "data", "holdings_config.json")
    if not os.path.exists(config_path):
        raise FileNotFoundError(
            f"holdings_config.json 없음: {config_path}\n"
            "  update_portfolio.py 를 실행하거나 파일을 직접 생성하세요."
        )
    with open(config_path, encoding="utf-8") as f:
        cfg = json.load(f)
    return cfg["holdings"]


HOLDINGS = _load_holdings()
ETF_TICKERS = [h["ticker"] for h in HOLDINGS if h["ticker"] not in ("CASH_GUARANTEED", "CASH")]

# ── 1. ETF 시세·지표 수집 ──────────────────────────────────────────────────
def collect_etf_metrics(mock=False):
    """ETF별 현재가·3M모멘텀·6M MDD·수수료 수집
    소스 우선순위: FinanceDataReader → pykrx → 폴백(가격만)
    """
    if mock:
        return _mock_etf_metrics()

    end = datetime.today()
    start_str = (end - timedelta(days=200)).strftime("%Y-%m-%d")
    start_pkrx = (end - timedelta(days=200)).strftime("%Y%m%d")
    end_pkrx   = end.strftime("%Y%m%d")

    EXPENSE_RATIO = {
        "442580": 0.45, "487240": 0.45,
        "445290": 0.40, "360750": 0.07, "485540": 0.25, "0177N0": 0.30,
    }

    def _compute_from_series(close_series, ticker):
        price = float(close_series.iloc[-1])
        idx_3m = max(0, len(close_series) - 63)
        idx_1m = max(0, len(close_series) - 21)
        mom_3m = (price / float(close_series.iloc[idx_3m]) - 1) * 100
        mom_1m = (price / float(close_series.iloc[idx_1m]) - 1) * 100
        roll_max = close_series.rolling(len(close_series), min_periods=1).max()
        mdd = float(((close_series / roll_max) - 1).min() * 100)
        vol = float(close_series.pct_change().rolling(20).std().iloc[-1] * (252**0.5) * 100)
        return {
            "ticker": ticker,
            "price": round(price, 0),
            "expense_ratio": EXPENSE_RATIO.get(ticker, 0.30),
            "momentum_3m": round(mom_3m, 2),
            "momentum_1m": round(mom_1m, 2),
            "mdd_6m": round(mdd, 2),
            "vol_annualized": round(vol, 2),
        }

    metrics = []
    failed  = []

    # ── 1차 시도: FinanceDataReader ────────────────────────────────────────
    fdr_ok = False
    try:
        import FinanceDataReader as fdr
        fdr_ok = True
    except ImportError:
        print("  [경고] FinanceDataReader 미설치 — pip install finance-datareader")

    if fdr_ok:
        import pandas as pd
        for ticker in ETF_TICKERS:
            try:
                df = fdr.DataReader(ticker, start_str)
                if df.empty:
                    failed.append(ticker)
                    continue
                close_col = next((c for c in df.columns if c.lower() in ("close","종가")), df.columns[0])
                m = _compute_from_series(df[close_col].dropna(), ticker)
                metrics.append(m)
                print(f"  ✓ {ticker}  {m['price']:,.0f}원  3M {m['momentum_3m']:+.1f}%  MDD {m['mdd_6m']:.1f}%")
            except Exception as e:
                failed.append(ticker)
                print(f"  [FDR 실패] {ticker}: {type(e).__name__}")

    if not fdr_ok:
        failed = list(ETF_TICKERS)

    # ── 2차 시도: pykrx (FDR 실패 종목) ──────────────────────────────────
    if failed:
        try:
            import pandas as pd
            from pykrx import stock as pkrx
            for ticker in failed[:]:
                try:
                    df = pkrx.get_etf_ohlcv_by_date(start_pkrx, end_pkrx, ticker)
                    if df.empty:
                        continue
                    m = _compute_from_series(df["종가"], ticker)
                    metrics.append(m)
                    failed.remove(ticker)
                    print(f"  ✓ {ticker} (pykrx)  {m['price']:,.0f}원  3M {m['momentum_3m']:+.1f}%")
                except Exception as e:
                    print(f"  [pykrx 실패] {ticker}: {type(e).__name__}")
        except ImportError:
            print("  [경고] pykrx 미설치 — pip install pykrx")
        except Exception as e:
            print(f"  [경고] pykrx 초기화 실패: {e}")

    # ── 3차 시도: Naver Finance ETF API (현재가만) ─────────────────────────
    # threeMonthEarnRate도 제공되지만 역일(calendar) 3개월 기준이라
    # 우리 momentum_3m(63 거래일 기준)과 계산 방식이 달라 혼용하지 않는다.
    if failed:
        try:
            import requests
            naver_url = (
                "https://finance.naver.com/api/sise/etfItemList.nhn"
                "?etfType=0&targetColumn=market_sum&sortOrder=desc"
            )
            r = requests.get(naver_url, timeout=8)
            r.raise_for_status()
            naver_dict = {
                item["itemcode"]: item
                for item in r.json()["result"]["etfItemList"]
            }
            for ticker in failed[:]:
                item = naver_dict.get(ticker)
                if item and item.get("nowVal"):
                    metrics.append({
                        "ticker":         ticker,
                        "price":          float(item["nowVal"]),
                        "expense_ratio":  EXPENSE_RATIO.get(ticker, 0.30),
                        "momentum_3m":    None,   # OHLCV 없어 계산 불가
                        "momentum_1m":    None,
                        "mdd_6m":         None,
                        "vol_annualized": None,
                    })
                    failed.remove(ticker)
                    print(f"  ✓ {ticker} (Naver 가격만): {float(item['nowVal']):,.0f}원  ※모멘텀/MDD 미산출")
        except Exception as e:
            print(f"  [경고] Naver ETF API 실패: {e}")

    if failed:
        print(f"  ⚠️  시세 조회 실패 종목 {len(failed)}개 (가격 제외): {failed}")

    return metrics


def _mock_etf_metrics():
    """네트워크 없이 구조 테스트용 모의 데이터
    ※ 가격은 2026-06-30 증권사 앱 확인 값 (스크린샷 기준)
    """
    return [
        {"ticker": "442580", "price": 146480, "expense_ratio": 0.45,
         "momentum_3m": 12.4, "momentum_1m": 3.7, "mdd_6m": -8.1, "vol_annualized": 28.5},
        {"ticker": "487240", "price": 42960, "expense_ratio": 0.45,
         "momentum_3m": 8.7, "momentum_1m": 5.2, "mdd_6m": -11.2, "vol_annualized": 22.3},
        {"ticker": "445290", "price": 34960, "expense_ratio": 0.40,
         "momentum_3m": 7.3, "momentum_1m": 1.0, "mdd_6m": -9.5, "vol_annualized": 24.0},
        {"ticker": "360750", "price": 28610, "expense_ratio": 0.07,
         "momentum_3m": 4.2, "momentum_1m": 1.0, "mdd_6m": -9.1, "vol_annualized": 16.5},
        {"ticker": "485540", "price": 16250, "expense_ratio": 0.25,
         "momentum_3m": 6.8, "momentum_1m": 2.3, "mdd_6m": -10.3, "vol_annualized": 20.8},
        {"ticker": "0177N0", "price": 16570, "expense_ratio": 0.30,
         "momentum_3m": 3.1, "momentum_1m": 2.2, "mdd_6m": -3.2, "vol_annualized": 8.4},
    ]


# ── 2. 매크로 + 글로벌 시장 지수 수집 ──────────────────────────────────────
def collect_macro(mock=False):
    """KOSPI/KOSDAQ/글로벌 지수, 금리, 환율 수집
    수집 항목: KOSPI, KOSDAQ, S&P500, NASDAQ, NASDAQ100, 미국금리, 미국10Y국채, USD/KRW, CPI
    """
    if mock:
        return _mock_macro()
    try:
        import FinanceDataReader as fdr
        import pandas as pd
        import ssl, certifi
    except ImportError:
        raise ImportError("pip install finance-datareader certifi 실행 후 재시도하세요.")

    # macOS Python 신규 설치 시 SSL 인증서 문제 해결
    ssl._create_default_https_context = ssl.create_default_context
    import os
    os.environ["SSL_CERT_FILE"] = certifi.where()
    os.environ["REQUESTS_CA_BUNDLE"] = certifi.where()

    macro = {}
    start_short = (datetime.today() - timedelta(days=10)).strftime("%Y-%m-%d")
    start_100   = (datetime.today() - timedelta(days=100)).strftime("%Y-%m-%d")
    start_60    = (datetime.today() - timedelta(days=60)).strftime("%Y-%m-%d")

    # ── 1순위: pykrx — KOSPI/KOSDAQ (KRX 공식 데이터, 가장 신뢰성 높음) ────
    try:
        import pandas as pd
        from pykrx import stock as pkrx
        today_str = datetime.today().strftime("%Y%m%d")
        start_pkrx = (datetime.today() - timedelta(days=15)).strftime("%Y%m%d")

        idx_map_pkrx = {
            "1001": ("kospi",  "KOSPI"),
            "2001": ("kosdaq", "KOSDAQ"),
        }
        for code, (key, label) in idx_map_pkrx.items():
            try:
                df_idx = pkrx.get_index_ohlcv_by_date(start_pkrx, today_str, code)
                if not df_idx.empty:
                    close_col = "종가" if "종가" in df_idx.columns else df_idx.columns[0]
                    series = df_idx[close_col].dropna()
                    price_now  = float(series.iloc[-1])
                    price_prev = float(series.iloc[-2]) if len(series) >= 2 else price_now
                    chg_pct = (price_now / price_prev - 1) * 100
                    macro[key]          = round(price_now, 2)
                    macro[f"{key}_chg"] = round(chg_pct, 2)
                    print(f"  ✓ {label} (pykrx): {price_now:,.2f}  ({chg_pct:+.2f}%)")
                    # KOSPI MA60
                    if code == "1001":
                        ma60 = float(series.rolling(min(60, len(series))).mean().iloc[-1])
                        trend = "상승" if price_now > ma60 else "하락"
                        macro["kospi_ma60"]  = round(ma60, 0)
                        macro["kospi_zone"]  = f"KOSPI {trend}추세 ({price_now:,.0f} / MA60 {ma60:,.0f})"
            except Exception as e:
                print(f"  [경고] {label} (pykrx): {type(e).__name__}: {e}")
    except ImportError:
        print("  [경고] pykrx 미설치 — pip install pykrx")
    except Exception as e:
        print(f"  [경고] pykrx 초기화 실패: {e}")

    # ── 2순위: FDR — 글로벌 지수 (S&P500/NASDAQ/NASDAQ100) + 미수집 국내 지수 보완 ──
    fdr_index_map = {
        "US500": ("sp500",     "S&P500"),
        "IXIC":  ("nasdaq",    "NASDAQ"),
        "NDX":   ("nasdaq100", "NASDAQ100"),
    }
    # KOSPI/KOSDAQ가 pykrx에서 수집 실패한 경우 FDR 시도
    if "kospi" not in macro:
        fdr_index_map["KS11"] = ("kospi", "KOSPI")
    if "kosdaq" not in macro:
        fdr_index_map["KQ11"] = ("kosdaq", "KOSDAQ")

    for fdr_code, (key, label) in fdr_index_map.items():
        try:
            df = fdr.DataReader(fdr_code, start_short)
            close_col = next((c for c in df.columns if c.lower() in ("close","종가")), df.columns[0])
            series = df[close_col].dropna()
            price_now  = float(series.iloc[-1])
            price_prev = float(series.iloc[-2]) if len(series) >= 2 else price_now
            chg_pct    = (price_now / price_prev - 1) * 100
            macro[key]          = round(price_now, 2)
            macro[f"{key}_chg"] = round(chg_pct, 2)
            print(f"  ✓ {label} (FDR): {price_now:,.2f}  ({chg_pct:+.2f}%)")
            if fdr_code == "KS11" and "kospi_zone" not in macro:
                ma60 = float(series.rolling(min(60, len(series))).mean().iloc[-1])
                trend = "상승" if price_now > ma60 else "하락"
                macro["kospi_ma60"] = round(ma60, 0)
                macro["kospi_zone"] = f"KOSPI {trend}추세 ({price_now:,.0f} / MA60 {ma60:,.0f})"
        except Exception as e:
            print(f"  [경고] {label} ({fdr_code}): {e}")

    if "kospi_zone" not in macro:
        macro["kospi_zone"] = "조회 실패"

    # ── FRED: 금리·환율 ───────────────────────────────────────────────────
    fred_map = {
        "DFF":      "base_rate_us",   # 미국 기준금리(FFR)
        "DGS10":    "us_10y_yield",   # 미국 10년 국채금리
        "DEXKOUS":  "usdkrw",         # USD/KRW 환율
        "CPIAUCSL": "cpi_us",         # 미국 CPI
    }
    for fred_code, key in fred_map.items():
        try:
            df = fdr.DataReader(f"FRED:{fred_code}", start_60)
            val = float(df.iloc[-1, 0])
            macro[key] = round(val, 4)
            print(f"  ✓ {fred_code}: {val}")
        except Exception as e:
            print(f"  [경고] {fred_code}: {e}")

    # ── 3순위 폴백: yfinance (FDR/FRED 실패 시 글로벌 지수·환율 보완) ─────────
    # 개선 2026-06-30: FDR 불안정 시 yfinance로 보완, 매크로 판단 품질 안정화
    _yf_needed = {k for k in ["sp500","nasdaq","nasdaq100","usdkrw","base_rate_us","us_10y_yield"]
                  if k not in macro}
    if _yf_needed:
        try:
            import yfinance as yf
            _yf_map = {
                "^GSPC":  ("sp500",       "S&P500"),
                "^IXIC":  ("nasdaq",      "NASDAQ"),
                "^NDX":   ("nasdaq100",   "NASDAQ100"),
                "KRW=X":  ("usdkrw",      "USD/KRW"),
                "^TNX":   ("us_10y_yield","미국10Y금리"),
                "^IRX":   ("base_rate_us","미국단기금리(참고)"),
            }
            for yf_sym, (key, label) in _yf_map.items():
                if key not in _yf_needed:
                    continue
                try:
                    ticker_obj = yf.Ticker(yf_sym)
                    hist = ticker_obj.history(period="5d")
                    if hist.empty:
                        continue
                    val = float(hist["Close"].dropna().iloc[-1])
                    # ^IRX(13주 T-bill) → 연환산 % 근사치 (실제 FFR과 유사)
                    if yf_sym == "^IRX":
                        val = round(val, 2)
                    elif yf_sym == "^TNX":
                        val = round(val, 3)
                    else:
                        val = round(val, 2)
                    macro[key] = val
                    print(f"  ✓ {label} (yfinance 폴백): {val:,.2f}")
                except Exception as e:
                    print(f"  [경고] {label} (yfinance): {e}")
        except ImportError:
            print("  [안내] yfinance 미설치 — pip install yfinance 시 글로벌 지수 폴백 사용 가능")

    # ── 4순위 폴백: 전일 캐시 값 (yfinance도 실패 시 사용) ──────────────────
    # 당일 조회 실패 항목에 한해 어제 저장된 summary JSON에서 값을 복구
    # 표기: None 대신 "전일값" 플래그 추가 → 리포트에 "(전일 기준)" 표시
    _still_missing = [k for k in ["sp500","nasdaq","nasdaq100","usdkrw","base_rate_us","us_10y_yield"]
                      if k not in macro]
    if _still_missing:
        _cache = _load_macro_cache()
        if _cache:
            for k in _still_missing:
                if k in _cache and _cache[k] is not None:
                    macro[k] = _cache[k]
                    macro[f"{k}_cache"] = True   # 전일 캐시 플래그 — 리포트에서 "(전일 기준)" 표시
                    print(f"  ✓ {k} (전일 캐시): {_cache[k]}  ※ 전일 기준")
        else:
            print("  [안내] 전일 캐시 없음 — 최초 실행이거나 캐시 파일이 없습니다.")

    # ── 절대 원칙: 조회 실패 항목은 None 유지, 절대 임의값 삽입 금지 ──────
    # 한국 기준금리만 예외 (한국은행 공식 발표 고정값, 변경 시 코드 수동 업데이트)
    macro["base_rate_kr"] = 2.75  # 출처: 한국은행 기준금리 (2024-10 인하 후 동결)
    macro["regime"] = _determine_regime(macro)

    # 조회 실패 항목 명시
    missing = [k for k in ["kospi","kosdaq","sp500","nasdaq","nasdaq100",
                            "base_rate_us","us_10y_yield","usdkrw"]
               if k not in macro]
    if missing:
        print(f"  ⚠️  실시간 조회 불가 항목: {missing}")
        print(f"     → 리포트에 '실시간 조회 불가' 표시됩니다.")

    return macro


def _load_macro_cache():
    """가장 최근 summary JSON에서 macro 값 추출 (전일 캐시 역할)"""
    import glob
    script_dir = os.path.dirname(os.path.abspath(__file__))
    data_dir   = os.path.join(script_dir, "..", "data")
    summaries  = sorted(glob.glob(os.path.join(data_dir, "summary_*.json")), reverse=True)
    if not summaries:
        return None
    try:
        with open(summaries[0], encoding="utf-8") as f:
            prev = json.load(f)
        return prev.get("macro", {})
    except Exception:
        return None


def _determine_regime(macro):
    """간단한 매크로 국면 판단 로직"""
    usdkrw = macro.get("usdkrw", 1350)
    base_us = macro.get("base_rate_us", 4.5)
    if base_us > 4.0 and usdkrw > 1380:
        return "고금리·강달러 (방어적 자산 선호)"
    elif base_us > 4.0 and usdkrw <= 1380:
        return "고금리·약달러 (국내 채권 유리)"
    elif base_us <= 4.0 and usdkrw > 1380:
        return "금리인하 전환 + 강달러 (해외 ETF 유리)"
    else:
        return "저금리·약달러 (위험자산 우호)"


def _mock_macro():
    """구조 테스트용 모의 매크로 데이터
    ※ 2026-06-30 WebSearch + 스크린샷 확인값 기준
    """
    return {
        "kospi": 8238.0,         # 출처: Investing.com 2026-06-30
        "kospi_chg": 0.52,
        "kospi_ma60": 7850.0,
        "kospi_zone": "KOSPI 상승추세 (현재 8,238 / MA60 7,850)",
        "kosdaq": 922.97,        # 출처: 증권사 앱 스크린샷 2026-06-30 14:10
        "kosdaq_chg": 0.26,
        "sp500": None,           # 미수집 — 실시간 조회 불가
        "nasdaq": None,
        "nasdaq100": None,
        "base_rate_us": None,    # FRED 조회 실패 시 None 유지 (절대 원칙)
        "us_10y_yield": None,
        "usdkrw": None,
        "base_rate_kr": 2.75,    # 출처: 한국은행 기준금리 (고정값)
        "cpi_us": None,
        "regime": "반도체 주도 강세장 (KOSPI 8,000+, 위험자산 우호)",
    }


# ── 3. 투자자별 매매동향 수집 (pykrx) ────────────────────────────────────────
def collect_investor_flow(mock=False):
    """KRX 투자자별 매매동향 수집 (기관/외국인/개인 × 매도/매수/순매수)
    출처: pykrx stock.get_market_trading_volume_by_investor()
    단위: 백만원 (pykrx 기본 단위)
    """
    if mock:
        return _mock_investor_flow()

    try:
        from pykrx import stock as pkrx
        from datetime import timedelta

        # 가장 최근 영업일 찾기 (오늘 포함 최근 5일 내 첫 영업일)
        today = datetime.today()
        date = today
        for _ in range(7):
            if date.weekday() < 5:  # 0=월요일, 4=금요일
                break
            date -= timedelta(days=1)
        date_str = date.strftime("%Y%m%d")

        result = {}
        for market, key in [("KOSPI", "kospi"), ("KOSDAQ", "kosdaq")]:
            try:
                df = pkrx.get_market_trading_volume_by_investor(date_str, date_str, market)
                if df.empty:
                    # 하루 전 시도
                    prev = date - timedelta(days=1)
                    for _ in range(5):
                        if prev.weekday() < 5:
                            break
                        prev -= timedelta(days=1)
                    df = pkrx.get_market_trading_volume_by_investor(
                        prev.strftime("%Y%m%d"), prev.strftime("%Y%m%d"), market)
                    date_str_used = prev.strftime("%Y%m%d")
                else:
                    date_str_used = date_str

                if not df.empty:
                    row = df.iloc[-1]
                    flow = {}
                    for investor in ["기관합계", "외국인합계", "개인"]:
                        flow[investor] = {}
                        for action in ["매도", "매수", "순매수"]:
                            try:
                                val = row[(action, investor)]
                                flow[investor][action] = int(val)
                            except Exception:
                                flow[investor][action] = 0

                    result[key] = {"date": date_str_used, "flow": flow}
                    foreign_net = flow.get("외국인합계", {}).get("순매수", 0)
                    print(f"  ✓ {market} 투자자 수급: 외국인 순매수 {foreign_net/100:.0f}억원")
                else:
                    print(f"  ⚠️  {market} 투자자 수급: 데이터 없음")

            except Exception as e:
                print(f"  [경고] {market} 투자자 수급 조회 실패: {type(e).__name__}: {e}")

        return result if result else None

    except ImportError:
        print("  [경고] pykrx 미설치 — pip install pykrx")
        return None
    except Exception as e:
        print(f"  [경고] 투자자 수급 수집 실패: {type(e).__name__}: {e}")
        return None


def _mock_investor_flow():
    """테스트용 모의 수급 데이터 (단위: 백만원) — 실제 투자에 절대 사용 금지"""
    return {
        "kospi": {
            "date": datetime.today().strftime("%Y%m%d"),
            "flow": {
                "기관합계":   {"매도": 3_200_000, "매수": 2_850_000, "순매수": -350_000},
                "외국인합계": {"매도": 4_100_000, "매수": 3_780_000, "순매수": -320_000},
                "개인":       {"매도": 5_800_000, "매수": 6_400_000, "순매수":  600_000},
            },
        },
        "kosdaq": {
            "date": datetime.today().strftime("%Y%m%d"),
            "flow": {
                "기관합계":   {"매도": 980_000,  "매수": 870_000,  "순매수": -110_000},
                "외국인합계": {"매도": 520_000,  "매수": 490_000,  "순매수":  -30_000},
                "개인":       {"매도": 2_400_000, "매수": 2_550_000, "순매수":  150_000},
            },
        },
    }


# ── 4. ETF 중복도 계산 ────────────────────────────────────────────────────
def collect_overlap(mock=False):
    """ETF 간 구성종목 중복도 (etf-it 또는 모의 데이터)"""
    if mock:
        return _mock_overlap()
    # etf-it 라이브러리 또는 직접 크롤링으로 확장 예정
    print("  [INFO] ETF 중복도 — 현재 모의값 사용 (추후 etf-it 연동)")
    return _mock_overlap()


def _mock_overlap():
    return {
        "top_overlap_pct": 42.0,
        "top_names": ["엔비디아", "TSMC", "삼성전자", "SK하이닉스", "마이크로소프트"],
        "note": "HBM반도체·AI전력·AI테크TOP10 간 반도체 종목 중복 높음",
    }


# ── 4. 요약 JSON 조립 ────────────────────────────────────────────────────
def build_summary_json(etf_metrics, macro, overlap, investor_flow=None):
    total_value = sum(h["value"] for h in HOLDINGS)
    risk_value  = sum(h["value"] for h in HOLDINGS if h["class"] == "risk")
    safe_value  = sum(h["value"] for h in HOLDINGS if h["class"] == "safe")
    cash_value  = next((h["value"] for h in HOLDINGS if h["ticker"] == "CASH"), 0)

    risk_ratio = round(risk_value / total_value * 100, 2)

    # 위험자산 한도 경보 레벨
    if risk_ratio >= 70:
        dc_alert = "🔴 한도 초과 — 즉시 매도 필요"
    elif risk_ratio >= 68:
        dc_alert = "🟠 한도 임박 — 신규 매수 금지"
    else:
        dc_alert = "🟢 정상"

    # ETF 메트릭을 ticker 키로 빠르게 조회
    metrics_map = {m["ticker"]: m for m in etf_metrics}

    holdings_out = []
    for h in HOLDINGS:
        m = metrics_map.get(h["ticker"], {})
        entry = {
            "ticker": h["ticker"],
            "name": h["name"],
            "class": h["class"],
            "weight": round(h["value"] / total_value * 100, 2),
            "value": h["value"],
            "cost": h["cost"],
            "profit": h["profit"],
            "profit_rate": round(h["profit"] / h["cost"] * 100, 2) if h["cost"] > 0 else 0,
            "leverage_or_inverse": h["leverage_or_inverse"],
        }
        if m:
            entry["price"] = m.get("price")
            entry["momentum_3m"] = m.get("momentum_3m")
            entry["momentum_1m"] = m.get("momentum_1m")
            entry["mdd_6m"] = m.get("mdd_6m")
            entry["vol_annualized"] = m.get("vol_annualized")
            entry["expense_ratio"] = m.get("expense_ratio")
        holdings_out.append(entry)

    summary = {
        "as_of": datetime.now().strftime("%Y-%m-%dT%H:%M:%S+09:00"),
        "total_value": total_value,
        "total_cost": sum(h["cost"] for h in HOLDINGS),
        "total_profit": sum(h["profit"] for h in HOLDINGS),
        "cash": cash_value,
        "risk_asset_ratio": risk_ratio,
        "safe_asset_ratio": round(safe_value / total_value * 100, 2),
        "dc_constraint": {
            "risk_limit_pct": 70.0,
            "current_risk_pct": risk_ratio,
            "headroom_pct": round(70.0 - risk_ratio, 2),
            "alert": dc_alert,
        },
        "holdings": holdings_out,
        "overlap": overlap,
        "macro": macro,
        "investor_flow": investor_flow,   # 투자자별 매매동향 (None이면 조회 실패)
        "valuation": {"attractiveness_index": "unknown"},
        "_meta": {"mock": False},         # run() 에서 mock 여부 설정
    }
    return summary


# ── 5. 실행 진입점 ────────────────────────────────────────────────────────
def run(mock=False, output_dir="."):
    mode = "MOCK" if mock else "LIVE"
    print(f"\n{'='*55}")
    print(f"  DC형 퇴직연금 데이터 파이프라인  [{mode} 모드]")
    print(f"  {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"{'='*55}")

    print("\n[1/3] ETF 시세·지표 수집 중...")
    etf_metrics = collect_etf_metrics(mock=mock)

    print("\n[2/3] 매크로 지표 수집 중...")
    macro = collect_macro(mock=mock)

    print("\n[3/4] ETF 중복도 분석 중...")
    try:
        from layer1_overlap import analyze_portfolio_overlap
        overlap = analyze_portfolio_overlap(HOLDINGS)
        if not overlap.get("pairs"):
            raise ValueError("중복도 데이터 없음")
    except Exception:
        overlap = collect_overlap(mock=mock)

    print("\n[4/4] 투자자별 매매동향 수집 중...")
    investor_flow = collect_investor_flow(mock=mock)

    print("\n[통합] 요약 JSON 생성 중...")
    summary = build_summary_json(etf_metrics, macro, overlap, investor_flow=investor_flow)
    summary["_meta"]["mock"] = mock   # mock 여부 전파 → 리포트 배너 표시용

    # DC 제약 경보 출력
    dc = summary["dc_constraint"]
    print(f"\n{'─'*55}")
    print(f"  ▶ 총 평가액:   {summary['total_value']:>15,.0f}원")
    print(f"  ▶ 총 수익금:   {summary['total_profit']:>15,.0f}원")
    print(f"  ▶ 위험자산:    {dc['current_risk_pct']:>5.1f}%  {dc['alert']}")
    print(f"  ▶ 여유 한도:   {dc['headroom_pct']:>5.2f}%p")
    print(f"  ▶ 매크로 국면: {macro.get('regime','?')}")
    print(f"{'─'*55}\n")

    # JSON 저장
    timestamp = datetime.now().strftime("%Y%m%d_%H%M")
    filename = os.path.join(output_dir, f"summary_{timestamp}.json")
    with open(filename, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    print(f"  ✓ 저장 완료: {filename}")
    return summary


if __name__ == "__main__":
    mock = "--mock" in sys.argv
    # 출력 디렉토리: 스크립트 위치의 ../data/
    script_dir = os.path.dirname(os.path.abspath(__file__))
    out_dir = os.path.join(script_dir, "..", "data")
    os.makedirs(out_dir, exist_ok=True)
    run(mock=mock, output_dir=out_dir)
