"""
워치리스트 매니저 v1.0
DC형 퇴직연금 ETF 투자 시스템

■ 슬롯 제한
  - 국내주식: 10개 (섹터별 최대 2개)
  - 해외지수:  3개
  - 해외테마:  5개
  - 합계:     18개

■ 진입 조건 (3가지 모두 충족)
  1. 스코어 ≥ 진입임계값 (Phase A: 48~50점)
  2. 해당 티어 슬롯 여유 있거나, 최하위 종목보다 +5점 이상
  3. 포트폴리오 중복도 < 70% (overlap_warning = False)

■ 자동 만료 조건 (OR)
  - 4주 연속 스코어 < 45점
  - 등재 후 12주 경과 + 누적 가상 수익률 < -10%
  - 동일 섹터(국내주식) 상위 종목이 +10점 이상 차이로 신규 진입 시 하위 교체

■ watchlist.json 스키마
  {
    "_meta": { version, last_updated, slots },
    "items": [ { ...per-ETF fields... } ]
  }
"""

import json
import os
from datetime import date, datetime, timedelta

PIPELINE_DIR   = os.path.dirname(os.path.abspath(__file__))
DATA_DIR       = os.path.join(PIPELINE_DIR, "..", "data")
WATCHLIST_PATH = os.path.join(DATA_DIR, "watchlist.json")

os.makedirs(DATA_DIR, exist_ok=True)

# ── 슬롯 설정 ─────────────────────────────────────────────────────────────
SLOT_LIMITS = {"국내주식": 10, "해외지수": 3, "해외테마": 5}
SECTOR_SLOT_LIMIT = 2       # 국내주식 섹터별 최대 슬롯

# ── 진입/만료 기준 ─────────────────────────────────────────────────────────
ENTRY_SCORE = {"국내주식": 48.0, "해외지수": 50.0, "해외테마": 48.0}
ENTRY_OVERLAP_MAX = 70.0    # 진입 차단 중복도 임계값 (%)
REPLACE_MARGIN    = 5.0     # 슬롯 교체 시 새 종목이 기존보다 높아야 하는 점수 차

EXPIRE_LOW_SCORE_WEEKS     = 4     # 연속 낮은 스코어 주수
EXPIRE_LOW_SCORE_THRESHOLD = 45.0  # 낮은 스코어 기준
EXPIRE_MAX_WEEKS           = 12    # 최대 관찰 주수
EXPIRE_LOSS_THRESHOLD      = -10.0 # 12주 이후 수익률 임계값 (%)


def _today_str() -> str:
    return date.today().isoformat()


def _weeks_since(date_str: str) -> float:
    try:
        d = datetime.strptime(date_str, "%Y-%m-%d").date()
        return (date.today() - d).days / 7
    except Exception:
        return 0.0


# ══════════════════════════════════════════════════════════════════════════════
# WatchlistManager
# ══════════════════════════════════════════════════════════════════════════════

class WatchlistManager:

    def __init__(self, path: str = WATCHLIST_PATH):
        self.path = path
        self._data = self._load()

    # ── 파일 I/O ──────────────────────────────────────────────────────────

    def _load(self) -> dict:
        if os.path.exists(self.path):
            with open(self.path, encoding="utf-8") as f:
                return json.load(f)
        return self._empty_schema()

    def _save(self):
        self._data["_meta"]["last_updated"] = _today_str()
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(self._data, f, ensure_ascii=False, indent=2)

    @staticmethod
    def _empty_schema() -> dict:
        return {
            "_meta": {
                "version": "1.0",
                "last_updated": _today_str(),
                "slots": SLOT_LIMITS,
                "phase": "A",
                "description": "DC형 퇴직연금 ETF 워치리스트",
            },
            "items": [],
        }

    # ── 조회 헬퍼 ─────────────────────────────────────────────────────────

    @property
    def active_items(self) -> list:
        return [i for i in self._data["items"] if i["status"] == "watching"]

    def active_by_tier(self, tier: str) -> list:
        return [i for i in self.active_items if i["tier"] == tier]

    def _sector_count(self, sector: str) -> int:
        return sum(1 for i in self.active_items
                   if i.get("domestic_sector") == sector)

    def _slot_used(self, tier: str) -> int:
        return len(self.active_by_tier(tier))

    def _slot_available(self, tier: str) -> bool:
        return self._slot_used(tier) < SLOT_LIMITS.get(tier, 0)

    def _lowest_in_tier(self, tier: str) -> dict | None:
        items = self.active_by_tier(tier)
        return min(items, key=lambda x: x.get("latest_score", 0)) if items else None

    # ── 진입 심사 ─────────────────────────────────────────────────────────

    def _can_enter(self, etf_result: dict) -> tuple[bool, str]:
        """
        (가능 여부, 사유) 반환.
        etf_result: etf_screener.run_screener() 결과 항목 1개.
        """
        tier    = etf_result.get("tier", "")
        score   = etf_result.get("score", 0)
        overlap = etf_result.get("overlap", 0)
        ticker  = etf_result.get("ticker", "")

        if tier not in SLOT_LIMITS:
            return False, f"관리 대상 티어 아님 ({tier})"

        # 이미 워치리스트에 있음
        if any(i["ticker"] == ticker for i in self.active_items):
            return False, "이미 등재됨"

        # 중복도 초과
        if overlap >= ENTRY_OVERLAP_MAX:
            return False, f"중복도 {overlap:.1f}% ≥ {ENTRY_OVERLAP_MAX}%"

        # 스코어 기준
        threshold = ENTRY_SCORE.get(tier, 48.0)
        if score < threshold:
            return False, f"스코어 {score:.1f} < 기준 {threshold}"

        # 섹터 슬롯 (국내주식)
        if tier == "국내주식":
            sector = etf_result.get("domestic_sector", "기타")
            if self._sector_count(sector) >= SECTOR_SLOT_LIMIT:
                # 교체 가능 여부 확인 (하위 종목보다 5점 이상 높아야)
                sector_items = [i for i in self.active_by_tier("국내주식")
                                if i.get("domestic_sector") == sector]
                lowest = min(sector_items, key=lambda x: x.get("latest_score", 0))
                if score >= lowest.get("latest_score", 0) + REPLACE_MARGIN:
                    return True, f"섹터 교체 (기존 최하위 {lowest['name']} {lowest.get('latest_score',0):.1f}pt 교체)"
                return False, (f"섹터 슬롯 만료 ({sector} 2/2 사용, "
                               f"기존 최하위 {lowest.get('latest_score',0):.1f}pt + {REPLACE_MARGIN}점 필요)")

        # 티어 슬롯
        if not self._slot_available(tier):
            lowest = self._lowest_in_tier(tier)
            if lowest and score >= lowest.get("latest_score", 0) + REPLACE_MARGIN:
                return True, f"티어 교체 ({lowest['name']} {lowest.get('latest_score',0):.1f}pt 교체)"
            return False, (f"티어 슬롯 만료 ({tier} {self._slot_used(tier)}/{SLOT_LIMITS[tier]})")

        return True, "신규 등재"

    # ── 등재 ─────────────────────────────────────────────────────────────

    def _add_item(self, etf_result: dict, reason: str = "") -> dict:
        today = _today_str()
        item = {
            "ticker":          etf_result["ticker"],
            "name":            etf_result["name"],
            "tier":            etf_result.get("tier", ""),
            "domestic_sector": etf_result.get("domestic_sector"),
            "region":          etf_result.get("region"),
            "theme":           etf_result.get("theme"),
            "entry_date":      today,
            "entry_price":     None,        # paper_trading.py에서 KRX 가격으로 채움
            "entry_score":     etf_result["score"],
            "latest_score":    etf_result["score"],
            "virtual_units":   100,
            "status":          "watching",
            "entry_reason":    reason,
            "score_history":   [{"date": today, "score": etf_result["score"]}],
            "price_history":   [],          # paper_trading.py에서 채움
            "consecutive_low_score_weeks": 0,
            "exit_date":       None,
            "exit_price":      None,
            "exit_reason":     None,
            "virtual_return_pct": None,
        }
        self._data["items"].append(item)
        return item

    def _expire_item(self, ticker: str, reason: str, current_price: float | None = None):
        for item in self._data["items"]:
            if item["ticker"] == ticker and item["status"] == "watching":
                item["status"]      = "expired"
                item["exit_date"]   = _today_str()
                item["exit_price"]  = current_price
                item["exit_reason"] = reason
                if current_price and item.get("entry_price"):
                    item["virtual_return_pct"] = round(
                        (current_price - item["entry_price"]) / item["entry_price"] * 100, 2
                    )
                break

    # ── 스코어 업데이트 ───────────────────────────────────────────────────

    def _update_score(self, ticker: str, new_score: float):
        today = _today_str()
        for item in self._data["items"]:
            if item["ticker"] == ticker and item["status"] == "watching":
                item["latest_score"] = new_score
                item["score_history"].append({"date": today, "score": new_score})
                # 연속 낮은 스코어 카운트
                if new_score < EXPIRE_LOW_SCORE_THRESHOLD:
                    item["consecutive_low_score_weeks"] += 1
                else:
                    item["consecutive_low_score_weeks"] = 0
                break

    # ── 자동 만료 체크 ────────────────────────────────────────────────────

    def _check_expiry(self, item: dict) -> tuple[bool, str]:
        """만료 여부와 사유 반환."""
        # 4주 연속 낮은 스코어
        if item.get("consecutive_low_score_weeks", 0) >= EXPIRE_LOW_SCORE_WEEKS:
            return True, f"{EXPIRE_LOW_SCORE_WEEKS}주 연속 {EXPIRE_LOW_SCORE_THRESHOLD}점 미만"

        # 12주 경과 + 수익률 임계 이하
        weeks = _weeks_since(item.get("entry_date", _today_str()))
        ret   = item.get("virtual_return_pct")
        if weeks >= EXPIRE_MAX_WEEKS and ret is not None and ret < EXPIRE_LOSS_THRESHOLD:
            return True, f"{EXPIRE_MAX_WEEKS}주 경과 + 수익률 {ret:.1f}% < {EXPIRE_LOSS_THRESHOLD}%"

        return False, ""

    # ── 전체 업데이트 (스크리너 실행 후 호출) ────────────────────────────

    def update(self, screener_results: list) -> tuple[list, list]:
        """
        스크리너 결과를 받아 워치리스트 진입/만료 처리.
        반환: (추가된 종목명 리스트, 만료된 종목명 리스트)
        """
        today = _today_str()
        score_map = {r["ticker"]: r for r in screener_results}
        added   = []
        expired = []

        # 1. 기존 활성 항목 스코어 업데이트 + 만료 체크
        for item in list(self.active_items):
            ticker = item["ticker"]
            if ticker in score_map:
                self._update_score(ticker, score_map[ticker]["score"])

            should_expire, reason = self._check_expiry(item)
            if should_expire:
                self._expire_item(ticker, reason)
                expired.append(item["name"])

        # 2. 슬롯 교체 — 섹터 교체 먼저 처리 (국내주식)
        for r in sorted(screener_results, key=lambda x: -x["score"]):
            if r.get("is_held") or r["tier"] not in SLOT_LIMITS:
                continue
            if any(i["ticker"] == r["ticker"] for i in self.active_items):
                continue
            ok, reason = self._can_enter(r)
            if ok:
                if "교체" in reason:
                    # 교체 대상 찾아서 만료
                    if r["tier"] == "국내주식":
                        sector = r.get("domestic_sector", "기타")
                        sector_items = [i for i in self.active_by_tier("국내주식")
                                        if i.get("domestic_sector") == sector]
                        if sector_items:
                            lowest = min(sector_items, key=lambda x: x.get("latest_score", 0))
                            self._expire_item(lowest["ticker"], f"슬롯 교체 → {r['name']} 진입")
                            expired.append(lowest["name"])
                    else:
                        lowest = self._lowest_in_tier(r["tier"])
                        if lowest:
                            self._expire_item(lowest["ticker"], f"슬롯 교체 → {r['name']} 진입")
                            expired.append(lowest["name"])
                self._add_item(r, reason)
                added.append(r["name"])

        self._save()
        return added, expired

    # ── 가상 수익률 업데이트 (paper_trading.py에서 호출) ─────────────────

    def update_virtual_return(self, ticker: str, current_price: float):
        for item in self._data["items"]:
            if item["ticker"] == ticker and item["status"] == "watching":
                today = _today_str()
                item["price_history"].append({"date": today, "price": current_price})
                if item.get("entry_price") and item["entry_price"] > 0:
                    item["virtual_return_pct"] = round(
                        (current_price - item["entry_price"]) / item["entry_price"] * 100, 2
                    )
                break
        self._save()

    def set_entry_price(self, ticker: str, price: float):
        """등재 당일 KRX 종가로 가상 매수가 설정."""
        for item in self._data["items"]:
            if item["ticker"] == ticker and item["status"] == "watching":
                if item.get("entry_price") is None:
                    item["entry_price"] = price
                    item["price_history"] = [{"date": _today_str(), "price": price}]
                break
        self._save()

    def promote(self, ticker: str):
        """실제 포트폴리오 편입 시 상태를 'promoted'로 변경."""
        for item in self._data["items"]:
            if item["ticker"] == ticker and item["status"] == "watching":
                item["status"]    = "promoted"
                item["exit_date"] = _today_str()
                item["exit_reason"] = "포트폴리오 편입"
                break
        self._save()

    # ── 조회 ─────────────────────────────────────────────────────────────

    def get_watchlist_summary(self) -> dict:
        """리포트용 요약 딕셔너리 반환."""
        summary = {
            "total_active": len(self.active_items),
            "slots":        SLOT_LIMITS,
            "by_tier":      {},
            "items":        self.active_items,
        }
        for tier in SLOT_LIMITS:
            items = self.active_by_tier(tier)
            summary["by_tier"][tier] = {
                "used":  len(items),
                "limit": SLOT_LIMITS[tier],
                "items": items,
            }
        return summary

    def get_performance_summary(self) -> list:
        """성과 검증용 — 가상 수익률이 있는 모든 항목 반환 (활성 + 만료)."""
        return [i for i in self._data["items"] if i.get("virtual_return_pct") is not None]

    def print_status(self):
        print(f"\n{'='*60}")
        print(f"  📋 워치리스트 현황  [{_today_str()}]")
        print(f"{'='*60}")
        for tier, limit in SLOT_LIMITS.items():
            items = self.active_by_tier(tier)
            print(f"\n  [{tier}] {len(items)}/{limit}개")
            for item in sorted(items, key=lambda x: -x.get("latest_score", 0)):
                ret_str = (f"  가상수익 {item['virtual_return_pct']:+.1f}%"
                           if item.get("virtual_return_pct") is not None else "")
                weeks = _weeks_since(item.get("entry_date", _today_str()))
                print(f"    {item['score_history'][-1]['score']:.1f}pt  {item['name']:<28}"
                      f"  등재 {weeks:.1f}주{ret_str}")
        print()
