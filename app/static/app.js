// /api 아래 JSON 주소 호출 공통 함수
// - 로그인 쿠키 자동 전송
// - GET 외 요청은 X-CSRF-Token 헤더에 화면의 CSRF 토큰 포함
// - 실패 시 서버의 한국어 오류 문구(detail)를 담은 Error 발생
// 사용 예: const me = await dukpotApi("/api/me");
//          await dukpotApi("/api/pots/3/requests/7/accept", { method: "POST" });
async function dukpotApi(path, { method = "GET", body } = {}) {
  const headers = { Accept: "application/json" };
  if (method !== "GET") {
    headers["X-CSRF-Token"] = document.querySelector('meta[name="csrf-token"]')?.content ?? "";
  }
  if (body !== undefined) headers["Content-Type"] = "application/json";
  const res = await fetch(path, {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
    credentials: "same-origin",
  });
  const data = await res.json().catch(() => null);
  if (!res.ok) {
    const message = typeof data?.detail === "string" ? data.detail : "요청을 처리하지 못했어요";
    const error = new Error(message);
    error.status = res.status;
    throw error;
  }
  return data;
}
window.dukpotApi = dukpotApi;

// 비밀번호 보기 버튼: 표시/숨김 전환 (화면만 변경, 전송 값은 동일)
document.querySelectorAll("[data-toggle-password]").forEach((button) => {
  const input = document.getElementById(button.dataset.togglePassword);
  if (!input) return;
  button.addEventListener("click", () => {
    const show = input.type === "password";
    input.type = show ? "text" : "password";
    button.setAttribute("aria-pressed", String(show));
    button.setAttribute("aria-label", show ? "비밀번호 숨기기" : "비밀번호 보기");
  });
});

// 폼 전송 직전에 비밀번호 숨김 (뒤로 가기 시 노출 방지)
document.querySelectorAll("form").forEach((form) => {
  form.addEventListener("submit", () => {
    form.querySelectorAll("[data-toggle-password]").forEach((button) => {
      const input = document.getElementById(button.dataset.togglePassword);
      if (input) input.type = "password";
    });
  });
});
