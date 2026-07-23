"""
ETF 스크리너 v3.0 — Phase B
DC형 퇴직연금 투자 시스템

■ 3분류 ETF 유니버스
  - 국내주식: 한국 주식 기초자산 ETF (섹터별 최대 2개 워치리스트 슬롯)
  - 해외지수: 선진국·신흥국 지수 추종 ETF
  - 해외테마: 글로벌 특정 섹터/테마 ETF
  - 안전자산: 채권형 ETF (별도 관리)

■ 5팩터 스코어링 (100점)
  Phase A/B LIVE: 모멘텀 (25점) — pykrx KRX OHLCV
  Phase B LIVE  : 수급 (20점) — pykrx 외국인·기관 순매수 20일 백분위
  Phase B LIVE  : 펀더멘탈 (10~30점) — pykrx(국내) / yfinance(해외)
  Phase C LIVE  : 매크로 (15~35점) — FRED / ECOS (API 키 필요)
  Phase C LIVE  : 감성 (10점) — 네이버 뉴스 (API 키 필요)
  → API 키 미설정 팩터는 중립값(50%) 자동 적용

■ 워치리스트 슬롯: 국내주식 10 / 해외지수 3 / 해외테마 5 = 18

실행:
  python etf_screener.py             # 스크리닝 + HTML + 워치리스트 업데이트
  python etf_screener.py --show      # 터미널 출력만
  python etf_screener.py --html      # HTML만 (워치리스트 업데이트 없음)
  python etf_screener.py --watchlist # 워치리스트 상태만 출력
  python etf_screener.py --phase-a   # Phase A 모드 강제 (모멘텀만 LIVE)
"""

import json
import os
import sys
import subprocess
from datetime import date, timedelta, datetime

# ── pykrx import: webio.py의 import-time 로그인 스팸 방지 ──────────────────
# pykrx/website/comm/webio.py는 모듈 최상위에서 build_krx_session()을 호출.
# KRX_ID/KRX_PW가 환경변수에 있으면 import 즉시 로그인을 시도하므로
# import 직전에 환경변수를 임시 제거 → import 후 복원 → 1회만 제어된 로그인 시도.
_krx_id_env = os.environ.pop("KRX_ID", None)
_krx_pw_env = os.environ.pop("KRX_PW", None)
try:
    from pykrx import stock as krx_stock
    PYKRX_OK = True
except ImportError:
    PYKRX_OK = False
finally:
    if _krx_id_env: os.environ["KRX_ID"] = _krx_id_env
    if _krx_pw_env: os.environ["KRX_PW"] = _krx_pw_env

# ── KRX 로그인 1회 시도 (수급·지수PER용) ─────────────────────────────────────
# PYKRX_OK: pykrx 설치 여부 (가격/OHLCV — 로그인 불필요)
# KRX_AUTH_OK: KRX 세션 로그인 성공 여부 (수급·국내지수 PER — 로그인 필요)
#
# 근본 원인 (2026-07-02 확정):
#   get_auth_session()은 _auth_session=None인 동안 매 호출마다 build_krx_session()
#   재시도 → 파이프라인 1회 실행에서 17+ "KRX 로그인 시도..." 스팸 발생.
#   webio.py의 Get.read()/Post.read()는 get_session() 반환 None 시 anonymous
#   session으로 자동 폴백 → OHLCV·수급 데이터는 로그인 없이도 정상 작동.
#
# 수정 전략:
#   성공 → _auth_session 직접 주입 (수급·PER 데이터 사용 가능)
#   실패 → get_auth_session을 lambda: None으로 교체
#          (이후 모든 pykrx 호출에서 재시도 완전 차단,
#           webio.py anonymous fallback 유지 → OHLCV 정상)
#   ※ sentinel(_auth_session에 더미 객체 주입)은 금지 — is_valid() 경로에서
#     다른 side-effect가 발생하여 anonymous fallback도 차단됨이 확인됨.
KRX_AUTH_OK = False
if PYKRX_OK:
    import io as _io, contextlib as _ctx
    try:
        from pykrx.website.comm import auth as _krx_auth_mod
        _kia = _krx_id_env   # 이미 읽어둔 값 재사용 (환경변수 재탐색 불필요)
        _kiw = _krx_pw_env
        if _kia and _kiw:
            _buf = _io.StringIO()
            with _ctx.redirect_stdout(_buf), _ctx.redirect_stderr(_buf):
                _sess = _krx_auth_mod.build_krx_session(_kia, _kiw)
            if _sess is not None:
                _krx_auth_mod._auth_session = _sess   # 성공 시만 주입
                KRX_AUTH_OK = True
                print("  ✅ KRX 로그인 완료 (수급·PER 데이터 활성화)")
            else:
                # ─ 핵심 수정: 재시도 스팸 완전 차단 ─────────────────────────
                # get_auth_session()을 즉시 None 반환 lambda로 교체.
                # webio.py는 None → anonymous session 폴백 (OHLCV/수급 정상)
                _krx_auth_mod.get_auth_session = lambda: None
                print("  ⚠️  KRX 로그인 실패 → anonymous 모드 전환 (OHLCV 정상)")
        # else: KRX_ID/KRX_PW 미설정 → KRX_AUTH_OK = False 유지
    except Exception as _krx_ex:
        KRX_AUTH_OK = False
        # 예외 발생 시에도 get_auth_session 패치 시도 (스팸 방지)
        try:
            from pykrx.website.comm import auth as _ap
            _ap.get_auth_session = lambda: None
        except Exception:
            pass

# pykrx는 내부 오류를 logging.info() (root logger)로 직접 출력 → 루트 로거 필터로 억제
import logging as _logging

class _PykrxNoiseFilter(_logging.Filter):
    """pykrx ISIN 조회 실패 시 출력되는 NoneType 오류 메시지 억제"""
    _NOISE = frozenset(["'NoneType' object is not subscriptable"])
    def filter(self, record):
        return record.getMessage() not in self._NOISE

_root_logger = _logging.getLogger()
if not any(isinstance(f, _PykrxNoiseFilter) for f in _root_logger.filters):
    _root_logger.addFilter(_PykrxNoiseFilter())

PIPELINE_DIR      = os.path.dirname(os.path.abspath(__file__))
DATA_DIR          = os.path.join(PIPELINE_DIR, "..", "data")
HOLDINGS_PATH     = os.path.join(DATA_DIR, "holdings_config.json")
CONSTITUENTS_PATH = os.path.join(DATA_DIR, "etf_constituents.json")
WATCHLIST_PATH    = os.path.join(DATA_DIR, "watchlist.json")

os.makedirs(DATA_DIR, exist_ok=True)


# ══════════════════════════════════════════════════════════════════════════════
# 국내 ETF 섹터 분류 (워치리스트 섹터별 2개 상한 적용)
# ══════════════════════════════════════════════════════════════════════════════
DOMESTIC_SECTORS = [
    "시장지수", "반도체/IT", "AI/로봇", "에너지/인프라",
    "헬스케어", "2차전지", "금융", "배당/가치", "코스닥/중소형", "기타",
]

# ══════════════════════════════════════════════════════════════════════════════
# 5팩터 가중치 (티어별)
# ══════════════════════════════════════════════════════════════════════════════
SCORE_WEIGHTS = {
    "국내주식": {"momentum": 25, "supply": 20, "macro": 15, "fundamental": 30, "sentiment": 10},
    # ── 지수 추종형 ────────────────────────────────────────────────────────
    # 국내지수: KOSPI200·KOSDAQ150 추종 — 단기 모멘텀↓, 매크로·펀더멘탈 중심
    "국내지수":  {"momentum": 20, "supply": 15, "macro": 25, "fundamental": 30, "sentiment": 10},
    # 혼합지수: 지수+채권 혼합 — 모멘텀·수급 최소화, 매크로·펀더멘탈 극대화
    "혼합지수":  {"momentum": 10, "supply":  5, "macro": 35, "fundamental": 40, "sentiment": 10},
    # ── 해외지수: 단기 모멘텀↓, 글로벌 매크로·장기 가치 중심 (Option ②) ──
    "해외지수":  {"momentum": 15, "supply": 10, "macro": 45, "fundamental": 20, "sentiment": 10},
    "해외테마":  {"momentum": 25, "supply": 20, "macro": 15, "fundamental": 30, "sentiment": 10},
    "안전자산":  {"momentum":  5, "supply":  5, "macro": 40, "fundamental": 40, "sentiment": 10},
}

NEUTRAL_RATIO = 0.5   # 팩터 미구현/API 키 미설정 시 중립값 비율

# Phase 플래그 (run_screener()에서 결정, 전역 공유)
_PHASE_A_FORCED = False  # --phase-a 플래그 시 True

# 워치리스트 진입 스코어 기준
ENTRY_SCORE_THRESHOLD = {
    "국내주식": 48,
    "국내지수": 46,   # 지수형은 보수적 진입 기준
    "혼합지수": 44,
    "해외지수": 48,   # 구 50 → 48 (매크로 비중↑로 중립점 상승)
    "해외테마": 48,
}

# ══════════════════════════════════════════════════════════════════════════════
# ETF 유니버스
# ══════════════════════════════════════════════════════════════════════════════
ETF_UNIVERSE = [
    # ════════════════════════════════════════════════════════════════════
    # 국내지수 — 지수 추종형 (티어별 백분위 분리, 매크로·펀더멘탈 중심 평가)
    # ════════════════════════════════════════════════════════════════════
    # ── 코스피200 ────────────────────────────────────────────────────────
    {
        "ticker": "069500", "name": "KODEX 200",
        "tier": "국내지수", "domestic_sector": "코스피200", "class": "risk",
        "top_holdings": [
            {"name": "삼성전자", "weight": 28.5}, {"name": "SK하이닉스", "weight": 8.2},
            {"name": "LG에너지솔루션", "weight": 4.1}, {"name": "현대차", "weight": 3.2},
        ],
    },
    {
        "ticker": "102110", "name": "TIGER 200",
        "tier": "국내지수", "domestic_sector": "코스피200", "class": "risk",
        "top_holdings": [
            {"name": "삼성전자", "weight": 28.5}, {"name": "SK하이닉스", "weight": 8.2},
            {"name": "LG에너지솔루션", "weight": 4.1}, {"name": "현대차", "weight": 3.2},
        ],
    },
    {
        "ticker": "104520", "name": "RISE 200",
        "tier": "국내지수", "domestic_sector": "코스피200", "class": "risk",
        "top_holdings": [
            {"name": "삼성전자", "weight": 28.5}, {"name": "SK하이닉스", "weight": 8.2},
            {"name": "LG에너지솔루션", "weight": 4.1}, {"name": "현대차", "weight": 3.2},
        ],
    },
    {
        "ticker": "441640", "name": "SOL 200TR",
        "tier": "국내지수", "domestic_sector": "코스피200", "class": "risk",
        "top_holdings": [
            {"name": "삼성전자", "weight": 28.5}, {"name": "SK하이닉스", "weight": 8.2},
            {"name": "LG에너지솔루션", "weight": 4.1}, {"name": "현대차", "weight": 3.2},
        ],
    },
    # ── 코스닥 글로벌 (보유 종목) ─────────────────────────────────────────
    {
        "ticker": "461450", "name": "KODEX 코스닥글로벌",
        "tier": "국내지수", "domestic_sector": "코스닥/중소형", "class": "risk",
        "top_holdings": [
            {"name": "에코프로비엠", "weight": 7.2}, {"name": "셀트리온", "weight": 6.1},
            {"name": "HLB", "weight": 4.9}, {"name": "포스코DX", "weight": 4.3},
        ],
    },
    # ── 코스닥150 ────────────────────────────────────────────────────────
    {
        "ticker": "229200", "name": "KODEX 코스닥150",
        "tier": "국내지수", "domestic_sector": "코스닥150", "class": "risk",
        "top_holdings": [
            {"name": "에코프로비엠", "weight": 9.1}, {"name": "셀트리온헬스케어", "weight": 5.2},
            {"name": "엘앤에프", "weight": 4.8}, {"name": "카카오게임즈", "weight": 3.9},
        ],
    },
    {
        "ticker": "310970", "name": "TIGER 코스닥150",
        "tier": "국내지수", "domestic_sector": "코스닥150", "class": "risk",
        "top_holdings": [
            {"name": "에코프로비엠", "weight": 9.1}, {"name": "셀트리온헬스케어", "weight": 5.2},
            {"name": "엘앤에프", "weight": 4.8},
        ],
    },
    # ── 국내주식: 반도체/IT ───────────────────────────────────────────────
    {
        "ticker": "091160", "name": "KODEX 반도체",
        "tier": "국내주식", "domestic_sector": "반도체/IT", "class": "risk",
        "top_holdings": [
            {"name": "SK하이닉스", "weight": 24.3}, {"name": "삼성전자", "weight": 22.1},
            {"name": "DB하이텍", "weight": 8.4}, {"name": "한미반도체", "weight": 7.2},
        ],
    },
    {
        "ticker": "266410", "name": "TIGER KRX반도체",
        "tier": "국내주식", "domestic_sector": "반도체/IT", "class": "risk",
        "top_holdings": [
            {"name": "SK하이닉스", "weight": 22.1}, {"name": "삼성전자", "weight": 20.5},
            {"name": "한미반도체", "weight": 9.8}, {"name": "DB하이텍", "weight": 7.4},
        ],
    },
    # ── 국내주식: AI/로봇 ────────────────────────────────────────────────
    {
        "ticker": "489250", "name": "KODEX 로봇액티브",
        "tier": "국내주식", "domestic_sector": "AI/로봇", "class": "risk",
        "top_holdings": [
            {"name": "한화로보틱스", "weight": 12.3}, {"name": "두산로보틱스", "weight": 10.8},
            {"name": "레인보우로보틱스", "weight": 9.4}, {"name": "현대로보틱스", "weight": 7.2},
        ],
    },
    # ── 국내주식: 에너지/인프라 ──────────────────────────────────────────
    {
        "ticker": "453810", "name": "KODEX AI전력핵심설비",
        "tier": "국내주식", "domestic_sector": "에너지/인프라", "class": "risk",
        "top_holdings": [
            {"name": "HD현대일렉트릭", "weight": 15.2}, {"name": "효성중공업", "weight": 12.8},
            {"name": "LS일렉트릭", "weight": 11.4}, {"name": "현대일렉트릭", "weight": 9.6},
        ],
    },
    # ── 국내주식: 헬스케어 ───────────────────────────────────────────────
    {
        "ticker": "227540", "name": "TIGER 헬스케어",
        "tier": "국내주식", "domestic_sector": "헬스케어", "class": "risk",
        "top_holdings": [
            {"name": "셀트리온", "weight": 21.5}, {"name": "삼성바이오로직스", "weight": 19.8},
            {"name": "한미약품", "weight": 8.4}, {"name": "유한양행", "weight": 7.2},
        ],
    },
    # ── 국내주식: 2차전지 ────────────────────────────────────────────────
    {
        "ticker": "278540", "name": "KODEX 2차전지산업",
        "tier": "국내주식", "domestic_sector": "2차전지", "class": "risk",
        "top_holdings": [
            {"name": "LG에너지솔루션", "weight": 22.5}, {"name": "삼성SDI", "weight": 18.3},
            {"name": "에코프로비엠", "weight": 12.1}, {"name": "포스코퓨처엠", "weight": 9.8},
        ],
    },
    # ── 국내주식: 금융 ───────────────────────────────────────────────────
    {
        "ticker": "139270", "name": "TIGER 금융",
        "tier": "국내주식", "domestic_sector": "금융", "class": "risk",
        "top_holdings": [
            {"name": "KB금융", "weight": 18.4}, {"name": "신한지주", "weight": 16.2},
            {"name": "하나금융지주", "weight": 14.8}, {"name": "우리금융지주", "weight": 12.1},
        ],
    },
    # ── 국내주식: 배당/가치 ──────────────────────────────────────────────
    {
        "ticker": "266160", "name": "KODEX 배당성장",
        "tier": "국내주식", "domestic_sector": "배당/가치", "class": "risk",
        "top_holdings": [
            {"name": "삼성전자", "weight": 15.2}, {"name": "SK하이닉스", "weight": 8.4},
            {"name": "현대차", "weight": 7.8}, {"name": "POSCO홀딩스", "weight": 6.2},
        ],
    },

    # ════════════════════════════════════════════════════════════════════
    # 해외지수 — 글로벌 지수 추종 (티어별 백분위 분리, 매크로 45pt 중심)
    # ════════════════════════════════════════════════════════════════════
    # ── 미국 S&P500 (proxy: SPY) ─────────────────────────────────────────
    {
        "ticker": "360750", "name": "TIGER 미국S&P500",
        "tier": "해외지수", "region": "미국S&P500", "class": "risk",
        "top_holdings": [
            {"name": "Apple", "weight": 7.1}, {"name": "Microsoft", "weight": 6.8},
            {"name": "NVIDIA", "weight": 6.4}, {"name": "Amazon", "weight": 3.9},
        ],
    },
    {
        "ticker": "379800", "name": "KODEX 미국S&P500TR",
        "tier": "해외지수", "region": "미국S&P500", "class": "risk",
        "top_holdings": [
            {"name": "Apple", "weight": 7.1}, {"name": "Microsoft", "weight": 6.8},
            {"name": "NVIDIA", "weight": 6.4}, {"name": "Amazon", "weight": 3.9},
        ],
    },
    {
        "ticker": "468380", "name": "ACE 미국S&P500",
        "tier": "해외지수", "region": "미국S&P500", "class": "risk",
        "top_holdings": [
            {"name": "Apple", "weight": 7.1}, {"name": "Microsoft", "weight": 6.8},
            {"name": "NVIDIA", "weight": 6.4}, {"name": "Amazon", "weight": 3.9},
        ],
    },
    # ── 미국 나스닥100 (proxy: QQQ) ──────────────────────────────────────
    {
        "ticker": "133690", "name": "TIGER 미국나스닥100",
        "tier": "해외지수", "region": "미국나스닥100", "class": "risk",
        "top_holdings": [
            {"name": "Apple", "weight": 11.2}, {"name": "Microsoft", "weight": 9.8},
            {"name": "NVIDIA", "weight": 8.4}, {"name": "Amazon", "weight": 5.1},
        ],
    },
    {
        "ticker": "379810", "name": "KODEX 미국나스닥100TR",
        "tier": "해외지수", "region": "미국나스닥100", "class": "risk",
        "top_holdings": [
            {"name": "Apple", "weight": 11.2}, {"name": "Microsoft", "weight": 9.8},
            {"name": "NVIDIA", "weight": 8.4}, {"name": "Amazon", "weight": 5.1},
        ],
    },
    {
        "ticker": "367380", "name": "ACE 미국나스닥100",
        "tier": "해외지수", "region": "미국나스닥100", "class": "risk",
        "top_holdings": [
            {"name": "Apple", "weight": 11.2}, {"name": "Microsoft", "weight": 9.8},
            {"name": "NVIDIA", "weight": 8.4}, {"name": "Amazon", "weight": 5.1},
        ],
    },
    # ── 해외지수: 유럽·일본 ─────────────────────────────────────────────
    {
        "ticker": "195930", "name": "TIGER 유로스탁스50",
        "tier": "해외지수", "region": "유럽 선진국", "class": "risk",
        "top_holdings": [
            {"name": "ASML", "weight": 8.2}, {"name": "Novo Nordisk", "weight": 7.4},
            {"name": "LVMH", "weight": 5.8}, {"name": "SAP", "weight": 4.9},
        ],
    },
    {
        "ticker": "241180", "name": "TIGER 일본닛케이225",
        "tier": "해외지수", "region": "일본 선진국", "class": "risk",
        "top_holdings": [
            {"name": "Toyota", "weight": 5.2}, {"name": "Sony", "weight": 4.8},
            {"name": "Keyence", "weight": 4.1}, {"name": "SoftBank", "weight": 3.8},
        ],
    },
    # ── 해외지수: 신흥국 ─────────────────────────────────────────────────
    {
        "ticker": "385510", "name": "TIGER 인도니프티50",
        "tier": "해외지수", "region": "인도 신흥국", "class": "risk",
        "top_holdings": [
            {"name": "Reliance Industries", "weight": 10.2}, {"name": "Infosys", "weight": 8.4},
            {"name": "HDFC Bank", "weight": 7.8}, {"name": "TCS", "weight": 7.1},
        ],
    },
    {
        "ticker": "381180", "name": "TIGER 차이나CSI300",
        "tier": "해외지수", "region": "중국 신흥국", "class": "risk",
        "top_holdings": [
            {"name": "귀주모태주", "weight": 5.4}, {"name": "중국평안보험", "weight": 4.8},
            {"name": "초상은행", "weight": 4.2}, {"name": "공상은행", "weight": 3.9},
        ],
    },
    {
        "ticker": "251350", "name": "KODEX 선진국MSCI World",
        "tier": "해외지수", "region": "글로벌 선진국", "class": "risk",
        "top_holdings": [
            {"name": "Apple", "weight": 5.1}, {"name": "Microsoft", "weight": 4.8},
            {"name": "NVIDIA", "weight": 3.9}, {"name": "Amazon", "weight": 2.8},
        ],
    },

    # ── 해외테마: AI/반도체 ──────────────────────────────────────────────
    {
        "ticker": "442580", "name": "PLUS 글로벌AI반도체(HBM)",
        "tier": "해외테마", "theme": "AI/반도체", "class": "risk",
        "top_holdings": [
            {"name": "SK하이닉스", "weight": 18.2}, {"name": "NVIDIA", "weight": 15.4},
            {"name": "Micron", "weight": 12.8}, {"name": "삼성전자", "weight": 10.1},
        ],
    },
    {
        "ticker": "485540", "name": "KODEX AI테크TOP10",
        "tier": "해외테마", "theme": "AI/빅테크", "class": "risk",
        "top_holdings": [
            {"name": "NVIDIA", "weight": 22.1}, {"name": "Microsoft", "weight": 18.4},
            {"name": "Alphabet", "weight": 12.8}, {"name": "Meta", "weight": 10.2},
        ],
    },
    {
        "ticker": "461550", "name": "TIGER 글로벌AI&로보틱스",
        "tier": "해외테마", "theme": "AI/로봇", "class": "risk",
        "top_holdings": [
            {"name": "NVIDIA", "weight": 15.2}, {"name": "Microsoft", "weight": 12.4},
            {"name": "Alphabet", "weight": 8.9}, {"name": "ABB", "weight": 5.4},
        ],
    },
    # ── 해외테마: 헬스케어 / 인프라 ─────────────────────────────────────
    {
        "ticker": "381170", "name": "TIGER 글로벌헬스케어",
        "tier": "해외테마", "theme": "헬스케어", "class": "risk",
        "top_holdings": [
            {"name": "UnitedHealth", "weight": 9.2}, {"name": "Johnson & Johnson", "weight": 7.8},
            {"name": "Eli Lilly", "weight": 7.4}, {"name": "AbbVie", "weight": 6.1},
        ],
    },
    {
        "ticker": "453830", "name": "KODEX 미국AI전력&인프라",
        "tier": "해외테마", "theme": "AI/인프라", "class": "risk",
        "top_holdings": [
            {"name": "NextEra Energy", "weight": 10.2}, {"name": "Vistra Energy", "weight": 9.4},
            {"name": "Constellation Energy", "weight": 8.8}, {"name": "GE Vernova", "weight": 7.1},
        ],
    },

    # ── 안전자산: 채권 ───────────────────────────────────────────────────
    {
        "ticker": "114260", "name": "KODEX 국채3년",
        "tier": "안전자산", "class": "safe",
        "top_holdings": [{"name": "국고채", "weight": 100.0}],
    },
    {
        "ticker": "152380", "name": "KODEX 국채10년",
        "tier": "안전자산", "class": "safe",
        "top_holdings": [{"name": "국고채", "weight": 100.0}],
    },
    {
        "ticker": "136340", "name": "KODEX 단기채권PLUS",
        "tier": "안전자산", "class": "safe",
        "top_holdings": [{"name": "통안채", "weight": 60.0}, {"name": "국고채", "weight": 40.0}],
    },
]


# ══════════════════════════════════════════════════════════════════════════════
# 모멘텀 데이터 수집 (pykrx)
# ══════════════════════════════════════════════════════════════════════════════

def fetch_momentum_data(tickers: list) -> dict:
    """
    각 ticker의 12개월 OHLCV 수집 → 3M/6M/12-1M 수익률 반환.
    반환: {ticker: {"ret_3m": float, "ret_6m": float, "ret_12_1m": float, "ok": bool}}
    """
    if not PYKRX_OK:
        return {t: {"ret_3m": 0.0, "ret_6m": 0.0, "ret_12_1m": 0.0, "ok": False} for t in tickers}

    from_date = (date.today() - timedelta(days=380)).strftime("%Y%m%d")
    to_date   = date.today().strftime("%Y%m%d")

    import io as _io2, contextlib as _ctx2
    result = {}
    for ticker in tickers:
        try:
            _b = _io2.StringIO()
            with _ctx2.redirect_stdout(_b), _ctx2.redirect_stderr(_b):
                df = krx_stock.get_market_ohlcv(from_date, to_date, ticker)
            if df is None or len(df) < 20:
                result[ticker] = {"ret_3m": 0.0, "ret_6m": 0.0, "ret_12_1m": 0.0, "ok": False}
                continue

            close = df["종가"]
            cur   = float(close.iloc[-1])
            p_1m  = float(close.iloc[-21]) if len(close) >= 21  else float(close.iloc[0])
            p_3m  = float(close.iloc[-63]) if len(close) >= 63  else float(close.iloc[0])
            p_6m  = float(close.iloc[-126]) if len(close) >= 126 else float(close.iloc[0])
            p_12m = float(close.iloc[0])

            # 거래량 모멘텀: 최근 20거래일 vs 이전 20거래일 (수급 팩터 재사용용)
            vol_col = "거래량" if "거래량" in df.columns else df.columns[4]
            vol = df[vol_col]
            vol_recent = float(vol.tail(20).sum())
            vol_prev   = float(vol.iloc[-40:-20].sum()) if len(vol) >= 40 else float(vol.head(max(1, len(vol) - 20)).sum())

            result[ticker] = {
                "ret_3m":    (cur  - p_3m)  / p_3m   if p_3m  > 0 else 0.0,
                "ret_6m":    (cur  - p_6m)  / p_6m   if p_6m  > 0 else 0.0,
                "ret_12_1m": (p_1m - p_12m) / p_12m  if p_12m > 0 else 0.0,
                "vol_recent_20": vol_recent,
                "vol_prev_20":   vol_prev,
                "ok": True,
            }
        except Exception:
            result[ticker] = {"ret_3m": 0.0, "ret_6m": 0.0, "ret_12_1m": 0.0,
                              "vol_recent_20": 0.0, "vol_prev_20": 0.0, "ok": False}

    return result


def calc_momentum_scores(momentum_data: dict,
                         tier_map: dict | None = None) -> dict:
    """
    원시 수익률 → 티어 내 백분위 기반 0~max_pts 변환 (Option ①).

    tier_map: {ticker: tier} 제공 시 같은 티어끼리만 비교.
              미제공 시 전체 유니버스 통합 백분위 (기존 동작).
    - n==1 이면 해당 티어 ETF가 1개뿐 → 중립(50th pct) 적용.
    """
    composites: dict[str, float | None] = {}
    for ticker, d in momentum_data.items():
        if not d["ok"]:
            composites[ticker] = None
            continue
        composites[ticker] = d["ret_3m"] * 0.4 + d["ret_6m"] * 0.3 + d["ret_12_1m"] * 0.3

    # 티어별 valid 값 그룹 구성
    tier_pools: dict[str, list[float]] = {}
    for tk, comp in composites.items():
        if comp is None:
            continue
        tier = (tier_map or {}).get(tk, "__all__")
        tier_pools.setdefault(tier, []).append(comp)

    scores: dict[str, float] = {}
    for ticker, comp in composites.items():
        tier     = (tier_map or {}).get(ticker, "__all__")
        max_pts  = SCORE_WEIGHTS.get(tier, SCORE_WEIGHTS["국내주식"])["momentum"]
        neutral  = round(max_pts * NEUTRAL_RATIO, 2)

        if comp is None:
            scores[ticker] = neutral
            continue

        pool = sorted(tier_pools.get(tier, []))
        n    = len(pool)
        if n <= 1:                          # 비교군 없으면 중립
            scores[ticker] = neutral
        else:
            rank = sum(1 for v in pool if v <= comp)
            pct  = (rank - 1) / (n - 1)
            scores[ticker] = round(pct * max_pts, 2)

    return scores


# ══════════════════════════════════════════════════════════════════════════════
# Phase B-1: 수급 팩터 (외국인·기관 순매수 20일 백분위, 0~20점)
# ══════════════════════════════════════════════════════════════════════════════

def fetch_supply_demand_data(tickers: list,
                             momentum_data: dict | None = None) -> dict:
    """
    ETF 수급 팩터 — 거래량 모멘텀 (Volume Momentum) 방식.

    배경:
      pykrx get_market_trading_volume_by_investor()는 ISIN 조회를 사용하는데,
      ETF 종목코드에 대해 'NoneType' ISIN 오류가 발생해 모든 ETF에서 0 반환됨.
      → ETF에 적합한 OHLCV 기반 거래량 모멘텀으로 대체.

    최적화:
      momentum_data 제공 시 (fetch_momentum_data 결과) OHLCV를 재사용.
      → 추가 API 호출 없이 즉시 계산. (미제공 시 별도 OHLCV 호출)

    계산:
      vol_ratio = 최근 20거래일 거래량 합계 / 이전 20거래일 거래량 합계
      > 1.0 : 거래량 증가 → 수요 증가 (매수 압력 ↑)
      < 1.0 : 거래량 감소 → 수요 감소

    반환: {ticker: {"net_buy": float (vol_ratio), "ok": bool}}
    """
    if not PYKRX_OK or _PHASE_A_FORCED:
        return {t: {"net_buy": 1.0, "ok": False} for t in tickers}

    # ── 모멘텀 데이터 재사용 경로 (추가 API 호출 없음) ────────────────────────
    if momentum_data is not None:
        result = {}
        for t in tickers:
            m = momentum_data.get(t, {})
            if not m.get("ok") or "vol_recent_20" not in m:
                result[t] = {"net_buy": 1.0, "ok": False}
                continue
            prev = m.get("vol_prev_20", 0.0)
            if prev <= 0:
                result[t] = {"net_buy": 1.0, "ok": False}
                continue
            result[t] = {"net_buy": m["vol_recent_20"] / prev, "ok": True}
        return result

    # ── 폴백: 별도 OHLCV 호출 (momentum_data 미전달 시) ──────────────────────
    from_date = (date.today() - timedelta(days=65)).strftime("%Y%m%d")
    to_date   = date.today().strftime("%Y%m%d")
    import io, contextlib

    result = {}
    for ticker in tickers:
        try:
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                df = krx_stock.get_market_ohlcv(from_date, to_date, ticker)
            if df is None or len(df) < 10:
                result[ticker] = {"net_buy": 1.0, "ok": False}
                continue
            vol = df["거래량"] if "거래량" in df.columns else df.iloc[:, 4]
            recent = float(vol.tail(20).sum())
            prev   = float(vol.iloc[-40:-20].sum()) if len(vol) >= 40 else float(vol.head(max(1, len(vol) - 20)).sum())
            if prev <= 0:
                result[ticker] = {"net_buy": 1.0, "ok": False}
                continue
            result[ticker] = {"net_buy": recent / prev, "ok": True}
        except Exception:
            result[ticker] = {"net_buy": 1.0, "ok": False}
    return result


def calc_supply_scores(supply_data: dict,
                       tier_map: dict | None = None) -> dict:
    """
    순매수 금액 → 티어 내 백분위 → 0~max_pts (Option ①).
    데이터 실패 종목은 score_etf()에서 NEUTRAL_RATIO 처리 (None 반환).
    """
    # 티어별 순매수 풀 구성
    tier_pools: dict[str, list[float]] = {}
    for ticker, d in supply_data.items():
        if not d.get("ok"):
            continue
        tier = (tier_map or {}).get(ticker, "__all__")
        tier_pools.setdefault(tier, []).append(d["net_buy"])

    scores: dict[str, float] = {}
    for ticker, d in supply_data.items():
        tier    = (tier_map or {}).get(ticker, "__all__")
        max_pts = SCORE_WEIGHTS.get(tier, SCORE_WEIGHTS["국내주식"])["supply"]
        neutral = round(max_pts * NEUTRAL_RATIO, 2)

        if not d.get("ok"):
            # None을 반환하면 score_etf()가 NEUTRAL_RATIO 처리함
            # 여기서는 명시적 중립값 대신 dict에 아예 추가 안 해도 됨
            # 단, 호출부가 .get() 사용하므로 생략해도 안전
            continue

        pool = sorted(tier_pools.get(tier, []))
        n    = len(pool)
        if n <= 1:
            scores[ticker] = neutral
        else:
            rank = sum(1 for v in pool if v <= d["net_buy"])
            pct  = (rank - 1) / (n - 1)
            scores[ticker] = round(pct * max_pts, 2)

    return scores


# ══════════════════════════════════════════════════════════════════════════════
# Phase B-2: 펀더멘탈 팩터 (ETF 유형별 분리)
# ══════════════════════════════════════════════════════════════════════════════

# ── PER 평가 구간 (프록시별 구조적 밸류에이션 프리미엄 반영) ──────────────
# Option ③: 미국 지수는 고성장 빅테크 구조적 프리미엄 → PER 클램프 우상향
PER_CLAMP: dict[str, tuple[float, float]] = {
    "SPY":  (15.0, 38.0),   # S&P500: 정상 범위 15~38 (역사적 평균 ~20)
    "QQQ":  (20.0, 48.0),   # 나스닥100: 성장 프리미엄 20~48
    "EZU":  (10.0, 22.0),   # 유럽
    "EWJ":  (12.0, 22.0),   # 일본
    "INDA": (15.0, 30.0),   # 인도
    "FXI":  ( 7.0, 18.0),   # 중국
    "VT":   (13.0, 28.0),   # 글로벌
    "ACWI": (13.0, 28.0),
    "default": (10.0, 30.0),
}

# ── 국내지수 ETF → KRX 지수 코드 매핑 (pykrx get_index_fundamental 용) ──
INDEX_KRX_CODE: dict[str, str] = {
    "069500": "1028",   # KODEX 200      → 코스피200
    "102110": "1028",   # TIGER 200      → 코스피200
    "104520": "1028",   # RISE 200       → 코스피200
    "441640": "1028",   # SOL 200TR      → 코스피200
    "229200": "2203",   # KODEX 코스닥150 → 코스닥150
    "310970": "2203",   # TIGER 코스닥150 → 코스닥150
}

# ── yfinance 프록시 매핑 (해외 ETF 펀더멘탈용) ────────────────────────────
FUNDAMENTAL_YFINANCE_PROXY = {
    # 해외지수 — S&P500 계열 → SPY
    "360750": "SPY",    # TIGER 미국S&P500
    "379800": "SPY",    # KODEX 미국S&P500TR
    "468380": "SPY",    # ACE 미국S&P500
    # 해외지수 — 나스닥100 계열 → QQQ
    "133690": "QQQ",    # TIGER 미국나스닥100
    "379810": "QQQ",    # KODEX 미국나스닥100TR
    "367380": "QQQ",    # ACE 미국나스닥100
    # 해외지수 — 기타 국가
    "195930": "EZU",    # TIGER 유로스탁스 → iShares MSCI Eurozone
    "241180": "EWJ",    # TIGER 닛케이    → iShares MSCI Japan
    "385510": "INDA",   # TIGER 인도      → iShares MSCI India
    "381180": "FXI",    # TIGER 차이나    → iShares China Large-Cap
    "251350": "ACWI",   # KODEX 선진국MSCI → iShares ACWI
    # 해외테마 ETF → 유사 미국 ETF로 상대 강도 비교
    "442580": "SMH",    # PLUS HBM        → VanEck Semiconductor
    "485540": "SOXX",   # KODEX AI테크    → iShares Semiconductor
    "461550": "ROBO",   # TIGER 글로벌AI로봇 → ROBO Global
    "381170": "XLV",    # TIGER 글로벌헬스케어 → Health Care SPDR
    "453830": "QCLN",   # KODEX 미국AI전력인프라 → Clean Energy
}

# 해외테마 ETF 벤치마크 비교용
THEME_BENCHMARKS = {
    "AI/반도체": "SMH",
    "AI/빅테크": "QQQ",
    "AI/로봇":   "ROBO",
    "헬스케어":  "XLV",
    "AI/인프라": "ICLN",
}


def _fetch_pykrx_fundamental(ticker: str, holdings: list) -> dict:
    """
    pykrx get_market_fundamental()로 ETF 구성종목 가중평균 ROE·PER 계산.
    반환: {"roe": float, "per": float, "ok": bool}
    """
    if not KRX_AUTH_OK or not holdings:
        return {"roe": None, "per": None, "ok": False}

    try:
        today_str = date.today().strftime("%Y%m%d")
        # 3영업일 내 최근 거래일 탐색
        for delta in range(5):
            d = (date.today() - timedelta(days=delta)).strftime("%Y%m%d")
            try:
                fundamental_df = krx_stock.get_market_fundamental(d, d, "KOSPI")
                if fundamental_df is not None and len(fundamental_df) > 0:
                    today_str = d
                    break
            except Exception:
                continue

        fundamental_df = krx_stock.get_market_fundamental(today_str, today_str, "KOSPI")
        if fundamental_df is None or fundamental_df.empty:
            return {"roe": None, "per": None, "ok": False}

        # 구성종목 이름으로 매칭 (pykrx index = 종목코드)
        # ETF 구성종목 이름과 fundamental index 매핑 시도
        w_roe = 0.0
        w_per = 0.0
        total_w = 0.0
        for h in holdings:
            w = h.get("weight", 0)
            if w <= 0:
                continue
            # 종목명으로 코드 조회 (간접적)
            try:
                name = h.get("name", "")
                code = krx_stock.get_ticker_symbol(name) if hasattr(krx_stock, "get_ticker_symbol") else None
                if code and code in fundamental_df.index:
                    row = fundamental_df.loc[code]
                    roe_val = float(row.get("ROE", row.get("roe", 0)) or 0)
                    per_val = float(row.get("PER", row.get("per", 0)) or 0)
                    if 0 < per_val < 200 and -50 < roe_val < 200:
                        w_roe  += roe_val * w
                        w_per  += per_val * w
                        total_w += w
            except Exception:
                continue

        if total_w == 0:
            return {"roe": None, "per": None, "ok": False}

        return {
            "roe": round(w_roe / total_w, 2),
            "per": round(w_per / total_w, 2),
            "ok": True,
        }
    except Exception:
        return {"roe": None, "per": None, "ok": False}


def _fetch_yfinance_fundamental(proxy_ticker: str) -> dict:
    """
    yfinance로 미국 ETF 프록시 PER / 추천 컨센서스 조회.
    반환: {"per": float | None, "buy_ratio": float | None, "ret_1m": float | None, "ok": bool}
    """
    try:
        import io, contextlib, logging
        import yfinance as yf

        # yfinance 내부 핸들러가 stderr에 직접 ERROR 로그를 쓰므로
        # logging 레벨 + stderr redirect 병행으로 노이즈 억제
        logging.getLogger("yfinance").setLevel(logging.CRITICAL)
        _sink = io.StringIO()

        with contextlib.redirect_stderr(_sink):
            t    = yf.Ticker(proxy_ticker)
            info = t.info or {}

        import math as _math

        def _safe(v):
            """None 또는 NaN → None 으로 정규화."""
            if v is None:
                return None
            try:
                f = float(v)
                return None if _math.isnan(f) or _math.isinf(f) else f
            except (TypeError, ValueError):
                return None

        per_raw = info.get("trailingPE") or info.get("forwardPE")
        per     = _safe(per_raw)

        # 애널리스트 추천 (buy+strong_buy / total)
        recs = t.recommendations_summary if hasattr(t, "recommendations_summary") else None
        buy_ratio  = None
        if recs is not None and not recs.empty:
            row = recs.iloc[0]
            strong_buy = float(row.get("strongBuy", 0) or 0)
            buy        = float(row.get("buy", 0) or 0)
            total      = sum(float(row.get(c, 0) or 0)
                             for c in ["strongBuy", "buy", "hold", "sell", "strongSell"])
            buy_ratio = _safe((strong_buy + buy) / total) if total > 0 else None

        # 1개월 수익률 (해외테마 벤치마크 비교용)
        with contextlib.redirect_stderr(_sink):
            hist = t.history(period="2mo")
        ret_1m = None
        if hist is not None and not hist.empty:
            hist_c = hist.dropna(subset=["Close"])   # NaN Close 행 제거
            if len(hist_c) >= 21:
                cur   = float(hist_c["Close"].iloc[-1])
                p_1m  = float(hist_c["Close"].iloc[-21])
                ret_1m = _safe((cur - p_1m) / p_1m) if p_1m > 0 else None

        return {
            "per":       per,
            "buy_ratio": buy_ratio,
            "ret_1m":    ret_1m,
            "ok":        True,
        }
    except Exception:
        return {"per": None, "buy_ratio": None, "ret_1m": None, "ok": False}


def _score_domestic_fundamental(ticker: str, constituents: dict, max_pts: float = 30.0) -> float:
    """
    국내 ETF 펀더멘탈 점수 (0 ~ max_pts).
    pykrx ETF 구성종목 + 시장 펀더멘탈 활용.
    """
    holdings = constituents.get(ticker, {}).get("top_holdings", [])
    if not holdings:
        return max_pts * NEUTRAL_RATIO

    fd = _fetch_pykrx_fundamental(ticker, holdings)
    if not fd.get("ok"):
        return max_pts * NEUTRAL_RATIO

    roe = fd.get("roe", 0) or 0
    per = fd.get("per", 0) or 0

    # ROE 점수 (0~15): ROE 15% = 최고, 0% = 0점, 음수 = 0점
    roe_score = min(roe / 15.0, 1.0) * (max_pts * 0.5) if roe > 0 else 0

    # PER 점수 (0~15): PER 8 = 최고(저평가), PER 30+ = 0점
    # 역수: per_score = (1 - clamp((per-8)/(30-8), 0, 1)) * 15
    if per > 0:
        per_score = (1 - min(max((per - 8.0) / 22.0, 0.0), 1.0)) * (max_pts * 0.5)
    else:
        per_score = max_pts * 0.5 * 0.5  # 데이터 없으면 중립

    return round(roe_score + per_score, 2)


def _score_foreign_index_fundamental(ticker: str, max_pts: float = 10.0) -> float:
    """
    해외지수 ETF 펀더멘탈 점수 (0 ~ max_pts).
    yfinance 프록시 PER 기반. PER_CLAMP로 구조적 밸류에이션 프리미엄 반영 (Option ③).
    """
    proxy = FUNDAMENTAL_YFINANCE_PROXY.get(ticker)
    if not proxy:
        return max_pts * NEUTRAL_RATIO

    fd = _fetch_yfinance_fundamental(proxy)
    if not fd.get("ok") or fd.get("per") is None:
        return max_pts * NEUTRAL_RATIO

    per = fd["per"]
    lo, hi = PER_CLAMP.get(proxy, PER_CLAMP["default"])
    # per_score: PER=lo → 만점, PER=hi → 0점
    per_score = (1.0 - min(max((per - lo) / (hi - lo), 0.0), 1.0)) * max_pts
    return round(per_score, 2)


def _score_index_fundamental(ticker: str, max_pts: float = 30.0) -> float:
    """
    국내지수 ETF 펀더멘탈 점수 (0 ~ max_pts).
    pykrx get_index_fundamental()로 KRX 지수 PER 직접 조회.

    코스피200 정상 PER 범위: 9~18 (역사 평균 ~12)
    코스닥150 정상 PER 범위: 20~60 (고성장 특성)
    """
    if not KRX_AUTH_OK:
        return max_pts * NEUTRAL_RATIO

    krx_code = INDEX_KRX_CODE.get(ticker)
    if not krx_code:
        return max_pts * NEUTRAL_RATIO

    try:
        today_str = date.today().strftime("%Y%m%d")
        df = krx_stock.get_index_fundamental(today_str, today_str, krx_code)
        if df is None or df.empty or "PER" not in df.columns:
            return max_pts * NEUTRAL_RATIO

        per = float(df["PER"].iloc[-1])
        if per <= 0:
            return max_pts * NEUTRAL_RATIO

        # 코스피200 vs 코스닥150 평가 구간 분리
        if krx_code == "1028":   # 코스피200
            lo, hi = 9.0, 18.0
        else:                    # 코스닥150 (2203)
            lo, hi = 20.0, 55.0

        per_score = (1.0 - min(max((per - lo) / (hi - lo), 0.0), 1.0)) * max_pts
        return round(per_score, 2)

    except Exception:
        return max_pts * NEUTRAL_RATIO


def _score_foreign_theme_fundamental(ticker: str, etf: dict, max_pts: float = 30.0) -> float:
    """
    해외테마 ETF 펀더멘탈 점수 (0 ~ max_pts).
    ETF 수익률 vs 벤치마크(SMH/QQQ 등) 상대 강도 + 매수 컨센서스.
    """
    proxy = FUNDAMENTAL_YFINANCE_PROXY.get(ticker)
    if not proxy:
        return max_pts * NEUTRAL_RATIO

    fd = _fetch_yfinance_fundamental(proxy)
    if not fd.get("ok"):
        return max_pts * NEUTRAL_RATIO

    # 테마 벤치마크 vs ETF 프록시 상대 강도 (0~15점)
    theme = etf.get("theme", "")
    bench = THEME_BENCHMARKS.get(theme, "SPY")
    bench_fd = _fetch_yfinance_fundamental(bench) if bench != proxy else fd

    rs_score = max_pts * 0.5  # 기본 중립
    if fd.get("ret_1m") is not None and bench_fd.get("ret_1m") is not None:
        rel_strength = fd["ret_1m"] - bench_fd["ret_1m"]  # vs 벤치마크
        # +5%p 이상 = 최고, -5%p 이하 = 최저
        rs_ratio = min(max((rel_strength + 5.0) / 10.0, 0.0), 1.0)
        rs_score = rs_ratio * (max_pts * 0.5)

    # 매수 컨센서스 (0~15점)
    buy_score = max_pts * 0.5  # 기본 중립
    if fd.get("buy_ratio") is not None:
        buy_score = fd["buy_ratio"] * (max_pts * 0.5)

    return round(rs_score + buy_score, 2)


def fetch_fundamental_data(universe: list, constituents: dict) -> dict:
    """
    ETF 유형별로 펀더멘탈 점수 계산.
    반환: {ticker: fundamental_score(float)}
    """
    if _PHASE_A_FORCED:
        return {}  # Phase A 강제 모드 — 중립 적용

    result = {}
    risk_universe = [e for e in universe if e.get("class") == "risk"]

    # 국내지수 ETF (코스피200·코스닥150 — pykrx 지수 PER 직접 조회)
    domestic_idx = [e for e in risk_universe if e["tier"] == "국내지수"]
    if domestic_idx:
        print(f"  📐 펀더멘탈 — 국내지수 ETF {len(domestic_idx)}개 (pykrx 지수 PER)")
        for etf in domestic_idx:
            ticker  = etf["ticker"]
            w       = SCORE_WEIGHTS.get("국내지수", {})
            max_pts = w.get("fundamental", 30)
            result[ticker] = _score_index_fundamental(ticker, max_pts)

    # 국내주식 ETF
    domestic = [e for e in risk_universe if e["tier"] == "국내주식"]
    if domestic:
        print(f"  📐 펀더멘탈 — 국내 ETF {len(domestic)}개 (pykrx ROE·PER)")
        for etf in domestic:
            ticker  = etf["ticker"]
            w       = SCORE_WEIGHTS.get("국내주식", {})
            max_pts = w.get("fundamental", 30)
            result[ticker] = _score_domestic_fundamental(ticker, constituents, max_pts)

    # 해외지수 ETF
    foreign_idx = [e for e in risk_universe if e["tier"] == "해외지수"]
    if foreign_idx:
        print(f"  📐 펀더멘탈 — 해외지수 ETF {len(foreign_idx)}개 (yfinance PER)")
        for etf in foreign_idx:
            ticker  = etf["ticker"]
            w       = SCORE_WEIGHTS.get("해외지수", {})
            max_pts = w.get("fundamental", 10)
            result[ticker] = _score_foreign_index_fundamental(ticker, max_pts)

    # 해외테마 ETF
    foreign_theme = [e for e in risk_universe if e["tier"] == "해외테마"]
    if foreign_theme:
        print(f"  📐 펀더멘탈 — 해외테마 ETF {len(foreign_theme)}개 (상대강도·컨센서스)")
        for etf in foreign_theme:
            ticker  = etf["ticker"]
            w       = SCORE_WEIGHTS.get("해외테마", {})
            max_pts = w.get("fundamental", 30)
            result[ticker] = _score_foreign_theme_fundamental(ticker, etf, max_pts)

    return result


# ══════════════════════════════════════════════════════════════════════════════
# 중복도 계산
# ══════════════════════════════════════════════════════════════════════════════

def calc_portfolio_overlap(candidate: dict, constituents: dict) -> float:
    """후보 ETF와 현재 보유 ETF 간 최대 구성종목 중복도 (%)"""
    cand_h = {s["name"].lower(): s["weight"] for s in candidate.get("top_holdings", [])}
    if not cand_h:
        return 0.0
    overlaps = []
    for _, info in constituents.items():
        cur_h = {s["name"].lower(): s["weight"] for s in info.get("top_holdings", [])}
        common = set(cand_h) & set(cur_h)
        if not common:
            continue
        overlaps.append(sum(min(cand_h[n], cur_h[n]) for n in common))
    return round(max(overlaps) if overlaps else 0.0, 1)


# ══════════════════════════════════════════════════════════════════════════════
# 멀티팩터 스코어링
# ══════════════════════════════════════════════════════════════════════════════

def score_etf(
    etf: dict,
    momentum_score: float,
    overlap: float,
    held_tickers: set,
    supply_score:      float | None = None,
    fundamental_score: float | None = None,
    macro_score:       float | None = None,
    sentiment_score:   float | None = None,
) -> dict:
    """
    5팩터 점수 계산.
    각 팩터 스코어가 None 또는 NaN이면 해당 팩터 가중치의 NEUTRAL_RATIO(50%)를 중립값으로 사용.
    """
    import math as _math

    def _clean(v):
        """None / NaN / Inf → None 정규화."""
        if v is None:
            return None
        try:
            f = float(v)
            return None if _math.isnan(f) or _math.isinf(f) else f
        except (TypeError, ValueError):
            return None

    # 각 팩터 NaN 정규화 (source에서 이미 처리했어도 2차 방어)
    supply_score      = _clean(supply_score)
    fundamental_score = _clean(fundamental_score)
    macro_score       = _clean(macro_score)
    sentiment_score   = _clean(sentiment_score)
    momentum_score    = _clean(momentum_score)

    tier = etf.get("tier", "국내주식")
    w    = SCORE_WEIGHTS.get(tier, SCORE_WEIGHTS["국내주식"])

    f_momentum    = momentum_score    if momentum_score    is not None else w["momentum"]    * NEUTRAL_RATIO
    f_supply      = supply_score      if supply_score      is not None else w["supply"]      * NEUTRAL_RATIO
    f_fundamental = fundamental_score if fundamental_score is not None else w["fundamental"] * NEUTRAL_RATIO
    f_macro       = macro_score       if macro_score       is not None else w["macro"]       * NEUTRAL_RATIO
    f_sentiment   = sentiment_score   if sentiment_score   is not None else w["sentiment"]   * NEUTRAL_RATIO

    total = f_momentum + f_supply + f_macro + f_fundamental + f_sentiment

    # 어떤 팩터가 LIVE인지 추적
    live_flags = {
        "momentum":    momentum_score    is not None,
        "supply":      supply_score      is not None,
        "fundamental": fundamental_score is not None,
        "macro":       macro_score       is not None,
        "sentiment":   sentiment_score   is not None,
    }

    return {
        "total": round(min(max(total, 0), 100), 2),
        "factors": {
            "momentum":    round(f_momentum,    2),
            "supply":      round(f_supply,      2),
            "macro":       round(f_macro,       2),
            "fundamental": round(f_fundamental, 2),
            "sentiment":   round(f_sentiment,   2),
        },
        "live_flags":       live_flags,
        "overlap":          overlap,
        "is_held":          etf["ticker"] in held_tickers,
        "overlap_warning":  overlap >= 70,
    }


# ══════════════════════════════════════════════════════════════════════════════
# 스크리닝 실행
# ══════════════════════════════════════════════════════════════════════════════

def run_screener(phase_a_only: bool = False):
    """
    전체 스크리닝 실행.
    phase_a_only=True → 모멘텀 팩터만 LIVE (Phase A 모드).
    반환: (results 리스트, 위험자산비중, holdings)
    """
    global _PHASE_A_FORCED
    _PHASE_A_FORCED = phase_a_only

    with open(HOLDINGS_PATH, encoding="utf-8") as f:
        cfg = json.load(f)
    holdings     = cfg["holdings"]
    held_tickers = {h["ticker"] for h in holdings}
    total_val    = sum(h["value"] for h in holdings)
    risk_val     = sum(h["value"] for h in holdings if h.get("class") == "risk")
    risk_pct     = risk_val / total_val * 100 if total_val else 0.0

    constituents = {}
    if os.path.exists(CONSTITUENTS_PATH):
        with open(CONSTITUENTS_PATH, encoding="utf-8") as f:
            raw = json.load(f)
        constituents = {k: v for k, v in raw.items() if not k.startswith("_")}

    universe     = [e for e in ETF_UNIVERSE if not e.get("leverage_or_inverse")]
    tickers_list = [e["ticker"] for e in universe]

    # 티어맵: 티어별 백분위 분리에 사용 (Option ①)
    tier_map = {e["ticker"]: e.get("tier", "국내주식") for e in universe}

    # ── Phase A: 모멘텀 (항상 LIVE) ────────────────────────────────────────
    print(f"  📊 모멘텀 데이터 수집 중... ({len(tickers_list)}개)")
    mom_raw    = fetch_momentum_data(tickers_list)
    mom_scores = calc_momentum_scores(mom_raw, tier_map=tier_map)

    # ── Phase B-1: 수급 팩터 ───────────────────────────────────────────────
    supply_scores = {}
    if not phase_a_only and PYKRX_OK:
        print(f"  💰 수급 데이터 수집 중... (모멘텀 OHLCV 재사용)")
        try:
            supply_raw    = fetch_supply_demand_data(tickers_list, momentum_data=mom_raw)
            supply_scores = calc_supply_scores(supply_raw, tier_map=tier_map)
            live_count    = sum(1 for v in supply_raw.values() if v.get("ok"))
            print(f"     수급 LIVE: {live_count}/{len(tickers_list)}개")
        except Exception as e:
            print(f"  ⚠️  수급 데이터 실패: {e} — 중립 적용")

    # ── Phase B-2: 펀더멘탈 팩터 ──────────────────────────────────────────
    fundamental_scores = {}
    if not phase_a_only:
        try:
            fundamental_scores = fetch_fundamental_data(universe, constituents)
        except Exception as e:
            print(f"  ⚠️  펀더멘탈 데이터 실패: {e} — 중립 적용")

    # ── Phase C-1: 매크로 팩터 ─────────────────────────────────────────────
    macro_scores = {}
    if not phase_a_only:
        try:
            sys.path.insert(0, PIPELINE_DIR)
            from macro_data import get_macro_scores as _get_macro
            macro_scores = _get_macro(universe, SCORE_WEIGHTS)
            print(f"  🌐 매크로 팩터 수집 완료")
        except Exception as e:
            print(f"  ⚠️  매크로 데이터 실패: {e} — 중립 적용")

    # ── Phase C-2: 감성 팩터 ──────────────────────────────────────────────
    sentiment_scores = {}
    if not phase_a_only:
        try:
            from news_sentiment import get_sentiment_scores as _get_sentiment
            sentiment_scores = _get_sentiment(universe, SCORE_WEIGHTS)
            print(f"  📰 감성 팩터 수집 완료")
        except Exception as e:
            print(f"  ⚠️  감성 데이터 실패: {e} — 중립 적용")

    # ── 통합 스코어링 ──────────────────────────────────────────────────────
    results = []
    for etf in universe:
        ticker  = etf["ticker"]
        overlap = calc_portfolio_overlap(etf, constituents)
        tier    = etf.get("tier", "국내주식")
        mom_neutral = SCORE_WEIGHTS.get(tier, SCORE_WEIGHTS["국내주식"])["momentum"] * NEUTRAL_RATIO
        m_score = mom_scores.get(ticker, mom_neutral)

        sc_d = score_etf(
            etf, m_score, overlap, held_tickers,
            supply_score      = supply_scores.get(ticker),
            fundamental_score = fundamental_scores.get(ticker),
            macro_score       = macro_scores.get(ticker),
            sentiment_score   = sentiment_scores.get(ticker),
        )
        mom_d = mom_raw.get(ticker, {})

        results.append({
            **etf,
            "score":           sc_d["total"],
            "factors":         sc_d["factors"],
            "live_flags":      sc_d["live_flags"],
            "overlap":         overlap,
            "overlap_warning": sc_d["overlap_warning"],
            "is_held":         sc_d["is_held"],
            "mom_ret_3m":      mom_d.get("ret_3m",    0) * 100,
            "mom_ret_6m":      mom_d.get("ret_6m",    0) * 100,
            "mom_ret_12_1m":   mom_d.get("ret_12_1m", 0) * 100,
            "mom_data_ok":     mom_d.get("ok", False),
        })

    results.sort(key=lambda x: (-x["score"], x["name"]))
    return results, risk_pct, holdings


# ══════════════════════════════════════════════════════════════════════════════
# HTML 리포트
# ══════════════════════════════════════════════════════════════════════════════

def _tier_badge(tier: str) -> str:
    colors = {
        "국내주식": ("1e3a5f", "93c5fd"), "해외지수": ("14322a", "86efac"),
        "해외테마": ("2d1b69", "c4b5fd"), "안전자산": ("1f2937", "9ca3af"),
    }
    bg, fg = colors.get(tier, ("1f2937", "9ca3af"))
    return (f'<span style="background:#{bg};color:#{fg};padding:1px 7px;border-radius:8px;'
            f'font-size:0.78em;font-weight:700">{tier}</span>')


def _score_color(sc: float) -> str:
    return "#16a34a" if sc >= 58 else "#d97706" if sc >= 50 else "#94a3b8"


def build_html(results: list, risk_pct: float, date_str: str) -> str:
    watch_cands = [r for r in results if not r["is_held"] and not r["overlap_warning"]]
    top_by_tier = {t: [r for r in watch_cands if r["tier"] == t][:3]
                   for t in ["국내주식", "해외지수", "해외테마"]}

    top_cards = ""
    tier_labels = {"국내주식": "🇰🇷 국내주식", "해외지수": "🌏 해외지수", "해외테마": "🚀 해외테마"}
    for tier, items in top_by_tier.items():
        if not items:
            continue
        cards = ""
        for r in items:
            sc_col   = _score_color(r["score"])
            label    = r.get("domestic_sector") or r.get("region") or r.get("theme") or ""
            top2     = ", ".join(s["name"] for s in r.get("top_holdings", [])[:2])
            mom_col  = "#16a34a" if r["mom_ret_3m"] >= 0 else "#dc2626"
            mom_str  = f"{r['mom_ret_3m']:+.1f}%"
            cards += f"""
            <div style="background:#1e293b;border-radius:10px;padding:14px;border:1px solid #334155">
              <div style="display:flex;justify-content:space-between;margin-bottom:6px">
                <div>
                  <div style="font-weight:700;color:#f1f5f9;font-size:0.88em">{r['name']}</div>
                  <div style="font-size:0.74em;color:#64748b;margin-top:1px">{label}</div>
                </div>
                <div style="text-align:right">
                  <div style="font-size:1.3em;font-weight:800;color:{sc_col}">{r['score']:.1f}</div>
                  <div style="font-size:0.68em;color:#475569">/ 100</div>
                </div>
              </div>
              <div style="font-size:0.78em;color:#64748b">
                <span style="color:{mom_col}">3M {mom_str}</span> &nbsp;|&nbsp;
                모멘텀 {r['factors']['momentum']:.1f}pt &nbsp;|&nbsp;
                <span style="color:#475569">{top2[:32]}</span>
              </div>
            </div>"""
        top_cards += f"""
        <div style="margin-bottom:16px">
          <div style="font-size:0.82em;font-weight:700;color:#64748b;margin-bottom:8px">{tier_labels[tier]}</div>
          <div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(240px,1fr));gap:8px">{cards}</div>
        </div>"""

    rows = ""
    for r in results:
        sc_col   = _score_color(r["score"])
        ov_col   = "#dc2626" if r["overlap"] >= 70 else "#d97706" if r["overlap"] >= 40 else "#16a34a"
        mom_col  = "#16a34a" if r["mom_ret_3m"] >= 0 else "#dc2626"
        label    = r.get("domestic_sector") or r.get("region") or r.get("theme") or ""
        top3     = ", ".join(s["name"] for s in r.get("top_holdings", [])[:3])
        held_b   = ('<span style="background:#312e81;color:#c7d2fe;padding:1px 6px;border-radius:6px;'
                    'font-size:0.75em;font-weight:700">보유중</span> ') if r["is_held"] else ""
        warn_b   = ('<span style="background:#7f1d1d;color:#fca5a5;padding:1px 6px;border-radius:6px;'
                    'font-size:0.75em">중복⚠</span> ') if r["overlap_warning"] else ""
        no_data  = '<span style="color:#475569;font-size:0.74em"> ※부족</span>' if not r["mom_data_ok"] else ""
        rows += f"""<tr style="{'background:#1a1f35' if r['is_held'] else ''}">
          <td style="padding:9px 12px">
            {held_b}{warn_b}
            <div style="font-weight:600;color:#e2e8f0;font-size:0.87em">{r['name']}</div>
            <div style="font-size:0.73em;color:#475569;margin-top:1px">{r['ticker']}</div>
          </td>
          <td style="padding:9px 12px">{_tier_badge(r['tier'])}</td>
          <td style="padding:9px 12px;color:#64748b;font-size:0.82em">{label}</td>
          <td style="padding:9px 12px;text-align:center;font-weight:800;color:{sc_col}">{r['score']:.1f}</td>
          <td style="padding:9px 12px;text-align:center">
            <span style="color:{mom_col};font-weight:700">{r['mom_ret_3m']:+.1f}%</span>{no_data}
          </td>
          <td style="padding:9px 12px;text-align:center;color:{ov_col};font-weight:700">{r['overlap']:.0f}%</td>
          <td style="padding:9px 12px;font-size:0.78em;color:#64748b">{top3}</td>
        </tr>"""

    # 팩터 LIVE 현황 판단 (결과 첫 항목에서 확인)
    live_flags = results[0].get("live_flags", {}) if results else {}
    supply_live      = live_flags.get("supply", False)
    fundamental_live = live_flags.get("fundamental", False)
    macro_live       = live_flags.get("macro", False)
    sentiment_live   = live_flags.get("sentiment", False)

    def _status(live: bool, phase: str) -> str:
        return f'<span style="color:#16a34a">✅ LIVE</span>' if live else \
               f'<span style="color:#78716c">⏳ {phase} 중립</span>'

    phase_note = f"""
    <div style="background:#1c1917;border:1px solid #44403c;border-radius:8px;padding:12px 16px;
                margin-bottom:16px;font-size:0.82em;color:#78716c">
      <b style="color:#a8a29e">⚙ 팩터 스코어링 현황 (100점 만점)</b><br>
      ✅ <b>모멘텀 25점</b>: KRX OHLCV 3M·6M·12-1M 복합 — LIVE<br>
      {_status(supply_live, 'Phase B')} <b>수급 20점</b>: 외국인·기관 순매수 20일 백분위<br>
      {_status(fundamental_live, 'Phase B')} <b>펀더멘탈 10~30점</b>: pykrx ROE·PER / yfinance 상대강도<br>
      {_status(macro_live, 'Phase C')} <b>매크로 15~35점</b>: FRED / ECOS API (키 설정 시 활성)<br>
      {_status(sentiment_live, 'Phase C')} <b>감성 10점</b>: 네이버 뉴스 API (키 설정 시 활성)
    </div>"""

    return f"""<!DOCTYPE html>
<html lang="ko"><head>
  <meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
  <title>ETF 스크리너 v2 — {date_str}</title>
  <style>
    * {{ box-sizing:border-box; margin:0; padding:0; }}
    body {{ font-family:-apple-system,'Malgun Gothic',sans-serif; background:#0f1117; color:#e2e8f0; padding:20px; font-size:14px; }}
    .card {{ background:#161b2e; border-radius:14px; padding:20px; border:1px solid #1e293b; margin-bottom:16px; }}
    h2 {{ font-size:0.9em; font-weight:700; color:#94a3b8; margin-bottom:14px; }}
    table {{ width:100%; border-collapse:collapse; }}
    thead tr {{ background:#0f172a; }}
    th {{ padding:8px 12px; font-size:0.78em; color:#475569; font-weight:600; text-align:left; border-bottom:1px solid #1e293b; }}
    tbody tr:hover td {{ background:#1a2035 !important; }}
  </style>
</head><body>
  <div style="max-width:1100px;margin:0 auto">
    <div style="background:linear-gradient(135deg,#1e3a5f,#1d4ed8);color:white;border-radius:16px;padding:22px 26px;margin-bottom:20px">
      <div style="display:flex;justify-content:space-between;align-items:flex-start">
        <div>
          <h1 style="font-size:1.25em;font-weight:800;margin-bottom:4px">🔍 ETF 스크리너 v3.0</h1>
          <div style="font-size:0.82em;opacity:.7">{date_str} | 유니버스 {len(results)}개 | Phase B</div>
        </div>
        <div style="text-align:right">
          <div style="font-size:0.78em;color:#93c5fd">위험자산</div>
          <div style="font-size:1.5em;font-weight:800;color:{'#fca5a5' if risk_pct>=69 else '#fde047' if risk_pct>=65 else '#86efac'}">{risk_pct:.1f}%</div>
        </div>
      </div>
    </div>

    <div class="card">
      {phase_note}
      <h2>⭐ 티어별 신규 편입 후보 (미보유·중복70%미만)</h2>
      {top_cards}
    </div>

    <div class="card">
      <h2>📋 전체 ETF 유니버스 스코어링</h2>
      <table>
        <thead><tr>
          <th>ETF</th><th>분류</th><th>섹터/테마</th>
          <th style="text-align:center">스코어</th>
          <th style="text-align:center">3M 수익률</th>
          <th style="text-align:center">포트중복</th>
          <th>주요 구성종목</th>
        </tr></thead>
        <tbody>{rows}</tbody>
      </table>
    </div>
    <div style="text-align:center;color:#334155;font-size:0.75em;padding:12px 0">
      DC형 퇴직연금 허용 ETF | 레버리지·인버스 제외 | {date_str}
    </div>
  </div>
</body></html>"""


# ══════════════════════════════════════════════════════════════════════════════
# 메인
# ══════════════════════════════════════════════════════════════════════════════

def main():
    args         = sys.argv[1:]
    show_only    = "--show"      in args
    open_html    = "--html"      in args
    watch_only   = "--watchlist" in args
    skip_watch   = "--html"      in args
    phase_a_only = "--phase-a"   in args

    date_str = date.today().strftime("%Y-%m-%d")
    phase_tag = "v3.0 Phase B" if not phase_a_only else "v3.0 Phase A (강제)"
    print(f"\n{'='*60}")
    print(f"  ETF 스크리너 {phase_tag}  [{date_str}]")
    print(f"{'='*60}")

    if watch_only:
        try:
            sys.path.insert(0, PIPELINE_DIR)
            from watchlist_manager import WatchlistManager
            WatchlistManager().print_status()
        except Exception as e:
            print(f"  워치리스트 로드 실패: {e}")
        return

    results, risk_pct, holdings = run_screener(phase_a_only=phase_a_only)

    print(f"\n  📊 위험자산: {risk_pct:.1f}%")
    print(f"\n  🏆 티어별 TOP 3 후보 (미보유·중복<70%):")
    for tier in ["국내주식", "해외지수", "해외테마"]:
        top = [r for r in results if r["tier"] == tier
               and not r["is_held"] and not r["overlap_warning"]][:3]
        if not top:
            continue
        print(f"\n  [{tier}]")
        for i, r in enumerate(top, 1):
            m = f"3M {r['mom_ret_3m']:+.1f}%" if r["mom_data_ok"] else "데이터부족"
            print(f"    {i}. [{r['score']:.1f}pt] {r['name']:<28} {m}")

    if not show_only:
        html_path = os.path.join(DATA_DIR, f"screener_{date_str}.html")
        with open(html_path, "w", encoding="utf-8") as f:
            f.write(build_html(results, risk_pct, date_str))
        print(f"\n  📄 HTML: {html_path}")

        if not skip_watch:
            try:
                sys.path.insert(0, PIPELINE_DIR)
                from watchlist_manager import WatchlistManager
                wm = WatchlistManager()
                added, expired = wm.update(results)
                if added:
                    print(f"  ✅ 워치리스트 추가: {', '.join(added)}")
                if expired:
                    print(f"  🗑  워치리스트 만료: {', '.join(expired)}")
            except Exception as e:
                print(f"  ⚠️  워치리스트 업데이트 실패: {e}")

        if open_html:
            subprocess.Popen(["open", html_path])
        return html_path

    return None


if __name__ == "__main__":
    main()
