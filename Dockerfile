# ---------- 1단계: Tailwind CSS 만들기 ----------
# Node 없이 Tailwind "독립 실행 파일"(standalone CLI) 하나로 CSS를 만들어요.
# 그래서 팀원 PC에는 Node도 Tailwind도 설치할 필요가 없어요.
FROM python:3.12-slim AS css

# TARGETARCH는 Docker가 자동으로 채워 줘요 (Intel/AMD = amd64, Apple 실리콘 = arm64).
ARG TARGETARCH
ARG TAILWIND_VERSION=v4.3.5
# 보안: 내려받은 파일이 공식 배포본과 같은지 SHA-256으로 확인해요 (값은 공식 sha256sums.txt에서 가져왔어요).
ARG TAILWIND_SHA256_X64=e47695cee3f0d90623a91f3939b08bdee610eb5ad99340adff9d4145b284d6cc
ARG TAILWIND_SHA256_ARM64=ffcd0d21dbd7c605dc12743ff0c0b47debc963c86b399674084c1c8f2c96ecad

RUN set -eu; \
    case "${TARGETARCH:-amd64}" in \
      arm64) arch=arm64; sum="$TAILWIND_SHA256_ARM64" ;; \
      *)     arch=x64;   sum="$TAILWIND_SHA256_X64" ;; \
    esac; \
    python -c "import sys, urllib.request; urllib.request.urlretrieve(sys.argv[1], sys.argv[2])" \
      "https://github.com/tailwindlabs/tailwindcss/releases/download/${TAILWIND_VERSION}/tailwindcss-linux-${arch}" \
      /usr/local/bin/tailwindcss; \
    echo "$sum  /usr/local/bin/tailwindcss" | sha256sum -c -; \
    chmod +x /usr/local/bin/tailwindcss

WORKDIR /srv
COPY app ./app
# 템플릿에서 실제로 쓴 클래스만 골라 app/static/dist/app.css 를 만들어요.
RUN tailwindcss -i app/styles/app.css -o app/static/dist/app.css --minify


# ---------- 2단계: 실제 실행 이미지 ----------
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /srv

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
# 1단계에서 만든 CSS만 가져와요 (Tailwind 실행 파일은 실행 이미지에 들어가지 않아요).
COPY --from=css /srv/app/static/dist ./app/static/dist

# 보안: root가 아닌 일반 사용자로 실행하고, DB는 /data 폴더(볼륨)에만 써요.
RUN useradd --create-home appuser && mkdir /data && chown appuser /data
USER appuser

EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
