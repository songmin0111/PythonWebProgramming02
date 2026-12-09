![덕팟 표지](docs/images/cover.jpg)

# 덕팟 (Dukpot)

덕성여대 기숙사생을 위한 **에스크로 안심정산 공동구매** 웹 서비스입니다.
공동구매 대금을 개설자(총대)에게 바로 보내지 않고 덕팟이 포인트로 보관했다가, 참여자가 물품 수령을 확인하면 정산하여 먹튀와 미수령 위험을 줄입니다.

> 파이썬 웹 프로그래밍 기말 프로젝트

- 배포 주소: https://dukpot.onrender.com
- API 문서(Swagger): https://dukpot.onrender.com/docs
- 서버 상태 확인: `GET /health` → `{"status": "ok"}`

## 팀원

| 이름   | 역할 |
| ------ | ---- |
| 이송민 | 프론트, 로그인·회원가입·로그아웃, 지갑·토스 결제 충전, 마이 화면, 참여 신청, 주문 완료·수령 확인·정산, 문제 신고, 팟 취소·환불 |
| 김지원 | 배포, 팟 만들기·수정·조회·검색, 댓글, 신청 관리(수락·거절·수정·취소), 도착 알리기 |
| 함께   | 기획, 기능명세 확정, 테스트, 발표·제출 |

## 만든 이유

기숙사나 학교 주변 공동구매는 당근이나 에브리타임 글로 사람을 모으는데, 사람이 잘 모이지 않고 모르는 사람에게 돈을 먼저 보내는 것도 불안합니다. 덕팟은 같은 학교 사람끼리 팟을 모으고, 대금은 덕팟이 보관한 뒤 수령 확인 후 정산하는 에스크로 방식으로 이 문제를 해결합니다.

## 서비스 흐름

1. **총대**가 팟(공동구매)을 만들고 마감 시각과 목표 금액을 정합니다.
2. **참여자**가 메뉴(사진·링크 첨부 가능)를 골라 신청하면 해당 금액이 **보관 포인트(HOLD)** 로 잡힙니다.
3. 총대가 신청을 **수락 또는 거절**합니다. 거절하거나 취소하면 보관 포인트가 바로 환불(REFUND)됩니다.
4. 총대가 주문하고 물건이 도착하면 도착 알림을 보냅니다.
5. 참여자가 **수령 확인**을 누릅니다. 총대를 뺀 확정 참여자가 모두 확인하면 총대에게 정산(SETTLE)되고, 남은 포인트는 참여자에게 환불됩니다.
6. 물건이 오지 않거나 수량이 맞지 않으면 **문제 신고**를 할 수 있으며, 신고가 들어오면 정산이 보류됩니다.

![서비스 흐름](docs/images/flow.jpg)

팟 상태: `RECRUITING`(모집 중) → `ORDERED`(주문 완료) → `ARRIVED`(도착) → `SETTLED`(정산 완료) / `ON_HOLD`(정산 보류) / `CANCELED`(취소)

## 주요 기능

- **회원**: 학교 이메일 가입(`@duksung.ac.kr` 형식), 닉네임·기숙사 선택, 로그인·로그아웃, 쿠키 세션
- **공동구매 팟**: 개설·수정·취소, 카테고리(배달·식료품·생필품·기타), 목록·검색·상세, 댓글, 참여 신청·수정·취소, 총대의 신청 수락/거절
- **에스크로 정산**: 신청 시 포인트 보관 → 수령 확인 → 정산·환불, 배송비는 확정 인원으로 내림하여 나누고 남는 차액은 총대가 부담
- **지갑·포인트**: 토스페이먼츠 **테스트 결제**로 충전(10,000 · 30,000 · 50,000 · 100,000원), 충전·보관·환불·정산 내역을 거래 원장에 한 줄씩 기록, 원장 필터(HOLD · SETTLE · REFUND)
- **마이 화면**: 참여 중 · 내가 연 팟 · 완료 내역
- **문제 신고**: 신고 시 정산 보류, 신고자가 해결 확인을 하면 재개
- **마감 자동 정리**: 별도 스케줄러 없이, 페이지를 열 때마다 마감이 지났는데 목표 금액을 채우지 못한 모집 중 팟을 취소하고 환불
- **신청 사진 정리 도구**: DB가 가리키지 않는 업로드 사진을 정리하는 명령

## 화면 미리보기

**팟 만들기 · 참여 신청** (왼쪽 총대, 오른쪽 참여자)

![팟 만들기와 참여 신청](docs/images/host-create.jpg)

**홈 · 팟 참여**

![홈과 팟 참여](docs/images/participant-join.jpg)

**신청 확인 · 문제 신고**

![신청 확인과 문제 신고](docs/images/review-report.jpg)

**포인트 충전 · 거래 원장**

![포인트 충전과 거래 원장](docs/images/wallet-ledger.jpg)

### 신경 쓴 부분 (돈이 오가는 서비스)

- **거래 원장**: 포인트가 움직일 때마다 원장(`ledger`)에 기록하여 추적할 수 있습니다.
- **동시 요청 방어**: 상태가 아직 바뀌기 전일 때만 바꾸는 조건부 UPDATE로 환불이 두 번 되는 것을 방지합니다.
- **결제 승인**: 외부 토스 승인 API를 기다리는 부분만 `async`로 처리하고, 승인 요청 전에 주문을 `PROCESSING`으로 바꿔 같은 주문의 이중 승인을 차단합니다.
- **보안**: 비밀번호 argon2 해시, 폼마다 CSRF 토큰, 로그인 실패 제한(같은 계정·IP 10분 5회), 사진 파일명 검증과 `nosniff` 헤더, `SECRET_KEY`가 비어 있거나 16자 미만이면 서버 시작 차단

## 기술 스택

| 구분 | 사용 기술 |
| ---- | --------- |
| 백엔드 | Python, FastAPI, Uvicorn |
| 화면 | Jinja2 템플릿(서버 사이드 렌더링), Tailwind CSS v4 (standalone CLI), 약간의 JavaScript |
| DB | SQLite + SQLAlchemy |
| 인증·보안 | pwdlib[argon2], itsdangerous(세션 서명), CSRF 토큰 |
| 결제 | 토스페이먼츠 테스트 결제 (httpx로 승인 API 호출) |
| 테스트 | pytest |
| 배포 | Docker (멀티 스테이지), Docker Compose, Render |
| 디자인·협업 | Figma, GitHub(이슈·PR), Notion |

## 실행 방법

### 1. 환경 변수 (.env)

```bash
cp .env.example .env
```

| 변수 | 설명 | 기본값 |
| ---- | ---- | ------ |
| `SECRET_KEY` | 세션 서명용 비밀 키입니다. **16자 이상 랜덤 문자열이 필수**이며 `change-me`이면 서버가 시작되지 않습니다. | 없음 |
| `DATABASE_URL` | DB 경로 | `sqlite:///./dukpot.db` |
| `UPLOAD_DIR` | 참여 신청 사진 저장 폴더 | `uploads` |
| `TOSS_CLIENT_KEY` | 토스페이먼츠 테스트 클라이언트 키 (`test_ck_...`) | 없음 (비우면 충전 결제 버튼이 막힙니다) |
| `TOSS_SECRET_KEY` | 토스페이먼츠 테스트 시크릿 키 (`test_sk_...`) | 없음 |
| `COOKIE_SECURE` | HTTPS에서만 쿠키를 전송합니다 (배포 시 `true`) | `false` |

> 토스 키는 토스페이먼츠 개발자센터에서 발급한 **테스트 키**만 사용하며, `.env`는 커밋하지 않습니다.
> `COOKIE_SECURE`는 `.env.example`에는 없지만 `app/core/config.py`에서 읽습니다.

### 2. Docker로 실행 (추천)

Docker Desktop만 있으면 되며, Tailwind CSS는 빌드 과정에서 자동으로 만들어집니다.

```bash
docker compose up --build
```

- 접속: http://localhost:8000
- DB와 업로드 사진은 `dukpot-data` 볼륨(`/data`)에 저장되어 재시작해도 유지됩니다.
- 템플릿(`app/templates`)이나 `app/styles/app.css`를 수정했다면 `--build`를 붙여 다시 실행해야 CSS에 반영됩니다.

### 3. 가상환경으로 실행

> Tailwind CSS를 만들지 않으므로 화면 스타일은 적용되지 않습니다. 서버 로직 확인과 pytest 용도입니다.

```bash
python -m venv venv
# Windows
venv\Scripts\activate
# macOS / Linux
source venv/bin/activate

pip install -r requirements.txt
cp .env.example .env     # SECRET_KEY 등 값 채우기
uvicorn app.main:app --reload
```

접속: http://127.0.0.1:8000 (루트 주소는 로그인했으면 `/pots`, 아니면 `/login`으로 이동합니다.)

### 쓰지 않는 신청 사진 정리

DB가 가리키지 않는 참여 신청 사진(`uploads/participations/`)을 찾습니다. 기본은 목록만 보여 주며 `--delete`를 붙여야 삭제합니다. 최근 60분 이내 파일은 업로드 중일 수 있어 제외하며 `--min-age`로 바꿀 수 있습니다.

```bash
python -m app.cleanup_photos            # 목록만 (dry-run)
python -m app.cleanup_photos --delete   # 실제 삭제
docker compose exec web python -m app.cleanup_photos --delete   # Docker
```

## 테스트

```bash
pip install -r requirements.txt
pip install pytest          # requirements.txt에는 pytest가 없습니다
pytest
```

- 테스트는 임시 SQLite DB를 사용하며 테스트마다 테이블을 새로 만듭니다(`tests/conftest.py`). 실제 `.env`나 DB는 건드리지 않습니다.
- 로그인, 회원가입, 팟 작성·조회·수정·취소, 참여·수락, 주문·도착·정산, 지갑·충전, 신고, 마감 만료, 동시성, 사진 업로드·정리, 오류 화면 등을 기능별 파일로 나누어 검증합니다.
- 테스트 개수: **286개** (2026-12-09 `pytest` 실행 결과 286개 통과)

## 폴더 구조

```
.
├── app/
│   ├── main.py              # FastAPI 앱, 라우터 등록, 마감 팟 정리 미들웨어, /health
│   ├── database.py          # SQLAlchemy 엔진·세션, SQLite 스키마 마이그레이션
│   ├── models.py            # User, LedgerEntry, Pot, Participation, OrderItem,
│   │                        # Comment, PaymentOrder, Report, UserSession, LoginFailure
│   ├── dependencies.py      # 로그인 확인 의존성
│   ├── errors.py            # 오류 화면(HTML) / /api 오류(JSON)
│   ├── templating.py        # Jinja2 설정
│   ├── cleanup_photos.py    # 고아 사진 정리 명령
│   ├── core/                # config(환경변수), csrf, security, redirects, timeutil, common_passwords
│   ├── routers/             # 요청 받기·검증 (auth, me, wallet, uploads, api, pots/)
│   │   └── pots/            # browse, form, join, manage, settle, cancel, report
│   ├── services/            # 정산·환불 등 규칙과 DB 저장
│   │   └── pots/            # browse, participation, lifecycle, settlement, reports
│   ├── schemas/             # 입력 검증 (auth, user, pots)
│   ├── templates/           # Jinja2 화면 (pots/, wallet/ 포함)
│   ├── styles/app.css       # Tailwind 원본 (디자인 토큰)
│   └── static/              # app.js, dist/app.css(Docker가 생성, git 제외)
├── docs/images/             # README 이미지
├── tests/                   # pytest
├── Dockerfile               # 1단계 Tailwind 빌드 → 2단계 실행 이미지
├── docker-compose.yml
├── requirements.txt
├── .env.example
└── CONTRIBUTING.md
```

설계는 **Router → Service → SQLAlchemy 모델 → Jinja 템플릿** 순서이며, Router는 요청을 받아 넘기기만 하고 정산·환불 같은 규칙은 모두 Service에 모았습니다.

## 주요 화면 주소

| 주소 | 설명 |
| ---- | ---- |
| `/signup`, `/login` | 회원가입, 로그인 |
| `/pots` | 공동구매 팟 목록 |
| `/wallet` | 지갑·거래 원장 |
| `/wallet/charge` | 포인트 충전 (토스 테스트 결제) |
| `/me` | 참여 중 · 내가 연 팟 · 완료 내역 |
| `/api/me` | JSON API (현재는 이 하나) |
| `/health` | 서버 상태 확인 |
| `/docs` | Swagger 문서 |

## 화면 스타일 (Tailwind CSS)

- 원본은 `app/styles/app.css` 하나이며, Figma의 색·글꼴·글자 크기·모서리 값이 `@theme` 토큰으로 들어 있습니다.
- 만들어진 CSS(`app/static/dist/app.css`)는 Docker가 생성하며 git에는 올리지 않습니다.
- 자주 쓰는 클래스: 색 `text-primary` `bg-primary` `text-ink` `border-line`, 글자 `text-caption` `text-body` `text-heading` `text-title`, 모서리 `rounded-input` `rounded-button` `rounded-card`, 부품 `field` `input` `btn-primary` `btn-link` `chip`

## 협업 규칙

자세한 내용은 [CONTRIBUTING.md](CONTRIBUTING.md)를 참고해 주세요.

1. 작업 전에 **이슈**를 먼저 만듭니다.
2. 최신 `develop`에서 `feat/#이슈번호` 브랜치를 만들어 작업합니다.
3. `develop`으로 **PR**을 올리고(본문에 `close #이슈번호`), 팀원 리뷰 후 머지합니다.
4. 제출 직전에 `develop` → `main`으로 머지합니다.
5. 커밋 메시지: `[타입] #이슈번호: 설명` (예: `[feat] #3: 공동구매 글 작성 기능 추가`)

## 한계와 앞으로의 계획

- 포인트는 덕팟 안에서만 쓰는 값이며, 결제는 토스 **테스트 환경**입니다. 실결제·출금 연동은 MVP 이후 계획입니다.
- 마감 정리는 페이지를 열 때 실행되므로, 아무도 접속하지 않는 동안에는 정리되지 않습니다.
- 참여자가 수령 확인을 하지 않을 때 자동으로 확정하는 기능은 아직 없습니다.
- 신고를 중립적으로 판단하는 관리자 화면이 없습니다.
- 앞으로의 계획: 푸시 알림, 덕성여대 재학생 인증, 팟 채팅, 신고 관리자 화면, 실결제·출금, DB·파일 저장소 확장
