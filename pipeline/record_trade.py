"""
매매일지 기록 도구 — record_trade.py
DC형 퇴직연금 투자 시스템

사용법:
  # 매수
  python3 pipeline/record_trade.py buy 445290 "KODEX 코스닥글로벌" 583 17135

  # 매도
  python3 pipeline/record_trade.py sell 445290 "KODEX 코스닥글로벌" 583 18000

  # 매매일지 조회
  python3 pipeline/record_trade.py show

  # 매매일지 조회 (특정 종목)
  python3 pipeline/record_trade.py show 445290
"""

import json
import os
import sys
from datetime import date

BASE_DIR     = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
JOURNAL_PATH = os.path.join(BASE_DIR, "data", "trade_journal.json")
HOLDINGS_PATH = os.path.join(BASE_DIR, "data", "holdings_config.json")


# ══════════════════════════════════════════════════════════════════════════════
# 헬퍼
# ══════════════════════════════════════════════════════════════════════════════

def load_journal() -> dict:
    if os.path.exists(JOURNAL_PATH):
        with open(JOURNAL_PATH, encoding="utf-8") as f:
            return json.load(f)
    return {"_comment": "DC형 퇴직연금 매매일지", "trades": []}


def save_journal(data: dict):
    with open(JOURNAL_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def load_holdings() -> dict:
    with open(HOLDINGS_PATH, encoding="utf-8") as f:
        return json.load(f)


def save_holdings(data: dict):
    with open(HOLDINGS_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def next_trade_id(trades: list) -> str:
    year = date.today().year
    prefix = f"TR-{year}-"
    nums = [int(t["id"].split("-")[-1]) for t in trades if t["id"].startswith(prefix)]
    n = max(nums) + 1 if nums else 1
    return f"{prefix}{n:03d}"


# ══════════════════════════════════════════════════════════════════════════════
# 매수 처리
# ══════════════════════════════════════════════════════════════════════════════

def record_buy(ticker: str, name: str, qty: int, price: int, memo: str = ""):
    amount = qty * price
    trade_date = date.today().isoformat()

    # ── 매매일지 기록 ───────────────────────────────────────────────────────
    journal = load_journal()
    trade = {
        "id":              next_trade_id(journal["trades"]),
        "date":            trade_date,
        "action":          "BUY",
        "ticker":          ticker,
        "name":            name,
        "qty":             qty,
        "price":           price,
        "amount":          amount,
        "cost_basis":      None,
        "realized_profit": None,
        "return_pct":      None,
        "memo":            memo,
    }
    journal["trades"].append(trade)
    save_journal(journal)

    # ── holdings_config 업데이트 ────────────────────────────────────────────
    cfg = load_holdings()
    holdings = cfg["holdings"]

    # 기존 종목 찾기
    existing = next((h for h in holdings if h["ticker"] == ticker), None)

    if existing:
        old_qty  = existing.get("qty") or 0
        old_cost = existing.get("cost") or 0
        new_qty  = old_qty + qty
        new_cost = old_cost + amount
        new_avg  = round(new_cost / new_qty) if new_qty else 0
        existing["qty"]       = new_qty
        existing["cost"]      = new_cost
        existing["avg_price"] = new_avg
        existing["name"]      = name          # 이름도 최신화
        existing["value"]     = new_qty * price   # 당일 종가 기준 잠정
        existing["profit"]    = (new_qty * price) - new_cost
        existing["_last_trade"] = trade_date
    else:
        # 신규 종목
        holdings.append({
            "ticker":           ticker,
            "name":             name,
            "class":            "risk",
            "value":            amount,
            "avg_price":        price,
            "qty":              qty,
            "cost":             amount,
            "profit":           0,
            "leverage_or_inverse": False,
            "_last_trade":      trade_date,
        })

    # 현금 차감
    cash = next((h for h in holdings if h["ticker"] == "CASH"), None)
    if cash:
        cash["value"] = max(0, (cash.get("value") or 0) - amount)
        cash["_memo"] = f"{trade_date} {name} 매수 {amount:,}원 차감"

    # _trade_log에도 추가 (기존 구조 호환)
    if "_trade_log" not in cfg:
        cfg["_trade_log"] = []
    cfg["_trade_log"].append({
        "date": trade_date, "action": "매수",
        "ticker": ticker, "name": name,
        "qty": qty, "price": price, "amount": amount,
        "memo": memo,
    })

    cfg["_updated"] = trade_date
    save_holdings(cfg)

    print(f"\n  ✅ 매수 기록 완료 [{trade['id']}]")
    print(f"     {name} ({ticker})")
    print(f"     {qty:,}주 × {price:,}원 = {amount:,}원")
    if existing:
        print(f"     보유 현황: {existing['qty']:,}주, 평단 {existing['avg_price']:,}원")
    print()


# ══════════════════════════════════════════════════════════════════════════════
# 매도 처리
# ══════════════════════════════════════════════════════════════════════════════

def record_sell(ticker: str, name: str, qty: int, price: int, memo: str = ""):
    amount = qty * price
    trade_date = date.today().isoformat()

    cfg = load_holdings()
    holdings = cfg["holdings"]
    existing = next((h for h in holdings if h["ticker"] == ticker), None)

    cost_basis      = None
    realized_profit = None
    return_pct      = None

    if existing:
        old_qty  = existing.get("qty") or 0
        old_cost = existing.get("cost") or 0
        avg      = existing.get("avg_price") or (old_cost / old_qty if old_qty else 0)

        cost_basis      = round(avg * qty)
        realized_profit = amount - cost_basis
        return_pct      = round(realized_profit / cost_basis * 100, 2) if cost_basis else None

        new_qty  = old_qty - qty
        new_cost = max(0, old_cost - cost_basis)

        if new_qty <= 0:
            # 전량 매도 → 종목 제거
            holdings.remove(existing)
        else:
            existing["qty"]    = new_qty
            existing["cost"]   = new_cost
            existing["value"]  = new_qty * price
            existing["profit"] = (new_qty * price) - new_cost
            existing["_last_trade"] = trade_date

        # 현금 증가
        cash = next((h for h in holdings if h["ticker"] == "CASH"), None)
        if cash:
            cash["value"] = (cash.get("value") or 0) + amount
            cash["_memo"] = f"{trade_date} {name} 매도 {amount:,}원 입금"

    # ── 매매일지 기록 ───────────────────────────────────────────────────────
    journal = load_journal()
    trade = {
        "id":              next_trade_id(journal["trades"]),
        "date":            trade_date,
        "action":          "SELL",
        "ticker":          ticker,
        "name":            name,
        "qty":             qty,
        "price":           price,
        "amount":          amount,
        "cost_basis":      cost_basis,
        "realized_profit": realized_profit,
        "return_pct":      return_pct,
        "memo":            memo,
    }
    journal["trades"].append(trade)
    save_journal(journal)

    if "_trade_log" not in cfg:
        cfg["_trade_log"] = []
    cfg["_trade_log"].append({
        "date": trade_date, "action": "매도",
        "ticker": ticker, "name": name,
        "qty": qty, "price": price, "amount": amount,
        "realized_profit": realized_profit,
        "memo": memo,
    })

    cfg["_updated"] = trade_date
    save_holdings(cfg)

    sign = "+" if (realized_profit or 0) >= 0 else ""
    print(f"\n  ✅ 매도 기록 완료 [{trade['id']}]")
    print(f"     {name} ({ticker})")
    print(f"     {qty:,}주 × {price:,}원 = {amount:,}원")
    if realized_profit is not None:
        print(f"     실현손익: {sign}{realized_profit:,}원  ({sign}{return_pct}%)")
    print()


# ══════════════════════════════════════════════════════════════════════════════
# 매매일지 조회
# ══════════════════════════════════════════════════════════════════════════════

def show_journal(ticker_filter: str = None):
    journal = load_journal()
    trades  = journal.get("trades", [])

    if ticker_filter:
        trades = [t for t in trades if t["ticker"] == ticker_filter]

    if not trades:
        print("  매매 기록이 없습니다.")
        return

    print()
    print("  ══════════════════════════════════════════════════════════")
    print("    DC형 퇴직연금 — 매매일지")
    print("  ══════════════════════════════════════════════════════════")
    print(f"  {'ID':<12} {'날짜':<12} {'구분':<6} {'종목':<22} {'수량':>7} {'단가':>9} {'금액':>13} {'손익':>12}")
    print("  " + "─" * 94)

    total_buy  = 0
    total_sell = 0
    total_profit = 0

    for t in sorted(trades, key=lambda x: x["date"]):
        action = "▲매수" if t["action"] == "BUY" else "▼매도"
        name   = t["name"][:20]
        profit_str = ""
        if t["action"] == "SELL" and t.get("realized_profit") is not None:
            p = t["realized_profit"]
            profit_str = f"{'+' if p>=0 else ''}{p:,}원"
            total_profit += p

        if t["action"] == "BUY":
            total_buy += t["amount"]
        else:
            total_sell += t["amount"]

        print(f"  {t['id']:<12} {t['date']:<12} {action:<6} {name:<22} "
              f"{t['qty']:>7,} {t['price']:>9,} {t['amount']:>13,} {profit_str:>12}")

        if t.get("memo"):
            print(f"  {'':12} {'':12} {'':6} └ {t['memo']}")

    print("  " + "─" * 94)
    print(f"  총 매수: {total_buy:,}원  |  총 매도: {total_sell:,}원  |  실현손익 합계: {'+' if total_profit>=0 else ''}{total_profit:,}원")
    print()


# ══════════════════════════════════════════════════════════════════════════════
# 보유 현황 요약
# ══════════════════════════════════════════════════════════════════════════════

def show_holdings():
    cfg = load_holdings()
    holdings = cfg["holdings"]

    print()
    print("  ══════════════════════════════════════════════════════════")
    print(f"    보유 현황  (기준: {cfg.get('_updated', '-')})")
    print("  ══════════════════════════════════════════════════════════")
    print(f"  {'종목':<24} {'수량':>8} {'평단':>9} {'평가금액':>14} {'손익':>13}")
    print("  " + "─" * 72)

    total_value  = 0
    total_cost   = 0
    for h in holdings:
        v = h.get("value") or 0
        c = h.get("cost") or 0
        p = h.get("profit") or 0
        total_value += v
        total_cost  += c
        avg   = h.get("avg_price")
        qty   = h.get("qty")
        sign  = "+" if p >= 0 else ""
        avg_s = f"{avg:,}" if avg else "—"
        qty_s = f"{qty:,}" if qty else "—"
        print(f"  {h['name']:<24} {qty_s:>8} {avg_s:>9} {v:>14,} {sign}{p:>12,}")

    print("  " + "─" * 72)
    total_profit = total_value - total_cost
    sign = "+" if total_profit >= 0 else ""
    print(f"  {'합계':<24} {'':>8} {'':>9} {total_value:>14,} {sign}{total_profit:>12,}")
    print()


# ══════════════════════════════════════════════════════════════════════════════
# CLI 진입점
# ══════════════════════════════════════════════════════════════════════════════

def main():
    args = sys.argv[1:]

    if not args or args[0] in ("help", "-h", "--help"):
        print(__doc__)
        return

    cmd = args[0].lower()

    if cmd in ("buy", "매수"):
        if len(args) < 5:
            print("사용법: record_trade.py buy <티커> <종목명> <수량> <단가> [메모]")
            sys.exit(1)
        ticker = args[1]
        name   = args[2]
        qty    = int(args[3].replace(",", ""))
        price  = int(args[4].replace(",", ""))
        memo   = args[5] if len(args) > 5 else ""
        record_buy(ticker, name, qty, price, memo)

    elif cmd in ("sell", "매도"):
        if len(args) < 5:
            print("사용법: record_trade.py sell <티커> <종목명> <수량> <단가> [메모]")
            sys.exit(1)
        ticker = args[1]
        name   = args[2]
        qty    = int(args[3].replace(",", ""))
        price  = int(args[4].replace(",", ""))
        memo   = args[5] if len(args) > 5 else ""
        record_sell(ticker, name, qty, price, memo)

    elif cmd in ("show", "조회", "log"):
        ticker_filter = args[1] if len(args) > 1 else None
        show_journal(ticker_filter)
        show_holdings()

    else:
        print(f"알 수 없는 명령: {cmd}")
        print("사용 가능: buy, sell, show")
        sys.exit(1)


if __name__ == "__main__":
    main()
