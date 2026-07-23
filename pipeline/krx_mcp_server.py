#!/usr/bin/env python3
"""
KRX MCP Server
pykrx 기반 한국 주식·ETF 가격 데이터를 Claude에 직접 제공하는 MCP 서버.

설치:
    pip install mcp pykrx

실행 (직접):
    python pipeline/krx_mcp_server.py

Claude 플러그인에서 자동 실행됨 (.mcp.json 참조).
"""

import os as _os
from mcp.server.fastmcp import FastMCP

# ── pykrx import-time 로그인 스팸 방지 ───────────────────────────────────────
# webio.py는 모듈 최상위에서 build_krx_session()을 호출.
# KRX_ID/KRX_PW가 있으면 import 즉시 로그인 시도 → 실패 시 매 API 호출마다 재시도.
# 해결: import 전 env 제거 → import 후 복원 → 1회 제어 로그인 후 get_auth_session 패치.
_krx_id = _os.environ.pop("KRX_ID", None)
_krx_pw = _os.environ.pop("KRX_PW", None)
from pykrx import stock
if _krx_id: _os.environ["KRX_ID"] = _krx_id
if _krx_pw: _os.environ["KRX_PW"] = _krx_pw

# 1회 로그인 시도 후 실패 시 get_auth_session 패치 (재시도 스팸 완전 차단)
try:
    import io as _io, contextlib as _ctx
    from pykrx.website.comm import auth as _krx_auth
    if _krx_id and _krx_pw:
        _buf = _io.StringIO()
        with _ctx.redirect_stdout(_buf), _ctx.redirect_stderr(_buf):
            _sess = _krx_auth.build_krx_session(_krx_id, _krx_pw)
        if _sess is not None:
            _krx_auth._auth_session = _sess
        else:
            _krx_auth.get_auth_session = lambda: None  # anonymous fallback 유지
    else:
        _krx_auth.get_auth_session = lambda: None
except Exception:
    pass

from datetime import date, timedelta
import json

mcp = FastMCP("krx-stock-server")


def _latest_trading_day(ticker: str, max_lookback: int = 5) -> tuple[str, int]:
    """가장 최근 거래일의 종가를 반환. (날짜문자열 YYYYMMDD, 종가)"""
    today = date.today()
    for delta in range(max_lookback):
        d = (today - timedelta(days=delta)).strftime("%Y%m%d")
        try:
            df = stock.get_market_ohlcv(d, d, ticker)
            if df is not None and not df.empty:
                close = int(df.iloc[0]["종가"])
                if close > 0:
                    return d, close
        except Exception:
            continue
    return "", 0


@mcp.tool()
def get_price(ticker: str) -> str:
    """
    한국 주식·ETF의 최근 거래일 종가를 조회한다.

    Args:
        ticker: 종목코드 (예: "005930", "442580")

    Returns:
        JSON 문자열 {"ticker", "date", "close", "currency"}
    """
    d, close = _latest_trading_day(ticker)
    if not close:
        return json.dumps({"error": f"[{ticker}] 최근 5거래일 데이터 없음"}, ensure_ascii=False)
    return json.dumps({"ticker": ticker, "date": d, "close": close, "currency": "KRW"}, ensure_ascii=False)


@mcp.tool()
def get_prices_batch(tickers: list[str]) -> str:
    """
    여러 종목의 종가를 한 번에 조회한다.

    Args:
        tickers: 종목코드 리스트 (예: ["005930", "442580", "360750"])

    Returns:
        JSON 문자열 — 종목코드를 키로 하는 dict
    """
    result = {}
    for ticker in tickers:
        d, close = _latest_trading_day(ticker)
        if close:
            result[ticker] = {"date": d, "close": close, "currency": "KRW"}
        else:
            result[ticker] = {"error": "데이터 없음"}
    return json.dumps(result, ensure_ascii=False)


@mcp.tool()
def get_ohlcv(ticker: str, from_date: str, to_date: str) -> str:
    """
    기간별 OHLCV(시가·고가·저가·종가·거래량)를 조회한다.

    Args:
        ticker: 종목코드 (예: "005930")
        from_date: 시작일 YYYYMMDD (예: "20260101")
        to_date:   종료일 YYYYMMDD (예: "20260630")

    Returns:
        JSON 문자열 — 날짜별 OHLCV 리스트
    """
    try:
        df = stock.get_market_ohlcv(from_date, to_date, ticker)
        if df is None or df.empty:
            return json.dumps({"error": f"[{ticker}] {from_date}~{to_date} 데이터 없음"}, ensure_ascii=False)
        df.index = df.index.strftime("%Y-%m-%d")
        records = df.rename(columns={
            "시가": "open", "고가": "high", "저가": "low",
            "종가": "close", "거래량": "volume"
        })[["open", "high", "low", "close", "volume"]].to_dict(orient="index")
        return json.dumps({"ticker": ticker, "data": records}, ensure_ascii=False)
    except Exception as e:
        return json.dumps({"error": str(e)}, ensure_ascii=False)


@mcp.tool()
def get_portfolio_prices(holdings_config_path: str = "") -> str:
    """
    holdings_config.json의 모든 보유 종목 현재가를 일괄 조회한다.
    경로를 비워두면 기본 경로(data/holdings_config.json)를 사용한다.

    Returns:
        JSON 문자열 — {ticker: {name, date, close, currency}} dict
    """
    import os

    if not holdings_config_path:
        # 이 파일 기준 상대 경로
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        holdings_config_path = os.path.join(base, "data", "holdings_config.json")

    try:
        with open(holdings_config_path, encoding="utf-8") as f:
            config = json.load(f)
    except Exception as e:
        return json.dumps({"error": f"holdings_config.json 로딩 실패: {e}"}, ensure_ascii=False)

    holdings = config.get("holdings", [])
    result = {}
    for h in holdings:
        ticker = h.get("ticker", "")
        name = h.get("name", ticker)
        if not ticker:
            continue
        d, close = _latest_trading_day(ticker)
        if close:
            result[ticker] = {"name": name, "date": d, "close": close, "currency": "KRW"}
        else:
            result[ticker] = {"name": name, "error": "KRX 데이터 없음"}

    return json.dumps(result, ensure_ascii=False, indent=2)


@mcp.tool()
def get_market_index(index: str = "KOSPI") -> str:
    """
    KOSPI 또는 KOSDAQ 지수의 최근 값을 조회한다.

    Args:
        index: "KOSPI" 또는 "KOSDAQ"

    Returns:
        JSON 문자열 {"index", "date", "close"}
    """
    ticker_map = {"KOSPI": "1001", "KOSDAQ": "2001"}
    ticker = ticker_map.get(index.upper(), "1001")
    today = date.today()
    for delta in range(5):
        d = (today - timedelta(days=delta)).strftime("%Y%m%d")
        try:
            df = stock.get_index_ohlcv(d, d, ticker)
            if df is not None and not df.empty:
                close = float(df.iloc[0]["종가"])
                if close > 0:
                    return json.dumps({"index": index.upper(), "date": d, "close": close}, ensure_ascii=False)
        except Exception:
            continue
    return json.dumps({"error": f"{index} 지수 데이터 없음"}, ensure_ascii=False)


if __name__ == "__main__":
    mcp.run(transport="stdio")
