# 덕팟 (Dukpot)

덕성여대 기숙사생을 위한 **에스크로 공동구매** 웹 서비스입니다.
공동구매 대금을 바로 개설자에게 보내지 않고 플랫폼이 잠시 보관했다가, 물품 수령이 확인되면 정산하는 방식으로 먹튀를 막습니다.

> 파이썬 웹 프로그래밍 기말 프로젝트

## 팀원

| 이름   | 역할 |
| ------ | ---- |
| 이송민 |      |
| 김지원 |      |

## 기술 스택

- Python, FastAPI, Uvicorn
- Jinja2 템플릿 (서버 사이드 렌더링)
- SQLite + SQLAlchemy
- pwdlib[argon2] (비밀번호 해시), itsdangerous (세션)
- 토스페이먼츠 테스트 결제

## 실행 방법

### Docker로 실행 (추천)

Docker Desktop만 있으면 돼요. Tailwind CSS도 빌드 과정에서 자동으로 만들어져요.

```bash
cp .env.example .env   # 처음 한 번, 값 채우기
docker compose up --build
```

템플릿(`app/templates`)이나 `app/styles/app.css`를 고쳤으면 `--build`를 붙여서 다시 실행해야 CSS에 반영돼요.

### 가상환경으로 실행

> 이 방법은 Tailwind CSS를 만들지 않아서 화면 스타일이 빠져요. 서버 로직이나 pytest 확인용으로 써요.

```bash
# 1. 가상환경 만들기
python -m venv venv
# Windows
venv\Scripts\activate
# macOS / Linux
source venv/bin/activate

# 2. 패키지 설치
pip install -r requirements.txt

# 3. 환경 변수 설정
cp .env.example .env   # 값 채우기

# 4. 서버 실행 (앱 코드 작성 후)
uvicorn app.main:app --reload
```

브라우저에서 http://127.0.0.1:8000 으로 접속해요.

### 쓰지 않는 신청 사진 정리

DB가 가리키지 않는 참여 신청 사진(`uploads/participations/`)을 찾아요. 기본은 목록만 보여 주고, `--delete`를 붙여야 지워요. 최근 60분 이내 파일은 업로드 중일 수 있어서 빼요(`--min-age`로 변경).

```bash
python -m app.cleanup_photos            # 가상환경: 목록만 (dry-run)
python -m app.cleanup_photos --delete   # 실제로 삭제
docker compose exec web python -m app.cleanup_photos --delete   # Docker
```

## 화면 스타일 (Tailwind CSS)

- 원본은 `app/styles/app.css` 하나예요. Figma 색·글꼴·글자 크기·모서리 값이 `@theme` 안에 토큰으로 들어 있어요.
- 만들어진 CSS(`app/static/dist/app.css`)는 Docker가 만들고, git에는 올리지 않아요.
- 템플릿에는 Tailwind 클래스를 바로 적어요. 자주 쓰는 토큰 클래스:

| 용도 | 클래스 |
| ---- | ------ |
| 색 | `text-primary` `bg-primary` `text-ink` `text-ink-sub` `border-line` `bg-bg` `bg-accent-soft` |
| 글자 크기 | `text-caption`(13) `text-body-sm`(14) `text-body`(15) `text-lead`(16) `text-heading`(19) `text-title`(26) `text-display`(40) |
| 모서리 | `rounded-input`(14) `rounded-button`(16) `rounded-card`(16) |
| 간격 | Tailwind 기본 4px 단위: `gap-4`=16px, `px-6`=24px |

- 화면마다 반복되는 부품은 클래스 하나로 써요: `field` `field-label` `input`(오류면 `invalid` 추가) `error-text` `btn-primary` `btn-link` `chip`
- 비밀번호 칸은 `_password_field.html`, 로그아웃 버튼은 `_logout_form.html`을 include해요.

## 비동기 처리

- **적용한 곳:** 토스 결제 승인 (`app/services/wallet.py`의 `toss_confirm`·`confirm_charge`, `/wallet/charge/success`). 외부 서버 응답을 기다리는 구간(최대 10초)이라 `httpx.AsyncClient`와 `await`로, 기다리는 동안 서버가 다른 요청을 처리해요.
- **DB 작업:** SQLAlchemy를 동기 방식으로 써서 대부분의 라우트는 `def`예요(FastAPI가 스레드풀에서 실행). `async` 함수 안에서 DB를 쓸 때는 `run_in_threadpool`로 감싸 이벤트 루프를 막지 않아요.

## 폴더 구조

> 앱 코드 작성 후 채울 예정이에요.

## 협업 규칙

자세한 내용은 [CONTRIBUTING.md](CONTRIBUTING.md)를 봐 주세요.

1. 작업 전에 **이슈**를 먼저 만들어요.
2. `develop`에서 `feat/#이슈번호` 브랜치를 만들어 작업해요.
3. 작업이 끝나면 `develop`으로 **PR**을 올리고, 팀원 리뷰 후 머지해요.
