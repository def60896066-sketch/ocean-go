/* 写稿：上新商品（跨境卖货）、回询盘（外贸）、写推广帖（港澳迎客）。
   三个能力共用这一份实现，只是场景包不同：/api/scenarios 里各带自己的示例、市场和主题。
   输入还是两种方式：一句话说清任务，或者把原文贴进来。页面打开时预填的示例照旧；切换方式时，例句「」里的内容会被拆进对应的框。
   跑完的结果由 result.js 画。 */
(() => {
  "use strict";
  const O = window.Ocean;
  const SCENARIOS = { listing: "ecommerce", reply: "foreign_trade", post: "gba_life" };
  const drafts = {};  // 每个能力自己的输入：切到别的标签再回来，写过的还在
  const shown = {};  // 每个能力最近一次的结果：切走再回来，直接回到它
  const state = { mode: "line", busy: false, auto: false };
  const value = (host, selector) => { const el = host.querySelector(selector); const text = el?.value.trim(); return text ? text : null; };
  const pick = (host, selector, text) => { const el = host.querySelector(selector); if (el) el.value = text ?? ""; };

  /* ---------- 预填：示例的一句话里，「」前面几个字说明引号里是什么 ---------- */
  function prefillPaste(host, scenarioId) {
    const task = host.querySelector("#agent-task")?.value || "";
    const parts = [];
    const pattern = /([^「」”]{0,14})[「“]([^」”]{6,})[」”]/g;
    let match;
    while ((match = pattern.exec(task))) parts.push({ before: match[1], text: match[2] });
    if (!parts.length) return;
    const trade = scenarioId === "foreign_trade";
    let copyPart = parts.find((part) => /文案|草稿|开发信|推广/.test(part.before));
    let inquiryPart = parts.find((part) => /询盘|来信|邮件/.test(part.before));
    if (!copyPart && !inquiryPart && parts.length === 1 && !trade) copyPart = parts[0];
    if (trade && !inquiryPart) inquiryPart = parts.find((part) => part !== copyPart && /[A-Za-z]{4,}/.test(part.text)) || parts.find((part) => part !== copyPart);
    if (trade && !copyPart) copyPart = parts.find((part) => part !== inquiryPart && !/[A-Za-z]{4,}/.test(part.text));
    // 框里已经有内容就不覆盖
    if (copyPart && !value(host, "#agent-copy")) pick(host, "#agent-copy", copyPart.text);
    if (inquiryPart && !value(host, "#agent-inquiry")) pick(host, "#agent-inquiry", inquiryPart.text);
  }

  function fill(host, example, paste, demo, scenarioId) {
    const recorded = demo ? example?.recorded : null;
    const [first, second] = [...(example?.task || "").matchAll(/「([^」]+)」/g)].map((match) => match[1]);
    const trade = scenarioId === "foreign_trade";
    const tail = (example?.task || "").split("」。").at(-1).split("」，").at(-1).slice(0, 300);
    pick(host, "#agent-task", example?.task || "");
    pick(host, "#agent-question", recorded?.question || (paste ? (example?.question || tail) : ""));
    pick(host, "#agent-inquiry", recorded?.inquiry || (paste && trade ? first || "" : ""));
    pick(host, "#agent-copy", recorded?.product_text || (paste ? (example?.product_text || (trade ? second : first) || "") : ""));
    pick(host, "#agent-facts", recorded?.product_facts || (paste ? example?.product_facts || "" : ""));
    pick(host, "#agent-market", recorded?.market || "");
    pick(host, "#agent-category", recorded?.category || "");
  }

  // 打开以前的一次运行：输入放回表单，结果照那次画
  function restore(host, trace) {
    const task = trace.task || {};
    pick(host, "#agent-task", task.task || "");
    pick(host, "#agent-copy", task.product_text || "");
    pick(host, "#agent-inquiry", task.inquiry || "");
    pick(host, "#agent-question", task.question || "");
    pick(host, "#agent-facts", task.product_facts || "");
    for (const [selector, wanted] of [["#agent-market", task.market], ["#agent-category", task.category]]) {
      const select = host.querySelector(selector);
      if (select && wanted && [...select.options].some((option) => option.value === wanted)) select.value = wanted;
    }
    return task.task ? "line" : "paste";
  }

  const missingCopy = (host, scenarioId) => (scenarioId === "foreign_trade"
    ? (value(host, "#agent-inquiry") ? "" : "先贴上采购商的询盘，才知道要回什么。")
    : (value(host, "#agent-copy") ? "" : "先贴一段要改的文案，才能帮你改。"));

  function keep(host, id) {
    if (!host.isConnected || !host.querySelector("#agent-task")) return;
    drafts[id] = Object.fromEntries(["#agent-task", "#agent-copy", "#agent-inquiry", "#agent-question", "#agent-facts", "#agent-market", "#agent-category"].map((selector) => [selector, host.querySelector(selector)?.value]));
    drafts[id].mode = state.mode;
    drafts[id].llm = host.querySelector("#agent-llm")?.checked;
  }

  function mount(host, ctx) {
    const id = ctx.cap.id;
    const scenarioId = SCENARIOS[id];
    const scenario = O.scenario(scenarioId) || O.scenario("ecommerce");
    const examples = scenario.examples || [];
    const demo = O.demo();
    const trade = scenarioId === "foreign_trade";
    const params = ctx.params || new URLSearchParams();
    state.mode = "line";
    host.innerHTML = `<p class="lead">${O.esc(ctx.cap.summary)}</p>
      <div class="modes" role="group" aria-label="怎么告诉它">
        <button type="button" class="mode on" data-mode="line" aria-pressed="true">说一句话</button>
        <button type="button" class="mode" data-mode="paste" aria-pressed="false">贴原文</button>
      </div>
      <div id="pane-line">
        <div class="field"><textarea id="agent-task" rows="4" aria-label="任务"></textarea>
          <div class="examples" id="agent-examples"></div></div>
      </div>
      <div id="pane-paste" hidden>
        <div class="field"><span class="label" id="agent-copy-label">${O.esc(scenario.copy_label || "文案")}</span><textarea id="agent-copy" rows="5" placeholder="贴要改的那段文案，不用整理成一句话"></textarea></div>
        <div class="field" id="agent-inquiry-field" ${trade ? "" : "hidden"}><span class="label">询盘原文</span><textarea id="agent-inquiry" rows="5" placeholder="贴采购商发来的询盘"></textarea></div>
        <div class="field"><span>商品事实<span class="help">可选，一行一条</span></span><textarea id="agent-facts" rows="2" placeholder="这一件是什么、有什么、没有什么。例如：是精华不是面膜；没有小样。写稿时关于商品本身的说法只用这里和文案"></textarea></div>
        <div class="field"><span>想弄清楚什么<span class="help">可选</span></span><input type="text" id="agent-question" placeholder="例如：日本买家关心哪些使用体验？"></div>
        <div class="examples"><button type="button" id="agent-paste-example">填入示例</button></div>
        <p class="small bad" id="paste-hint" hidden></p>
      </div>
      <details class="intake"><summary>指定市场和品类<span class="muted">（不说就自动认）</span></summary>
        <div class="row">
          <label class="field">市场<select id="agent-market"><option value="">自动认</option>${O.options((scenario.markets || []).map((row) => [row.id, row.open ? `${row.name}（没有评论库，上网现查）` : row.name]))}</select></label>
          <label class="field">${O.esc(scenario.subject_label || "品类")}<select id="agent-category"><option value="">自动认</option>${O.options((scenario.subjects || []).map((row) => [row.id, row.name]))}</select></label>
        </div>
        <label class="check"><input type="checkbox" id="agent-llm" ${O.ready("llm") ? "checked" : ""}> 用 AI 写外文稿</label>
        <p class="small muted" id="agent-llm-note">${O.ready("llm") ? "不勾的话只给中文建议。" : O.esc(O.state.registry.features.llm.hint)}</p>
      </details>
      <div class="form-actions">
        <button type="button" class="primary" id="agent-run">${O.esc(ctx.cap.verb)}</button>
        <span class="examples"><button type="button" data-quick="example">用示例跑一遍</button><button type="button" data-quick="own">换成我的内容</button></span>
      </div>`;
    const $ = (selector) => host.querySelector(selector);
    const examplesBox = $("#agent-examples");
    examplesBox.innerHTML = examples.map((example, index) => `<button type="button" data-example="${index}">换一个示例 · ${O.esc(example.label)}</button>`).join("");
    // 预填：这个场景的第一个示例；演示模式填录好的那次
    fill(host, examples[0], false, demo, scenarioId);
    if (drafts[id]) {
      for (const [selector, text] of Object.entries(drafts[id])) if (selector.startsWith("#")) pick(host, selector, text);
      $("#agent-llm").checked = drafts[id].llm;
    }
    if (demo) for (const field of host.querySelectorAll("input, textarea, select")) { field.readOnly = true; if (field.tagName === "SELECT") field.disabled = true; }

    const syncHint = () => { const hint = $("#paste-hint"); const text = missingCopy(host, scenarioId); hint.hidden = !(state.mode === "paste" && hint.classList.contains("shown") && text); hint.textContent = text || ""; };
    const setMode = (mode) => {
      state.mode = mode;
      for (const button of host.querySelectorAll(".mode")) { const on = button.dataset.mode === mode; button.classList.toggle("on", on); button.setAttribute("aria-pressed", String(on)); }
      $("#pane-line").hidden = mode !== "line";
      $("#pane-paste").hidden = mode !== "paste";
      if (mode === "paste") prefillPaste(host, scenarioId);
      syncHint();
    };
    host.querySelector(".modes").addEventListener("click", (event) => { const button = event.target.closest("[data-mode]"); if (button) setMode(button.dataset.mode); });
    examplesBox.addEventListener("click", (event) => {
      const button = event.target.closest("[data-example]");
      if (!button) return;
      setMode("line");
      fill(host, examples[+button.dataset.example], false, demo, scenarioId);
    });
    $("#agent-paste-example").addEventListener("click", () => { fill(host, examples[0], true, demo, scenarioId); syncHint(); });
    $("#pane-paste").addEventListener("input", syncHint);

    // 最近一次运行的输入：结果页上的「原样再跑一次」用它，不管表单后来改没改
    let lastBody = null;
    const foldLine = (final) => O.panel.fold(`这次说的是：${O.clip(final.task.task || final.task.product_text || final.task.inquiry || "", 70)}`, "换一个");
    const showResult = (final) => { shown[id] = final; foldLine(final); O.use("result-page")?.show(final, { rerun: () => again(lastBody) }); };
    const again = async (body) => {
      if (!body || state.busy) return;
      state.busy = true;
      try { showResult(await O.run.live(body)); }
      catch { /* 进度区已经说了没做成，以及怎么回去 */ }
      finally { state.busy = false; }
    };
    const run = async () => {
      if (state.busy) return;
      if (state.mode === "paste" && missingCopy(host, scenarioId)) {
        $("#paste-hint").classList.add("shown");
        syncHint();
        (trade ? $("#agent-inquiry") : $("#agent-copy")).focus();
        return;
      }
      const paste = state.mode === "paste";
      const body = { task: $("#agent-task").value, scenario: scenarioId, market: $("#agent-market").value || null, category: $("#agent-category").value || null,
        product_text: paste ? value(host, "#agent-copy") : null, product_facts: value(host, "#agent-facts"), question: paste ? value(host, "#agent-question") : null,
        inquiry: paste ? value(host, "#agent-inquiry") : null, use_llm: $("#agent-llm").checked };
      if (!body.task.trim() && !body.product_text && !body.inquiry && !body.question) { // nothing said at all
        $("#paste-hint").classList.add("shown");
        syncHint();
        (paste ? $("#agent-copy") : $("#agent-task")).focus();
        return;
      }
      keep(host, id);
      lastBody = { ...body };
      await again(lastBody);
    };
    $("#agent-run").addEventListener("click", () => run());
    host.querySelector('[data-quick="example"]').addEventListener("click", () => { setMode("line"); fill(host, examples[0], false, demo, scenarioId); run(); });
    host.querySelector('[data-quick="own"]').addEventListener("click", () => {
      if (demo) { fill(host, examples[0], false, demo, scenarioId); setMode("paste"); return; }
      const task = $("#agent-task");
      const example = examples.find((item) => item.task === task.value);
      if (example) {
        task.value = "";
        if ($("#agent-copy").value === example.product_text) $("#agent-copy").value = "";
        if ($("#agent-facts").value === example.product_facts) $("#agent-facts").value = "";
      }
      setMode("paste");
      $("#agent-copy").focus();
    });
    $("#agent-task").addEventListener("keydown", (event) => { if ((event.ctrlKey || event.metaKey) && event.key === "Enter") { event.preventDefault(); run(); } });
    host.addEventListener("input", () => keep(host, id));

    // 深链：?replay=编号 打开以前的一次运行；?run=1 用预填的示例直接跑
    const replay = params.get("replay");
    if (replay && /^[0-9A-Za-z-]+$/.test(replay)) {
      O.run.open(replay).then((final) => {
        if (!host.isConnected) return;
        if ((final.task.scenario || scenarioId) !== scenarioId) { O.go(pageOfScenario(final.task.scenario), { replay }, { replace: true }); return; }
        setMode(restore(host, final.trace));
        const task = final.task;
        lastBody = { task: task.task || "", scenario: scenarioId, market: task.market || null, category: task.category || null, product_text: task.product_text || null,
          product_facts: task.product_facts || null, question: task.question || null, inquiry: task.inquiry || null, use_llm: O.ready("llm") };
        showResult(final);
      }).catch((error) => O.result.failed(error));
    } else if (params.get("run") === "1" && !demo && !state.auto && $("#agent-task").value.trim()) {
      state.auto = true;
      run();
    } else if (shown[id] && !O.panel.wasOpen(id)) {
      // 跑过一次又切走再回来：输入还开着就接着写，否则直接回到刚才的结果（表单照常画好，「换一个」时能用）
      if (shown[id].task?.scenario && shown[id].task.scenario !== scenarioId) return;
      showResult(shown[id]);
    }
  }
  const pageOfScenario = (scenarioId) => ({ ecommerce: "listing", foreign_trade: "reply", gba_life: "post" }[scenarioId] || "listing");

  // 上一步的结论带进来：卖点调研、选品调研交过来的商品、市场和方向
  const accept = async (artifact, ctx) => {
    const host = document.getElementById("cap-body");
    const p = artifact.payload || {};
    const name = p.market_name || O.marketName(p.market);
    let mode = "line";
    if (artifact.kind === "selling_point") {
      // 交来的是一个卖点就写进去；只是一个方向（没有买家评论支撑）时，只带上商品和要弄清的问题
      const point = p.point !== undefined ? p.point : artifact.label;
      const sentence = `我想把「${p.product_text || "这个商品"}」卖到${name}，${point ? `商品页先讲「${point}」。` : ""}${p.question || "哪些当地买家的反馈能帮我确认这个卖点？"}`;
      pick(host, "#agent-task", sentence);
    } else if (artifact.kind === "selection_report") {
      const direction = (p.directions || [])[0];
      pick(host, "#agent-task", `我在为${name}站准备「${p.product_text || p.subject_name || "这个商品"}」上新${direction ? `，想先讲「${direction}」` : ""}。哪些当地买家的反馈能帮我选卖点？`);
    } else if (artifact.kind === "review_focus") {
      pick(host, "#agent-task", `我在为${name}站准备${p.category_name || ""}类商品上新。当地买家的评论里，「${p.title || "有几个方面"}」被提到最多。${p.question || "哪些反馈能帮我确认卖点？"}`);
    } else if (artifact.kind === "check_result") {
      // 检查过的文案：原文放进「贴原文」，任务里写上要避开的说法
      mode = "paste";
      pick(host, "#agent-task", `把这段文案改成${name}站的商品页稿，避开这些说法：${(p.risks || []).join("、") || "功效和绝对化宣称"}。哪些当地买家的反馈能帮我确认卖点？`);
      pick(host, "#agent-copy", p.product_text || "");
    }
    pick(host, "#agent-facts", p.product_facts || host.querySelector("#agent-facts").value);
    for (const [selector, wanted] of [["#agent-market", p.market], ["#agent-category", p.category]]) {
      const select = host.querySelector(selector);
      if (select && wanted && [...select.options].some((option) => option.value === wanted)) select.value = wanted;
    }
    host.querySelector(`.mode[data-mode="${mode}"]`)?.click();  // 带着新填的任务，切到对应的方式
    const task = host.querySelector(mode === "paste" ? "#agent-copy" : "#agent-task");
    task.scrollIntoView({ block: "center" });
    task.focus();
  };

  for (const [id, scenarioId] of Object.entries(SCENARIOS)) {
    O.capability(id, { mount, leave: () => { keep(document.getElementById("cap-body"), id); }, accept });
  }
})();
