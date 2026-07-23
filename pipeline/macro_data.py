"""
매크로 데이터 파이프라인 v1.0 — Phase C-1
DC형 퇴직연금 ETF 투자 시스템

■ 데이터 소스
  - FRED API: 미국 10Y 국채(DGS10), 기준금리(FEDFUNDS), CPI(CPIAUCSL), GDP 성장률(A191RL1Q225SBEA)
  - ECOS API: 한국 국고채 3Y/10Y (한국은행 경제통계시스템)
  - pykrx: 원달러 환율 (KRW/USD)

■ 매크로 팩터 점수화 (ETF 티어별 가중치 다름)
  - 국내주식: 15점 만점  → 국내 금리·환율·경기 환경 반영
  - 해외지수: 35점 만점  → 미국 금리·GDP·달러 지수 중심 (비중 최대)
  - 해외테마: 15점 만점  → 미국 금리+테마별 매크로 민감도

■ API 키 설정 (환경변수 또는 .env 파일)
  FRED_API_KEY=your_key   # https://fred.stlouisfed.org/docs/api/api_key.html (무료)
  ECOS_API_KEY=your_key   # https://ecos.bok.or.kr/api/#/DevNote/guideFor (무료)

■ 캐시: data/macro_cache.json (당일 1회만 API 호출)

■ 미구성 시 동작: 중립값(0.5배율) 반환, 경고 출력
"""

import json
import os
import sys
from datetime import date, datetime, timedelta
from typing import Optional

PIPELINE_DIR  = os.path.dirname(os.path.abspath(__file__))
DATA_DIR      = os.path.join(PIPELINE_DIR, "..", "data")
CACHE_PATH    = os.path.join(DATA_DIR, "macro_cache.json")

os.makedirs(DATA_DIR, exist_ok=True)

# ── API 키 ────────────────────────────────────────────────────────────────────
FRED_API_KEY = os.environ.get("FRED_API_KEY", "")
ECOS_API_KEY = os.environ.get("ECOS_API_KEY", "")

# FRED 시리즈 코드
FRED_SERIES = {
    "us10y":  "DGS10",         # 미국 10년 국채 금리 (%)
    "fedfunds": "FEDFUNDS",    # 연준 기준금리 (%)
    "cpi":    "CPIAUCSL",      # 미국 CPI (전년동월비 계산용)
    "gdp":    "A191RL1Q225SBEA",  # 미국 실질 GDP 성장률 (QoQ 연율화, %)
}

# ECOS 통계코드 (한국은행)
ECOS_STAT = {
    "kr3y":  ("817Y002", "010190000"),  # 국고채 3년
    "kr10y": ("817Y002", "010200000"),  # 국고채 10년
}

# 캐시 유효 시간 (시간 단위)
CACHE_TTL_HOURS = 6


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
# FRED API 데이터 수집
# ══════════════════════════════════════════════════════════════════════════════

def _fetch_fred_series(series_id: str, limit: int = 10) -> list:
    """FRED API에서 최근 N개 관측값 반환. 실패 시 []."""
    if not FRED_API_KEY:
        return []
    try:
        import urllib.request, ssl, certifi
        ctx = ssl.create_default_context(cafile=certifi.where())
        from_date = (date.today() - timedelta(days=400)).strftime("%Y-%m-%d")
        url = (f"https://api.stlouisfed.org/fred/series/observations"
               f"?series_id={series_id}&api_key={FRED_API_KEY}&file_type=json"
               f"&observation_start={from_date}&sort_order=desc&limit={limit}")
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, context=ctx, timeout=10) as r:
            data = json.loads(r.read())
        obs = data.get("observations", [])
        # 유효한 수치만 반환 (value != ".")
        return [(o["date"], float(o["value"])) for o in obs if o["value"] != "."]
    except Exception as e:
        print(f"  [FRED] {series_id} 조회 실패: {e}")
        return []


def fetch_fred_data() -> dict:
    """
    FRED 지표 수집.
    반환: {
        "us10y_current": float,      # 현재 미국 10년 금리
        "us10y_3m_ago":  float,      # 90일 전 미국 10년 금리
        "fedfunds":      float,      # 현재 기준금리
        "fedfunds_6m_ago": float,    # 6개월 전 기준금리
        "cpi_yoy":       float,      # 최신 CPI YoY (%)
        "cpi_3m_ago_yoy": float,     # 3개월 전 CPI YoY (%)
        "gdp_growth":    float,      # 최신 GDP 성장률 (QoQ 연율)
    }
    """
    result = {}
    if not FRED_API_KEY:
        print("  [FRED] FRED_API_KEY 미설정 — 중립 매크로 스코어 적용")
        return result

    # 10년 금리
    us10y = _fetch_fred_series("DGS10", 100)
    if us10y:
        result["us10y_current"] = us10y[0][1]
        # 90일 전
        target = date.today() - timedelta(days=90)
        idx = next((i for i, (d, _) in enumerate(us10y)
                    if datetime.strptime(d, "%Y-%m-%d").date() <= target), None)
        result["us10y_3m_ago"] = us10y[idx][1] if idx is not None else us10y[-1][1]

    # 기준금리
    ff = _fetch_fred_series("FEDFUNDS", 8)
    if ff:
        result["fedfunds"]      = ff[0][1]
        result["fedfunds_6m_ago"] = ff[min(5, len(ff)-1)][1]

    # CPI — YoY 계산 (현재 vs 12개월 전)
    cpi = _fetch_fred_series("CPIAUCSL", 18)
    if len(cpi) >= 13:
        result["cpi_yoy"]       = (cpi[0][1] / cpi[12][1] - 1) * 100
        result["cpi_3m_ago_yoy"] = (cpi[3][1] / cpi[15][1] - 1) * 100 if len(cpi) >= 16 else result["cpi_yoy"]

    # GDP 성장률
    gdp = _fetch_fred_series("A191RL1Q225SBEA", 4)
    if gdp:
        result["gdp_growth"] = gdp[0][1]

    return result


# ══════════════════════════════════════════════════════════════════════════════
# ECOS API (한국은행)
# ══════════════════════════════════════════════════════════════════════════════

def fetch_ecos_data() -> dict:
    """
    한국은행 ECOS API에서 국고채 금리 수집.
    반환: {
        "kr3y_current": float,   # 현재 국고채 3년 금리
        "kr3y_3m_ago":  float,
        "kr10y_current": float,  # 현재 국고채 10년 금리
        "kr10y_3m_ago":  float,
    }
    """
    result = {}
    if not ECOS_API_KEY:
        print("  [ECOS] ECOS_API_KEY 미설정 — 한국 금리 중립 적용")
        return result

    from_date = (date.today() - timedelta(days=120)).strftime("%Y%m%d")
    to_date   = date.today().strftime("%Y%m%d")

    for key, (stat_code, item_code) in ECOS_STAT.items():
        try:
            import urllib.request, ssl, certifi
            ctx = ssl.create_default_context(cafile=certifi.where())
            url = (f"https://ecos.bok.or.kr/api/StatisticSearch/{ECOS_API_KEY}/json/kr"
                   f"/1/20/{stat_code}/DD/{from_date}/{to_date}/{item_code}")
            req = urllib.request.Request(url, headers={"Accept": "application/json"})
            with urllib.request.urlopen(req, context=ctx, timeout=10) as r:
                data = json.loads(r.read())
            rows = data.get("StatisticSearch", {}).get("row", [])
            # 날짜 내림차순 정렬
            rows.sort(key=lambda x: x.get("TIME", ""), reverse=True)
            if rows:
                current = float(rows[0]["DATA_VALUE"])
                # 약 90일 전 (영업일 기준 약 63개)
                idx_90 = min(62, len(rows)-1)
                ago_90 = float(rows[idx_90]["DATA_VALUE"])
                result[f"{key}_current"] = current
                result[f"{key}_3m_ago"]  = ago_90
        except Exception as e:
            print(f"  [ECOS] {key} 조회 실패: {e}")

    return result


# ══════════════════════════════════════════════════════════════════════════════
# 매크로 지표 분석 및 점수화
# ══════════════════════════════════════════════════════════════════════════════

def _rate_direction(current: Optional[float], ago: Optional[float],
                    threshold: float = 0.25) -> str:
    """금리 방향 판단. 반환: 'rising', 'falling', 'neutral'"""
    if current is None or ago is None:
        return "neutral"
    diff = current - ago
    if diff > threshold:
        return "rising"
    elif diff < -threshold:
        return "falling"
    return "neutral"


def _cpi_trend(cpi_now: Optional[float], cpi_3m: Optional[float]) -> str:
    """CPI 트렌드. 반환: 'easing', 'rising', 'stable'"""
    if cpi_now is None or cpi_3m is None:
        return "stable"
    if cpi_now < cpi_3m - 0.3:
        return "easing"
    if cpi_now > cpi_3m + 0.3:
        return "rising"
    return "stable"


def _gdp_level(gdp: Optional[float]) -> str:
    """GDP 성장률 수준. 반환: 'strong', 'moderate', 'weak'"""
    if gdp is None:
        return "moderate"
    if gdp >= 3.0:
        return "strong"
    if gdp >= 1.0:
        return "moderate"
    return "weak"


def _fed_stance(ff_now: Optional[float], ff_6m: Optional[float]) -> str:
    """Fed 통화정책 스탠스. 반환: 'easing', 'neutral', 'tightening'"""
    if ff_now is None or ff_6m is None:
        return "neutral"
    diff = ff_now - ff_6m
    if diff < -0.125:
        return "easing"
    if diff > 0.125:
        return "tightening"
    return "neutral"


# ── ETF 티어/섹터별 매크로 민감도 테이블 ─────────────────────────────────────
# 각 매크로 상황(키)이 해당 ETF에 유리(+1), 중립(0), 불리(-1)인지 정의
# 최종 점수 = Σ(상황값 × 민감도) → 정규화

MACRO_SENSITIVITY = {
    # ── 국내지수 (코스피200·코스닥150) ───────────────────────────────────────
    # 한국 금리가 가장 중요한 변수; 글로벌 금리·달러도 간접 영향
    "국내지수": {
        "코스피200": {
            "kr_rate_falling": 0.9,  # 한국은행 금리 인하 → 직접 수혜
            "fed_easing":      0.7,  # 글로벌 위험선호 → 외국인 수급 유입
            "us10y_falling":   0.5,  # 달러 약세 → 원화·신흥국 자산 강세
            "cpi_easing":      0.6,  # 물가 안정 → 추가 금리 인하 여지
            "gdp_strong":      0.7,  # 한국 기업 실적 개선
            "cpi_stable":      0.4,  # 안정적 물가 → 기업 마진 보호
        },
        "코스닥150": {
            "kr_rate_falling": 0.9,  # 성장주 할인율 감소 → 밸류에이션 직접 상승
            "fed_easing":      0.8,  # 글로벌 유동성 → 위험자산 선호
            "us10y_falling":   0.7,  # 금리 하락 = 고성장주 수혜
            "cpi_easing":      0.7,  # 물가 안정 → 추가 완화 기대
            "gdp_strong":      0.8,  # 기업 성장세 가속
        },
        # 기본 카테고리
        "기타": {
            "kr_rate_falling": 0.8, "fed_easing": 0.6,
            "us10y_falling": 0.5, "cpi_easing": 0.5, "gdp_strong": 0.6,
        },
    },
    # ── 혼합지수 (채권+주식 혼합) ────────────────────────────────────────────
    # 채권 비중으로 인해 금리 하락이 가장 강력한 수혜 요인
    "혼합지수": {
        "채권혼합": {
            "us10y_falling":   0.8,  # 미국 채권 가격 상승
            "fed_easing":      0.9,  # 채권+주식 모두 수혜
            "cpi_easing":      0.8,  # 인플레 완화 = 채권 실질수익률 보존
            "kr_rate_falling": 0.9,  # 한국 채권 가격 상승
            "gdp_moderate":    0.6,  # 안정 성장 = 혼합형 최적 환경
            "cpi_stable":      0.5,  # 물가 안정 = 채권 매력 유지
        },
        "기타": {
            "us10y_falling": 0.7, "fed_easing": 0.8,
            "kr_rate_falling": 0.8, "cpi_easing": 0.7, "gdp_moderate": 0.5,
        },
    },
    # ── 국내주식 섹터별 ──────────────────────────────────────────────────────
    "국내주식": {
        "시장지수":   {"us10y_falling": 0.5, "fed_easing": 0.8, "cpi_easing": 0.6, "gdp_strong": 0.7, "kr_rate_falling": 0.7},
        "반도체/IT":  {"us10y_falling": 0.7, "fed_easing": 0.8, "cpi_easing": 0.7, "gdp_strong": 0.8, "kr_rate_falling": 0.6},
        "AI/로봇":    {"us10y_falling": 0.8, "fed_easing": 0.7, "cpi_easing": 0.6, "gdp_strong": 0.7, "kr_rate_falling": 0.5},
        "에너지/인프라": {"us10y_rising": 0.3, "fed_easing": 0.5, "gdp_strong": 0.8, "cpi_rising": 0.4, "kr_rate_falling": 0.4},
        "헬스케어":   {"us10y_neutral": 0.5, "fed_easing": 0.4, "cpi_easing": 0.5, "gdp_moderate": 0.6, "kr_rate_falling": 0.5},
        "2차전지":    {"us10y_falling": 0.5, "fed_easing": 0.6, "cpi_easing": 0.5, "gdp_strong": 0.7, "kr_rate_falling": 0.6},
        "금융":       {"us10y_rising": 0.8, "fed_tightening": 0.6, "gdp_strong": 0.7, "cpi_stable": 0.5, "kr_rate_rising": 0.8},
        "배당/가치":  {"us10y_neutral": 0.5, "fed_easing": 0.4, "gdp_moderate": 0.6, "cpi_stable": 0.6, "kr_rate_falling": 0.5},
        "코스닥/중소형": {"us10y_falling": 0.6, "fed_easing": 0.8, "cpi_easing": 0.7, "gdp_strong": 0.8, "kr_rate_falling": 0.7},
        "기타":       {"us10y_neutral": 0.5, "fed_easing": 0.5, "cpi_stable": 0.5, "gdp_moderate": 0.5, "kr_rate_neutral": 0.5},
    },
    # ── 해외지수 ─────────────────────────────────────────────────────────────
    "해외지수": {
        # 미국 지수 — 금리·Fed 정책에 가장 민감 (매크로 45pt 최대 활용)
        "미국S&P500":   {"us10y_falling": 0.8, "fed_easing": 0.9, "cpi_easing": 0.8, "gdp_strong": 0.9},
        "미국나스닥100": {"us10y_falling": 0.9, "fed_easing": 0.9, "cpi_easing": 0.8, "gdp_strong": 0.8},
        # 기타 선진국
        "미국 선진국":   {"us10y_falling": 0.8, "fed_easing": 0.9, "cpi_easing": 0.8, "gdp_strong": 0.9},
        "글로벌 선진국": {"us10y_falling": 0.7, "fed_easing": 0.8, "cpi_easing": 0.7, "gdp_strong": 0.8},
        "유럽 선진국":   {"us10y_neutral": 0.4, "fed_easing": 0.6, "cpi_easing": 0.7, "gdp_moderate": 0.7},
        "일본 선진국":   {"us10y_rising":  0.3, "fed_tightening": 0.3, "cpi_rising": 0.4, "gdp_strong": 0.7},
        "인도 신흥국":   {"us10y_falling": 0.5, "fed_easing": 0.7, "cpi_easing": 0.6, "gdp_strong": 0.9},
        "중국 신흥국":   {"us10y_neutral": 0.4, "fed_easing": 0.5, "cpi_easing": 0.5, "gdp_strong": 0.8},
    },
    # ── 해외테마 ─────────────────────────────────────────────────────────────
    "해외테마": {
        "AI/반도체":  {"us10y_falling": 0.8, "fed_easing": 0.8, "cpi_easing": 0.7, "gdp_strong": 0.8},
        "AI/빅테크":  {"us10y_falling": 0.9, "fed_easing": 0.9, "cpi_easing": 0.8, "gdp_strong": 0.7},
        "AI/로봇":    {"us10y_falling": 0.7, "fed_easing": 0.7, "cpi_easing": 0.6, "gdp_strong": 0.8},
        "헬스케어":   {"us10y_neutral": 0.5, "fed_easing": 0.5, "cpi_easing": 0.6, "gdp_moderate": 0.7},
        "AI/인프라":  {"us10y_falling": 0.5, "fed_easing": 0.6, "gdp_strong": 0.8, "cpi_rising": 0.3},
    },
}

# 기본 민감도 (섹터 미매핑 시)
_DEFAULT_SENSITIVITY = {"us10y_falling": 0.5, "fed_easing": 0.5, "cpi_easing": 0.5, "gdp_strong": 0.5}


def _get_active_macro_signals(fred: dict, ecos: dict) -> dict:
    """
    현재 매크로 환경에서 활성화된 신호 세트 반환.
    반환: {"us10y_falling": bool, "fed_easing": bool, ...}
    """
    us10y_dir = _rate_direction(fred.get("us10y_current"), fred.get("us10y_3m_ago"))
    fed_stance = _fed_stance(fred.get("fedfunds"), fred.get("fedfunds_6m_ago"))
    cpi_trnd   = _cpi_trend(fred.get("cpi_yoy"), fred.get("cpi_3m_ago_yoy"))
    gdp_lvl    = _gdp_level(fred.get("gdp_growth"))
    kr_dir     = _rate_direction(ecos.get("kr10y_current"), ecos.get("kr10y_3m_ago"), 0.15)

    return {
        # 미국 10년 금리
        "us10y_falling": us10y_dir == "falling",
        "us10y_rising":  us10y_dir == "rising",
        "us10y_neutral": us10y_dir == "neutral",
        # 연준 스탠스
        "fed_easing":     fed_stance == "easing",
        "fed_tightening": fed_stance == "tightening",
        # CPI
        "cpi_easing": cpi_trnd == "easing",
        "cpi_rising": cpi_trnd == "rising",
        "cpi_stable": cpi_trnd == "stable",
        # GDP
        "gdp_strong":   gdp_lvl == "strong",
        "gdp_moderate": gdp_lvl == "moderate",
        "gdp_weak":     gdp_lvl == "weak",
        # 한국 금리
        "kr_rate_falling": kr_dir == "falling",
        "kr_rate_rising":  kr_dir == "rising",
        "kr_rate_neutral": kr_dir == "neutral",
    }


def _score_single_etf(etf: dict, signals: dict, tier: str, max_pts: float) -> float:
    """단일 ETF의 매크로 팩터 점수 계산 (0 ~ max_pts)."""
    if not signals:
        return max_pts * 0.5  # 데이터 없으면 중립

    # 섹터/리전/테마 추출
    category = (etf.get("domestic_sector")
                 or etf.get("region")
                 or etf.get("theme")
                 or "기타")

    tier_map = MACRO_SENSITIVITY.get(tier, {})
    sensitivity = tier_map.get(category, _DEFAULT_SENSITIVITY)

    # 가중 합산 (활성화된 신호 × 민감도)
    score_sum = 0.0
    weight_sum = 0.0
    for signal_key, weight in sensitivity.items():
        if signals.get(signal_key, False):
            score_sum  += weight
        weight_sum += weight

    if weight_sum == 0:
        return max_pts * 0.5

    ratio = score_sum / weight_sum  # 0.0 ~ 1.0

    # ─── neutral baseline ─────────────────────────────────────────────────────
    # sensitivity map이 bullish 신호만 담아서, neutral 환경(비악재)에서도 0pt가 나오는 문제 방지.
    # 활성 신호가 없어도 "악재 부재 = 중립" → 최소 45% 보장.
    # (예: TIGER 미국S&P500 — 금리 중립/GDP 보통 → 실제 환경 중립, 0pt는 과도한 패널티)
    NEUTRAL_FLOOR = 0.45
    if ratio < NEUTRAL_FLOOR:
        ratio = NEUTRAL_FLOOR

    return round(ratio * max_pts, 2)


def get_macro_scores(universe: list, score_weights: dict) -> dict:
    """
    ETF 유니버스 전체의 매크로 팩터 점수 계산.

    Args:
        universe: ETF 유니버스 리스트 (etf_screener.ETF_UNIVERSE 형식)
        score_weights: 티어별 팩터 가중치 (etf_screener.SCORE_WEIGHTS 형식)

    Returns:
        {ticker: macro_score(float)} — 티어별 매크로 가중치 최대점 기준 0~max_pts
    """
    cache = _load_cache()
    if _cache_valid(cache) and "signals" in cache:
        signals = cache["signals"]
        fred    = cache.get("fred", {})
        ecos    = cache.get("ecos", {})
        print("  [매크로] 캐시 사용 (당일 데이터)")
    else:
        print("  [매크로] FRED/ECOS 데이터 수집 중...")
        fred    = fetch_fred_data()
        ecos    = fetch_ecos_data()
        signals = _get_active_macro_signals(fred, ecos)
        _save_cache({"fred": fred, "ecos": ecos, "signals": signals})

    # 신호 요약 출력
    if fred or ecos:
        active = [k for k, v in signals.items() if v]
        print(f"  [매크로] 활성 신호: {', '.join(active) if active else '없음'}")
        if "us10y_current" in fred:
            _10y = fred.get("us10y_current") or 0
            _fed = fred.get("fedfunds") or "-"
            _cpi = fred.get("cpi_yoy") or 0
            print(f"  [매크로] 미국10Y: {_10y:.2f}%  "
                  f"Fed: {_fed}%  "
                  f"CPI(YoY): {_cpi:.1f}%")

    scores = {}
    for etf in universe:
        ticker = etf["ticker"]
        tier   = etf.get("tier", "국내주식")
        w      = score_weights.get(tier, score_weights.get("국내주식", {}))
        max_pts = w.get("macro", 15)
        scores[ticker] = _score_single_etf(etf, signals, tier, max_pts)

    return scores


# ══════════════════════════════════════════════════════════════════════════════
# 매크로 요약 보고
# ══════════════════════════════════════════════════════════════════════════════

def get_macro_summary() -> dict:
    """
    현재 매크로 환경 요약 딕셔너리 반환.
    layer4_report.py 등에서 보고서에 포함할 때 사용.
    """
    cache = _load_cache()
    if not _cache_valid(cache):
        fred    = fetch_fred_data()
        ecos    = fetch_ecos_data()
        signals = _get_active_macro_signals(fred, ecos)
        _save_cache({"fred": fred, "ecos": ecos, "signals": signals})
    else:
        fred    = cache.get("fred", {})
        ecos    = cache.get("ecos", {})
        signals = cache.get("signals", {})

    us10y_dir  = _rate_direction(fred.get("us10y_current"), fred.get("us10y_3m_ago"))
    fed_stance_ = _fed_stance(fred.get("fedfunds"), fred.get("fedfunds_6m_ago"))
    cpi_trnd_  = _cpi_trend(fred.get("cpi_yoy"), fred.get("cpi_3m_ago_yoy"))
    gdp_lvl_   = _gdp_level(fred.get("gdp_growth"))

    return {
        "us10y_current":   fred.get("us10y_current"),
        "us10y_direction": us10y_dir,
        "fedfunds":        fred.get("fedfunds"),
        "fed_stance":      fed_stance_,
        "cpi_yoy":         fred.get("cpi_yoy"),
        "cpi_trend":       cpi_trnd_,
        "gdp_growth":      fred.get("gdp_growth"),
        "gdp_level":       gdp_lvl_,
        "kr10y_current":   ecos.get("kr10y_current"),
        "active_signals":  [k for k, v in signals.items() if v],
        "data_available":  bool(fred or ecos),
        "cached_at":       cache.get("_cached_at"),
    }


# ══════════════════════════════════════════════════════════════════════════════
# 메인 (독립 실행용)
# ══════════════════════════════════════════════════════════════════════════════

def main():
    print(f"\n{'='*55}")
    print(f"  매크로 데이터 파이프라인 v1.0")
    print(f"  {datetime.now().strftime('%Y-%m-%d %H:%M')}")
    print(f"{'='*55}")

    # API 키 상태
    print(f"\n  API 키 상태:")
    print(f"  FRED_API_KEY: {'✅ 설정됨' if FRED_API_KEY else '❌ 미설정 (export FRED_API_KEY=...) '}")
    print(f"  ECOS_API_KEY: {'✅ 설정됨' if ECOS_API_KEY else '❌ 미설정 (export ECOS_API_KEY=...)'}")

    if not FRED_API_KEY and not ECOS_API_KEY:
        print("\n  ⚠️  API 키 없음 — 중립 스코어만 출력 가능")
        print("  FRED 무료 등록: https://fred.stlouisfed.org/docs/api/api_key.html")
        print("  ECOS 무료 등록: https://ecos.bok.or.kr/api/#/DevNote/guideFor")
        return

    # 강제 갱신
    if "--refresh" in sys.argv:
        if os.path.exists(CACHE_PATH):
            os.remove(CACHE_PATH)
        print("  캐시 삭제 — 신규 수집")

    summary = get_macro_summary()

    print(f"\n  📊 현재 매크로 환경 요약:")
    if summary["us10y_current"] is not None:
        print(f"  미국 10Y 국채: {summary['us10y_current']:.2f}% ({summary['us10y_direction']})")
    if summary["fedfunds"] is not None:
        print(f"  Fed 기준금리:  {summary['fedfunds']:.2f}% ({summary['fed_stance']})")
    if summary["cpi_yoy"] is not None:
        print(f"  미국 CPI(YoY): {summary['cpi_yoy']:.2f}% ({summary['cpi_trend']})")
    if summary["gdp_growth"] is not None:
        print(f"  미국 GDP 성장: {summary['gdp_growth']:.1f}% QoQ 연율 ({summary['gdp_level']})")
    if summary["kr10y_current"] is not None:
        print(f"  한국 10Y 국채: {summary['kr10y_current']:.2f}%")
    print(f"\n  활성 신호: {', '.join(summary['active_signals']) if summary['active_signals'] else '없음'}")

    if summary["cached_at"]:
        print(f"\n  캐시 시각: {summary['cached_at']}")
    print()


if __name__ == "__main__":
    main()
