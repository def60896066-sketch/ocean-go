/* 接着问：一次运行做完以后，带着这次的市场、商品和依据再问一句。
   换市场或换商品会重跑一遍；几个市场比一比按同一套方法打分；问依据只从这次的依据里找；新问题只补查它需要的资料。
   POST /api/agent/followup 流式返回：要么一段回答，要么一个 rerun（带着输入再跑一次，结果替换当前页面上的）。 */
(() => {
  "use strict";
  const O = window.Ocean;
  const esc = O.esc;
  const INTENT = { rerun: "换条件重跑", compare: "几个市场比一比", explain: "从这次的依据里找", ask: "补查需要的资料" };

  function mount(host, ev, { fold, rerunTo } = {}) {
    host.innerHTML = `<p class="small muted">换一个市场、问一句依据、问个价格都行。可以说「它」「这个」，接着上一轮问。</p>
      <div class="chips">${(ev.views?.followups || []).map((chip) => `<button type="button" class="ghost chip" data-ask="${esc(chip.text)}" title="${esc(chip.text)}">${esc(chip.label)}</button>`).join("")}</div>
      <form class="ask-form"><input name="text" aria-label="想接着问什么" maxlength="300" autocomplete="off" placeholder="例如：那德国呢？ / 和韩国比先做哪个 / 卖 2980 日元能赚多少？ / 要办哪些认证？">
        <button type="button" class="link" data-example>填个例子</button><button type="submit" class="btn ghost strong">问</button></form>
      <div class="thread" aria-live="polite"></div>`;
    const form = host.querySelector(".ask-form");
    const input = form.elements.text;
    const submit = form.querySelector('[type="submit"]');
    const thread = host.querySelector(".thread");
    const chips = [...host.querySelectorAll("[data-ask]")];
    let queue = [];
    if (O.demo()) {  // 线上演示：按录好的顺序回放，追问的输入框里预填下一句
      chips.forEach((button) => { button.disabled = true; });
      window.researchDemoFollowups(ev.run_id).then((items) => {
        if (!host.isConnected || !items) return;
        queue = [...items];
        chips.forEach((button) => { button.hidden = !items.includes(button.dataset.ask); button.disabled = false; });
        input.value = queue[0] || "";
        if (!queue.length) input.placeholder = "这个案例录下的追问都看过了";
      }).catch(() => {});
    }
    form.querySelector("[data-example]").addEventListener("click", () => {
      input.value = O.demo() ? queue[0] || input.value : ev.views?.followups?.[0]?.text || "展开讲讲这次结论的依据";
      input.focus();
    });
    chips.forEach((button) => button.addEventListener("click", () => {
      if (O.demo()) { input.value = button.dataset.ask; form.requestSubmit(); }
      else ask(button.dataset.ask);
    }));
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      const text = input.value.trim();
      if (!text) return;
      if (!O.demo()) input.value = "";
      const done = await ask(text);
      if (O.demo() && host.isConnected) {
        if (done) queue = queue.filter((item) => item !== text);
        input.value = done ? queue[0] || "" : text;
        if (!input.value) input.placeholder = "这一轮录下的追问都看过了";
      }
    });

    async function ask(text) {
      const turn = document.createElement("div");
      turn.className = "turn";
      turn.innerHTML = `<p class="q">${esc(text)}</p><p class="status small muted" role="status">正在理解这个问题…</p><div class="a"></div>`;
      thread.prepend(turn);
      const status = turn.querySelector(".status"), out = turn.querySelector(".a");
      const controls = [...host.querySelectorAll("[data-ask], [data-example]"), submit];
      controls.forEach((button) => { button.disabled = true; });
      let rerun = null;
      let done = false;
      try {
        await O.stream("/api/agent/followup", { run_id: ev.run_id, text, use_llm: O.ready("llm") }, (event) => {
          if (event.type === "followup_start") status.textContent = INTENT[event.intent] || "正在查";
          else if (event.type === "tool_start") status.textContent = `正在${O.DOING[event.tool] || "查"}`;
          else if (event.type === "answer") {
            done = true;
            for (const item of event.evidence || []) O.run.evidence[item.id] = item;  // 追问找到的依据并进这次运行的，问里的出处才点得开
            status.textContent = "";
            out.innerHTML = `<ul class="lines">${event.lines.map((line) => `<li>${O.evidence.cited(line)}</li>`).join("")}</ul>`;
          } else if (event.type === "rerun") { rerun = event; status.textContent = `${event.reason}。正在重跑…`; }
          else if (event.type === "error") throw O.failure(String(event.message || "这次追问没有完成"), 422);
        });
        if (rerun) {
          fold?.();
          const final = await O.run.live({ ...rerun.payload, use_llm: O.ready("llm") });
          done = true;
          turn.remove();
          rerunTo?.(final);  // 重跑的结果怎么接，由放这个面板的那一页决定
        }
      } catch (error) { status.textContent = O.say(error); }
      finally { controls.forEach((button) => { button.disabled = false; }); }
      return done;
    }
  }

  O.part("ask", { mount });
})();
