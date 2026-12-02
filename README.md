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

## 폴더 구조

> 앱 코드 작성 후 채울 예정이에요.

## 협업 규칙

자세한 내용은 [CONTRIBUTING.md](CONTRIBUTING.md)를 봐 주세요.

1. 작업 전에 **이슈**를 먼저 만들어요.
2. `develop`에서 `feat/#이슈번호` 브랜치를 만들어 작업해요.
3. 작업이 끝나면 `develop`으로 **PR**을 올리고, 팀원 리뷰 후 머지해요.
