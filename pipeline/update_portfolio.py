"""
포트폴리오 자동 업데이트 스크립트
DC형 퇴직연금 ETF 투자 시스템

퇴직연금 앱 스크린샷을 찍어 이 스크립트에 넘기면:
  1. Claude AI가 이미지에서 종목·평가액·수량·수익률을 추출
  2. data/holdings_config.json 자동 업데이트
  3. (선택) 전체 파이프라인 재실행

실행 방법:
  # 스크린샷으로 자동 업데이트 (Anthropic API 키 필요)
  python update_portfolio.py screenshot.png

  # API 키를 환경변수로 전달
  ANTHROPIC_API_KEY=sk-ant-... python update_portfolio.py screenshot.png

  # 파이프라인까지 자동 실행
  python update_portfolio.py screenshot.png --run-pipeline

  # 수동 입력 모드 (API 키 없을 때)
  python update_portfolio.py --manual
"""

import json
import os
import sys
import base64
import shutil
from datetime import datetime

PIPELINE_DIR  = os.path.dirname(os.path.abspath(__file__))
DATA_DIR      = os.path.join(PIPELINE_DIR, "..", "data")
HOLDINGS_PATH = os.path.join(DATA_DIR, "holdings_config.json")


# ── 유틸 ─────────────────────────────────────────────────────────────────────
def load_config():
    with open(HOLDINGS_PATH, encoding="utf-8") as f:
        return json.load(f)


def save_config(cfg):
    """저장 전 .bak 백업 생성"""
    if os.path.exists(HOLDINGS_PATH):
        shutil.copy2(HOLDINGS_PATH, HOLDINGS_PATH + ".bak")
    cfg["_updated"] = datetime.now().strftime("%Y-%m-%d %H:%M")
    cfg["_total_value"] = sum(h["value"] for h in cfg["holdings"])
    with open(HOLDINGS_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    print(f"  ✅ holdings_config.json 업데이트 완료")
    print(f"  📁 {HOLDINGS_PATH}")


def fmt(n):
    return f"{int(n):,}" if n is not None else "-"


def print_holdings(holdings, title="현재 포트폴리오"):
    total = sum(h["value"] for h in holdings)
    risk  = sum(h["value"] for h in holdings if h["class"] == "risk")
    print(f"\n  ── {title} ──────────────────────────────────────────")
    print(f"  {'종목명':<30} {'구분':4} {'평가액':>14} {'비중':>6} {'수익률':>7}")
    print(f"  {'─'*70}")
    for h in holdings:
        w = h["value"] / total * 100 if total else 0
        pr = h["profit"] / h["cost"] * 100 if h.get("cost", 0) > 0 else 0
        cls = "안전" if h["class"] == "safe" else "위험"
        print(f"  {h['name']:<30} {cls:4} {fmt(h['value']):>14} {w:>5.1f}% {pr:>+6.1f}%")
    print(f"  {'─'*70}")
    print(f"  총 평가액: {fmt(total)}원   위험자산: {risk/total*100:.1f}%")


# ── Claude API 스크린샷 파싱 ──────────────────────────────────────────────────
PARSE_SYSTEM = """당신은 한국 DC형 퇴직연금 포트폴리오 스크린샷을 분석하는 전문가입니다.

스크린샷에서 다음 정보를 추출하여 JSON 배열로 반환하세요:
각 종목마다:
- ticker: 종목코드 (없으면 이름에서 유추)
- name: 종목명 (정확히 그대로)
- class: "safe" (예금, 채권혼합, 이율보증형) 또는 "risk" (ETF, 주식형)
- value: 평가금액 (원, 숫자만)
- qty: 수량/좌수 (없으면 null)
- avg_price: 평균단가 (없으면 null)
- cost: 원금/매입금액 (없으면 value로 추정)
- profit: 평가손익 (없으면 0)
- leverage_or_inverse: 레버리지/인버스 여부 (bool)

현금/예수금은 ticker를 "CASH"로, 이율보증형은 "CASH_GUARANTEED"로 설정.
반드시 JSON 배열만 반환 (마크다운 불필요):
[{"ticker": "...", "name": "...", ...}, ...]"""


def parse_screenshot_with_claude(image_path):
    """Claude API vision으로 스크린샷 파싱"""
    api_key = os.getenv("ANTHROPIC_API_KEY")
    if not api_key:
        raise EnvironmentError(
            "ANTHROPIC_API_KEY 환경변수가 없습니다.\n"
            "  export ANTHROPIC_API_KEY='sk-ant-...'\n"
            "  또는 python update_portfolio.py --manual 로 수동 입력하세요."
        )

    try:
        import anthropic
    except ImportError:
        raise ImportError(
            "anthropic 패키지 없음.\n"
            "  pip install anthropic --break-system-packages"
        )

    print(f"  📷 스크린샷 읽는 중: {image_path}")
    with open(image_path, "rb") as f:
        img_data = base64.standard_b64encode(f.read()).decode("utf-8")

    ext = os.path.splitext(image_path)[1].lower()
    media_type_map = {".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                      ".png": "image/png", ".webp": "image/webp"}
    media_type = media_type_map.get(ext, "image/png")

    client = anthropic.Anthropic(api_key=api_key)
    print("  🤖 Claude AI 분석 중...")

    response = client.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=2000,
        system=PARSE_SYSTEM,
        messages=[{
            "role": "user",
            "content": [
                {
                    "type": "image",
                    "source": {"type": "base64", "media_type": media_type, "data": img_data},
                },
                {"type": "text", "text": "위 스크린샷에서 포트폴리오 종목 정보를 추출해 JSON 배열로 반환해주세요."}
            ]
        }]
    )

    raw = response.content[0].text.strip()
    # JSON 블록 추출
    if "```" in raw:
        raw = raw.split("```")[1]
        if raw.startswith("json"):
            raw = raw[4:]
    return json.loads(raw.strip())


# ── 수동 입력 모드 ────────────────────────────────────────────────────────────
def manual_update():
    """터미널에서 직접 종목 정보 입력"""
    print("\n  ── 수동 포트폴리오 업데이트 ──────────────────────────────────────")
    print("  (스크린샷 없이 직접 숫자를 입력합니다)")

    cfg = load_config()
    holdings = cfg["holdings"]
    print_holdings(holdings, "현재 저장된 포트폴리오")

    print("\n  수정할 종목 번호를 입력하세요 (전체 입력: all, 종료: q):")
    for i, h in enumerate(holdings):
        total_v = sum(x["value"] for x in holdings)
        w = h["value"] / total_v * 100 if total_v else 0
        print(f"  [{i}] {h['name']} — {fmt(h['value'])}원 ({w:.1f}%)")

    choice = input("\n  번호 입력 (q=종료): ").strip()
    if choice.lower() == "q":
        print("  취소.")
        return

    if choice.lower() == "all":
        targets = list(range(len(holdings)))
    else:
        try:
            targets = [int(x.strip()) for x in choice.split(",")]
        except ValueError:
            print("  올바른 번호를 입력하세요.")
            return

    for idx in targets:
        if not (0 <= idx < len(holdings)):
            continue
        h = holdings[idx]
        print(f"\n  ▶ {h['name']} (현재: {fmt(h['value'])}원)")

        val_str = input(f"    평가금액 [{fmt(h['value'])}]: ").strip()
        if val_str:
            h["value"] = int(val_str.replace(",", "").replace("원", ""))

        if h.get("qty") is not None:
            qty_str = input(f"    수량 [{h['qty']}주]: ").strip()
            if qty_str:
                h["qty"] = int(qty_str.replace(",", "").replace("주", ""))

            avg_str = input(f"    평균단가 [{fmt(h['avg_price'])}]: ").strip()
            if avg_str:
                h["avg_price"] = int(avg_str.replace(",", ""))

        profit_str = input(f"    평가손익 [{fmt(h['profit'])}]: ").strip()
        if profit_str:
            sign = -1 if profit_str.startswith("-") else 1
            h["profit"] = sign * int(profit_str.replace(",", "").replace("-", "").replace("원", ""))
        h["cost"] = h["value"] - h["profit"]

    save_config(cfg)
    print_holdings(holdings, "업데이트 후 포트폴리오")


# ── 파싱 결과 검증 및 병합 ────────────────────────────────────────────────────
def merge_parsed(parsed_list, cfg):
    """Claude가 파싱한 결과를 기존 config에 병합"""
    existing = {h["ticker"]: h for h in cfg["holdings"]}
    new_by_name = {h["name"]: h for h in parsed_list}

    updated_count = 0
    for h in cfg["holdings"]:
        # 이름으로 먼저 매칭
        parsed = new_by_name.get(h["name"])
        if parsed is None:
            # ticker로 재시도
            parsed = next((p for p in parsed_list if p.get("ticker") == h["ticker"]), None)
        if parsed is None:
            print(f"  [스킵] {h['name']} — 스크린샷에서 찾지 못함")
            continue

        # value, qty, avg_price, profit 업데이트
        for field in ["value", "qty", "avg_price", "profit"]:
            if parsed.get(field) is not None:
                h[field] = parsed[field]
        h["cost"] = h["value"] - h.get("profit", 0)
        updated_count += 1
        print(f"  ✓ 업데이트: {h['name']} → {fmt(h['value'])}원")

    print(f"\n  총 {updated_count}/{len(cfg['holdings'])}개 종목 업데이트됨")
    return cfg


# ── 메인 ─────────────────────────────────────────────────────────────────────
def main():
    args = sys.argv[1:]

    print("\n" + "="*55)
    print("  DC형 퇴직연금 포트폴리오 업데이트")
    print(f"  {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print("="*55)

    run_pipeline = "--run-pipeline" in args
    args = [a for a in args if not a.startswith("--")]

    # ── 수동 모드 ──
    if "--manual" in sys.argv:
        manual_update()
        if run_pipeline:
            _run_pipeline()
        return

    # ── 스크린샷 모드 ──
    if not args:
        print("\n  사용법:")
        print("    python update_portfolio.py <screenshot.png>    # Claude AI 자동 파싱")
        print("    python update_portfolio.py --manual            # 수동 입력")
        print("    python update_portfolio.py <img> --run-pipeline # 파이프라인까지 실행")
        sys.exit(0)

    image_path = args[0]
    if not os.path.exists(image_path):
        print(f"  ❌ 파일 없음: {image_path}")
        sys.exit(1)

    try:
        print(f"\n  [1/3] Claude AI로 스크린샷 파싱 중...")
        parsed = parse_screenshot_with_claude(image_path)
        print(f"  ✅ {len(parsed)}개 종목 인식됨")

        print(f"\n  [2/3] holdings_config.json 업데이트 중...")
        cfg = load_config()
        cfg = merge_parsed(parsed, cfg)
        save_config(cfg)

        print(f"\n  [3/3] 최종 포트폴리오 확인")
        print_holdings(cfg["holdings"])

    except EnvironmentError as e:
        print(f"\n  ⚠️  {e}")
        print("\n  → 수동 입력 모드로 전환하시겠습니까? (y/n): ", end="")
        if input().strip().lower() == "y":
            manual_update()
        sys.exit(0)
    except Exception as e:
        print(f"\n  ❌ 오류: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)

    if run_pipeline:
        _run_pipeline()


def _run_pipeline():
    print("\n" + "="*55)
    print("  파이프라인 자동 실행...")
    print("="*55)
    os.chdir(PIPELINE_DIR)
    os.system("python3 run_pipeline.py --no-notify")


if __name__ == "__main__":
    main()
