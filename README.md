# 토스증권 Open API — 거래 스켈레톤

토스증권 공식 Open API로 계좌 조회·보유 주식 조회·주문까지 이어지는
뼈대 코드입니다. 기존 `toss_auto_bot`(조회 전용)과는 별개의 새 프로젝트입니다.

공식 문서: https://developers.tossinvest.com/docs
OpenAPI 스펙: https://openapi.tossinvest.com/openapi-docs/latest/openapi.json

> ⚠️ **공식 모의투자/샌드박스가 없습니다.** `DRY_RUN=false`로 낸 주문은
> 처음부터 실제 돈이 움직입니다. 실주문 전에는 반드시 DRY_RUN으로
> 요청 내용을 확인하세요.

## 파일

| 파일 | 내용 |
|---|---|
| `toss_client.py` | API 클라이언트. 토큰 관리, 계좌·보유·매수 가능 금액 조회, 주문 생성·정정·취소, 안전장치(DRY_RUN 기본값, 금액 상한, confirm, 멱등성 키, 429 백오프). 국내(KR)·미국(US) 듀얼마켓 대응 |
| `test_dual_market.py` | 듀얼마켓 스모크 테스트 (네트워크 없이 검증, 32개 케이스). `python3 test_dual_market.py` |
| `check_balance.py` | 읽기 전용 스모크 테스트. 토큰 + 계좌 + 보유 주식 + 매수 가능 금액만 조회하고 주문은 내지 않음 |
| `requirements.txt` | `requests`만 사용 |
| `.env.example` | `.env` 템플릿 (값은 비어 있음) |
| `.gitignore` | `.env`를 Git에서 제외 |

## 설정 순서

### 1. 키 발급 — 사용자 본인이 직접 (에이전트가 대신 못 합니다)

1. 토스증권 WTS(PC 웹, tossinvest.com)에 로그인합니다.
2. **설정 > Open API** 메뉴에서 `client_id`와 `client_secret`을 발급합니다.
3. `client_secret`은 화면을 벗어나면 다시 안 보이니, 발급 즉시 안전한 곳에 복사해 두세요.

### 2. 허용 IP 등록 — ⚠️ 이 VM은 고정 IP가 아닙니다

같은 메뉴 하단의 **허용 IP 관리**에서 API를 호출할 머신의 공인 IP를
등록해야 합니다. 등록되지 않은 IP에서 호출하면 403(`ip-not-allowed`)으로
차단됩니다.

**이 VM의 공인 IP 측정 결과 (2026-12-02 01:25 KST, 1분 안에 6회 측정):**

- IPv6 (Fastly 대역 `2a04:4e41::/32`)가 매번 바뀝니다.
  `2a04:4e41:2c:4f43::debe:4f43`, `2a04:4e41:20:25ce::2961:25ce`,
  `2a04:4e41:c:18fa::34a4:18fa`, `2a04:4e41:20:39fc::9ade:b9fc`,
  `2a04:4e41:24:56b9::6afc:56b9`, `2a04:4e41:2c:3f8e::f2fc:bf8e`
- IPv4로 보면 `87.81.233.127` (Fastly, 미국 뉴욕)로 나오기도 합니다.
- 즉, **이 VM의 외부 IP는 고정 IP가 아니라 요청마다 바뀌는 동적 IP입니다.**
  단일 IP를 등록해서는 403이 뜰 수 있습니다. 공식 FAQ도 "실행할 때마다
  공인 IP가 바뀌는 환경이면 고정 IP를 확보한 뒤 등록하라"고 명시합니다.

**결론: 이 VM에서 상시 가동은 부적합합니다.** 다음 중 하나를 정해야 합니다.

- 고정 공인 IP가 있는 환경에서 실행 (집 PC, 고정 IP VPS 등)하고 그 IP를 등록
- 또는 WTS 허용 IP 관리에서 IP 범위(CIDR) 등록이 가능한지 확인

어느 쪽이든, 등록한 IP에서 호출하는지 `check_balance.py`로 먼저 확인하세요.

### 3. `.env` 채우기

```bash
cp .env.example .env
# .env를 열어 TOSS_CLIENT_ID / TOSS_CLIENT_SECRET / TOSS_ACCOUNT_SEQ를 채웁니다.
chmod 600 .env
```

- `TOSS_ACCOUNT_SEQ`는 비워둬도 됩니다. 처음 실행할 때 첫 BROKERAGE
  계좌를 자동으로 고릅니다. 다만 계좌가 여러 개면 `.env`에 고정하세요.
- `.env`는 절대 Git·채팅·클라우드에 올리지 마세요.

### 4. 의존성 설치 및 잔고 조회 (읽기 전용)

```bash
pip install -r requirements.txt
python3 check_balance.py
```

계좌 목록·보유 주식·매수 가능 금액(KRW/USD)이 나오면 연결 완료입니다.
이 단계에서는 주문을 내지 않습니다.

## 안전 모델

| 장치 | 내용 |
|---|---|
| DRY_RUN 기본 true | `TOSS_DRY_RUN=true`(기본)면 주문/정정/취소가 서버에 닿지 않고 보낼 요청을 로그로만 남깁니다. |
| confirm 필수 | 실주문(`dry_run=False`)은 호출마다 `confirm=True`를 명시해야 합니다. 없으면 예외를 냅니다. |
| 금액 상한 | 시장별 상한. 국내 `TOSS_MAX_ORDER_AMOUNT_KRW`(기본 100만원), 미국 `TOSS_MAX_ORDER_AMOUNT_USD`(기본 700달러 ≈ 100만원). 추정 금액이 상한을 넘으면 요청 전에 차단합니다. 시장가 주문은 가격을 몰라 상한 검사를 건너뛰고 경고만 남깁니다. |
| 고액 주문 | 1억원 이상은 `confirmHighValueOrder=true`를 자동으로 붙입니다(상한을 올린 경우에만 도달). 30억원 이상은 API가 거부하므로 클라이언트에서 먼저 막습니다. |
| 토큰 1개 공유 | 토큰 유효기간 24시간. 만료 2분 전에만 갱신하고, 이미 있는 토큰은 재사용합니다. 병렬로 여러 개 발급하면 서로를 무효화합니다. `token-revoked`가 오면 재발급하지 않고 에러를 냅니다. |
| 멱등성 키 | `clientOrderId`를 주문마다 자동 생성합니다(uuid hex 32자). 10분 안에 같은 키로 재요청하면 서버가 최초 결과를 그대로 반환합니다. |
| 429 대응 | `Retry-After`를 존중하고 지수 백오프(1s→2s→4s…+jitter, 최대 5회)로 재시도합니다. |
| 키 보안 | 키는 환경변수/`.env`로만 주입합니다. 로그에는 토큰을 마스킹합니다. |

## 듀얼마켓 (국내 KR + 미국 US)

대상 시장은 국내·미국 둘 다입니다. `place_order`에 `market="KR"` 또는
`market="US"`를 넘기면 되고, 안 넘기면 종목 코드로 추정합니다.
국내 종목 코드는 6자리 영숫자(예: `005930`, `0101N0`), 미국은 영문
티커(예: `AAPL`, `BRK.B`)입니다. 애매한 종목은 `market`을 명시하세요.

| 항목 | 국내(KR) | 미국(US) |
|---|---|---|
| 종목 코드 | 6자리 영숫자 | 영문 티커 |
| 수량 | 양의 정수만 | 정수 기본. 소수점은 시장가 매도(MARKET+SELL)에만, 6자리까지 |
| 소수점 매수 | 불가 | 수량 대신 금액 주문(`orderAmount`, 달러) 사용 |
| 금액 주문 | 불가 | `orderAmount` + `MARKET` 전용 |
| 가격 | 정수(원), 호가 단위 필수 | 소수(달러). $1 미만 4자리까지, $1 이상 2자리까지 |
| timeInForce | `OPG`(시가) 가능 | `CLS`(장 마감, LIMIT만) 가능 |
| 1건 상한 | `TOSS_MAX_ORDER_AMOUNT_KRW` (기본 100만원) | `TOSS_MAX_ORDER_AMOUNT_USD` (기본 700달러) |
| 매수 가능 금액 | KRW | USD (자동환전 안 됨 — 달러를 먼저 확보) |

### 미국 금액·소수점 주문 시간 제한

미국 금액 주문(`orderAmount`)과 소수점 수량 매도는 **정규장 시작부터
정규장 종료 1시간 전까지만** 접수됩니다. 그 외 시간에는 API가
`422 amount-order-outside-regular-hours` /
`422 fractional-quantity-outside-regular-hours`로 거부합니다.
주문 전에 `get_market_calendar("US")`로 정규장 시간을 확인하세요.
클라이언트는 시간 검사를 하지 않고, 서버 거부 시 안내 문구를 보여줍니다.

### 국내 SOR(통합 거래소) 전제

국내 주문·정정은 투자자지시 거래소가 **통합(SOR)** 인 계좌에서만 접수됩니다.
KRX 또는 NXT로 지정된 계좌면 `422 investor-exchange-not-integrated`로
거부됩니다. API로는 설정을 바꿀 수 없으니, 토스증권 앱의 거래소 설정을
통합으로 바꾼 뒤 다시 주문하세요. 이 오류가 나면 클라이언트가 안내 문구로
알려줍니다.

### 통화별 매수 가능 금액

`get_buying_power(market="KR")` → KRW, `get_buying_power(market="US")` → USD.
미국 주식은 자동환전이 안 되니, 미국 매수 전에는 USD 매수 가능 금액을
확인하세요. 달러가 부족하면 `422 insufficient-buying-power`로 거부됩니다.

### 정정 규칙

- 국내: `quantity` 필수(양의 정수). 가격만 바꾸는 정정은 안 됩니다.
- 미국: `quantity` 전달 불가. 가격만 정정합니다. 수량을 주면
  `400 us-modify-quantity-not-supported`로 거부됩니다.
- `modify_order(..., market="KR"/"US")`로 시장을 넘기면 클라이언트가
  먼저 검사합니다. 안 넘기면 서버 판단을 따릅니다.

### 미국 레버리지·인버스 ETF

투자자 성향 등록·위험 고지·약관 동의 등 사전 요건이 안 된 종목은
`422 prerequisite-required`로 거부됩니다. Open API로는 등록할 수 없으니
토스증권 앱에서 해당 종목 구매 화면의 안내 절차를 먼저 마치세요.

## 실행 환경 — 결론: PC(고정 IP)에서 돌리고, 폰은 텔레그램으로 조종

사용자 희망은 모바일(갤럭시 Z Flip7) 직접 실행, 안 되면 PC입니다.
검증 결과, **모바일 직접 실행은 상시 가동용으로 부적합**합니다.
권장 구조는 **실행은 고정 IP PC에서, 조종·모니터링은 폰의 텔레그램으로**
입니다.

### 모바일 직접 실행이 fragile한 이유

1. **허용 IP가 안 맞습니다 (결정적).** 토스증권 공식 FAQ가 직접
   명시합니다: "실행할 때마다 공인 IP가 바뀌는 환경(클라우드 인스턴스,
   서버리스, **모바일 네트워크** 등)이면 등록한 IP와 실제 호출 IP가
   달라져 차단됩니다. 고정 IP를 확보한 뒤 허용 IP 목록에 등록하세요."
   모바일 데이터는 CGNAT 뒤에 있어 공인 IP가 여러 사용자와 공유되고,
   비행기 모드·재부팅·커버리지 이탈·타워 이동·4G/5G 전환 때마다 새
   데이터 세션이 열리면서 IP가 바뀔 수 있습니다. 집 와이파이에 붙어도
   공유기 공인 IP는 재접속·DHCP 갱신 때 바뀝니다. IP가 바뀌는 순간
   모든 호출이 403(`ip-not-allowed`)으로 막힙니다.
2. **안드로이드가 백그라운드 프로세스를 죽입니다.** Doze 모드(화면
   꺼지면 네트워크·CPU 제한), 안드로이드 12+ 팬텀 프로세스 킬러,
   삼성 One UI의 공격적인 배터리 관리(절전 앱 지정)가 각각 독립적으로
   동작합니다. Termux 웨이크락 + 배터리 제한 해제 + Termux:Boot로
   완화는 되지만, 커뮤니티 검증 기준 "보통 며칠은 버틴다" 수준이지
   보장이 없습니다. 조용히 죽은 봇은 주문을 놓치거나 포지션을 방치합니다.
3. **주력 폰이라 부담이 큽니다.** 상시 웨이크락은 배터리를 갉아먹고,
   키(`client_secret`)가 분실 가능한 기기에 상주합니다.

### 권장 구조: PC 실행 + 텔레그램 조종

- **실행기:** 고정 공인 IP가 있는 집 PC(또는 고정 IP VPS)에서 봇을
  상시 실행합니다. 그 IP를 WTS 허용 IP 목록에 등록합니다.
- **조종:** 폰의 텔레그램으로 조종합니다. 이미 있는 텔레그램 봇
  @beommusebot + 1분 폴러를 확장하는 방식입니다. 명령 예시:
  `/잔고` (보유·매수 가능 금액 KR/USD), `/주문` (주문 내용을 보내면
  봇이 확인 메시지를 먼저 보내고, 사용자가 확인하면 그때
  `confirm=True`로 실주문), `/주문목록`, `/취소`.
- **안전:** 텔레그램 명령은 사용자 채팅 ID만 받습니다. 주문은
  채팅에서 명시적으로 확인한 뒤에만 나가고, 상한·DRY_RUN 규칙은
  그대로 적용됩니다. 텔레그램 조종기는 다음 단계에서 만들 예정입니다.

### 모바일 직접 실행 (폴백 — 되긴 되는데, 책임지고 권하지는 않음)

꼭 폰에서 직접 돌려야 한다면, 아래 조건을 전부 갖춰야 합니다.

1. Termux는 **F-Droid 버전**으로 설치합니다(Play 스토어 버전은
   2022년에 멈췄습니다). `pkg install python termux-api`, Termux:API
   앱과 Termux:Boot 앱도 같은 스토어(F-Droid)로 맞춥니다.
2. `termux-wake-lock`으로 웨이크락을 겁니다. 배터리 소모가 늘어납니다.
3. 설정 > 앱 > Termux > 배터리에서 **제한 없음**을 고릅니다. 삼성은
   설정 > 배터리 > 백그라운드 사용 제한에서 Termux·Termux:Boot·
   Termux:API를 절전 앱에서 빼야 합니다.
4. 안드로이드 12+ 팬텀 프로세스 킬러: 개발자 옵션의 "하위 프로세스
   제한 사용 안 함"(안드로이드 14+)을 켜거나 ADB로 해제합니다.
5. Termux:Boot에 `~/.termux/boot/` 스크립트를 넣어 재부팅 뒤 자동
   재시작합니다.
6. **와이파이에서만 실행**하고, 시작할 때 공인 IP를 확인해 등록된
   IP와 다르면 시작하지 않는 사전 검사를 넣습니다. 그래도 공유기
   IP가 바뀌면 그 자리에서 403이 뜹니다.
7. 생존 확인용 heartbeat(주기적으로 텔레그램에 "살아있음" 보고)를
   넣지 않으면, 죽은 줄 모르고 지나갑니다.

**판정: 모바일 직접 실행은 "되는 경우도 있다"가 아니라, IP 문제와
프로세스 킬러 때문에 상시 매매용으로는 믿을 수 없습니다. PC 실행 +
텔레그램 조종을 권장합니다.**

## 확인된 API (공식 스펙 기준)

베이스 URL: `https://openapi.tossinvest.com`
웹소켓: `wss://openapi-ws.tossinvest.com/ws/v1` (이 스켈레톤에서는 미사용)

| 엔드포인트 | 설명 | 헤더 |
|---|---|---|
| `POST /oauth2/token` | 토큰 발급 (Client Credentials Grant, `expires_in`=86400) | — |
| `GET /api/v1/accounts` | 계좌 목록 (`accountSeq`, `accountNo`, `accountType`) | 토큰만 |
| `GET /api/v1/holdings` | 보유 주식 (종목별 + 합산 평가) | 토큰 + 계좌 |
| `GET /api/v1/buying-power?currency=KRW\|USD` | 매수 가능 금액 | 토큰 + 계좌 |
| `GET /api/v1/sellable-quantity?symbol=` | 판매 가능 수량 | 토큰 + 계좌 |
| `GET /api/v1/commissions` | 매매 수수료 | 토큰 + 계좌 |
| `POST /api/v1/orders` | 주문 생성 (LIMIT/MARKET, 수량/금액 기반) | 토큰 + 계좌 |
| `POST /api/v1/orders/{orderId}/modify` | 주문 정정 (국내: 수량 필수, 미국: 가격만) | 토큰 + 계좌 |
| `POST /api/v1/orders/{orderId}/cancel` | 주문 취소 | 토큰 + 계좌 |
| `GET /api/v1/orders`, `GET /api/v1/orders/{orderId}` | 주문 목록/상세 조회 | 토큰 + 계좌 |

계좌·자산·주문 API는 `Authorization: Bearer {token}` 외에
`X-Tossinvest-Account: {accountSeq}` 헤더가 필수입니다.

## 자주 만나는 에러

| 코드 | 뜻 | 대응 |
|---|---|---|
| `ip-not-allowed` (403) | 허용 IP 목록에 없는 IP | WTS 허용 IP 관리에 호출 머신의 공인 IP 등록 (이 VM은 동적 IP라 부적합) |
| `token-revoked` (401) | 다른 프로세스가 새 토큰 발급 | 모든 프로세스가 하나의 토큰을 공유하도록 정리. 이 클라이언트가 멋대로 재발급하면 안 됨 |
| `expired-token` (401) | 토큰 만료 | 클라이언트가 자동 갱신 후 1회 재시도 |
| `confirm-high-value-required` (400) | 1억원 이상인데 확인 플래그 없음 | `confirm=True`로 재호출 (플래그는 자동 설정) |
| `investor-exchange-not-integrated` (422) | 국내 주문은 SOR 통합 계좌에서만 가능 | 토스증권 앱에서 거래소 설정을 통합(SOR)으로 변경 |
| `amount-order-outside-regular-hours` (422) | 미국 금액 주문은 정규장 시간에만 가능 | 정규장 시작 ~ 종료 1시간 전 시간대에 주문 (`get_market_calendar("US")`로 확인) |
| `fractional-quantity-outside-regular-hours` (422) | 미국 소수점 수량 매도는 정규장 시간에만 가능 | 정규장 시작 ~ 종료 1시간 전 시간대에 주문 |
| `fractional-quantity-scale-exceeded` (400) | 소수점 수량 6자리 초과 | 소수점 6자리까지로 줄이기 |
| `us-modify-quantity-not-supported` (400) | 미국 정정은 가격만 가능 | 정정에서 quantity 빼기 |
| `prerequisite-required` (422) | 종목 거래 사전 요건 미충족 (미국 레버리지·인버스 ETF 등) | 토스증권 앱에서 해당 종목 구매 화면의 등록 절차 먼저 완료 |
| `opposite-pending-order-exists` (409) | 같은 종목 반대 방향 미체결 주문 존재 | 기존 미체결 주문을 취소하거나 체결된 뒤 재주문 |
| `insufficient-buying-power` (422) | 주문 가능 금액 부족 | 미국 주식은 자동환전 안 됨. 달러를 먼저 확보 |
| `order-hours-closed` (422) | 주문 불가 시간 | 장 운영 시간 확인 후 재시도 |
| `idempotency-key-conflict` (422) | 같은 `clientOrderId`로 다른 내용 요청 | 새 키로 주문 (클라이언트는 매번 새 키 생성) |

## 실주문 예시 (결정된 뒤에)

```python
from toss_client import TossClient

client = TossClient()  # .env에서 설정 로드

# 1) 먼저 DRY_RUN으로 확인할 것
client.place_order(symbol="005930", side="BUY", order_type="LIMIT",
                   quantity="1", price="70000")
# → [DRY_RUN] 로그만 남기고 서버에 보내지 않음

# 2) 진짜 주문: dry_run=False + confirm=True를 둘 다 명시
client.place_order(symbol="005930", side="BUY", order_type="LIMIT",
                   quantity="1", price="70000",
                   dry_run=False, confirm=True)

# 3) 미국: 100달러 금액 매수 (MARKET 전용, 정규장 시간에만 접수)
client.place_order(symbol="AAPL", side="BUY", order_type="MARKET",
                   order_amount="100")

# 4) 미국: 0.5주 시장가 매도 (소수점 매도는 MARKET+SELL만 가능)
client.place_order(symbol="AAPL", side="SELL", order_type="MARKET",
                   quantity="0.5")

# 5) 시장별 매수 가능 금액 확인 (자동환전 안 됨)
client.get_buying_power(market="KR")  # KRW
client.get_buying_power(market="US")  # USD
```

## 아직 없는 것 (다음 단계에서 정할 것)

- 매매 전략 (종목 선정, 진입/청산 조건) — 없음
- 자동 매매 루프/스케줄러 — 없음 (주문은 호출할 때만 나갑니다)
- 웹소켓 실시간 시세/체결 구독 — 없음
- 텔레그램 조종기 (PC 실행 + 폰 조종) — 설계만 있음, 미구현
- 예산·1건 상한 — 기본값(국내 100만원/미국 700달러)으로 동작 중. 사용자가 바꾸면 `.env`에서 조정
- 주문 확인 방식 — 기본은 호출마다 `confirm=True` 필수. 텔레그램 확인 흐름은 조종기 구현 때 정함

## 결정된 것

- 대상 시장: 국내 + 미국 둘 다
- 실행 환경: 모바일 희망이나 직접 실행은 부적합 → PC(고정 IP) 실행 + 텔레그램 조종 권장
- 이 VM은 동적 IP라 상시 가동 부적합. 고정 IP 환경이 필요합니다

## 데이터 이용 정책 (공식 FAQ)

API로 받은 정보는 본인의 매매 목적에만 쓸 수 있습니다. 제3자 배포와
상업적 이용은 금지됩니다.
