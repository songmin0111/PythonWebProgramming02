// /api 아래 JSON 주소를 부르는 공통 함수.
// - 같은 주소라서 로그인 쿠키가 자동으로 같이 가요.
// - GET이 아니면 화면의 CSRF 토큰을 X-CSRF-Token 헤더에 넣어 줘요.
// - 실패하면 서버가 준 한국어 오류 문구(detail)를 담아 Error를 던져요.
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

// 비밀번호 눈 버튼: 누르면 입력한 비밀번호를 보여주거나 다시 숨겨요.
// (화면에서만 바뀌고, 서버로 보내는 값은 그대로예요.)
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

// 폼을 보내기 직전에는 항상 다시 숨겨요 (뒤로 가기 했을 때 비밀번호가 보이지 않게).
document.querySelectorAll("form").forEach((form) => {
  form.addEventListener("submit", () => {
    form.querySelectorAll("[data-toggle-password]").forEach((button) => {
      const input = document.getElementById(button.dataset.togglePassword);
      if (input) input.type = "password";
    });
  });
});
