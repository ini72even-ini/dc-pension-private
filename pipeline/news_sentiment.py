"""
뉴스 감성 분석 v1.0 — Phase C-2
DC형 퇴직연금 ETF 투자 시스템

■ 데이터 소스 (우선순위 순)
  1. 네이버 뉴스 검색 API (NAVER_CLIENT_ID, NAVER_CLIENT_SECRET 환경변수 필요)
  2. 네이버 금융 모바일 RSS 폴백
  3. 네이버 금융 HTML 크롤링 폴백

■ API 키 설정 (환경변수)
  NAVER_CLIENT_ID=your_id         # https://developers.naver.com (무료)
  NAVER_CLIENT_SECRET=your_secret

■ 감성 분류 (규칙 기반 + 키워드 가중치)
  긍정 키워드: 급등, 상승, 돌파, 호실적, 매수, 강세, 반등, 최고, 신고가, ...
  부정 키워드: 급락, 하락, 우려, 리스크, 규제, 약세, 최저, 매도, 공포, ...

■ 출력: {ticker: score(0~10)} — 감성 중립=5점, 극긍정=10점, 극부정=0점

■ 캐시: data/sentiment_cache.json (6시간 유효)
"""

import json
import os
import re
import sys
from datetime import date, datetime, timedelta
from typing import Optional
import urllib.parse
import urllib.request

PIPELINE_DIR   = os.path.dirname(os.path.abspath(__file__))
DATA_DIR       = os.path.join(PIPELINE_DIR, "..", "data")
CACHE_PATH     = os.path.join(DATA_DIR, "sentiment_cache.json")

os.makedirs(DATA_DIR, exist_ok=True)

# API 키
NAVER_CLIENT_ID     = os.environ.get("NAVER_CLIENT_ID", "")
NAVER_CLIENT_SECRET = os.environ.get("NAVER_CLIENT_SECRET", "")

CACHE_TTL_HOURS = 6

# ── 감성 키워드 ────────────────────────────────────────────────────────────────
POSITIVE_KEYWORDS = {
    "급등": 1.5, "급반등": 1.5, "신고가": 1.5, "돌파": 1.2,
    "상승": 1.0, "강세": 1.0, "호실적": 1.3, "매수": 0.8,
    "수혜": 1.2, "성장": 0.8, "기대": 0.7, "기회": 0.8,
    "사상 최고": 1.5, "연고점": 1.3, "반등": 1.0,
    "훈풍": 1.0, "긍정적": 0.8, "낙관": 0.9, "호조": 1.0,
    "최대 실적": 1.3, "수주": 0.9, "투자 확대": 0.8,
    "상향": 0.9, "목표주가 상향": 1.2, "Buy": 0.8, "Strong Buy": 1.2,
}

NEGATIVE_KEYWORDS = {
    "급락": 1.5, "폭락": 1.8, "신저가": 1.5, "붕괴": 1.8,
    "하락": 1.0, "약세": 1.0, "우려": 0.8, "리스크": 0.7,
    "불안": 0.8, "매도": 0.8, "규제": 0.9, "제재": 1.0,
    "적자": 1.2, "손실": 1.0, "경고": 1.0, "위기": 1.3,
    "공포": 1.2, "비관": 0.9, "위험": 0.8, "부진": 0.9,
    "목표주가 하향": 1.2, "Sell": 0.8, "Underperform": 1.0,
    "침체": 1.2, "수요 감소": 1.0, "실망": 0.8,
}

# ── ETF별 검색 키워드 ─────────────────────────────────────────────────────────
ETF_SEARCH_KEYWORDS = {
    # 국내주식
    "069500": ["코스피 ETF", "코스피 전망", "한국 증시"],
    "102110": ["코스피 ETF", "코스피 전망", "한국 증시"],
    "229200": ["코스닥 ETF", "코스닥 전망", "코스닥150"],
    "310970": ["코스닥 ETF", "코스닥 전망", "코스닥150"],
    "091160": ["반도체 ETF", "삼성전자 반도체", "SK하이닉스"],
    "266410": ["반도체 ETF", "KRX반도체", "SK하이닉스 주가"],
    "489250": ["로봇 ETF", "로봇 산업", "두산로보틱스"],
    "453810": ["AI전력 ETF", "전력 인프라", "HD현대일렉트릭"],
    "227540": ["헬스케어 ETF", "바이오 ETF", "셀트리온 주가"],
    "278540": ["2차전지 ETF", "배터리 ETF", "LG에너지솔루션"],
    "139270": ["금융 ETF", "은행주", "KB금융 신한지주"],
    "266160": ["배당 ETF", "배당성장 ETF", "삼성전자 배당"],
    # 해외지수
    "360750": ["미국 S&P500", "나스닥 전망", "미국 증시"],
    "133690": ["나스닥100 ETF", "QQQ 전망", "미국 빅테크"],
    "195930": ["유럽 주식 ETF", "유로스탁스", "ECB 정책"],
    "241180": ["일본 주식 ETF", "닛케이 전망", "BOJ 금리"],
    "385510": ["인도 ETF", "인도 주식 전망", "니프티50"],
    "381180": ["중국 ETF", "중국 주식 전망", "A주"],
    "251350": ["선진국 ETF", "MSCI World", "글로벌 주식"],
    # 해외테마
    "442580": ["HBM 반도체", "글로벌 AI반도체", "엔비디아 HBM"],
    "485540": ["AI 테크 ETF", "엔비디아 주가", "미국AI빅테크"],
    "461550": ["AI 로봇 ETF", "글로벌 로봇", "엔비디아 AI"],
    "381170": ["글로벌 헬스케어", "바이오 글로벌", "일라이릴리"],
    "453830": ["미국 전력 ETF", "AI 인프라 ETF", "데이터센터 전력"],
}

# 섹터/티어별 기본 키워드 (ETF 미매핑 시)
TIER_KEYWORDS = {
    "국내주식": ["한국 증시", "코스피 전망"],
    "해외지수": ["미국 증시", "글로벌 주식"],
    "해외테마": ["AI 테마", "글로벌 테마 ETF"],
}


# ══════════════════════════════════════════════════════════════════════════════
# 캐시 관리
# ══════════════════════════════════════════════════════════════════════════════

def _load_cache() -> dict:
    if os.path.exists(CACHE_PATH):
        with open(CACHE_PATH, encoding="utf-8") as f:
            return json.load(f)
    return {}


def _save_cache(data: dict):
    data["_cached_at"] = datetime.now().isoformat()
    with open(CACHE_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def _cache_valid(cache: dict) -> bool:
    cached_at = cache.get("_cached_at")
    if not cached_at:
        return False
    try:
        dt = datetime.fromisoformat(cached_at)
        return (datetime.now() - dt).total_seconds() < CACHE_TTL_HOURS * 3600
    except Exception:
        return False


# ══════════════════════════════════════════════════════════════════════════════
# 뉴스 수집
# ══════════════════════════════════════════════════════════════════════════════

def _fetch_naver_api(query: str, display: int = 10) -> list[str]:
    """
    네이버 뉴스 검색 API 호출.
    반환: 헤드라인 문자열 리스트
    """
    if not NAVER_CLIENT_ID or not NAVER_CLIENT_SECRET:
        return []
    try:
        import ssl, certifi
        ctx = ssl.create_default_context(cafile=certifi.where())
        encoded = urllib.parse.quote(query)
        url = f"https://openapi.naver.com/v1/search/news.json?query={encoded}&display={display}&sort=date"
        req = urllib.request.Request(url, headers={
            "X-Naver-Client-Id":     NAVER_CLIENT_ID,
            "X-Naver-Client-Secret": NAVER_CLIENT_SECRET,
            "Accept": "application/json",
        })
        with urllib.request.urlopen(req, context=ctx, timeout=8) as r:
            data = json.loads(r.read())
        items = data.get("items", [])
        # HTML 태그 제거 후 제목+설명 반환
        headlines = []
        for item in items:
            title = re.sub(r"<[^>]+>", "", item.get("title", ""))
            desc  = re.sub(r"<[^>]+>", "", item.get("description", ""))
            headlines.append(f"{title} {desc}")
        return headlines
    except Exception as e:
        print(f"  [네이버API] '{query}' 실패: {e}")
        return []


def _fetch_naver_rss_fallback(query: str) -> list[str]:
    """
    네이버 뉴스 RSS 폴백 (API 키 없을 때).
    반환: 헤드라인 문자열 리스트 (최대 10개)
    """
    try:
        import ssl, certifi, urllib.request
        ctx = ssl.create_default_context(cafile=certifi.where())
        encoded = urllib.parse.quote(query)
        url = f"https://finance.naver.com/news/news_search.naver?q={encoded}&sm=top_hty&field=0"
        req = urllib.request.Request(url, headers={
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36",
        })
        with urllib.request.urlopen(req, context=ctx, timeout=8) as r:
            html = r.read().decode("cp949", errors="ignore")

        # 제목 패턴 추출 (class="articleSubject" 또는 링크 텍스트)
        titles = re.findall(r'<a[^>]+class="[^"]*subject[^"]*"[^>]*>([^<]+)</a>', html)
        if not titles:
            titles = re.findall(r'class="articleSubject"[^>]*>\s*<a[^>]*>([^<]+)</a>', html)
        return [t.strip() for t in titles[:10] if t.strip()]
    except Exception:
        return []


def fetch_headlines_for_query(query: str) -> list[str]:
    """단일 쿼리의 뉴스 헤드라인 수집 (API → RSS 폴백)."""
    headlines = _fetch_naver_api(query, display=10)
    if not headlines:
        headlines = _fetch_naver_rss_fallback(query)
    return headlines


# ══════════════════════════════════════════════════════════════════════════════
# 감성 점수 계산
# ══════════════════════════════════════════════════════════════════════════════

def _calc_text_sentiment(texts: list[str]) -> float:
    """
    텍스트 리스트의 평균 감성 점수 계산.
    반환: -1.0 (극부정) ~ +1.0 (극긍정)
    """
    if not texts:
        return 0.0

    total_pos = 0.0
    total_neg = 0.0
    total_weight = 0.0

    for text in texts:
        text_lower = text.lower()
        pos = sum(w for kw, w in POSITIVE_KEYWORDS.items() if kw in text)
        neg = sum(w for kw, w in NEGATIVE_KEYWORDS.items() if kw in text)
        total_pos += pos
        total_neg += neg
        total_weight += max(1.0, pos + neg)

    if total_weight == 0:
        return 0.0

    # 정규화: -1 ~ +1
    raw = (total_pos - total_neg) / total_weight
    return max(-1.0, min(1.0, raw))


def _sentiment_to_score(sentiment: float, max_pts: float = 10.0) -> float:
    """
    감성 점수 (-1 ~ +1) → ETF 점수 (0 ~ max_pts).
    중립(0) = max_pts * 0.5
    """
    normalized = (sentiment + 1.0) / 2.0  # 0.0 ~ 1.0
    return round(normalized * max_pts, 2)


def _get_keywords_for_etf(etf: dict) -> list[str]:
    """ETF 딕셔너리에서 검색 키워드 결정."""
    ticker = etf["ticker"]
    if ticker in ETF_SEARCH_KEYWORDS:
        return ETF_SEARCH_KEYWORDS[ticker]
    tier = etf.get("tier", "국내주식")
    return TIER_KEYWORDS.get(tier, ["ETF 전망"])


def get_sentiment_scores(universe: list, score_weights: dict) -> dict:
    """
    ETF 유니버스 전체의 뉴스 감성 점수 계산.

    Args:
        universe:      etf_screener.ETF_UNIVERSE 형식
        score_weights: etf_screener.SCORE_WEIGHTS 형식

    Returns:
        {ticker: sentiment_score(float)} — 0 ~ max_pts(보통 10)
    """
    cache = _load_cache()
    if _cache_valid(cache) and "scores" in cache:
        print("  [감성] 캐시 사용 (당일 데이터)")
        scores = cache["scores"]
        # 유니버스에 없는 티커는 중립으로 처리
        result = {}
        for etf in universe:
            ticker  = etf["ticker"]
            tier    = etf.get("tier", "국내주식")
            w       = score_weights.get(tier, {})
            max_pts = w.get("sentiment", 10)
            if ticker in scores:
                # cache에는 raw ratio(-1~1)가 저장됨 → pts 변환 필요
                result[ticker] = _sentiment_to_score(scores[ticker], max_pts)
            else:
                result[ticker] = max_pts * 0.5
        return result

    if not NAVER_CLIENT_ID:
        print("  [감성] NAVER_CLIENT_ID 미설정 — 중립 감성 스코어 적용")

    # 쿼리별 헤드라인 수집 (중복 쿼리 방지)
    query_cache: dict[str, list] = {}
    ticker_sentiments: dict[str, float] = {}

    for etf in universe:
        tier = etf.get("tier", "국내주식")
        if tier == "안전자산":
            ticker_sentiments[etf["ticker"]] = 0.0
            continue

        keywords = _get_keywords_for_etf(etf)
        headlines = []
        for kw in keywords[:2]:  # 최대 2개 쿼리 (API 쿼터 절약)
            if kw not in query_cache:
                query_cache[kw] = fetch_headlines_for_query(kw)
            headlines.extend(query_cache[kw])

        sentiment = _calc_text_sentiment(headlines) if headlines else 0.0
        ticker_sentiments[etf["ticker"]] = sentiment

    # 캐시 저장
    _save_cache({"scores": ticker_sentiments})

    # max_pts 적용
    result = {}
    for etf in universe:
        ticker  = etf["ticker"]
        tier    = etf.get("tier", "국내주식")
        w       = score_weights.get(tier, {})
        max_pts = w.get("sentiment", 10)
        raw_sentiment = ticker_sentiments.get(ticker, 0.0)
        result[ticker] = _sentiment_to_score(raw_sentiment, max_pts)

    return result


# ══════════════════════════════════════════════════════════════════════════════
# 감성 요약 (보고서용)
# ══════════════════════════════════════════════════════════════════════════════

def get_sector_sentiment_summary(universe: list, scores: dict) -> dict:
    """
    티어별 평균 감성 점수 집계 (layer4_report.py 보고서 포함용).
    반환: {"국내주식": float, "해외지수": float, "해외테마": float}
    """
    tier_groups: dict[str, list] = {}
    for etf in universe:
        tier = etf.get("tier", "국내주식")
        if tier == "안전자산":
            continue
        sc = scores.get(etf["ticker"])
        if sc is not None:
            tier_groups.setdefault(tier, []).append(sc)

    return {tier: round(sum(vals) / len(vals), 2)
            for tier, vals in tier_groups.items() if vals}


# ══════════════════════════════════════════════════════════════════════════════
# 메인 (독립 실행용)
# ══════════════════════════════════════════════════════════════════════════════

def main():
    print(f"\n{'='*55}")
    print(f"  뉴스 감성 분석 v1.0")
    print(f"  {datetime.now().strftime('%Y-%m-%d %H:%M')}")
    print(f"{'='*55}")

    print(f"\n  API 키 상태:")
    print(f"  NAVER_CLIENT_ID:     {'✅ 설정됨' if NAVER_CLIENT_ID else '❌ 미설정'}")
    print(f"  NAVER_CLIENT_SECRET: {'✅ 설정됨' if NAVER_CLIENT_SECRET else '❌ 미설정'}")

    if not NAVER_CLIENT_ID:
        print("\n  ⚠️  API 키 없음 — 네이버 RSS 폴백으로 테스트합니다.")
        print("  네이버 개발자센터 등록: https://developers.naver.com")

    # 테스트 쿼리
    test_queries = ["반도체 ETF", "미국 S&P500", "AI 테마 ETF"]
    for q in test_queries:
        print(f"\n  🔍 '{q}' 뉴스:")
        heads = fetch_headlines_for_query(q)
        if heads:
            for h in heads[:3]:
                print(f"    • {h[:60]}")
            sentiment = _calc_text_sentiment(heads)
            score = _sentiment_to_score(sentiment)
            print(f"    감성: {sentiment:+.3f}  →  {score:.1f}점/10점")
        else:
            print("    헤드라인 없음 (중립 5점 적용)")
    print()


if __name__ == "__main__":
    main()
