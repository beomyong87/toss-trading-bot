"""잔고 조회 스모크 테스트 (읽기 전용).

키가 준비된 뒤, 주문을 내기 전에 연결이 되는지 확인하는 용도입니다.
이 스크립트는 토큰 발급 + 계좌 목록 + 보유 주식 + 매수 가능 금액만
조회합니다. 주문을 내지 않으므로 실거래 위험이 없습니다.

실행:
    python3 check_balance.py
"""

import json
import logging
import sys

from toss_client import TossApiError, TossClient


def mask_account_no(account_no: str) -> str:
    if len(account_no) <= 5:
        return "***"
    return f"{account_no[:3]}***{account_no[-2:]}"


def main() -> int:
    logging.basicConfig(
        level=logging.INFO, format="%(levelname)s %(message)s"
    )
    try:
        client = TossClient()
    except ValueError as exc:
        print(f"설정 오류: {exc}", file=sys.stderr)
        return 2

    try:
        accounts = client.get_accounts()
    except TossApiError as exc:
        print(f"계좌 조회 실패: {exc}", file=sys.stderr)
        if exc.code in ("ip-not-allowed", "access_denied"):
            print(
                "→ WTS 설정 > Open API > 허용 IP 관리에 이 머신의 공인 IP가 "
                "등록돼 있는지 확인하세요.",
                file=sys.stderr,
            )
        return 1

    print(f"== 계좌 {len(accounts)}개 ==")
    for acc in accounts:
        print(
            f"- accountSeq={acc.get('accountSeq')} "
            f"type={acc.get('accountType')} "
            f"no={mask_account_no(str(acc.get('accountNo', '')))}"
        )

    if client.config.account_seq is None:
        brokerage = [
            a for a in accounts if a.get("accountType") == "BROKERAGE"
        ]
        picked = (brokerage or accounts)[0]
        print(
            f"\nTOSS_ACCOUNT_SEQ가 비어 있어 첫 계좌(accountSeq="
            f"{picked.get('accountSeq')})를 사용합니다. "
            ".env에 TOSS_ACCOUNT_SEQ를 고정하는 것을 권장합니다."
        )
        client.config.account_seq = picked.get("accountSeq")

    print("\n== 보유 주식 ==")
    holdings = client.get_holdings()
    print(json.dumps(holdings, ensure_ascii=False, indent=2))

    print("\n== 매수 가능 금액 ==")
    for currency in ("KRW", "USD"):
        power = client.get_buying_power(currency)
        print(f"- {currency}: {power.get('cashBuyingPower')}")

    print("\n읽기 전용 조회가 끝났습니다. 주문은 내지 않았습니다.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
