/* 写稿的结果页：人真正来拿的东西——写好的稿子、发布前检查、为什么这么写、接下来做什么。
   只读一次运行的结果，不重新跑：改稿走 /api/copy/revise，检查走 /api/preflight，下一封信走 /api/copy/followup。 */
(() => {
  "use strict";
  const O = window.Ocean;
  const esc = O.esc;
  const clean = O.plain;
  const ARTIFACT = { ecommerce: "listing", foreign_trade: "reply", gba_life: "post" };
  const FIELDS = {
    listing: [["title", "标题", "text"], ["bullets", "要点", "list"], ["description", "描述", "text"], ["hashtags", "标签", "tags"]],
    reply: [["subject", "主题", "text"], ["greeting", "称呼", "text"], ["body", "正文", "list"]],
    post: [["title", "标题", "text"], ["bullets", "要点", "list"], ["body", "正文", "text"], ["hashtags", "标签", "tags"]],
  };
  const LABELS = { listing: "商品页稿", reply: "询盘回信", post: "推广帖" };
  const STATUS = { pass: ["通过", "ok"], warn: ["留意", "warn"], fail: ["要处理", "bad"], na: ["不适用", ""] };
  const ROW_STATE = { kept: ["稿子里还在", "bad"], removed: ["稿子里已去掉", "ok"], new: ["写稿时带进来的", "bad"], open: ["没找到", "bad"], answered: ["问到了", "ok"],
    extra: ["原文没有", "warn"], problem: ["", "bad"], check: ["请核对", "warn"], note: ["提示", "warn"], suggest: ["建议", "warn"], cited: ["", "ok"], uncited: ["没有出处", "warn"],
    asked: ["问到了", "ok"], unasked: ["没问到", "warn"], cliche: ["套话", "warn"], subject: ["主题太空", "warn"], contact: ["导流", "warn"] };
  const CHINESE = new Set(["zh", "yue"]);
  const pct = (value) => (value === null || value === undefined ? "–" : `${(value * 100).toFixed(1)}%`);
  const clone = (value) => JSON.parse(JSON.stringify(value));

  let S = null;   // 这一次结果的状态
  let host = null;
  let timer = 0;
  let ticket = 0;
  let glossTicket = 0;
  const $ = (selector) => host.querySelector(selector);
  const $$ = (selector) => [...host.querySelectorAll(selector)];
  const version = () => S.versions[S.index];
  const kind = () => S.checklist?.artifact || ARTIFACT[S.ev.task.scenario] || "listing";
  const known = () => (S.ev.evidence || []).map((item) => item.id);
  const needsGloss = () => { const language = S.checklist?.language; return !!language && !CHINESE.has(language) && O.ready("llm"); };
  const shortName = (value) => String(value || "").split(/[，,。；;\n]/)[0].slice(0, 30);

  async function api(path, body) { return O.api(path, { body }); }

  /* ---------- 稿子的每一句：外文在上，中文意思在下 ---------- */
  const glossOf = (v) => (v?.gloss?.units && v.glossKey === JSON.stringify(v.draft) ? v.gloss : null);
  const provenance = (unit) => (unit.orig?.length ? `<span class="orig">改自原文第 ${unit.orig.join("、")} 句</span>` : S.ev.task.product_text ? '<span class="orig">新增</span>' : "");
  const unitHtml = (unit) => `<div class="unit"><div class="foreign">${bodyText(unit.text)}</div>${unit.zh && unit.ok ? `<div class="zh">${esc(unit.zh)}${provenance(unit)}</div>` : unit.problem ? `<div class="zh bad">这句的中文意思没核对上：${esc(unit.problem)}</div>` : ""}</div>`;
  // 正文里的出处编号默认不显示；打开「显示出处」才出来，能点开看
  const bodyText = (text) => (S.showCites ? O.evidence.withIds(text) : esc(clean(text)));
  const renderPairs = (pairs) => (pairs || []).filter((pair) => pair.to).map((pair) => `<div class="unit ${esc(pair.mark)}"><div class="foreign">${esc(pair.to)}<i class="seg-mark">${pair.mark === "kept" ? "沿用原文" : "模型补充，请核对"}</i></div>
    <div class="zh">${pair.from ? `原文：${esc(pair.from)}` : "没有说明它来自原文的哪一句"}</div></div>`).join("");
  function piece(text, key, index) {
    const v = version();
    let body;
    if (v.alignment) {  // 只做了语言本地化的稿子：每句旁边是它改自原文的那一句
      const pairs = v.alignment[key] || [];
      body = Array.isArray(v.draft[key]) ? renderPairs([pairs[index]]) : renderPairs(pairs);
    } else {
      const gloss = S.showGloss ? glossOf(v) : null;
      const units = gloss ? (gloss.units || []).filter((unit) => unit.field === key && unit.index === index) : [];
      body = units.length ? units.map(unitHtml).join("") : `<div class="unit"><div class="foreign">${bodyText(text)}</div></div>`;
    }
    const ids = O.citeIds(text);
    const excluded = ids.length && ids.every((id) => S.exclude.has(id));
    const drop = S.reviseOpen && ids.length && !v.unsupported ? `<button type="button" class="piece-x${excluded ? " on" : ""}" data-exclude="${esc(ids.join(","))}">${excluded ? "已标不适用" : "这条不适用"}</button>` : "";
    return `<div class="piece${excluded ? " excluded" : ""}">${body}${drop}</div>`;
  }
  function field([key, label, type]) {
    const draft = version().draft;
    const value = draft[key];
    if (value === undefined || value === null || value === "" || (Array.isArray(value) && !value.length)) return "";
    const title = key === "title" || key === "subject" ? " is-title" : "";
    if (S.editing) {
      if (type === "list") return `<div class="d-field${title}" data-field="${key}"><div class="d-label">${label}</div>${value.map((item, index) => `<textarea class="edit" data-edit="${key}.${index}" rows="2">${esc(item)}</textarea>`).join("")}</div>`;
      if (type === "tags") return `<div class="d-field${title}" data-field="${key}"><div class="d-label">${label}</div><input class="edit" data-edit="${key}" value="${esc(value.join(" "))}"></div>`;
      return `<div class="d-field${title}" data-field="${key}"><div class="d-label">${label}</div><textarea class="edit" data-edit="${key}" rows="${key === "description" || key === "body" ? 5 : 2}">${esc(value)}</textarea></div>`;
    }
    if (type === "list") return `<div class="d-field${title}" data-field="${key}"><div class="d-label">${label}</div>${value.map((item, index) => piece(item, key, index)).join("")}</div>`;
    if (type === "tags") return `<div class="d-field${title}" data-field="${key}"><div class="d-label">${label}</div><div class="tags">${value.map((tag) => `<span class="tag">#${esc(String(tag).replace(/^#/, ""))}</span>`).join("")}</div></div>`;
    return `<div class="d-field${title}" data-field="${key}"><div class="d-label">${label}</div>${piece(value, key, 0)}</div>`;
  }
  function plainText(draft) {  // 复制和导出拿到的：不带出处编号
    const out = [];
    const title = clean(draft.title || draft.subject);
    if (title) out.push(kind() === "reply" ? `Subject: ${title}` : title);
    if (draft.greeting) out.push("", clean(draft.greeting));
    for (const item of draft.bullets || []) out.push("", `・${clean(item)}`);
    for (const item of (Array.isArray(draft.body) ? draft.body : draft.body ? [draft.body] : [])) out.push("", clean(item));
    if (draft.description) out.push("", clean(draft.description));
    const tags = (draft.hashtags || []).map((tag) => "#" + String(tag).replace(/^#/, ""));
    if (tags.length) out.push("", tags.join(" "));
    return out.join("\n").trim();
  }

  /* ---------- 没有外文稿时：中文的策略，和一句为什么 ---------- */
  function noDraftReason() {
    const validation = S.content?.validation || {};
    if (!S.content?.llm?.configured) {
      return O.ready("llm")
        ? { text: "这次没有用 AI 写稿，所以只给了中文建议。点「原样再跑一次」前，在输入里勾上「用 AI 写外文稿」。", localize: true }
        : { text: O.state.registry.features.llm.hint, localize: false };
    }
    if (validation.skipped) return { text: validation.skipped, localize: true };
    if (validation.problems?.length) return { text: "AI 写的稿子没有通过核对，没有采用。下面是它依据的建议：", localize: true };
    return { text: "这次没有写出外文稿。下面是依据买家反馈给的建议。", localize: true };
  }
  function brief(template) {  // 中文策略：先讲什么、补什么、收什么、要回应什么。每条后面能点回依据
    const ledger = O.run.evidence;
    const src = (ids) => { const found = (ids || []).filter((id) => ledger[id]); return found.length ? ` <button type="button" class="src" data-cite="${esc(found.join(","))}">依据</button>` : ""; };
    const row = (item, prefix) => {
      if (prefix) {
        const id = `${prefix}-${item.rule_id}`;
        return `<li><b>${esc(item.title || "")}</b>${item.match ? `：「${esc(item.match)}」` : ""}${ledger[id] ? ` <button type="button" class="src" data-cite="${esc(id)}">依据</button>` : ""}<div class="small muted">${esc(item.note || "")}</div></li>`;
      }
      if (item.norm !== undefined) return `<li><b>${esc(item.topic_zh || "")}</b>：${esc(item.norm)}${src([item.norm_id])}</li>`;
      return `<li><b>${esc(item.label_zh || item.label || "")}</b>${item.value ? ` ${esc(item.value)}` : ""}${item.rows ? `（${O.num(item.rows)} 条评论）` : ""}${src(item.evidence)}<div class="small muted">${esc(item.note || "")}</div></li>`;
    };
    const block = (title, items, prefix) => (items?.length ? `<div class="brief-group"><h4>${title}</h4><ul>${items.map((item) => row(item, prefix)).join("")}</ul></div>` : "");
    return `<div class="brief">${block("先讲", template.lead_with)}${block("补上", template.add_points)}${block("收起", template.de_emphasize)}${block("要回应的顾虑", template.address_pain_points)}
      ${block("必须回应", template.must_answer)}${block("必须写进回复的要素", template.open_requirements)}${block("要回避的说法", template.avoid, "RULE")}${block("用语提示", template.wording_notes, "NOTE")}${block("当地的表达习惯", template.culture_notes)}</div>`;
  }

  function glossState(v) {
    if (!needsGloss() || !v?.draft || v.alignment) return "";
    const gloss = v.gloss;
    if (v.glossPending || !gloss) return '<p class="small muted">每句下面的中文意思正在翻译…</p>';
    if (gloss.ok === false && gloss.error) return `<p class="small muted">中文意思这次没有翻译出来：${esc(O.say(new Error(gloss.error)))}</p>`;
    const failed = (gloss.units || []).filter((unit) => !unit.ok).length;
    return S.showGloss && failed ? `<p class="small muted">有 ${failed} 句的中文意思没核对上，已经标出来。发布用外文。</p>` : "";
  }
  async function fetchGloss(draft, sourceText) {
    const task = S.ev.task;
    return api("/api/copy/gloss", { scenario: task.scenario, market: task.market, draft, source_text: sourceText || null });
  }
  async function regloss() {
    const v = version();
    if (!v?.draft || !needsGloss() || v.alignment) return;
    v.gloss = null; v.glossKey = ""; v.glossPending = true;
    if (!S.editing) renderDeliverable();
    const mine = ++glossTicket;
    try { const gloss = await fetchGloss(v.draft, S.ev.task.product_text); if (mine !== glossTicket) return; v.gloss = gloss; v.glossKey = JSON.stringify(v.draft); }
    catch (error) { if (mine !== glossTicket) return; v.gloss = { ok: false, error: error.message }; v.glossKey = JSON.stringify(v.draft); }
    v.glossPending = false;
    if (!S.editing && mine === glossTicket) renderDeliverable();
  }

  /* ---------- 稿子 ---------- */
  function limitsHtml() {
    const item = S.checklist?.items?.find((entry) => entry.id === "limits");
    return item?.rows?.length ? `<p class="limits">${item.rows.map((row) => `<span class="${row.fits ? "" : "over"}"><b>${esc(row.name)}</b> ${esc(row.notes.join("，").replace(/ 字符$/g, ""))}</span>`).join("")}</p>` : "";
  }
  function renderDeliverable() {
    const box = $("#r-deliv");
    if (!box) return;
    const c = S.content;
    const v = version();
    const draft = v?.draft;
    if (!c) { box.innerHTML = ""; return; }
    const versions = S.versions.length > 1 ? `<span class="versions">${S.versions.map((item, index) => `<button type="button" class="ver${index === S.index ? " on" : ""}" data-version="${index}">${esc(item.label)}</button>`).join("")}</span>` : "";
    if (!draft) {
      const reason = noDraftReason();
      box.innerHTML = `<div class="brief-wrap"><h3>先这么写</h3>${c.template ? brief(c.template) : '<p class="muted">这次没有给文案，所以没有建议。</p>'}
        ${reason.localize && O.ready("llm") && S.ev.task.product_text ? `<div class="localize"><p>也可以只把原文翻成当地语言、换成当地说法，不补卖点。每句旁边标出它来自原文的哪一句。</p><button type="button" class="ghost" id="copy-localize">只做翻译和本地化</button></div>` : ""}</div>
        ${S.ev.task.product_text ? `<details class="more source"><summary>对照我的原文案</summary><div class="more-body"><p>${esc(S.ev.task.product_text)}</p></div></details>` : ""}`;
      $("#copy-localize")?.addEventListener("click", localize);
      return;
    }
    const status = v.origin === "localize"
      ? '<span class="tag warn">只做了翻译和本地化</span><span class="small muted">没有买家一侧的依据。每一句都能对回原文；对不上的已经标出来，请核对。</span>'
      : `${c.mode === "research" && v.origin === "agent" ? '<span class="tag warn">核对稿，请你自己确认</span>' : '<span class="tag ok">已核对</span>'}${v.dirty ? '<span class="small muted">你改过</span>' : ""}${v.origin === "revise" ? '<span class="small muted">按你的意见重写过</span>' : ""}`;
    const asked = Array.isArray(draft.to_confirm) && draft.to_confirm.length && !v.unsupported
      ? `<div class="note warn"><b>这几件事要你补一句：</b>${draft.to_confirm.map((item) => `<span class="tag warn">${esc(item)}</span>`).join(" ")}<p class="small">当地的买家在意这些，但原文没说这件商品怎么样，稿子就没有替你编。填进「商品事实」再重写，就能写进去。</p>
          <p><button type="button" class="link" id="copy-confirm">补上这几句并重写</button></p></div>` : "";
    const honesty = v.origin === "agent" && c.validation?.honesty?.length ? `<div class="note warn"><b>请你核对：</b>${c.validation.honesty.map(esc).join("；")}</div>` : "";
    const wording = (c.wording || []).filter((item) => JSON.stringify(draft).includes(item.term));
    const suggestions = wording.length ? `<p class="wording small"><span class="muted">换个说法：</span>${wording.map((item) => `<button type="button" class="link" data-term="${esc(item.term)}" data-suggest="${esc(item.suggest)}">「${esc(item.term)}」→ ${esc(item.suggest)}</button>`).join("")}</p>` : "";
    box.innerHTML = `<div class="deliv-tools">${versions}
        <button type="button" class="link" id="copy-edit">${S.editing ? "改好了" : "改一改"}</button>
        <button type="button" class="link${S.reviseOpen ? " on" : ""}" id="copy-revise">按意见重写</button>
        ${needsGloss() ? `<button type="button" class="link" id="gloss-toggle">${S.showGloss ? "收起中文意思" : "看中文意思"}</button>` : ""}
        <button type="button" class="link${S.showCites ? " on" : ""}" id="cite-toggle">${S.showCites ? "收起出处" : "看出处"}</button>
      </div>
      <div class="deliv-status">${status}${glossState(v)}</div>
      <div class="paper deliv${S.showCites ? "" : " hide-cites"}">${limitsHtml()}${FIELDS[kind()].map(field).join("")}</div>
      ${asked}${honesty}${suggestions}
      ${S.ev.task.product_text ? `<details class="more source"><summary>对照我的原文案</summary><div class="more-body"><p>${esc(S.ev.task.product_text)}</p></div></details>` : ""}
      <div class="revise" id="revise-box" ${S.reviseOpen ? "" : "hidden"}>
        <div class="row">
          <label class="field">想怎么改<textarea id="revise-instruction" rows="2" placeholder="例如：把香味放到第一条；语气再正式一点">${esc(S.instruction)}</textarea></label>
          <label class="field">商品事实<span class="help">这一件是什么、有什么、没有什么</span><textarea id="revise-facts" rows="2" placeholder="例如：是头戴式耳机，没有卡片夹层；续航 30 小时">${esc(S.facts)}</textarea></label>
        </div>
        <p class="small muted" id="revise-excluded">${S.exclude.size ? `重写时不再用：${[...S.exclude].length} 条标了不适用的依据` : "哪条要点不适合你的商品，点要点旁的「这条不适用」，重写时就不参考它"}</p>
        <div class="form-actions"><button type="button" class="link" id="revise-example">填入示例意见</button>
          <button type="button" class="primary" id="revise-go" ${draft && c.evidence && Object.keys(c.evidence).length ? "" : "disabled"} title="${draft && c.evidence && Object.keys(c.evidence).length ? "" : "这次运行没有可引用的依据，按意见重写没有东西可参考"}">按意见重写</button></div>
        <div id="revise-result">${S.notice}</div>
      </div>`;
    wireDeliverable();
  }
  function wireDeliverable() {
    $("#copy-edit")?.addEventListener("click", () => { S.editing = !S.editing; if (!S.editing) S.reviseOpen = false; renderDeliverable(); schedule(); });
    $("#copy-revise")?.addEventListener("click", () => { S.reviseOpen = !S.reviseOpen; S.notice = ""; renderDeliverable(); });
    $("#cite-toggle")?.addEventListener("click", () => { S.showCites = !S.showCites; renderDeliverable(); });
    $("#gloss-toggle")?.addEventListener("click", () => { S.showGloss = !S.showGloss; renderDeliverable(); });
    $("#copy-confirm")?.addEventListener("click", () => {  // 把要补的方面列成一行一条，等运营填
      const asked = (version().draft.to_confirm || []).filter((item) => !S.facts.includes(item));
      S.facts = [S.facts.trim(), ...asked.map((item) => `${item}：`)].filter(Boolean).join("\n");
      if (!S.instruction.trim()) S.instruction = "把我补的商品事实写进稿子";
      S.reviseOpen = true; S.notice = ""; renderDeliverable();
      $("#revise-facts")?.focus();
    });
    $$(".ver").forEach((button) => button.addEventListener("click", () => { S.index = +button.dataset.version; S.editing = false; S.reviseOpen = false; S.notice = ""; S.exclude = new Set(version().exclude || []); S.letter = null; renderDeliverable(); schedule(); }));
    $$("[data-exclude]").forEach((button) => button.addEventListener("click", () => {
      const ids = button.dataset.exclude.split(",");
      const drop = ids.every((id) => S.exclude.has(id));
      ids.forEach((id) => (drop ? S.exclude.delete(id) : S.exclude.add(id)));
      renderDeliverable();
    }));
    $$("[data-edit]").forEach((input) => input.addEventListener("input", () => {
      const [key, index] = input.dataset.edit.split(".");
      const draft = version().draft;
      if (index === undefined) draft[key] = input.tagName === "INPUT" ? input.value.split(/\s+/).filter(Boolean).map((tag) => tag.replace(/^#/, "")) : input.value;
      else draft[key][+index] = input.value;
      version().dirty = true;
      schedule();
    }));
    const instruction = $("#revise-instruction"), facts = $("#revise-facts");
    instruction?.addEventListener("input", () => { S.instruction = instruction.value; });
    facts?.addEventListener("input", () => { S.facts = facts.value; });
    $("#revise-example")?.addEventListener("click", () => {
      const examples = {
        ecommerce: "把最贴合当地买家关切的卖点放到第一条，保留已核实的规格，去掉无法核实的功效承诺。",
        foreign_trade: "改成清晰简短的回信，报价、交期和认证这些还没核实的事写成待确认项。",
        gba_life: "把价格和适用条件写在开头，语气自然，删掉没核实过的承诺。",
      };
      instruction.value = S.instruction = examples[S.ev.task.scenario] || examples.ecommerce;
      facts.value = S.facts = S.ev.task.product_facts || S.facts || "";
      instruction.focus();
    });
    $("#revise-go")?.addEventListener("click", revise);
    $$("[data-suggest]").forEach((button) => button.addEventListener("click", () => apply(button.dataset.term, String(button.dataset.suggest).split(/[、（]/)[0].trim())));
  }
  function apply(find, replace) {
    if (!find) return;
    const draft = version().draft;
    for (const [key, , type] of FIELDS[kind()]) {
      if (type === "tags") continue;
      if (type === "list") draft[key] = (draft[key] || []).map((item) => item.split(find).join(replace));
      else if (typeof draft[key] === "string") draft[key] = draft[key].split(find).join(replace);
    }
    version().dirty = true;
    renderDeliverable();
    schedule();
  }
  async function revise() {
    const button = $("#revise-go");
    const task = S.ev.task;
    if (!S.instruction.trim() && !S.facts.trim() && !S.exclude.size) { S.notice = O.ui.note("写一句想怎么改，或者填一条商品事实，或者把一条要点标成不适用。", "warn"); $("#revise-result").innerHTML = S.notice; return; }
    button.disabled = true;
    S.notice = O.ui.loading("正在按你的意见改写…");
    $("#revise-result").innerHTML = S.notice;
    try {
      const reply = await api("/api/copy/revise", { scenario: task.scenario, market: task.market, category: task.category, product_text: task.product_text || "", draft: version().draft,
        instruction: S.instruction, facts: S.facts, exclude: [...S.exclude], inquiry: task.inquiry || null });
      if (!reply.ok || !reply.draft) S.notice = O.ui.note(`${esc(reply.error || "这一版没有通过核对，稿子没有动：")}${esc((reply.validation?.problems || []).join("；"))}`, "warn");
      else {
        S.versions.push({ draft: reply.draft, label: `第 ${S.versions.length + 1} 版`, origin: "revise", validation: reply.validation, exclude: [...S.exclude] });
        S.index = S.versions.length - 1;
        S.notice = O.ui.note("改好了，核对通过。", "ok");
        schedule();
      }
    } catch (error) { S.notice = O.ui.fail(error); }
    renderDeliverable();
    if ($("#revise-go")) $("#revise-go").disabled = false;
  }
  async function localize() {
    const button = $("#copy-localize");
    if (button) { button.disabled = true; button.textContent = "正在翻译…"; }
    const task = S.ev.task;
    try {
      const reply = await api("/api/copy/localize", { scenario: task.scenario, market: task.market, category: task.category, product_text: task.product_text || "", inquiry: task.inquiry || null });
      if (!reply.ok || !reply.draft) { renderDeliverable(); $("#r-deliv").insertAdjacentHTML("beforeend", O.ui.note(`没有通过核对，稿子没有采用：${esc(reply.error || (reply.validation?.problems || []).join("；"))}`, "warn")); return; }
      S.versions.push({ draft: reply.draft, alignment: reply.alignment, added: reply.added || 0, omitted: reply.omitted || [], label: "语言本地化", origin: "localize", validation: reply.validation, unsupported: true });
      S.index = S.versions.length - 1;
      renderDeliverable();
      schedule();
    } catch (error) { renderDeliverable(); $("#r-deliv").insertAdjacentHTML("beforeend", O.ui.fail(error)); }
  }

  /* ---------- 发布前检查：跟着稿子走 ---------- */
  function schedule() { clearTimeout(timer); timer = setTimeout(() => { recheck().then(regloss); }, 600); }
  async function recheck() {
    const task = S.ev.task, v = version();
    const box = $("#r-checks");
    if (!box) return;
    box.innerHTML = `<h3>发布前检查</h3>${O.ui.loading("正在检查稿子…")}`;
    const mine = ++ticket;
    try {
      const checklist = await api("/api/preflight", { scenario: task.scenario, market: task.market, category: task.category, source_text: task.product_text || "",
        draft: v?.draft ? v.draft : null, inquiry: task.inquiry || null,
        validation: v?.origin === "agent" ? S.content.validation : (v?.validation && !v.unsupported && !v.dirty ? v.validation : null),
        known_evidence: known(), unsupported: !!v?.unsupported, facts: S.facts || task.product_facts || null });
      if (mine !== ticket) return;
      S.checklist = checklist;
      renderChecklist();
      renderVerdict();
      if (!S.editing && needsGloss() && (!v?.draft || v.glossKey !== JSON.stringify(v.draft))) renderDeliverable();  // 现在知道是什么语言了，中文意思的开关才出来
    } catch (error) {
      if (mine !== ticket) return;
      box.innerHTML = `<h3>发布前检查</h3>${O.ui.fail(error, '<button type="button" class="ghost" data-recheck>重新检查</button>')}`;
      box.querySelector("[data-recheck]")?.addEventListener("click", recheck);
      renderVerdict();
    }
  }
  function verdictHtml() {
    if (!S.checklist) return { html: S.ev.task.product_text || S.versions.length ? "正在检查稿子…" : "", tone: "" };
    const summary = S.checklist.summary || {};
    return { html: `<span class="tag ${summary.fail ? "bad" : summary.warn ? "warn" : "ok"}">发布前检查</span>${esc(summary.headline || "")}`,
      tone: summary.fail ? "has-fail" : summary.warn ? "has-warn" : "all-pass" };
  }
  function renderVerdict() {
    const node = host.querySelector(".verdict");
    if (!node) return;
    const verdict = verdictHtml();
    node.innerHTML = verdict.html;
  }
  function renderChecklist() {
    const r = S.checklist;
    const item = (entry) => {
      const [label, cls] = STATUS[entry.status] || STATUS.na;
      const rows = (entry.rows || []).map((row) => {
        const state = ROW_STATE[row.state] || [];
        if (row.name) return `<li><span class="tag ${row.fits ? "ok" : "bad"}">${row.fits ? "放得下" : "超出"}</span><b>${esc(row.name)}</b><span class="muted small">${esc(row.notes.join("，"))}</span></li>`;
        return `<li>${state[0] ? `<span class="tag ${state[1]}">${state[0]}</span>` : ""}<b>${esc(row.shown || row.text || [row.value, row.unit].filter(Boolean).join("") + (row.label ? `（${row.label}）` : ""))}</b>
          ${row.answer ? `<span class="small muted">稿子里写作「${esc(row.answer)}」</span>` : ""}${row.how ? `<span class="small muted">稿子里是「${esc(row.how)}」</span>` : ""}${row.note ? `<span class="small muted">${esc(row.note)}</span>` : ""}
          ${row.context && row.state !== "asked" ? `<div class="small muted">${esc(row.from || "原文")}：${esc(row.context)}</div>` : ""}
          ${row.cites?.length ? `<div>${row.cites.map((id) => `<button type="button" class="src" data-cite="${esc(id)}">依据</button>`).join("")}</div>` : ""}</li>`;
      }).join("");
      // 页面能替人做的改法：删掉找到的词，或者换成给定的词；其余留给人
      const usable = (fix) => fix.find && (fix.action === "remove" || (fix.action === "replace" && fix.replace));
      const fixes = (entry.fixes || []).filter(usable).map((fix) => `<div class="fix"><span>「${esc(fix.find)}」${fix.replace ? ` → <b>${esc(fix.replace)}</b>` : " → 删掉"}</span><span class="small muted">${esc(fix.note)}</span>
        <button type="button" class="ghost" data-apply="${esc(fix.find)}" data-replace="${esc(fix.replace || "")}">${fix.replace ? "替换" : "删掉"}</button></div>`).join("");
      const manual = (entry.fixes || []).filter((fix) => !usable(fix)).map((fix) => `<div class="fix"><span>${fix.find ? `「${esc(fix.find)}」` : ""}</span><span class="small muted">${esc(fix.note)}</span><span class="tag">需要你来定</span></div>`).join("");
      const details = rows ? `<details class="chk-more"><summary>明细</summary><ul class="chk-rows">${rows}</ul></details>` : "";
      const caveat = entry.caveat ? `<p class="small muted">${esc(entry.caveat)}</p>` : "";
      if (entry.status === "pass" && !fixes && !manual) return `<div class="chk pass" data-item="${esc(entry.id)}"><details class="chk-line"><summary><span class="tag ok">通过</span><b>${esc(entry.title)}</b><span class="small muted">${esc(entry.detail)}</span></summary><ul class="chk-rows">${rows}</ul>${caveat}</details></div>`;
      return `<div class="chk ${esc(entry.status)}" data-item="${esc(entry.id)}"><p class="chk-head"><span class="tag ${cls}">${label}</span><b>${esc(entry.title)}</b></p><p>${esc(entry.detail)}</p>
        ${fixes || manual ? `<div class="fixes">${fixes}${manual}</div>` : ""}${details}${caveat}</div>`;
    };
    const order = { fail: 0, warn: 1, pass: 2, na: 3 };
    const items = [...r.items].sort((a, b) => (order[a.status] ?? 9) - (order[b.status] ?? 9));
    $("#r-checks").innerHTML = `<h3>发布前检查<small>${r.target === "source" ? "还没有稿子，先查了原文" : "改稿的时候会跟着更新"}</small></h3>${items.map(item).join("")}<p class="small muted">${esc(r.caveat)}</p>`;
    $$("#r-checks [data-apply]").forEach((button) => button.addEventListener("click", () => { apply(button.dataset.apply, button.dataset.replace); O.flash(button, button.dataset.replace ? "已替换" : "已删掉"); }));
    const limits = $("#r-deliv .limits");
    if (limits) limits.outerHTML = limitsHtml();
  }

  /* ---------- 这封询盘（接单）---------- */
  function inquiryHtml() {
    const check = S.ev.views?.inquiry_gap?.check;
    if (!check || S.ev.task.scenario !== "foreign_trade") return "";
    const who = [check.name && `署名 ${esc(check.name)}`, check.company && `公司 ${esc(check.company)}`].filter(Boolean).join("，");
    const missing = (check.missing || []).slice(0, 6);
    return `<section class="block" id="r-inquiry"><h3>这封询盘</h3>
      <p><span class="tag ${check.grade === "A" ? "ok" : check.grade === "C" ? "warn" : ""}">${esc(check.grade)} 级 · ${esc(check.grade_label)}</span> <span>${esc(check.kind_label)}</span></p>
      <p class="small muted">${esc(check.kind_reason)}；${esc(check.grade_reason)}${who ? `；${who}` : ""}</p>
      ${missing.length ? `<p><b>报价前先问清：</b>${missing.map((item) => `<span class="ask">${esc(item.label)} <button type="button" class="src" data-cite="${esc(item.id)}">看询盘原句</button></span>`).join(" ")}</p><p class="small muted">回信里已经问到了。</p>` : ""}</section>`;
  }

  /* ---------- 为什么这么写：卖点怎么取舍（卖货）---------- */
  function picksHtml() {
    const m = S.ev.views?.mismatch;
    if (!m?.method) return "";
    const market = S.ev.task.market_name;
    const home = m.domestic_source?.source === "zhihu" ? "知乎" : "国内";
    const lists = [["both_care", "两边都在意", "保留，放前面"], ["only_overseas", `只有${market}在意`, "补上"], ["only_domestic", `只有${home}在意`, "收起来"]];
    if (!lists.some(([key]) => (m[key] || []).length)) return "";
    const ledger = O.run.evidence;
    const row = (entry) => `<li><b>${esc(entry.label_zh)}</b><span class="small muted">${esc(market)} ${pct(entry.overseas_share)} · ${esc(home)} ${pct(entry.domestic_share)}</span>${entry.cell_id && ledger[entry.cell_id] ? `<button type="button" class="src" data-cite="${esc(entry.cell_id)}">看两边原话</button>` : ""}</li>`;
    return `<details class="more" id="r-picks"><summary>为什么这么写：卖点怎么取舍<small class="muted">数字是两边有多少评论提到这一点</small></summary>
      <div class="more-body cols">${lists.map(([key, title, advice]) => `<div><h4>${esc(title)} <span class="tag">${esc(advice)}</span></h4><ul class="plain">${(m[key] || []).map(row).join("") || "<li class='muted small'>没有</li>"}</ul></div>`).join("")}</div></details>`;
  }

  /* ---------- 带回知乎：点了「接下来」才展开 ---------- */
  const questionsList = (q) => !(q?.questions?.length) ? "" : `<ul class="plain questions">${q.questions.map((item) => `<li><a href="${esc(item.url)}" target="_blank" rel="noopener noreferrer" title="${esc(item.via || "")}">${esc(item.title)}</a>${item.votes ? `<span class="small muted">${O.num(item.votes)} 个赞同</span>` : ""}
    <button type="button" class="ghost" data-answer="${esc(item.title)}" data-answer-url="${esc(item.url || "")}">用这次的结果写回答</button></li>`).join("")}</ul>`;
  function zhihuHtml() {
    const views = S.ev.views || {};
    const idea = views.distribution?.zhihu_idea;
    const asked = questionsList(views.distribution?.zhihu_questions);
    if (!idea?.text && !asked) return "";
    return `<section class="block" id="r-zhihu" hidden><h3>带回知乎</h3>
      ${idea?.text ? `<p class="small muted">把这次的两边对比写成了一条想法，复制后由你发布。</p><div class="form-actions"><button type="button" class="ghost" id="copy-idea">复制想法草稿</button></div>
        <details class="more source"><summary>先看看草稿</summary><div class="more-body"><div class="paper idea">${esc(idea.text)}</div></div></details>` : ""}
      ${asked ? `<details class="more"${idea?.text ? "" : " open"}><summary>这几个问题你可以答（${O.num(views.distribution.zhihu_questions.questions.length)}）</summary><div class="more-body">${asked}</div></details><div id="answer-result">${answerHtml()}</div>` : ""}</section>`;
  }
  function answerHtml() {
    const answer = S.answer;
    if (!answer) return "";
    if (answer.pending) return O.ui.loading("正在写回答…");
    if (!answer.ok) return O.ui.note(`没有写出回答：${esc(answer.error || (answer.validation?.problems || []).join("；"))}`, "warn");
    return `<div class="answer"><div class="paper idea">${esc(answer.rendered)}</div><p class="small muted">${esc(answer.note || "")}回答里的事实都带着出处，发布前自己读一遍。</p><button type="button" class="ghost" id="copy-answer">复制回答</button></div>`;
  }
  async function writeAnswer(title, url) {
    const task = S.ev.task;
    S.answer = { pending: true, question: { title, url } };
    const box = $("#answer-result");
    if (box) box.innerHTML = answerHtml();
    try { S.answer = await api("/api/zhihu/answer-draft", { scenario: task.scenario, market: task.market, question_title: title, question_url: url, task, evidence: S.ev.evidence || [], views: S.ev.views || {} }); }
    catch (error) { S.answer = { ok: false, error: O.say(error), question: { title, url } }; }
    if ($("#answer-result")) $("#answer-result").innerHTML = answerHtml();
    $("#copy-answer")?.addEventListener("click", (event) => O.copy(S.answer.rendered, event.currentTarget));
  }

  /* ---------- 下一封信（接单）---------- */
  const letterPlain = (draft) => [`Subject: ${clean(draft.subject)}`, "", clean(draft.greeting), "", ...(draft.body || []).map((p) => clean(p))].join("\n");
  function letterHtml(letter) {
    if (!letter) return "";
    if (!letter.ok) return O.ui.note(`这一版没有通过检查，没有给出信：${esc(letter.validation ? (letter.validation.problems || []).join("；") : letter.error || "")}`, "warn");
    const draft = letter.draft, gloss = letter.gloss;
    const bodies = (draft.body || []).map((paragraph, index) => {
      const units = gloss?.units ? gloss.units.filter((unit) => unit.field === "body" && unit.index === index) : [];
      return units.length ? units.map(unitHtml).join("") : `<div class="unit"><div class="foreign">${esc(clean(paragraph))}</div></div>`;
    });
    const titles = gloss?.units ? gloss.units.filter((unit) => unit.field === "subject") : [];
    const validation = letter.validation || {};
    return `<div class="paper letter"><div class="d-field"><div class="d-label">主题</div>${titles.length ? titles.map(unitHtml).join("") : `<div class="unit"><div class="foreign">${esc(clean(draft.subject))}</div></div>`}</div>
      <div class="d-field"><div class="d-label">正文</div><div class="unit"><div class="foreign">${esc(draft.greeting)}</div></div>${bodies.join("")}</div></div>
      <p class="small muted">${validation.words !== undefined ? `${validation.words} 词，${validation.questions} 个问句。` : ""}报价、交期、认证、付款这些事不替你承诺，发之前自己定。</p>
      <div class="form-actions"><button type="button" class="ghost" id="copy-letter">复制这封信</button></div></div>`;
  }
  function letterHtmlBlock() {
    const v = version();
    const kinds = v?.draft && kind() === "reply" && !v.unsupported ? O.scenario(S.ev.task.scenario)?.followups || [] : [];
    if (!kinds.length) return "";
    return `<section class="block" id="r-letter" hidden><h3>下一封信</h3><p class="small muted">回信发出去以后的三种情况。做法来自知乎上做外贸的人：不催、给一个理由、只问一个对方回一个字就能答的问题。</p>
      <div class="followups">${kinds.map((item) => `<button type="button" class="ghost followup${S.letter?.kind === item.id ? " on" : ""}" data-letter="${esc(item.id)}" ${S.letter?.pending ? "disabled" : ""}><b>${esc(item.label)}</b><small>${esc(item.when)}</small></button>`).join("")}</div>
      <div id="letter-result">${S.letter ? (S.letter.pending ? O.ui.loading("正在写下一封信…") : letterHtml(S.letter)) : ""}</div></section>`;
  }
  async function writeLetter(letterKind) {
    const task = S.ev.task, v = version();
    S.letter = { kind: letterKind, pending: true };
    renderLetter();
    try {
      const letter = await api("/api/copy/followup", { scenario: task.scenario, market: task.market, category: task.category, product_text: task.product_text || "", draft: v.draft, kind: letterKind, inquiry: task.inquiry || null,
        facts: S.facts || task.product_facts || "", exclude: [...S.exclude] });
      if (letter.ok && letter.draft && needsGloss()) letter.gloss = await fetchGloss(letter.draft, null).catch((error) => ({ ok: false, error: error.message }));
      S.letter = letter;
    } catch (error) { S.letter = { kind: letterKind, ok: false, error: O.say(error) }; }
    renderLetter();
  }
  function renderLetter() {
    const box = $("#r-letter");
    if (!box) return;
    const wasHidden = box.hidden;
    box.outerHTML = letterHtmlBlock();
    $("#r-letter").hidden = wasHidden;
    $$("[data-letter]").forEach((button) => button.addEventListener("click", () => writeLetter(button.dataset.letter)));
    $("#copy-letter")?.addEventListener("click", (event) => O.copy(letterPlain(S.letter.draft), event.currentTarget));
  }

  /* ---------- 接下来 ---------- */
  function renderNext() {
    const box = $("#r-next");
    if (!box) return;
    const task = S.ev.task;
    const release = O.use("release");
    // 渠道发布包要从一次运行的洞察里选卖点：卖货、有评论库和商品页模板的站点才有
    const canRelease = task.scenario === "ecommerce" && ["JP", "DE", "FR", "ES", "US"].includes(task.market) && release?.available(S.ev);
    const releaseBox = $("#r-release");
    if (!canRelease) releaseBox?.remove();
    const items = [];
    if (canRelease) items.push({ label: "做成两份渠道稿", hint: "Amazon 商品页 + 短视频，选一个卖点", primary: true, onClick: () => openMore(releaseBox, true) });
    if (O.enabled("distribute")) items.push({ label: "看看怎么发", hint: "各渠道的形式和发布前清单", primary: !canRelease, onClick: () => O.go("distribute", { accept: "draft" }) });
    if ($("#r-zhihu")) items.push({ label: "带回知乎", hint: "想法草稿，或者答一个问题", onClick: () => openMore($("#r-zhihu")) });
    if ($("#r-letter")) items.push({ label: "写下一封信", hint: "没回音、嫌贵、样品后没下文", onClick: () => openMore($("#r-letter")) });
    if (!items.length) { box.innerHTML = ""; return; }
    box.innerHTML = `<section class="next"><h3>接下来</h3><div class="next-list">${items.map((item, index) => `<button type="button" class="next-item${item.primary ? " primary" : ""}" data-next="${index}"><b>${item.label}</b><small>${item.hint}</small></button>`).join("")}</div></section>`;
    box.querySelectorAll("[data-next]").forEach((node) => node.addEventListener("click", items[+node.dataset.next].onClick));
    function openMore(node, mountRelease) {
      if (!node) return;
      if (mountRelease && !node.dataset.mounted) { node.dataset.mounted = "1"; release.mount(node.querySelector(".more-body"), S.ev); }
      node.hidden = false;
      if (node.tagName === "DETAILS") node.open = true;
      node.scrollIntoView({ block: "start" });
    }
  }

  /* ---------- 依据与高级区 ---------- */
  function reportHtml() {
    const sections = S.ev.report?.sections || [];
    if (!sections.length) return "";
    const qualification = S.ev.views?.research?.goal === "qualification";
    const paragraphs = (section) => (section.paragraphs || []).filter((p) => !(S.versions.some((v) => v.draft) && section.id === "copy" && p.text.startsWith("目标语言草稿：")));
    return `<details class="more" id="r-report"><summary>这份稿子的依据<small class="muted">每句话是怎么来的</small></summary><div class="more-body">
      ${sections.filter((section) => !qualification || section.id !== "copy").map((section) => `<h4>${esc(section.title)}</h4>${paragraphs(section).map((p) => `<p>${O.evidence.cited(p.text)}</p>`).join("") || '<p class="muted">这一节没有内容。</p>'}`).join("")}</div></details>`;
  }
  function renderDebug() {
    const ev = S.ev, validation = ev.validation || {}, stats = ev.stats || {};
    O.debug.add("这次运行的细节", `<dl class="kv">
        <dt>运行编号</dt><dd><code>${esc(ev.run_id)}</code> <a href="/api/agent/runs/${encodeURIComponent(ev.run_id)}" target="_blank" rel="noopener">完整记录</a></dd>
        <dt>稿子来源</dt><dd>${esc({ llm: "大模型撰写", template: "模板撰写" }[ev.report?.writer] || ev.report?.writer || "")}${S.content?.llm?.model ? ` · ${esc(S.content.llm.model)}` : ""}</dd>
        <dt>引用核对</dt><dd>${validation.ok ? "通过" : `没通过：${esc((validation.problems || []).join("；"))}`}（${validation.resolved ?? "–"}/${validation.citations ?? "–"} 能回溯）</dd>
        <dt>没做完的步骤</dt><dd>${stats.degraded?.length ? stats.degraded.map(esc).join("、") : "没有"}</dd></dl>
      ${S.content?.validation?.problems?.length ? `<p class="small">写稿时的核对意见：${S.content.validation.problems.map(esc).join("；")}</p>` : ""}
      ${version()?.draft?.notes ? `<p class="small">模型说明：${esc(version().draft.notes)}</p>` : ""}`);
  }

  /* ---------- 导出 ---------- */
  function markdown() {
    const ev = S.ev, task = ev.task, v = version(), r = S.checklist;
    const lines = [`# ${task.market_name}${r?.artifact_label || ""}`, "", `> 任务：${task.task || task.product_text || ""}`, ""];
    if (v?.draft) {
      lines.push("## 稿子", "", plainText(v.draft), "", v.unsupported ? "> 只做了翻译和本地化，没有买家一侧的依据，发布前请逐句核对。" : "", "");
      const gloss = glossOf(v);
      if (gloss?.units?.some((unit) => unit.ok)) {
        lines.push("## 稿子的中文意思（读稿用，发布用外文）", "");
        for (const [key, label] of FIELDS[kind()]) {
          const units = gloss.units.filter((unit) => unit.field === key);
          if (units.length) lines.push(`**${label}**`, ...units.map((unit) => `- ${unit.ok ? unit.zh : `（没核对上：${unit.problem || ""}）`}`), "");
        }
      }
    }
    if (S.letter?.ok) lines.push("## 下一封信：" + (S.letter.label || ""), "", letterPlain(S.letter.draft), "");
    if (r) lines.push("## 发布前检查", "", ...r.items.map((entry) => `- [${(STATUS[entry.status] || STATUS.na)[0]}] ${entry.title}：${entry.detail}`), "", `> ${r.caveat}`, "");
    if (S.content?.template && !v?.draft) {
      lines.push("## 建议", "");
      for (const [title, key] of [["先讲", "lead_with"], ["补上", "add_points"], ["收起", "de_emphasize"], ["要回应的顾虑", "address_pain_points"]]) {
        const items = S.content.template[key] || [];
        if (items.length) lines.push(`**${title}**`, ...items.map((item) => `- ${item.label_zh || item.label || item.title || ""}`), "");
      }
      lines.push("");
    }
    lines.push("## 依据", "");
    for (const section of ev.report?.sections || []) lines.push(`### ${section.title}`, "", ...(section.paragraphs || []).map((p) => O.plain(p.text)), "");
    return lines.join("\n");
  }
  function exportMarkdown() {
    O.download(markdown(), `Ocean go_${S.ev.task.market}_${S.ev.task.category}_${S.ev.run_id}.md`);
  }

  /* ---------- 一次结果，从头到尾 ---------- */
  function show(ev, { rerun } = {}) {
    const content = ev.views?.content || null;
    S = { ev, content, versions: [], index: 0, editing: false, reviseOpen: false, exclude: new Set(), checklist: null, facts: ev.task?.product_facts || "",
      instruction: "", notice: "", letter: null, answer: null, showCites: false, showGloss: true, rerun };
    const localized = content?.localized;
    if (content?.draft) S.versions.push({ draft: clone(content.draft), label: "第 1 版", origin: "agent" });
    else if (localized?.ok && localized.draft) S.versions.push({ draft: clone(localized.draft), alignment: localized.alignment, added: localized.added || 0, omitted: localized.omitted || [], label: "语言本地化", origin: "localize", validation: localized.validation, unsupported: true });
    const task = ev.task;
    const title = S.versions.length ? (version().origin === "localize" ? "只做了翻译和本地化的稿子" : "稿子写好了") : "这次没有写出外文稿";
    const hasDraft = S.versions.length > 0;
    host = O.result.open({ kicker: `${esc(task.market_name)} · ${esc(task.category_name)} · ${esc(LABELS[ARTIFACT[task.scenario]] || "稿子")}`,
      title, verdict: task.product_text || hasDraft ? "正在检查稿子…" : "",
      primary: hasDraft ? { label: "复制稿子", onClick: (event) => O.copy(plainText(version().draft), event.currentTarget) } : null,
      actions: [{ label: "导出留底", onClick: exportMarkdown }, { label: "原样再跑一次", onClick: () => rerun?.() }] });
    host.insertAdjacentHTML("beforeend", `<section class="block deliv-sec" id="r-deliv"></section>${inquiryHtml()}<section class="block" id="r-checks"></section>
        ${picksHtml()}${zhihuHtml()}<div id="r-letter-wrap">${letterHtmlBlock()}</div>
        <details class="more" id="r-ask"><summary>接着问<small class="muted">换一个市场、问依据、问价格都能</small></summary><div class="more-body"></div></details>
        ${reportHtml()}<details class="more" id="r-release" hidden><summary>做成两份渠道稿<small class="muted">Amazon 商品页 + 短视频</small></summary><div class="more-body"></div></details>
        <div id="r-next"></div>`);
    renderDeliverable();
    $("#copy-idea")?.addEventListener("click", async (event) => { await O.copy(S.ev.views.distribution.zhihu_idea.text, event.currentTarget); });
    $$("[data-answer]").forEach((button) => button.addEventListener("click", () => writeAnswer(button.dataset.answer, button.dataset.answerUrl || null)));
    $$("[data-letter]").forEach((button) => button.addEventListener("click", () => writeLetter(button.dataset.letter)));
    renderNext();
    O.use("ask")?.mount($("#r-ask .more-body"), ev, { rerunTo: (again) => {
      const page = O.run.pageOf(again.task, again.views);
      if (["listing", "reply", "post"].includes(page)) show(again, { rerun });
      else O.go(page, { replay: again.run_id }, { replace: true });  // 换成了一个调研问题：去调研那一页看
    } });
    renderDebug();
    O.handoff.offer({ kind: "draft", label: `${task.market_name} · ${LABELS[ARTIFACT[task.scenario]] || "稿子"}`,
      payload: { run_id: ev.run_id, scenario: task.scenario, market: task.market, market_name: task.market_name, category: task.category, category_name: task.category_name } });
    if (S.content) recheck().then(regloss);
    else $("#r-checks").innerHTML = `<h3>发布前检查</h3><p class="muted">这次没有给文案，没有可以检查的稿子。</p>`;
  }

  O.part("result-page", { show });
})();
