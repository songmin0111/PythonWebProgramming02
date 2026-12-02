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
