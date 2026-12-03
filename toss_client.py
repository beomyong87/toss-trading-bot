"""
토스증권 Open API 클라이언트 — 스켈레톤 (실거래 뼈대).

공식 문서 기준 (2026-12-02 확인):
- 개발자 가이드: https://developers.tossinvest.com/docs
- OpenAPI 스펙: https://openapi.tossinvest.com/openapi-docs/latest/openapi.json
- 베이스 URL: https://openapi.tossinvest.com

안전 모델 (이 파일의 핵심):
- 기본값은 DRY_RUN=True. 주문/정정/취소는 기본적으로 서버에 닿지 않고
  보낼 요청 내용을 로그로만 남깁니다.
- 실주문은 호출마다 confirm=True 를 명시해야 합니다.
- 주문 금액 상한(MAX_ORDER_AMOUNT_KRW, 기본 100만원)을 넘으면
  요청 전에 차단합니다. 상한을 올려도 1억원 이상은 confirmHighValueOrder,
  30억원 이상은 API 자체가 거부합니다(422 max-order-amount-exceeded).
- 토큰은 클라이언트당 1개만 유효합니다. 이 클라이언트는 토큰 1개를
  공유·재사용하고, 만료 직전에만 새로 발급합니다. 병렬로 토큰을
  여러 개 발급하면 서로를 무효화하므로 절대 하지 않습니다.
- clientOrderId(멱등성 키)는 주문마다 자동 생성합니다. 10분 안에
  같은 키로 재요청하면 서버가 최초 결과를 그대로 반환합니다.
- 429는 Retry-After를 존중하고 지수 백오프로 재시도합니다.
- 모의투자/샌드박스가 없습니다. DRY_RUN=False인 주문은 처음부터
  실제 돈이 움직입니다.
- 국내(KR)와 미국(US) 둘 다 지원합니다. market 파라미터("KR"/"US")로
  시장을 지정하고, 안 주면 종목 코드로 추정합니다(6자리 영숫자 코드=KR,
  그 외 티커=US). 미국 금액 주문(orderAmount)과 소수점 수량 매도는
  정규장 시작 ~ 정규장 종료 1시간 전까지만 접수됩니다. 국내 주문은
  투자자지시 거래소가 통합(SOR)인 계좌에서만 접수됩니다.

키/토큰은 절대 파일·로그에 남기지 않습니다. 로그에는 토큰 앞 6자만
마스킹해서 찍습니다. 키는 환경변수 또는 .env 파일로만 주입합니다.
"""

from __future__ import annotations

import json
import logging
import os
import random
import threading
import time
import uuid
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Optional

import requests

BASE_URL_DEFAULT = "https://openapi.tossinvest.com"
TOKEN_PATH = "/oauth2/token"

# 토큰 만료 여유분(초). 만료 2분 전에 미리 갱신합니다.
TOKEN_EXPIRY_SAFETY_SECONDS = 120
# API 규정: 1억원 이상 주문은 confirmHighValueOrder=true 필요.
HIGH_VALUE_THRESHOLD_KRW = 100_000_000
# API 규정: 30억원 이상 주문은 플래그와 무관하게 거부됨.
MAX_ORDER_AMOUNT_KRW_API = 3_000_000_000

# 재시도 정책
MAX_RETRIES = 5
BACKOFF_BASE_SECONDS = 1.0
BACKOFF_MAX_SECONDS = 16.0

MARKETS = ("KR", "US")


def detect_market(symbol: str) -> str:
    """종목 코드로 시장을 추정합니다.

    국내 종목 코드는 6자리 영숫자(예: 005930, 0101N0)이고, 미국은
    영문 티커(예: AAPL, BRK.B)입니다. 6자리 영숫자 코드에 숫자가
    하나라도 있으면 KR, 그 외는 US로 봅니다. market 파라미터를
    명시하면 그 값이 우선하므로, 애매한 종목은 명시해 주세요.
    """
    code = symbol.strip().upper()
    if len(code) == 6 and code.isalnum() and any(c.isdigit() for c in code):
        return "KR"
    return "US"


def _is_fractional(value: Decimal) -> bool:
    return value != value.to_integral_value()


def _decimal_places(value: Decimal) -> int:
    return max(0, -value.as_tuple().exponent)

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# 설정
# ---------------------------------------------------------------------------

def _load_dotenv(path: Optional[str | Path] = None) -> None:
    """최소 .env 로더. 없는 키만 채웁니다(환경변수가 우선).

    경로를 지정하지 않으면 현재 디렉토리와 이 파일이 있는 디렉토리의
    .env를 순서대로 찾습니다. 값에 따옴표가 있으면 벗깁니다.
    """
    candidates: list[Path] = []
    if path:
        candidates.append(Path(path))
    candidates.append(Path.cwd() / ".env")
    candidates.append(Path(__file__).resolve().parent / ".env")
    for cand in candidates:
        if not cand.is_file():
            continue
        for raw in cand.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("export "):
                line = line[len("export "):].strip()
            if "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.strip()
            value = value.strip().strip("'\"")
            if key and key not in os.environ:
                os.environ[key] = value
        return  # 첫 번째로 찾은 .env만 읽습니다.


@dataclass
class TossConfig:
    client_id: str
    client_secret: str
    account_seq: Optional[int] = None
    base_url: str = BASE_URL_DEFAULT
    dry_run: bool = True
    max_order_amount_krw: Decimal = Decimal("1000000")
    # 미국 1건 상한(달러). 기본 700달러 ≈ 100만원(환율 1400 기준).
    max_order_amount_usd: Decimal = Decimal("700")
    usd_krw_rate: Decimal = Decimal("1400")
    timeout_seconds: float = 10.0

    @classmethod
    def from_env(cls, dotenv_path: Optional[str | Path] = None) -> "TossConfig":
        _load_dotenv(dotenv_path)
        client_id = os.environ.get("TOSS_CLIENT_ID", "").strip()
        client_secret = os.environ.get("TOSS_CLIENT_SECRET", "").strip()
        if not client_id or not client_secret:
            raise ValueError(
                "TOSS_CLIENT_ID / TOSS_CLIENT_SECRET이 비어 있습니다. "
                ".env에 키를 채우거나 환경변수로 넘겨주세요. "
                "키는 WTS(PC 웹) 설정 > Open API에서 사용자가 직접 발급합니다."
            )
        account_seq_raw = os.environ.get("TOSS_ACCOUNT_SEQ", "").strip()
        account_seq = int(account_seq_raw) if account_seq_raw else None
        dry_run_raw = os.environ.get("TOSS_DRY_RUN", "true").strip().lower()
        return cls(
            client_id=client_id,
            client_secret=client_secret,
            account_seq=account_seq,
            base_url=os.environ.get("TOSS_BASE_URL", BASE_URL_DEFAULT).rstrip("/"),
            dry_run=dry_run_raw not in ("0", "false", "no", "off"),
            max_order_amount_krw=Decimal(
                os.environ.get("TOSS_MAX_ORDER_AMOUNT_KRW", "1000000")
            ),
            max_order_amount_usd=Decimal(
                os.environ.get("TOSS_MAX_ORDER_AMOUNT_USD", "700")
            ),
            usd_krw_rate=Decimal(os.environ.get("TOSS_USD_KRW_RATE", "1400")),
            timeout_seconds=float(os.environ.get("TOSS_TIMEOUT_SECONDS", "10")),
        )


# ---------------------------------------------------------------------------
# 예외
# ---------------------------------------------------------------------------

class TossApiError(Exception):
    """토스증권 Open API 에러 응답."""

    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        request_id: Optional[str] = None,
    ) -> None:
        super().__init__(f"[{status}] {code}: {message}")
        self.status = status
        self.code = code
        self.message = message
        self.request_id = request_id


# ---------------------------------------------------------------------------
# 클라이언트
# ---------------------------------------------------------------------------

class TossClient:
    """토스증권 Open API 클라이언트.

    - 토큰 1개를 공유합니다. 여러 TossClient 인스턴스를 만들더라도
      토큰 발급은 한 번만 하고 재사용하는 것이 원칙입니다. 이 클래스는
      인스턴스마다 토큰을 캐시하므로, 실전에서는 프로세스당 인스턴스
      1개를 만들어 공유해 사용하세요.
    - 모든 주문 계열 호출은 기본 DRY_RUN입니다.
    """

    def __init__(self, config: Optional[TossConfig] = None) -> None:
        self.config = config or TossConfig.from_env()
        self.session = requests.Session()
        self.session.headers.update({"Accept": "application/json"})
        self._token: Optional[str] = None
        self._token_expires_at: float = 0.0
        self._token_lock = threading.Lock()

    # -- 토큰 ---------------------------------------------------------------

    def get_token(self, force: bool = False) -> str:
        """액세스 토큰을 반환합니다. 유효한 토큰이 있으면 재사용합니다.

        토큰 유효기간은 24시간(expires_in=86400)입니다. 만료 2분 전이면
        새로 발급합니다. 토큰은 클라이언트당 1개만 유효하므로, 이
        메서드를 병렬로 여러 번 호출해도 발급은 1번만 일어납니다.
        """
        with self._token_lock:
            now = time.time()
            if (
                not force
                and self._token
                and now < self._token_expires_at - TOKEN_EXPIRY_SAFETY_SECONDS
            ):
                return self._token
            resp = self.session.post(
                f"{self.config.base_url}{TOKEN_PATH}",
                data={
                    "grant_type": "client_credentials",
                    "client_id": self.config.client_id,
                    "client_secret": self.config.client_secret,
                },
                timeout=self.config.timeout_seconds,
            )
            body = self._parse_body(resp)
            if resp.status_code != 200:
                self._raise_from_body(resp.status_code, body, "토큰 발급")
            self._token = body["access_token"]
            expires_in = int(body.get("expires_in", 86400))
            self._token_expires_at = now + expires_in
            log.info("토큰 발급 완료 (유효 %d초)", expires_in)
            return self._token

    # -- 내부 요청 ----------------------------------------------------------

    @staticmethod
    def _parse_body(resp: requests.Response) -> dict[str, Any]:
        try:
            data = resp.json()
        except ValueError:
            data = {}
        return data if isinstance(data, dict) else {"raw": data}

    @staticmethod
    def _raise_from_body(
        status: int, body: dict[str, Any], where: str
    ) -> None:
        err = body.get("error") or {}
        code = err.get("code") or body.get("error") or "unknown-error"
        message = err.get("message") or body.get("error_description") or ""
        request_id = err.get("requestId")
        hint = ""
        if code == "ip-not-allowed" or (
            status == 403 and code == "access_denied"
        ):
            hint = " WTS 설정 > Open API > 허용 IP 관리에 이 머신의 공인 IP가 등록돼 있는지 확인하세요."
        elif code == "token-revoked":
            hint = (
                " 다른 프로세스가 새 토큰을 발급해 이 토큰이 무효화됐습니다."
                " 토큰은 클라이언트당 1개만 유효하니, 모든 프로세스가 하나의 토큰을 공유하도록 맞추세요."
                " 이 클라이언트가 멋대로 재발급하면 다른 쪽 토큰을 죽입니다."
            )
        elif code == "confirm-high-value-required":
            hint = " 1억원 이상 주문은 confirmHighValueOrder=true가 필요합니다."
        elif code == "investor-exchange-not-integrated":
            hint = (
                " 계좌의 투자자지시 거래소가 통합(SOR)이 아닙니다. 국내 주문·정정은"
                " SOR 계좌에서만 접수됩니다. 토스증권 앱의 거래소 설정을 통합(SOR)으로"
                " 바꾼 뒤 다시 주문하세요."
            )
        elif code == "amount-order-outside-regular-hours":
            hint = (
                " 미국 금액 주문(orderAmount)은 정규장 시작부터 정규장 종료 1시간"
                " 전까지만 접수됩니다. get_market_calendar('US')로 정규장 시간을"
                " 확인하세요."
            )
        elif code == "fractional-quantity-outside-regular-hours":
            hint = (
                " 미국 소수점 수량 매도는 정규장 시작부터 정규장 종료 1시간 전까지만"
                " 접수됩니다. get_market_calendar('US')로 정규장 시간을 확인하세요."
            )
        elif code == "fractional-quantity-scale-exceeded":
            hint = " 소수점 수량은 소수점 6자리까지만 허용됩니다."
        elif code == "us-modify-quantity-not-supported":
            hint = " 미국 주문 정정은 가격만 가능합니다. 수량은 정정할 수 없습니다."
        elif code == "prerequisite-required":
            hint = (
                " 해당 종목 거래에 필요한 사전 요건(투자자 성향 등록·위험 고지·약관"
                " 동의 등)이 안 돼 있습니다. Open API로는 등록할 수 없으니 토스증권"
                " 앱에서 해당 종목 구매 화면의 안내 절차를 먼저 마치세요."
            )
        elif code == "order-hours-closed":
            hint = (
                " 주문 불가 시간입니다. 국내·미국 장 운영 시간은"
                " get_market_calendar('KR'/'US')로 확인하세요."
            )
        elif code == "insufficient-buying-power":
            hint = (
                " 주문 가능 금액이 부족합니다. 미국 주식은 자동환전이 안 되니 달러"
                " 매수 가능 금액을 먼저 확보하세요."
            )
        raise TossApiError(status, str(code), f"{where}: {message}{hint}", request_id)

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: Optional[dict[str, Any]] = None,
        json_body: Optional[dict[str, Any]] = None,
        need_account: bool = True,
        allow_retry_5xx: bool = False,
    ) -> Any:
        """공통 요청. 429는 Retry-After + 지수 백오프로 재시도합니다.

        - 401 expired-token: 토큰을 한 번 갱신하고 재시도합니다.
        - 401 token-revoked: 재발급하지 않고 그대로 에러를 냅니다.
        - 5xx 재시도는 GET과 멱등성 키가 있는 주문 생성에만 허용합니다.
          정정/취소는 멱등성 키가 없어 5xx 때 재시도하지 않습니다.
        """
        account_seq = self.config.account_seq
        if need_account and account_seq is None:
            raise ValueError(
                "account_seq가 없습니다. GET /api/v1/accounts로 계좌 목록을 먼저 조회해 "
                "TOSS_ACCOUNT_SEQ를 채우거나, 생성자에 account_seq를 넘겨주세요."
            )
        url = f"{self.config.base_url}{path}"
        attempt = 0
        refreshed = False
        while True:
            token = self.get_token()
            headers = {"Authorization": f"Bearer {token}"}
            if need_account:
                headers["X-Tossinvest-Account"] = str(account_seq)
            resp = self.session.request(
                method,
                url,
                params=params,
                json=json_body,
                headers=headers,
                timeout=self.config.timeout_seconds,
            )
            body = self._parse_body(resp)
            status = resp.status_code

            if status == 200:
                # 일반 API는 {"result": ...} envelope, 토큰은 raw JSON입니다.
                return body.get("result", body)

            if status == 401 and body.get("error", {}).get("code") == "expired-token" and not refreshed:
                log.info("토큰 만료 — 갱신 후 재시도합니다.")
                self.get_token(force=True)
                refreshed = True
                continue

            if status == 429 and attempt < MAX_RETRIES:
                wait = self._retry_wait_seconds(resp, attempt)
                log.warning("429 수신 — %.1f초 대기 후 재시도 (%d/%d)", wait, attempt + 1, MAX_RETRIES)
                time.sleep(wait)
                attempt += 1
                continue

            if 500 <= status < 600 and allow_retry_5xx and attempt < MAX_RETRIES:
                wait = self._retry_wait_seconds(resp, attempt)
                log.warning("%d 수신 — %.1f초 대기 후 재시도 (%d/%d)", status, wait, attempt + 1, MAX_RETRIES)
                time.sleep(wait)
                attempt += 1
                continue

            self._raise_from_body(status, body, f"{method} {path}")

    @staticmethod
    def _retry_wait_seconds(resp: requests.Response, attempt: int) -> float:
        retry_after = resp.headers.get("Retry-After")
        if retry_after:
            try:
                return max(float(retry_after), 0.0)
            except ValueError:
                pass
        base = min(BACKOFF_BASE_SECONDS * (2 ** attempt), BACKOFF_MAX_SECONDS)
        return base + random.uniform(0, 0.5)

    # -- 계좌·자산 (읽기 전용) ----------------------------------------------

    def get_accounts(self) -> list[dict[str, Any]]:
        """계좌 목록 조회. GET /api/v1/accounts (토큰만 필요).

        반환: [{"accountNo": "...", "accountSeq": 1, "accountType": "BROKERAGE"}]
        accountSeq는 이후 모든 계좌·주문 호출의 X-Tossinvest-Account 값입니다.
        """
        return self._request("GET", "/api/v1/accounts", need_account=False)

    def get_holdings(self, symbol: Optional[str] = None) -> dict[str, Any]:
        """보유 주식 조회. GET /api/v1/holdings.

        symbol을 주면 해당 종목만 필터링합니다. 반환은 HoldingsOverview
        (투자원금·평가금액·손익 합산 + 종목별 items)입니다.
        """
        params = {"symbol": symbol} if symbol else None
        return self._request("GET", "/api/v1/holdings", params=params)

    def get_buying_power(
        self,
        currency: Optional[str] = None,
        market: Optional[str] = None,
    ) -> dict[str, Any]:
        """매수 가능 금액 조회. GET /api/v1/buying-power?currency=KRW|USD.

        시장을 기준으로 통화를 고릅니다. market="KR"면 KRW, "US"면 USD입니다.
        currency를 직접 주면 그 값이 우선합니다. 둘 다 안 주면 KRW입니다.
        미국 주식은 자동환전이 안 되니, 미국 매수 전에는 USD 매수 가능
        금액을 확인하세요.
        """
        if currency is None and market is not None:
            market = market.upper()
            if market not in MARKETS:
                raise ValueError('market은 "KR" 또는 "US"여야 합니다.')
            currency = "KRW" if market == "KR" else "USD"
        if currency is None:
            currency = "KRW"
        return self._request(
            "GET", "/api/v1/buying-power", params={"currency": currency}
        )

    def get_market_calendar(self, market: str = "KR") -> dict[str, Any]:
        """장 운영 정보 조회. GET /api/v1/market-calendar/{KR|US}.

        미국 금액 주문(orderAmount)과 소수점 수량 매도는 정규장 시작부터
        정규장 종료 1시간 전까지만 접수되니, 주문 전에 이 API로 정규장
        시간을 확인하세요. 휴장일은 국내 통합 장 정보가 null로 나옵니다.
        """
        market = market.upper()
        if market not in MARKETS:
            raise ValueError('market은 "KR" 또는 "US"여야 합니다.')
        return self._request("GET", f"/api/v1/market-calendar/{market}")

    def get_sellable_quantity(self, symbol: str) -> dict[str, Any]:
        """판매 가능 수량 조회. GET /api/v1/sellable-quantity?symbol=..."""
        return self._request(
            "GET", "/api/v1/sellable-quantity", params={"symbol": symbol}
        )

    def check_sellable_quantity(
        self, symbol: str, quantity: str
    ) -> tuple[bool, Optional[str]]:
        """판매 가능 수량을 조회해 주문 수량과 비교합니다.

        반환: (충분한지 여부, 판매 가능 수량). 가능 수량 응답이 없으면
        확인을 건너뛰고 (True, None)을 반환합니다. 매도 전 확인용 헬퍼로,
        place_order(verify_sellable=True)에서도 씁니다.
        """
        resp = self.get_sellable_quantity(symbol)
        available_raw = resp.get("sellableQuantity")
        if available_raw is None:
            log.warning("sellableQuantity 응답이 없어 확인을 건너뜁니다: %s", resp)
            return True, None
        try:
            available = Decimal(str(available_raw))
            wanted = Decimal(quantity)
        except InvalidOperation:
            return True, str(available_raw)
        return wanted <= available, str(available_raw)

    def get_commissions(self) -> list[dict[str, Any]]:
        """매매 수수료 조회. GET /api/v1/commissions."""
        return self._request("GET", "/api/v1/commissions")

    def list_orders(self, status: Optional[str] = None) -> Any:
        """주문 목록 조회. GET /api/v1/orders?status=OPEN|CLOSED."""
        params = {"status": status} if status else None
        return self._request("GET", "/api/v1/orders", params=params)

    def get_order(self, order_id: str) -> Any:
        """주문 상세 조회. GET /api/v1/orders/{orderId}."""
        return self._request("GET", f"/api/v1/orders/{order_id}")

    # -- 주문 (기본 DRY_RUN) -------------------------------------------------

    def _estimate_amounts(
        self,
        market: str,
        *,
        quantity: Optional[Decimal] = None,
        price: Optional[Decimal] = None,
        order_amount: Optional[Decimal] = None,
    ) -> tuple[Optional[Decimal], Optional[Decimal]]:
        """주문 금액을 추정합니다. (시장 통화 기준 금액, 원화 환산 추정치).

        - 국내: 수량×가격(원). 미국: 수량×가격 또는 orderAmount(달러)를
          환율(TOSS_USD_KRW_RATE)로 원화 환산합니다. 원화 환산치는
          고액 플래그 판단용 추정치입니다.
        - 시장가 주문은 가격을 몰라 계산이 안 되면 (None, None)을 반환합니다.
        """
        market_amount: Optional[Decimal] = None
        try:
            if quantity is not None and price is not None:
                market_amount = quantity * price
            elif order_amount is not None:
                market_amount = order_amount
        except InvalidOperation:
            return None, None
        if market_amount is None:
            return None, None
        amount_krw = (
            market_amount
            if market == "KR"
            else market_amount * self.config.usd_krw_rate
        )
        return market_amount, amount_krw

    def _dry_run_log(
        self, method: str, path: str, body: Optional[dict[str, Any]]
    ) -> dict[str, Any]:
        masked_headers = {
            "Authorization": "Bearer ****** (마스킹됨)",
            "X-Tossinvest-Account": str(self.config.account_seq),
        }
        log.info(
            "[DRY_RUN] %s %s%s\n  headers=%s\n  body=%s",
            method,
            self.config.base_url,
            path,
            json.dumps(masked_headers, ensure_ascii=False),
            json.dumps(body, ensure_ascii=False),
        )
        return {
            "dry_run": True,
            "method": method,
            "url": f"{self.config.base_url}{path}",
            "body": body,
        }

    def place_order(
        self,
        *,
        symbol: str,
        side: str,
        order_type: str = "LIMIT",
        quantity: Optional[str] = None,
        price: Optional[str] = None,
        order_amount: Optional[str] = None,
        time_in_force: str = "DAY",
        market: Optional[str] = None,
        confirm: bool = False,
        client_order_id: Optional[str] = None,
        dry_run: Optional[bool] = None,
        verify_sellable: bool = False,
    ) -> dict[str, Any]:
        """주문 생성. POST /api/v1/orders.

        - market: "KR" | "US". 안 주면 종목 코드로 추정합니다(6자리 영숫자
          코드=KR, 그 외 티커=US). 애매하면 명시해 주세요.
        - side: "BUY" | "SELL"
        - order_type: "LIMIT" (지정가) | "MARKET" (시장가)
        - quantity: 수량 기반 주문.
          - 국내: 양의 정수만 가능. 소수점 불가.
          - 미국: 정수 기본. 소수점은 시장가 매도(MARKET+SELL)에만 허용,
            소수점 6자리까지. 소수점 매수는 order_amount를 씁니다.
        - price: LIMIT일 때 필수, MARKET일 때 전달 금지.
          - 국내: 정수(원), 호가 단위에 맞아야 합니다.
          - 미국: 소수(달러). $1 미만은 소수점 4자리까지, $1 이상은
            2자리까지(그 이하 자릿수는 API가 절삭합니다).
        - order_amount: 금액 기반 주문(미국 MARKET 전용, 달러).
          체결 수량은 체결 시점의 시장가에 따라 결정됩니다.
        - time_in_force: "DAY"(기본) | "CLS"(미국+LIMIT만) | "OPG"(국내만).
        - 미국 금액 주문과 소수점 수량 주문은 정규장 시작부터 정규장 종료
          1시간 전까지만 접수됩니다. 그 외 시간에는 API가 422로 거부합니다.
          장 시간은 get_market_calendar("US")로 확인하세요.
        - 국내 주문은 투자자지시 거래소가 통합(SOR)인 계좌에서만 접수됩니다.
          KRX/NXT 지정 계좌면 422 investor-exchange-not-integrated로 거부되니
          토스증권 앱의 거래소 설정을 통합으로 바꿔야 합니다.
        - 미국 주식은 자동환전이 안 됩니다. 달러 매수 가능 금액이 부족하면
          422 insufficient-buying-power로 거부됩니다.
        - verify_sellable=True면 실주문 전에 판매 가능 수량을 조회해
          부족하면 요청 전에 차단합니다. DRY_RUN에서는 서버에 닿지 않으므로
          이 검사는 실주문 때만 동작합니다.
        - dry_run 기본값은 설정(TOSS_DRY_RUN, 기본 true)입니다.
          dry_run이면 서버에 요청을 보내지 않고 내용을 로그로만 남깁니다.
        - 실주문(dry_run=False)은 confirm=True가 필수입니다.
        - client_order_id를 안 주면 자동 생성합니다(멱등성 키, 10분 유효).
        """
        dry_run = self.config.dry_run if dry_run is None else dry_run
        market = (market or detect_market(symbol)).upper()
        if market not in MARKETS:
            raise ValueError('market은 "KR" 또는 "US"여야 합니다.')
        side = side.upper()
        if side not in ("BUY", "SELL"):
            raise ValueError('side는 "BUY" 또는 "SELL"이어야 합니다.')
        order_type = order_type.upper()
        if order_type not in ("LIMIT", "MARKET"):
            raise ValueError('order_type은 "LIMIT" 또는 "MARKET"이어야 합니다.')
        time_in_force = time_in_force.upper()

        if order_amount is not None and quantity is not None:
            raise ValueError("quantity와 order_amount는 함께 쓸 수 없습니다.")
        if order_amount is None and quantity is None:
            raise ValueError("quantity 또는 order_amount 중 하나는 필요합니다.")
        if order_type == "LIMIT" and price is None:
            raise ValueError("LIMIT 주문은 price가 필수입니다.")
        if order_type == "MARKET" and price is not None:
            raise ValueError("MARKET 주문은 price를 전달할 수 없습니다.")

        # 금액 주문은 미국 MARKET 전용입니다.
        amount: Optional[Decimal] = None
        if order_amount is not None:
            if market != "US":
                raise ValueError("order_amount(금액 주문)는 미국 주식 전용입니다.")
            if order_type != "MARKET":
                raise ValueError("order_amount는 MARKET 주문에서만 쓸 수 있습니다.")
            try:
                amount = Decimal(order_amount)
            except InvalidOperation:
                raise ValueError(f"order_amount 형식이 잘못됐습니다: {order_amount!r}")
            if amount <= 0:
                raise ValueError("order_amount는 양수여야 합니다.")

        # 수량 검증 (시장별 소수점 규칙).
        qty: Optional[Decimal] = None
        if quantity is not None:
            try:
                qty = Decimal(quantity)
            except InvalidOperation:
                raise ValueError(f"quantity 형식이 잘못됐습니다: {quantity!r}")
            if qty <= 0:
                raise ValueError("quantity는 양수여야 합니다.")
            if _is_fractional(qty):
                if not (market == "US" and order_type == "MARKET" and side == "SELL"):
                    raise ValueError(
                        "소수점 수량은 미국 주식 시장가 매도(MARKET+SELL)에만 "
                        "허용됩니다. 소수점 매수는 order_amount를 쓰세요."
                    )
                if _decimal_places(qty) > 6:
                    raise ValueError(
                        "소수점 수량은 소수점 6자리까지만 허용됩니다 "
                        "(400 fractional-quantity-scale-exceeded)."
                    )
            elif market == "KR":
                # 정수는 통과. (소수점 국내 주문은 위 분기에서 이미 차단됨)
                pass

        # 가격 검증 (시장별 자리수 규칙).
        prc: Optional[Decimal] = None
        if price is not None:
            try:
                prc = Decimal(price)
            except InvalidOperation:
                raise ValueError(f"price 형식이 잘못됐습니다: {price!r}")
            if prc <= 0:
                raise ValueError("price는 양수여야 합니다.")
            if market == "KR" and _is_fractional(prc):
                raise ValueError("국내 주문 가격은 정수(원)만 가능합니다.")
            if market == "US":
                places = _decimal_places(prc)
                limit = 4 if prc < 1 else 2
                if places > limit:
                    raise ValueError(
                        f"미국 주문 가격 ${prc}는 소수점 {limit}자리까지만 가능합니다. "
                        "그 이하 자릿수는 API가 절삭합니다."
                    )

        # timeInForce 검증.
        if time_in_force == "CLS" and not (market == "US" and order_type == "LIMIT"):
            raise ValueError("CLS(장 마감 주문)는 미국 주식 + LIMIT 조합만 지원합니다.")
        if time_in_force == "OPG" and market != "KR":
            raise ValueError("OPG(장 개시 주문)는 국내 주식 전용입니다.")

        # 금액 추정 + 시장별 상한 검사.
        market_amount, amount_krw = self._estimate_amounts(
            market, quantity=qty, price=prc, order_amount=amount
        )
        if market_amount is not None:
            cap = (
                self.config.max_order_amount_krw
                if market == "KR"
                else self.config.max_order_amount_usd
            )
            currency_label = "원" if market == "KR" else "달러"
            if market_amount > cap:
                raise ValueError(
                    f"주문 금액 추정 {market_amount:,.2f}{currency_label}이(가) "
                    f"{market} 상한 {cap:,.2f}{currency_label}을(를) 넘습니다. "
                    "상한을 올리려면 "
                    + (
                        "TOSS_MAX_ORDER_AMOUNT_KRW를 바꾸세요."
                        if market == "KR"
                        else "TOSS_MAX_ORDER_AMOUNT_USD를 바꾸세요."
                    )
                )
            if amount_krw is not None and amount_krw >= MAX_ORDER_AMOUNT_KRW_API:
                raise ValueError(
                    "30억원 이상 주문은 API가 거부합니다(422 max-order-amount-exceeded)."
                )
        else:
            log.warning(
                "시장가 주문이라 금액을 사전에 알 수 없어 상한 검사를 건너뜁니다. "
                "정확한 상한 검사를 원하면 reference price로 LIMIT 주문을 쓰세요."
            )

        # 매도 전 판매 가능 수량 확인 (실주문 때만, 서버 조회 1회).
        if verify_sellable and not dry_run and side == "SELL" and qty is not None:
            ok, available = self.check_sellable_quantity(symbol, str(qty))
            if not ok:
                raise ValueError(
                    f"판매 가능 수량({available})이 주문 수량({qty})보다 적습니다."
                )

        body: dict[str, Any] = {
            "clientOrderId": client_order_id or uuid.uuid4().hex,
            "symbol": symbol,
            "side": side,
            "orderType": order_type,
            "timeInForce": time_in_force,
        }
        if qty is not None:
            body["quantity"] = str(qty)
        if amount is not None:
            body["orderAmount"] = str(amount)
        if prc is not None:
            body["price"] = str(prc)
        if amount_krw is not None and amount_krw >= HIGH_VALUE_THRESHOLD_KRW:
            # 1억원 이상은 이 플래그가 없으면 400으로 거부됩니다.
            body["confirmHighValueOrder"] = True

        if dry_run:
            return self._dry_run_log("POST", "/api/v1/orders", body)
        if not confirm:
            raise ValueError(
                "실주문에는 confirm=True가 필수입니다. "
                "주문 내용을 확인한 뒤 명시적으로 확인해 주세요."
            )
        return self._request(
            "POST", "/api/v1/orders", json_body=body, allow_retry_5xx=True
        )

    def modify_order(
        self,
        order_id: str,
        *,
        order_type: str = "LIMIT",
        quantity: Optional[str] = None,
        price: Optional[str] = None,
        market: Optional[str] = None,
        confirm: bool = False,
        dry_run: Optional[bool] = None,
    ) -> dict[str, Any]:
        """주문 정정. POST /api/v1/orders/{orderId}/modify.

        - market: "KR" | "US". 주면 시장별 규칙을 엄격히 검사합니다.
          - 국내: quantity 필수(양의 정수). 가격만 바꾸는 정정은 안 됩니다.
          - 미국: quantity 전달 불가(가격만 정정). quantity를 주면
            400 us-modify-quantity-not-supported로 거부됩니다.
          - market을 안 주면 quantity/price를 그대로 보내고 서버 판단을
            따릅니다. 정정할 주문의 시장을 알면 market을 넘기세요.
        - LIMIT일 때 price 필수, MARKET일 때 price 전달 금지.
        - 정정/취소에는 멱등성 키가 없습니다. 5xx 때는 재시도하지 않으니
          결과를 직접 조회해서 확인하세요.
        """
        dry_run = self.config.dry_run if dry_run is None else dry_run
        if market is not None:
            market = market.upper()
            if market not in MARKETS:
                raise ValueError('market은 "KR" 또는 "US"여야 합니다.')
            if market == "KR" and quantity is None:
                raise ValueError("국내 주문 정정은 quantity가 필수입니다(양의 정수).")
            if market == "US" and quantity is not None:
                raise ValueError(
                    "미국 주문 정정은 가격만 가능합니다. quantity를 주면 "
                    "400 us-modify-quantity-not-supported로 거부됩니다."
                )
        if quantity is not None:
            try:
                qty = Decimal(quantity)
            except InvalidOperation:
                raise ValueError(f"quantity 형식이 잘못됐습니다: {quantity!r}")
            if qty <= 0 or _is_fractional(qty):
                raise ValueError("정정 수량은 양의 정수여야 합니다.")
        body: dict[str, Any] = {"orderType": order_type}
        if quantity is not None:
            body["quantity"] = str(quantity)
        if price is not None:
            body["price"] = str(price)
        if dry_run:
            return self._dry_run_log(
                "POST", f"/api/v1/orders/{order_id}/modify", body
            )
        if not confirm:
            raise ValueError("실정정에는 confirm=True가 필수입니다.")
        return self._request(
            "POST",
            f"/api/v1/orders/{order_id}/modify",
            json_body=body,
            allow_retry_5xx=False,
        )

    def cancel_order(
        self,
        order_id: str,
        *,
        confirm: bool = False,
        dry_run: Optional[bool] = None,
    ) -> dict[str, Any]:
        """주문 취소. POST /api/v1/orders/{orderId}/cancel."""
        dry_run = self.config.dry_run if dry_run is None else dry_run
        if dry_run:
            return self._dry_run_log(
                "POST", f"/api/v1/orders/{order_id}/cancel", {}
            )
        if not confirm:
            raise ValueError("실취소에는 confirm=True가 필수입니다.")
        return self._request(
            "POST",
            f"/api/v1/orders/{order_id}/cancel",
            json_body={},
            allow_retry_5xx=False,
        )
