(() => {
  // The public replay contains recorded cases. Live chat is available in the full workbench.
  if (window.researchDemo) return;

  const $ = id => document.getElementById(id);
  const panel = $("ocean-assistant");
  const toggle = $("ocean-assistant-toggle");
  const dragArea = $("oa-drag-area");
  const resetPosition = $("oa-reset-position");
  const input = $("oa-input");
  const form = $("oa-form");
  const messages = $("oa-messages");
  const thread = messages.parentElement;
  const mobile = matchMedia("(max-width: 720px), (max-height: 500px)");
  const turns = [];
  let configured = false;
  let checking = false;
  let sending = false;
  let drag;

  function syncComposer() {
    $("oa-send").disabled = !configured || sending || !input.value.trim();
    $("oa-new").disabled = sending || (!turns.length && !input.value.trim() && $("oa-error").hidden);
    input.readOnly = sending;
    $("oa-progress").textContent = sending ? "正在想…" : "";
  }

  async function checkModel() {
    if (checking) return;
    checking = true;
    const connection = $("oa-connection");
    connection.textContent = "正在准备…";
    try {
      const response = await fetch("/api/assistant/status", { cache: "no-store" });
      if (!response.ok) throw new Error();
      const status = await response.json();
      configured = status.configured === true;
      connection.textContent = configured ? "可以提问了" : "AI 还没接上，暂时不能提问。请联系负责系统的人接入。";
    } catch {
      configured = false;
      connection.textContent = "现在连不上工作台，关掉再打开一次试试。";
    } finally {
      checking = false;
      syncComposer();
    }
  }

  function fitViewport() {
    if (panel.hidden) return;
    if (mobile.matches && window.visualViewport) {
      const viewport = window.visualViewport;
      const bottom = Math.max(0, innerHeight - viewport.height - viewport.offsetTop) + 8;
      panel.style.setProperty("--oa-mobile-height", `${viewport.height}px`);
      panel.style.setProperty("--oa-mobile-bottom", `${bottom}px`);
    } else if (panel.hasAttribute("data-floating")) {
      const rect = panel.getBoundingClientRect();
      moveTo(rect.left, rect.top);
    }
    $("oa-move").disabled = mobile.matches;
  }

  function setOpen(open) {
    panel.hidden = !open;
    toggle.setAttribute("aria-expanded", String(open));
    if (open) {
      fitViewport();
      checkModel();
      thread.scrollTop = thread.scrollHeight;
      (mobile.matches ? $("ocean-assistant-title") : input).focus({ preventScroll: true });
    } else {
      toggle.focus({ preventScroll: true });
    }
  }

  function moveTo(x, y) {
    const { width, height } = panel.getBoundingClientRect();
    const margin = 8;
    const left = Math.max(margin, Math.min(x, document.documentElement.clientWidth - width - margin));
    const top = Math.max(margin, Math.min(y, innerHeight - height - margin));
    panel.style.setProperty("--oa-x", `${left}px`);
    panel.style.setProperty("--oa-y", `${top}px`);
    panel.setAttribute("data-floating", "");
    resetPosition.hidden = false;
  }

  dragArea.addEventListener("pointerdown", event => {
    if (mobile.matches || !event.isPrimary || event.button !== 0) return;
    const rect = panel.getBoundingClientRect();
    drag = { id: event.pointerId, x: event.clientX, y: event.clientY, left: rect.left, top: rect.top };
    dragArea.setPointerCapture(event.pointerId);
  });
  dragArea.addEventListener("pointermove", event => {
    if (drag?.id !== event.pointerId || mobile.matches) return;
    const dx = event.clientX - drag.x;
    const dy = event.clientY - drag.y;
    if (!panel.hasAttribute("data-dragging") && Math.hypot(dx, dy) < 4) return;
    panel.setAttribute("data-dragging", "");
    moveTo(drag.left + dx, drag.top + dy);
  });
  dragArea.addEventListener("lostpointercapture", () => {
    drag = null;
    panel.removeAttribute("data-dragging");
  });
  $("oa-move").addEventListener("keydown", event => {
    const step = 24;
    const delta = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step] }[event.key];
    if (!delta || mobile.matches) return;
    event.preventDefault();
    const rect = panel.getBoundingClientRect();
    moveTo(rect.left + delta[0], rect.top + delta[1]);
  });
  resetPosition.addEventListener("click", () => {
    panel.removeAttribute("data-floating");
    resetPosition.hidden = true;
    $("oa-move").focus({ preventScroll: true });
  });

  toggle.addEventListener("click", () => setOpen(panel.hidden));
  $("oa-close").addEventListener("click", () => setOpen(false));
  panel.addEventListener("keydown", event => {
    if (event.key !== "Escape" || event.isComposing) return;
    event.stopPropagation();
    setOpen(false);
  });
  window.addEventListener("resize", fitViewport);
  window.visualViewport?.addEventListener("resize", fitViewport);
  window.visualViewport?.addEventListener("scroll", fitViewport);
  toggle.hidden = false;

  function addMessage(role, text) {
    const message = document.createElement("div");
    message.className = "oa-message";
    message.dataset.role = role;
    const speaker = document.createElement("b");
    speaker.textContent = role === "user" ? "你" : "出海助手";
    const content = document.createElement("p");
    content.textContent = text;
    message.append(speaker, content);
    messages.append(message);
    thread.scrollTop = thread.scrollHeight;
    return message;
  }

  panel.querySelector(".oa-usage summary").addEventListener("click", () => {
    if (thread.scrollHeight - thread.scrollTop - thread.clientHeight < 12) {
      requestAnimationFrame(() => { thread.scrollTop = thread.scrollHeight; });
    }
  });

  function renderUsage(result, status) {
    $("oa-usage-status").textContent = status;
    const list = $("oa-usage");
    list.replaceChildren();
    if (!result) return;
    const usage = result.usage || {};
    const fields = [
      ["轮次", turns.length], ["模型", result.model], ["耗时", `${(result.elapsed_ms / 1000).toFixed(1)} 秒`],
      ["输入 Token", usage.prompt_tokens], ["输出 Token", usage.completion_tokens], ["总 Token", usage.total_tokens],
    ];
    for (const [label, value] of fields) {
      const group = document.createElement("div");
      const title = document.createElement("dt");
      const detail = document.createElement("dd");
      title.textContent = label;
      detail.textContent = value ?? "—";
      group.append(title, detail);
      list.append(group);
    }
  }

  function showError(text = "") {
    const error = $("oa-error");
    error.textContent = text;
    error.hidden = !text;
  }

  $("oa-welcome").addEventListener("click", event => {
    const prompt = event.target.closest("[data-oa-prompt]");
    if (!prompt || sending) return;
    if (input.value.trim()) {
      input.focus();
      return;
    }
    input.value = prompt.dataset.oaPrompt;
    syncComposer();
    input.focus();
  });
  $("oa-new").addEventListener("click", () => {
    turns.length = 0;
    messages.replaceChildren();
    $("oa-welcome").hidden = false;
    input.value = "";
    showError();
    renderUsage(null, "还没提问");
    syncComposer();
    input.focus();
  });
  input.addEventListener("input", syncComposer);
  input.addEventListener("keydown", event => {
    if (event.key !== "Enter" || event.shiftKey || event.isComposing || event.keyCode === 229) return;
    event.preventDefault();
    if (!$("oa-send").disabled) form.requestSubmit();
  });

  form.addEventListener("submit", async event => {
    event.preventDefault();
    const question = input.value.trim();
    if (!configured || sending || !question) return;
    sending = true;
    showError();
    input.value = "";
    $("oa-welcome").hidden = true;
    const pending = addMessage("user", question);
    renderUsage(null, "正在回答…");
    syncComposer();
    input.focus({ preventScroll: true });
    try {
      const response = await fetch("/api/assistant/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question, history: turns.slice(-8) }),
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok || typeof result.answer !== "string" || !result.answer.trim()) {
        const detail = typeof result.detail === "string" ? result.detail : "这次没有收到回答，请再问一次。";
        showError(detail);
      } else {
        const answer = result.answer.trim();
        turns.push({ question, answer: Array.from(answer).slice(0, 16000).join("") });
        addMessage("assistant", answer);
        renderUsage(result, "已回答");
        return;
      }
    } catch {
      showError("网络断了。你的问题还留在输入框里，再发一次就行。");
    } finally {
      sending = false;
      if (!$("oa-error").hidden) {
        pending.remove();
        input.value = question;
        $("oa-welcome").hidden = turns.length > 0;
        renderUsage(null, "这次没答上来");
      }
      syncComposer();
    }
  });
})();
