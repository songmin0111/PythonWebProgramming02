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

// 팟 만들기: 카테고리 선택에 따라 각 칸(제목·주문처·전할 말·수령 장소·메뉴 이름) 예시 문구 교체
// - form[data-field-examples]: {"카테고리 값": {"칸 이름": "예시 문구"}} JSON
document.querySelectorAll("form[data-field-examples]").forEach((form) => {
  let examples = {};
  try {
    examples = JSON.parse(form.dataset.fieldExamples) || {};
  } catch {
    return;
  }
  const apply = (category) => {
    const fields = examples[category] || {};
    Object.entries(fields).forEach(([name, text]) => {
      form.querySelectorAll(`[name="${name}"]`).forEach((el) => { el.placeholder = text; });
      // 메뉴 추가로 새로 생기는 줄도 같은 예시를 쓰도록 템플릿까지 교체
      const tpl = form.querySelector("#item-row-template");
      tpl?.content.querySelectorAll(`[name="${name}"]`).forEach((el) => { el.placeholder = text; });
    });
  };
  form.querySelectorAll('input[name="category"]').forEach((radio) => {
    radio.addEventListener("change", () => { if (radio.checked) apply(radio.value); });
  });
});

// 팟 만들기: 품목 줄 추가 (#item-row-template 내용을 #item-rows 끝에 복제)
document.querySelectorAll("[data-add-item]").forEach((button) => {
  button.addEventListener("click", () => {
    const template = document.getElementById("item-row-template");
    const rows = document.getElementById("item-rows");
    if (!template || !rows) return;
    rows.append(template.content.cloneNode(true));
  });
});

// 참여 신청: 내 주문 합계와 보관 포인트(합계 + 배송비) 표시, 입력할 때마다 갱신
// - 메뉴 줄 추가는 위 [data-add-item] 처리 공유, 이벤트 위임이라 추가된 줄도 반영
document.querySelectorAll("form[data-join-form]").forEach((form) => {
  const deliveryFee = Number(form.dataset.deliveryFee) || 0;
  const update = () => {
    let total = 0;
    form.querySelectorAll('input[name="item_price"]').forEach((input) => {
      const price = Number(input.value);
      if (Number.isFinite(price) && price > 0) total += Math.floor(price);
    });
    form.querySelectorAll("[data-join-total]").forEach((el) => {
      el.textContent = `${total.toLocaleString("ko-KR")}원`;
    });
    form.querySelectorAll("[data-join-deposit]").forEach((el) => {
      el.textContent = `${(total + deliveryFee).toLocaleString("ko-KR")}P`;
    });
  };
  form.addEventListener("input", update);
  update();
});
