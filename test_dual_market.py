"""듀얼마켓(KR/US) 스모크 테스트 — 네트워크 없이 검증합니다.

더미 키로 TossClient를 직접 만들고, DRY_RUN 주문 경로만 실행합니다.
실제 API 호출은 한 번도 하지 않습니다. 주문 검증 로직(미국 금액·
소수점 규칙, 국내 SOR 전제, 시장별 상한, 정정 규칙)이 스펙대로
동작하는지 확인하는 용도입니다.

실행:
    python3 test_dual_market.py
"""

import logging
from decimal import Decimal
from unittest.mock import patch

from toss_client import (
    TossApiError,
    TossClient,
    TossConfig,
    detect_market,
)

logging.disable(logging.CRITICAL)

PASSED = 0
FAILED = 0


def check(name, fn):
    global PASSED, FAILED
    try:
        fn()
    except Exception as exc:  # noqa: BLE001
        FAILED += 1
        print(f"FAIL {name}: {exc!r}")
    else:
        PASSED += 1
        print(f"PASS {name}")


def expect_error(name, fn, needle=None):
    def wrapped():
        try:
            fn()
        except ValueError as exc:
            if needle and needle not in str(exc):
                raise AssertionError(
                    f"에러는 났지만 안내 문구에 {needle!r}이 없습니다: {exc}"
                )
            return
        raise AssertionError("ValueError가 나야 하는데 주문이 통과했습니다")

    check(name, wrapped)


def make_client():
    return TossClient(
        TossConfig(
            client_id="dummy-id",
            client_secret="dummy-secret",
            account_seq=1,
            dry_run=True,
        )
    )


def main() -> int:
    client = make_client()

    # -- 시장 추정 ---------------------------------------------------------
    check("detect_market 005930 -> KR", lambda: _eq(detect_market("005930"), "KR"))
    check("detect_market 0101N0 -> KR", lambda: _eq(detect_market("0101N0"), "KR"))
    check("detect_market AAPL -> US", lambda: _eq(detect_market("AAPL"), "US"))
    check("detect_market BRK.B -> US", lambda: _eq(detect_market("BRK.B"), "US"))

    # -- 정상 dry-run 주문 --------------------------------------------------
    def kr_limit_buy():
        res = client.place_order(
            symbol="005930", side="BUY", order_type="LIMIT",
            quantity="1", price="70000",
        )
        assert res["dry_run"] is True
        assert res["body"]["quantity"] == "1"
        assert res["body"]["price"] == "70000"
        assert "orderAmount" not in res["body"]

    check("KR LIMIT 매수 dry-run", kr_limit_buy)

    def us_limit_buy():
        res = client.place_order(
            symbol="AAPL", side="BUY", order_type="LIMIT",
            quantity="1", price="250",
        )
        assert res["dry_run"] is True
        assert res["body"]["quantity"] == "1"
        assert res["body"]["price"] == "250"

    check("US LIMIT 매수 dry-run", us_limit_buy)

    def us_amount_buy():
        res = client.place_order(
            symbol="AAPL", side="BUY", order_type="MARKET", order_amount="100",
        )
        assert res["dry_run"] is True
        assert res["body"]["orderAmount"] == "100"
        assert "quantity" not in res["body"]

    check("US 금액 MARKET 매수 dry-run", us_amount_buy)

    def us_fractional_sell():
        res = client.place_order(
            symbol="AAPL", side="SELL", order_type="MARKET", quantity="0.5",
        )
        assert res["dry_run"] is True
        assert res["body"]["quantity"] == "0.5"

    check("US 소수점 MARKET 매도 dry-run", us_fractional_sell)

    def us_sub_dollar_price():
        # $1 미만은 소수점 4자리까지 허용
        res = client.place_order(
            symbol="SNDL", side="BUY", order_type="LIMIT",
            quantity="10", price="0.1234",
        )
        assert res["dry_run"] is True

    check("US $1 미만 4자리 가격 허용", us_sub_dollar_price)

    # -- 거부돼야 하는 주문 --------------------------------------------------
    expect_error(
        "US 소수점 매수 거부",
        lambda: client.place_order(
            symbol="AAPL", side="BUY", order_type="MARKET", quantity="0.5"
        ),
        "order_amount",
    )
    expect_error(
        "KR 소수점 수량 거부",
        lambda: client.place_order(
            symbol="005930", side="BUY", order_type="LIMIT",
            quantity="1.5", price="70000",
        ),
        "MARKET+SELL",
    )
    expect_error(
        "KR 소수점 가격 거부",
        lambda: client.place_order(
            symbol="005930", side="BUY", order_type="LIMIT",
            quantity="1", price="70000.5",
        ),
        "정수",
    )
    expect_error(
        "US $1 이상 3자리 가격 거부",
        lambda: client.place_order(
            symbol="AAPL", side="BUY", order_type="LIMIT",
            quantity="1", price="250.123",
        ),
        "2자리",
    )
    expect_error(
        "US 소수점 7자리 수량 거부",
        lambda: client.place_order(
            symbol="AAPL", side="SELL", order_type="MARKET", quantity="0.1234567"
        ),
        "6자리",
    )
    expect_error(
        "금액 주문 + LIMIT 거부",
        lambda: client.place_order(
            symbol="AAPL", side="BUY", order_type="LIMIT",
            order_amount="100", price="250",
        ),
        "MARKET",
    )
    expect_error(
        "금액 주문 + 국내 거부",
        lambda: client.place_order(
            symbol="005930", side="BUY", order_type="MARKET", order_amount="100"
        ),
        "미국 주식 전용",
    )
    expect_error(
        "US 상한 700달러 초과 거부",
        lambda: client.place_order(
            symbol="AAPL", side="BUY", order_type="MARKET", order_amount="1000"
        ),
        "상한",
    )
    expect_error(
        "KR 상한 100만원 초과 거부",
        lambda: client.place_order(
            symbol="005930", side="BUY", order_type="LIMIT",
            quantity="20", price="70000",
        ),
        "상한",
    )
    expect_error(
        "CLS 국내 거부",
        lambda: client.place_order(
            symbol="005930", side="BUY", order_type="LIMIT",
            quantity="1", price="70000", time_in_force="CLS",
        ),
        "CLS",
    )
    expect_error(
        "OPG 미국 거부",
        lambda: client.place_order(
            symbol="AAPL", side="BUY", order_type="LIMIT",
            quantity="1", price="250", time_in_force="OPG",
        ),
        "OPG",
    )
    expect_error(
        "수량+금액 동시 지정 거부",
        lambda: client.place_order(
            symbol="AAPL", side="BUY", order_type="MARKET",
            quantity="1", order_amount="100",
        ),
        "함께 쓸 수 없습니다",
    )

    # -- 정정 규칙 -----------------------------------------------------------
    def kr_modify_ok():
        res = client.modify_order(
            "ord-1", order_type="LIMIT", quantity="2", price="69000", market="KR"
        )
        assert res["dry_run"] is True

    check("KR 정정(수량+가격) dry-run", kr_modify_ok)

    def us_modify_ok():
        res = client.modify_order(
            "ord-2", order_type="LIMIT", price="245", market="US"
        )
        assert res["dry_run"] is True
        assert "quantity" not in res["body"]

    check("US 정정(가격만) dry-run", us_modify_ok)

    expect_error(
        "KR 정정 수량 누락 거부",
        lambda: client.modify_order(
            "ord-1", order_type="LIMIT", price="69000", market="KR"
        ),
        "quantity가 필수",
    )
    expect_error(
        "US 정정 수량 전달 거부",
        lambda: client.modify_order(
            "ord-2", order_type="LIMIT", quantity="2", price="245", market="US"
        ),
        "가격만",
    )

    # -- 매수 가능 금액: 시장 → 통화 매핑 (네트워크 모킹) ----------------------
    def buying_power_kr():
        with patch.object(
            client, "_request", return_value={"cashBuyingPower": "1000000"}
        ) as mocked:
            res = client.get_buying_power(market="KR")
            assert mocked.call_args.kwargs["params"] == {"currency": "KRW"}
            assert res["cashBuyingPower"] == "1000000"

    check("get_buying_power KR -> KRW", buying_power_kr)

    def buying_power_us():
        with patch.object(
            client, "_request", return_value={"cashBuyingPower": "500.00"}
        ) as mocked:
            res = client.get_buying_power(market="US")
            assert mocked.call_args.kwargs["params"] == {"currency": "USD"}
            assert res["cashBuyingPower"] == "500.00"

    check("get_buying_power US -> USD", buying_power_us)

    def market_calendar():
        with patch.object(
            client, "_request", return_value={"integrated": {}}
        ) as mocked:
            client.get_market_calendar("US")
            assert mocked.call_args.args[1] == "/api/v1/market-calendar/US"

    check("get_market_calendar US 경로", market_calendar)

    # -- 판매 가능 수량 확인 (네트워크 모킹) ----------------------------------
    def sellable_ok():
        with patch.object(
            client, "get_sellable_quantity",
            return_value={"sellableQuantity": "10"},
        ):
            ok, avail = client.check_sellable_quantity("AAPL", "0.5")
            assert ok is True and avail == "10"

    check("판매 가능 수량 충분", sellable_ok)

    def sellable_short():
        with patch.object(
            client, "get_sellable_quantity",
            return_value={"sellableQuantity": "0.3"},
        ):
            ok, avail = client.check_sellable_quantity("AAPL", "0.5")
            assert ok is False and avail == "0.3"

    check("판매 가능 수량 부족 감지", sellable_short)

    # -- 에러 안내 문구 -------------------------------------------------------
    def sor_hint():
        try:
            TossClient._raise_from_body(
                422,
                {"error": {"code": "investor-exchange-not-integrated",
                           "message": "not integrated"}},
                "POST /api/v1/orders",
            )
        except TossApiError as exc:
            assert "SOR" in str(exc), str(exc)
            assert "토스증권 앱" in str(exc), str(exc)
            return
        raise AssertionError("TossApiError가 나야 합니다")

    check("SOR 422 안내 문구", sor_hint)

    def amount_hours_hint():
        try:
            TossClient._raise_from_body(
                422,
                {"error": {"code": "amount-order-outside-regular-hours",
                           "message": "outside hours"}},
                "POST /api/v1/orders",
            )
        except TossApiError as exc:
            assert "정규장" in str(exc), str(exc)
            return
        raise AssertionError("TossApiError가 나야 합니다")

    check("금액 주문 시간외 422 안내 문구", amount_hours_hint)

    print(f"\n{PASSED} passed, {FAILED} failed")
    return 1 if FAILED else 0


def _eq(actual, expected):
    assert actual == expected, f"{actual!r} != {expected!r}"


if __name__ == "__main__":
    raise SystemExit(main())
