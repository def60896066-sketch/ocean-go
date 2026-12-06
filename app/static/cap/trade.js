/* 报价前调研：贴上采购商的询盘，看清报价前还要问清什么，并拿到一封英文回信草稿。
   回信的完整工作台（改稿、发布前检查、下一封信）在「回询盘」那一页，用的是同一次运行的结果。 */
(() => {
  "use strict";
  const O = window.Ocean;
  const esc = O.esc;
  const pct = O.pct;
  const src = (id, label = "看原话") => (id ? `<button type="button" class="src" data-cite="${esc(id)}">${esc(label)}</button>` : "");
  const FIELDS = ["market", "category", "inquiry", "product_text", "question"];
  const state = { values: {}, last: null, open: false, busy: false };
  let fillInto = () => {};

  const plainLetter = (draft) => [`Subject: ${O.plain(draft.subject)}`, "", O.plain(draft.greeting), "", ...(draft.body || []).map((p) => O.plain(p))].join("\n");
  const letterHtml = (draft, key) => (draft ? `<div class="paper letter" data-letter="${esc(key)}"><div class="d-field"><div class="d-label">主题</div><div class="foreign">${O.evidence.cited(draft.subject)}</div></div>
      <div class="d-field"><div class="d-label">正文</div><div class="foreign">${esc(draft.greeting)}</div>${(draft.body || []).map((p) => `<div class="foreign">${O.evidence.cited(p)}</div>`).join("")}</div></div>
      <div class="form-actions"><button type="button" class="ghost" data-copy-letter="${esc(key)}">复制英文草稿</button></div>` : "");

  function render(final) {
    const study = final.views?.research;
    if (!study || study.goal !== "qualification") return;
    state.last = final;
    const task = final.task;
    const ledger = O.run.evidence;
    const items = (rows, draw, empty) => (rows.length ? `<ul class="plain">${rows.map((row) => `<li>${draw(row)}</li>`).join("")}</ul>` : `<p class="muted">${empty}</p>`);
    const key = `ocean-go:research:${final.run_id}:qualification`;
    const offer = () => O.handoff.offer({ kind: "inquiry_brief", label: `${task.market_name} · ${O.clip(task.inquiry || task.product_text, 30)}`,
      payload: { market: task.market, market_name: task.market_name, category: task.category, category_name: task.category_name, inquiry: task.inquiry || "", product_text: task.product_text || "", question: task.question || "" } });
    O.result.show({ kicker: `${esc(task.market_name)} · ${esc(task.category_name)}`, title: study.grade ? `这封询盘：${esc(study.grade)} 级，${esc(study.grade_label)}` : "这封询盘的调研结果",
      verdict: `<p>${esc(study.question)}</p><p class="small muted">${esc(study.grade_reason || "")} 级别是按这封询盘说清楚了多少来定的。</p>`,
      primary: { label: "去写回信", onClick: () => { offer(); O.go("reply", { replay: final.run_id }); } },
      sections: [
        study.reply ? { title: "英文回信草稿", html: `${letterHtml(study.reply, "reply")}<p class="small muted">认证、报价、交期和付款条件，要你们团队自己确认。</p>` } : null,
        { title: "报价前先向买家确认", html: items(study.clarifications || [], (row) => `<b>${esc(row.label)}</b><p class="foreign">${esc(row.ask_en)}</p>`, "这封询盘把该说的都说了。剩下的事还是要人核对。") },
        { title: "这封询盘说了什么、现有草稿答没答", fold: true, html: `<p class="small muted">询盘里认出来的要求：</p>${items(study.requirements || [], (row) => `<b>${esc(row.label)}</b> ${esc(row.value)} ${src(row.id, "看询盘原句")}`, "这封询盘里没有认出明确的数量、贸易条款或认证要求。")}
            <p class="small muted sub">现有草稿对上了哪些：</p>${items(study.requested || [], (row) => `<b>${esc(row.label)}</b> <span class="tag ${row.covered ? "ok" : "warn"}">${row.covered ? "草稿提到了" : "草稿没提到"}</span><p>${esc(row.next)}</p>${row.evidence_id && ledger[row.evidence_id] ? src(row.evidence_id) : ""}`, "没有能归类的询盘要点。")}` },
        { title: "这个市场的买家和国内卖家各在意什么", fold: true, html: `${study.context.length ? `<p>${esc(study.target_source || "海外搜索")} ${O.num(study.target_rows)} 条，${esc(study.domestic_source || "国内讨论")} ${O.num(study.domestic_rows)} 条。${esc(study.basis || "")}，用来补充沟通线索。</p>` : ""}${items(study.context, (row) => `<b>${esc(row.label)}</b> ${esc(task.market_name)} ${pct(row.target)} · 国内 ${pct(row.domestic)} ${row.evidence_id && ledger[row.evidence_id] ? src(row.evidence_id, "看两边的原话") : ""}`, "这次没有可引用的海外与国内对照，仍可按询盘原文准备回复。")}` },
        study.followup ? { title: "没回音时的跟进信", fold: true, html: letterHtml(study.followup, "followup") } : null,
        { title: "记录接单进展", fold: true, html: "", mount: (node) => progressForm(node, final, task) },
        { title: "接着问", note: "换一个市场、问句依据都行", fold: true, html: "", mount: (node) => O.use("ask")?.mount(node.querySelector(".more-body"), final, { rerunTo: rerun }) },
      ].filter(Boolean),
      next: [{ label: "带着进展再调研一轮", onClick: nextRound }, { label: "换一封询盘", onClick: () => prefill({}) }] });
    O.result.host().querySelectorAll("[data-copy-letter]").forEach((button) => button.addEventListener("click", (event) => O.copy(plainLetter(study[button.dataset.copyLetter]), event.currentTarget)));
    O.debug.add("文字版报告", (final.report?.sections || []).map((section) => `<h4>${esc(section.title)}</h4>${(section.paragraphs || []).map((p) => `<p>${O.evidence.withIds(p.text)}</p>`).join("")}`).join(""));
  }
  const rerun = (again) => { const page = O.run.pageOf(again.task, again.views); if (page === "trade-research") render(again); else O.go(page, { replay: again.run_id }, { replace: true }); };

  // 接单到哪一步了：记在这个浏览器里；下一轮调研会把进展带上
  function progressForm(node, final, task) {
    const key = `ocean-go:research:${final.run_id}:qualification`;
    let saved = null;
    try { saved = JSON.parse(localStorage.getItem(key)); } catch { /* nothing saved */ }
    const root = node.querySelector(".more-body");
    root.innerHTML = `<form class="feedback">
        <div class="row">
          <label class="field">现在到哪一步<select name="outcome">${O.options([["pending", "等对方回复"], ["clarifying", "在确认规格"], ["quoted", "已经报价"], ["sample", "进入样品阶段"], ["closed", "已经结束"]], saved?.outcome)}</select></label>
        </div>
        <label class="field">结果和还要确认的事<textarea name="note" rows="2" maxlength="1200" placeholder="例如：确认了容量，预计交货日还没回">${esc(saved?.note || "")}</textarea></label>
        <div class="form-actions"><button type="button" class="link" data-example>填入示例</button><button type="submit" class="btn ghost strong">保存进展</button><span role="status">记录存在这个浏览器里。</span></div></form>`;
    const form = root.querySelector("form");
    const status = form.querySelector('[role="status"]');
    form.querySelector("[data-example]").addEventListener("click", () => {
      form.elements.outcome.value = "clarifying";
      form.elements.note.value = "示例：采购方确认需要 5 L 样品和欧规插头，已请工厂核实认证适用型号、样品交期和报价有效期。";
      status.textContent = "填的是示例，保存后能带着它再调研一轮。";
    });
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      saved = { outcome: form.elements.outcome.value, note: form.elements.note.value.trim() };
      try { localStorage.setItem(key, JSON.stringify(saved)); status.textContent = "存好了。"; }
      catch { status.textContent = "这个浏览器存不住，本页里还能用这条记录。"; }
    });
  }
  function nextRound() {
    const task = state.last?.task || {};
    let note = "";
    try { note = JSON.parse(localStorage.getItem(`ocean-go:research:${state.last.run_id}:qualification`))?.note || ""; } catch { /* nothing saved */ }
    prefill({ market: task.market, category: task.category, inquiry: task.inquiry || "", product_text: task.product_text || "",
      question: `根据这封询盘和最新的跟进，报价前还有哪些条件要确认？${note ? `进展记录：${note}` : ""}`.slice(0, 300) });
    document.querySelector('#cap-body [name="question"]')?.focus();
  }
  function prefill(values) {
    O.panel.unfold();
    O.result.hide();
    fillInto(values);
  }

  /* ---------- 输入 ---------- */
  function mount(host, ctx) {
    const params = ctx.params || new URLSearchParams();
    const scenario = O.scenario("foreign_trade");
    if (!scenario) { host.innerHTML = O.ui.empty("这个能力要的「外贸接单」场景包没有加载到"); return; }
    const demo = O.demo();
    const $ = (selector) => host.querySelector(selector);
    const field = (name) => host.querySelector(`[name="${name}"]`);
    host.innerHTML = `<p class="lead">${esc(ctx.cap.summary)}</p>
      <div class="row">
        <label class="field">采购商市场<select name="market">${O.options((scenario.markets || []).map((row) => [row.id, row.open ? `${row.name}（现查）` : row.name]), "DE")}</select></label>
        <label class="field">产品线<select name="category">${O.options((scenario.subjects || []).map((row) => [row.id, row.name]), "appliance")}</select></label>
      </div>
      <label class="field">采购商的询盘<textarea name="inquiry" maxlength="4000" rows="3" placeholder="把对方发来的邮件原样贴进来"></textarea></label>
      <label class="field">现有的回复草稿<span class="help">可以留空</span><textarea name="product_text" maxlength="2000" rows="2"></textarea></label>
      <label class="field">想弄清楚什么<textarea name="question" maxlength="300" rows="2"></textarea></label>
      <div class="form-actions"><button type="submit" class="primary" id="trade-run" ${demo ? "disabled" : ""}>${esc(ctx.cap.verb)}</button><span id="trade-progress" role="status">${demo ? "正在读取德国询盘的示例…" : ""}</span></div>
      <div class="examples"><button type="button" id="trade-example">填入示例</button></div>`;
    const run = $("#trade-run");
    const progress = $("#trade-progress");
    const fill = (values) => { for (const name of FIELDS) { const input = field(name); if (input && values[name] !== undefined) input.value = values[name] ?? ""; } };
    fillInto = fill;
    host.addEventListener("input", () => { for (const name of FIELDS) state.values[name] = field(name).value; });
    if (demo) for (const element of host.querySelectorAll("select, textarea")) { element.readOnly = true; if (element.tagName === "SELECT") element.disabled = true; }
    const defaultInquiry = (scenario.examples[0]?.task || "").match(/「([^」]+)」/g) || [];
    const go = async () => {
      if (state.busy) return;
      const inputs = Object.fromEntries(FIELDS.map((name) => [name, field(name).value.trim()]));
      if (!inputs.inquiry || !inputs.question) { progress.textContent = "先贴上询盘，再写一句想弄清楚什么。"; return; }
      state.values = { ...inputs };
      state.busy = true;
      try {
        const final = await O.run.live({ ...inputs, scenario: "foreign_trade", research_goal: "qualification", task: inputs.question });
        progress.textContent = "";
        O.panel.fold(`分析的是：${O.clip(inputs.inquiry, 70)}`, "换一封");
        render(final);
      } catch (error) { progress.textContent = O.say(error); }
      finally { state.busy = false; }
    };
    run.addEventListener("click", go);
    $("#trade-example").addEventListener("click", async () => {
      if (state.busy) return;
      try {
        fill(demo ? await window.researchDemo("trade") : { market: "DE", category: "appliance", inquiry: defaultInquiry[0]?.slice(1, -1), product_text: defaultInquiry[1]?.slice(1, -1), question: "报价前我需要向德国采购商和工厂确认什么？" });
        progress.textContent = "示例填好了，可以分析。";
      } catch { progress.textContent = "这个示例暂时读不出来，请刷新再试。"; }
    });
    // 点名要打开另一次运行的除外（线上演示里，「历史记录」就是这样打开录好的询盘）
    const replay = params.get("replay");
    if (replay && /^[0-9A-Za-z-]+$/.test(replay)) {
      O.run.open(replay).then((final) => {
        if (!host.isConnected) return;
        const task = final.task;
        fill({ market: task.market, category: task.category, inquiry: task.inquiry || "", product_text: task.product_text || "", question: task.question || "" });
        run.disabled = false;
        O.panel.fold(`分析的是：${O.clip(task.inquiry || task.question, 70)}`, "换一封");
        render(final);
      }).catch((error) => O.result.failed(error));
      return;
    }
    if (demo) {
      window.researchDemo("trade").then((value) => { fill(value); run.disabled = false; progress.textContent = "示例填好了，点「分析这封询盘」就能看。"; })
        .catch(() => { progress.textContent = "示例暂时读不出来，请刷新再试。"; });
      return;
    }
    if (state.values.inquiry) fill(state.values);
    // 跑过一次又切走再回来：输入还开着就接着写，否则直接回到刚才的结果（表单照常画好，「换一封」时能用）
    if (state.last && !O.panel.wasOpen("trade-research")) { O.panel.fold(`分析的是：${O.clip(state.last.task.inquiry || state.last.task.question, 70)}`, "换一封"); render(state.last); }
  }
  const accept = async (artifact) => {
    const p = artifact.payload || {};
    fillInto({ market: p.market, category: p.category, inquiry: p.inquiry || "", product_text: p.product_text || "", question: p.question || "报价前我需要向采购商和工厂确认什么？" });
    document.querySelector('#cap-body [name="question"]')?.focus();
  };

  O.capability("trade-research", { mount, accept });
})();
