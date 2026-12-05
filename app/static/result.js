/* Ocean go workbench, result layer. app.js renders the report; this draws what the person actually came for: the copy in
   full, the checks to run before publishing, and what to do next. It reads the run's final event (app.js dispatches
   "workbench:final") and never re-runs the agent: a rewrite goes to /api/copy/revise with the same evidence, a re-check
   to /api/preflight with the draft as it stands now, edits included. */
(() => {
  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
  const wb = window.workbench;
  const box = $("#result");
  if (!wb || !box) return;
  const { esc, withCites } = wb;

  const CITE = /\[[A-Za-z0-9_:\-]+(?:\s*[,，、]\s*[A-Za-z0-9_:\-]+)*\]/g;
  const citesOf = (text) => (String(text || "").match(CITE) || []).map((group) => group.slice(1, -1).split(/\s*[,，、]\s*/)).flat();
  const clean = (text) => String(text || "").replace(CITE, "").replace(/\s+([。，、；：！？,.!?])/g, "$1").trim();
  const ARTIFACT = { ecommerce: "listing", foreign_trade: "reply", gba_life: "post" };
  const FIELDS = {
    listing: [["title", "标题", "text"], ["bullets", "要点", "list"], ["description", "描述", "text"], ["hashtags", "标签", "tags"]],
    reply: [["subject", "主题", "text"], ["greeting", "称呼", "text"], ["body", "正文", "list"]],
    post: [["title", "标题", "text"], ["bullets", "要点", "list"], ["body", "正文", "text"], ["hashtags", "标签", "tags"]],
  };
  const STATUS = { pass: ["通过", "ok"], warn: ["注意", "degraded"], fail: ["需处理", "error"], na: ["不适用", "skipped"] };
  const MARK = { kept: "沿用原文", added: "模型补充，请核对" };
  const LABELS = { listing: "商品页", reply: "询盘回复", post: "推广帖" };
  const pct = (x) => (x === null || x === undefined ? "–" : `${(x * 100).toFixed(1)}%`);

  const current = { ev: null, content: null, versions: [], index: 0, editing: false, exclude: new Set(), checklist: null, history: null, notice: "", letter: null, answer: null };
  let disposeRelease = null;
  let timer = 0;
  let ticket = 0;
  let glossTicket = 0;
  let showCites = true;  // the evidence numbers inside the copy: on for whoever wants to check, one click away for whoever wants to read
  let showGloss = true;  // the Chinese under each sentence of a draft in another language: on, because the person has to read it to judge it
  const CHINESE = new Set(["zh", "yue"]);
  const needsGloss = () => { const language = current.checklist && current.checklist.language; return !!language && !CHINESE.has(language) && wb.llmConfigured(); };

  async function api(path, body) {
    const response = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.detail ? JSON.stringify(data.detail) : `${response.status} ${response.statusText}`);
    return data;
  }

  /* ---------- the draft on screen ---------- */
  const version = () => current.versions[current.index];
  const artifact = () => (current.checklist && current.checklist.artifact) || ARTIFACT[current.ev.task.scenario] || "listing";
  const knownEvidence = () => (current.ev.evidence || []).map((e) => e.id);

  function renderPairs(pairs) {  // a localized draft: every sentence next to the words of the source it came from, as the program checked them
    return (pairs || []).filter((p) => p.to).map((p) => `<div class="pair ${esc(p.mark)}"><div class="to">${esc(p.to)}<i class="seg-mark">${MARK[p.mark] || esc(p.mark)}</i></div><div class="from small muted">${p.from ? `原文：${esc(p.from)}` : "没有说明它来自原文的哪一句"}</div></div>`).join("");
  }

  function piece(text, key, index) {
    const v = version();
    const ids = citesOf(text);
    let body = withCites(text);
    if (v.alignment) {  // list fields carry one pair per item; a string field carries all of them
      const pairs = v.alignment[key] || [];
      body = Array.isArray(v.draft[key]) ? renderPairs([pairs[index]]) : renderPairs(pairs);
    } else if (showGloss && glossOf(v)) {
      body = glossed(glossOf(v), key, index) || body;
    }
    const excluded = ids.length && ids.every((id) => current.exclude.has(id));
    const drop = !current.editing && ids.length && !v.unsupported ? `<button type="button" class="piece-x ${excluded ? "on" : ""}" data-exclude="${esc(ids.join(","))}" title="这条不适用于我的产品：重写时不再用它的证据">${excluded ? "已标不适用" : "不适用"}</button>` : "";
    return `<div class="piece ${excluded ? "excluded" : ""}">${body}${drop}</div>`;
  }

  /* ---------- 对照稿: what each sentence says in Chinese ---------- */
  // The glosses belong to the draft exactly as they were asked about: once the person edits a sentence, the old
  // glosses are hidden until the programme has new ones, so a stale meaning is never shown next to a changed sentence.
  const glossOf = (v) => (v && v.gloss && v.gloss.units && v.glossKey === JSON.stringify(v.draft) ? v.gloss : null);
  const provenance = (u) => (u.orig && u.orig.length ? `<span class="orig">改自原文第 ${u.orig.join("、")} 句</span>` : current.ev.task.product_text ? `<span class="orig new">新增</span>` : "");
  const zhLine = (u) => (u.zh && u.ok ? `<div class="zh">${esc(u.zh)}${provenance(u)}</div>` : u.problem ? `<div class="zh bad">这句的中文意思没通过核对：${esc(u.problem)}</div>` : "");
  const unitHtml = (u) => `<div class="unit"><div class="foreign">${withCites(u.text)}</div>${zhLine(u)}</div>`;
  function glossed(g, key, index) {
    const units = (g.units || []).filter((u) => u.field === key && u.index === index);
    return units.length ? units.map(unitHtml).join("") : "";
  }
  const glossState = (v) => {
    if (!needsGloss() || !v || !v.draft || v.alignment) return "";
    const g = v.gloss;
    if (v.glossPending || !g) return `<div class="gloss-status small muted">${showGloss ? "" : "（已收起）"}中文意思：模型在逐句翻译…</div>`;
    if (g.ok === false && g.error) return `<div class="gloss-status small muted">中文意思：${esc(g.error)}</div>`;
    const failed = (g.units || []).filter((u) => !u.ok).length;
    return `<div class="gloss-status small muted">${showGloss ? "" : "（已收起）"}每句下面的中文意思是给读稿用的：程序核对了数字和原句一致、没有多出原句没有的说法${failed ? `；有 ${failed} 句没通过核对，已标出` : ""}。发布用外文。</div>`;
  };
  async function fetchGloss(draft, sourceText) {
    const task = current.ev.task;
    return api("/api/copy/gloss", { scenario: task.scenario, market: task.market, draft, source_text: sourceText || null });
  }
  async function regloss() {
    const v = version();
    if (!v || !v.draft || !needsGloss()) return;
    v.gloss = null; v.glossKey = ""; v.glossPending = true;
    if (!current.editing) renderDeliverable();
    const my = ++glossTicket;
    try {
      const g = await fetchGloss(v.draft, current.ev.task.product_text);
      if (my !== glossTicket) return;
      v.gloss = g; v.glossPending = false; v.glossKey = JSON.stringify(v.draft);
    } catch (error) {
      if (my !== glossTicket) return;
      v.gloss = { ok: false, error: error.message }; v.glossPending = false; v.glossKey = JSON.stringify(v.draft);
    }
    if (!current.editing) renderDeliverable();
  }

  function field(draft, [key, label, type]) {
    const value = draft[key];
    if (value === undefined || value === null || value === "" || (Array.isArray(value) && !value.length)) return "";
    if (current.editing) {
      if (type === "list") return `<div class="field" data-field="${key}"><div class="field-label">${label}</div>${value.map((item, i) => `<textarea class="edit" data-edit="${key}.${i}" rows="2">${esc(item)}</textarea>`).join("")}</div>`;
      if (type === "tags") return `<div class="field" data-field="${key}"><div class="field-label">${label}</div><input class="edit" data-edit="${key}" value="${esc(value.join(" "))}"></div>`;
      return `<div class="field" data-field="${key}"><div class="field-label">${label}</div><textarea class="edit ${key === "title" || key === "subject" ? "is-title" : ""}" data-edit="${key}" rows="${key === "description" || key === "body" ? 5 : 2}">${esc(value)}</textarea></div>`;
    }
    const head = key === "title" || key === "subject" ? " is-title" : "";
    if (type === "list") return `<div class="field${head}" data-field="${key}"><div class="field-label">${label}</div>${value.map((item, i) => piece(item, key, i)).join("")}</div>`;
    if (type === "tags") return `<div class="field" data-field="${key}"><div class="field-label">${label}</div><div class="tags">${value.map((t) => `<span class="tag">#${esc(String(t).replace(/^#/, ""))}</span>`).join("")}</div></div>`;
    return `<div class="field${head}" data-field="${key}"><div class="field-label">${label}</div>${piece(value, key, 0)}</div>`;
  }

  function plainText(draft) {  // what the clipboard and the export get: the copy without citation brackets
    const kind = artifact();
    const out = [];
    const title = clean(draft.title || draft.subject);
    if (title) out.push(kind === "reply" ? `Subject: ${title}` : title);
    if (draft.greeting) out.push("", clean(draft.greeting));
    for (const item of draft.bullets || []) out.push("", `・${clean(item)}`);
    for (const item of (Array.isArray(draft.body) ? draft.body : draft.body ? [draft.body] : [])) out.push("", clean(item));
    if (draft.description) out.push("", clean(draft.description));
    const tags = (draft.hashtags || []).map((t) => "#" + String(t).replace(/^#/, ""));
    if (tags.length) out.push("", tags.join(" "));
    return out.join("\n").trim();
  }

  /* ---------- the deliverable card ---------- */
  function noDraftReason(c) {
    const v = c.validation || {};
    if (!c.llm.configured) {  // the run did not use a model: either the service has none, or the box was unticked
      return wb.llmConfigured()
        ? { text: "这次运行没有启用大模型，所以只给了中文策略稿。勾上「允许调用大模型」再跑一次，或者只做语言本地化。", localize: true }
        : { text: "大模型未配置：这次只给了中文策略稿。配置方法见 README。", localize: false };
    }
    if (v.skipped) return { text: v.skipped, localize: true };
    if (v.problems && v.problems.length) return { text: "模型的稿子没有通过校验，已退回策略稿：" + v.problems.join("；"), localize: true };
    return { text: "这次没有生成目标语言稿。", localize: true };
  }

  function brief(template) {  // the Chinese strategy brief: what to lead with, add, drop, answer
    const known = new Set(knownEvidence());
    // An aspect carries a label and a list of evidence ids. A rule or a wording note carries a title, the words it matched
    // and its own id in the ledger (RULE-… / NOTE-…). A culture note carries a topic and the norm itself.
    const row = (items, withEvidence, prefix) => (items || []).map((i) => {
      if (prefix) {
        const id = `${prefix}-${i.rule_id}`;
        return `<li><b>${esc(i.title || "")}</b>${i.match ? `：「${esc(i.match)}」` : ""}${known.has(id) ? `<span class="cite" data-cite="${esc(id)}">${esc(id)}</span>` : ""}${i.note ? `<div class="small muted">${esc(i.note)}</div>` : ""}</li>`;
      }
      if (i.norm !== undefined) {
        return `<li><b>${esc(i.topic_zh || "")}</b>：${esc(i.norm)}${known.has(i.norm_id) ? `<span class="cite" data-cite="${esc(i.norm_id)}">${esc(i.norm_id)}</span>` : ""}</li>`;
      }
      return `<li><b>${esc(i.label_zh || i.label || "")}</b>${i.value ? ` ${esc(i.value)}` : ""}${i.rows ? `（${esc(i.rows)} 条）` : ""}${withEvidence ? (i.evidence || []).map((e) => `<span class="cite" data-cite="${esc(e)}">${esc(e)}</span>`).join("") : ""}${i.note ? `<div class="small muted">${esc(i.note)}</div>` : ""}</li>`;
    }).join("");
    const block = (title, items, withEvidence, prefix) => (items && items.length ? `<h4>${title}</h4><ul class="plain">${row(items, withEvidence, prefix)}</ul>` : "");
    return `<div class="brief">${block("前置", template.lead_with, true)}${block("补上", template.add_points, true)}${block("收起", template.de_emphasize)}${block("回应痛点", template.address_pain_points, true)}
      ${block("必须回应", template.must_answer, true)}${block("必须写进回复的要素", template.open_requirements, true)}${block("要回避的说法", template.avoid, false, "RULE")}${block("用语提示", template.wording_notes, false, "NOTE")}${block("文化提示", template.culture_notes)}</div>`;
  }

  function renderDeliverable() {
    const c = current.content;
    const card = $("#deliverable", box);
    if (!c) { card.hidden = true; return; }
    card.hidden = false;
    const v = version();
    const kind = artifact();
    const draft = v && v.draft;
    const kicker = `${esc(current.ev.task.market_name)} · ${esc(current.ev.task.category_name)} · ${esc(LABELS[kind])}`;
    const tabs = current.versions.length > 1 ? `<div class="versions">${current.versions.map((item, i) => `<button type="button" class="ver ${i === current.index ? "on" : ""}" data-version="${i}" title="${esc(item.label)}">${esc(item.label)}</button>`).join("")}</div>` : "";
    // The two things a person does with a finished copy come first: copy it out, or export it with its checks and evidence.
    const glossButton = draft && needsGloss() ? `<button type="button" class="pill-btn ${showGloss ? "on" : ""}" id="gloss-toggle" aria-pressed="${showGloss}" title="每句下面写中文意思，给读不懂这门语言的人看">${showGloss ? "收起中文意思" : "显示中文意思"}</button>` : "";
    const actions = draft ? `<div class="deliv-actions">${tabs}<button type="button" class="primary" id="copy-plain">复制稿子</button><button type="button" class="pill-btn" id="export-top" title="稿子、检查清单、依据和证据附录，存成 Markdown">导出</button><button type="button" class="pill-btn" id="copy-edit">${current.editing ? "完成" : "编辑"}</button><button type="button" class="pill-btn ${current.reviseOpen ? "on" : ""}" id="copy-revise">按意见重写</button>${glossButton}<button type="button" class="pill-btn ${showCites ? "on" : ""}" id="cite-toggle" aria-pressed="${showCites}" title="稿子里的编号能点开看出处">${showCites ? "收起出处" : "显示出处"}</button></div>` : "";
    let status = "", body = "";
    if (draft) {
      status = v.origin === "localize"
        ? `<span class="pill degraded">只做了语言和用语本地化</span><span class="small muted">没有顾客一侧的证据支撑。${v.added ? `有 ${v.added} 句在原文里找不到出处，已标出，请核对。` : "每一句都能对回原文。"}${v.omitted && v.omitted.length ? ` 原文里有、稿子里没有的：${esc(v.omitted.join("、"))}。` : ""}</span>`
        : `<span class="pill ok">${c.mode === "research" && v.origin === "agent" ? "询盘核对稿 · 待人工确认" : "大模型撰写 · 通过校验"}</span>${c.validation && c.validation.attempts > 1 && v.origin === "agent" ? `<span class="small muted">第一版没通过，重写一次后通过</span>` : ""}${v.origin === "revise" ? `<span class="small muted">按你的意见重写</span>` : ""}${v.dirty ? `<span class="small muted">你改过</span>` : ""}`;
      body = FIELDS[kind].map((f) => field(draft, f)).join("");
    } else {
      const reason = noDraftReason(c);
      status = `<span class="pill skipped">还没有目标语言稿</span><span class="small muted">${esc(reason.text)}</span>`;
      body = (c.template ? brief(c.template) : '<p class="muted">这次没有给文案，所以没有稿子。</p>') + (reason.localize && wb.llmConfigured() && current.ev.task.product_text
        ? `<div class="notice off localize-offer"><div>只做语言和用语本地化：不补卖点、不推断顾客在意什么，每句旁边标出它来自原文的哪一句。一次模型调用。</div><button type="button" class="pill-btn" id="copy-localize">只做语言和用语本地化</button></div>` : "");
    }
    const confirm = draft && Array.isArray(draft.to_confirm) && draft.to_confirm.length && !v.unsupported
      ? `<div class="notice off to-confirm"><div><b>待你补的事实：</b>${draft.to_confirm.map((t) => `<span class="pill skipped">${esc(t)}</span>`).join(" ")}<div class="small muted">目标市场的顾客在意这些方面，但原文案没写这件商品在这些方面怎么样，稿子就没替你编。把事实填进「产品事实」再重写，就能写进去。</div></div><button type="button" class="pill-btn" id="copy-confirm">填事实并重写</button></div>` : "";
    const honesty = v && v.origin === "agent" && c.validation && (c.validation.honesty || []).length
      ? `<div class="notice off"><b>请核对：</b>${c.validation.honesty.map((t) => esc(t)).join("；")}</div>` : "";
    const notes = draft && draft.notes ? `<details class="model-notes"><summary class="small muted">模型说明</summary><p>${esc(draft.notes)}</p></details>` : "";
    const wording = (draft ? c.wording || [] : []).filter((w) => JSON.stringify(draft).includes(w.term));
    const suggestions = wording.length ? `<div class="wording small"><span class="muted">用词建议：</span>${wording.map((w, i) => `<button type="button" class="suggest" data-term="${esc(w.term)}" data-suggest="${esc(w.suggest)}">「${esc(w.term)}」→ ${esc(w.suggest)}</button>`).join("")}</div>` : "";
    card.innerHTML = `<header class="deliv-head"><div><div class="kicker">${kicker}</div><h2>${esc(LABELS[kind])}</h2></div>${actions}</header>
      <div class="deliv-status">${status}</div>
      ${c.mode === "research" ? '<button type="button" class="pill-btn" data-insight-dashboard>返回报价调研和接单记录</button>' : ""}
      ${draft ? glossState(v) : ""}${inquiryCheck()}
      <div class="limits" id="limits-strip" hidden></div>
      <div class="deliv-body">${body}</div>
      ${current.ev.task.product_text ? `<details class="source-copy"><summary class="small muted">对照我的原文案</summary><p>${esc(current.ev.task.product_text)}</p></details>` : ""}
      ${confirm}${honesty}${suggestions}${notes}
      ${draft || c.template ? `<div class="revise-box" id="revise-box" ${current.reviseOpen ? "" : "hidden"}>
        <div class="revise-grid">
          <label><span class="field-label">意见<small class="muted">（想怎么改）</small></span><textarea id="revise-instruction" rows="2" placeholder="例如：把香味放到第一条；语气再正式一点">${esc(current.instruction)}</textarea></label>
          <label><span class="field-label">产品事实<small class="muted">（这一件是什么、有什么、没有什么）</small></span><textarea id="revise-facts" rows="2" placeholder="例如：是头戴式耳机，没有卡片夹层；续航 30 小时">${esc(current.facts)}</textarea></label>
        </div>
        <div class="revise-foot"><span class="small muted" id="revise-excluded">${current.exclude.size ? `不适用：${[...current.exclude].map((id) => `<span class="cite bad" data-cite="${esc(id)}">${esc(id)}</span>`).join(" ")}` : "在要点旁点「不适用」，重写时不再用它的证据"}</span>
          <button type="button" class="primary" id="revise-go" ${draft && (c.evidence && Object.keys(c.evidence).length) ? "" : "disabled"} title="${draft && c.evidence && Object.keys(c.evidence).length ? "" : "这次运行没有可引用的证据，按意见改写没有依据"}">按意见重写<small>一次模型调用</small></button></div>
         <div id="revise-result">${current.notice}</div>
      </div>` : ""}${nextLetter()}`;
    wireDeliverable(card, !!draft);
    box.classList.toggle("hide-cites", !showCites);
    renderLimits();
  }

  // 询盘体检 (接单): what kind of inquiry it is, how firm a quote can be, what the reply has to ask back. Read off
  // the inquiry check the run recorded; every id opens in the evidence drawer.
  function inquiryCheck() {
    const check = current.ev.views && current.ev.views.inquiry_gap && current.ev.views.inquiry_gap.check;
    if (!check || current.ev.task.scenario !== "foreign_trade") return "";
    const who = [check.name && `署名 ${esc(check.name)}`, check.company && `公司 ${esc(check.company)}`].filter(Boolean).join("，");
    const missing = (check.missing || []).slice(0, 5);
    return `<div class="inquiry-check"><div class="ic-head"><span class="grade ${esc(check.grade)}">${esc(check.grade)} 级 · ${esc(check.grade_label)}</span><span class="kind">${esc(check.kind_label)}</span><span class="small muted">${esc(check.kind_reason)}；${esc(check.grade_reason)}${who ? `；${who}` : ""}</span></div>
      ${missing.length ? `<div class="ic-ask"><b>报价前要问清：</b>${missing.map((q) => `<span class="ask">${esc(q.label)}<span class="cite" data-cite="${esc(q.id)}">${esc(q.id)}</span></span>`).join(" ")}<span class="small muted">回复稿里问到了，发布前检查会核对</span></div>` : ""}</div>`;
  }

  // 下一封信 (接单): what to write when the reply gets no answer, when the buyer says it is too expensive, when the
  // sample is followed by silence. One button, one model call, the programme counts words and questions.
  const letterPlain = (draft) => [`Subject: ${clean(draft.subject)}`, "", clean(draft.greeting), "", ...(draft.body || []).map((p) => clean(p))].join("\n");
  function letterHtml(letter) {
    if (!letter) return "";
    if (!letter.ok) return `<div class="notice">${esc(letter.error || "这一版没有通过检查，没有给出信：")}${letter.validation ? esc((letter.validation.problems || []).join("；")) : ""}</div>`;
    const draft = letter.draft, g = letter.gloss;
    const bodies = (draft.body || []).map((p, i) => {  // each paragraph as its sentences, each with its Chinese when there is one
      const units = g && g.units ? g.units.filter((u) => u.field === "body" && u.index === i) : [];
      return units.length ? units.map(unitHtml).join("") : `<div class="unit"><div class="foreign">${withCites(p)}</div></div>`;
    });
    const titleUnits = g && g.units ? g.units.filter((u) => u.field === "subject") : [];
    const v = letter.validation || {};
    return `<div class="letter"><div class="letter-head"><div class="field-label">主题</div>${titleUnits.length ? titleUnits.map(unitHtml).join("") : `<div class="unit"><div class="foreign">${withCites(draft.subject)}</div></div>`}</div>
      <div class="letter-body"><div class="unit"><div class="foreign">${esc(draft.greeting)}</div></div>${bodies.join("")}</div>
      <div class="small muted">${v.words !== undefined ? `${v.words} 词，${v.questions} 个问句` : ""}${v.attempts > 1 ? "；第一版没过检查，重写了一次" : ""}。${esc(letter.note || "")}报价、交期、认证、付款这类事不替你承诺，发送前自己定。</div>
      <div class="letter-actions"><button type="button" class="pill-btn" id="copy-letter">复制这封信</button></div></div>`;
  }
  function nextLetter() {
    const v = version();
    const kinds = v && v.draft && artifact() === "reply" && !v.unsupported ? wb.followups(current.ev.task.scenario) : [];
    if (!kinds.length) return "";
    return `<div class="next-letter" id="next-letter"><header class="card-head"><h3>下一封信</h3><span class="small muted">回复发出后的三种情况。做法来自知乎上外贸人的经验：不催问、给一个理由、只问一个对方回一个字就能答的问题</span></header>
      <div class="followup-buttons">${kinds.map((f) => `<button type="button" class="followup ${current.letter && current.letter.kind === f.id ? "on" : ""}" data-letter="${esc(f.id)}" ${current.letter && current.letter.pending ? "disabled" : ""}><b>${esc(f.label)}</b><small>${esc(f.when)}</small></button>`).join("")}</div>
      <div id="letter-result">${current.letter ? current.letter.pending ? '<div class="loading">模型在写下一封信…</div>' : letterHtml(current.letter) : ""}</div></div>`;
  }
  async function writeLetter(kind) {
    const task = current.ev.task, v = version();
    current.letter = { kind, pending: true };
    renderDeliverable();
    try {
      const r = await api("/api/copy/followup", { scenario: task.scenario, market: task.market, category: task.category, product_text: task.product_text || "", draft: v.draft, kind, inquiry: task.inquiry || null,
        facts: current.facts || task.product_facts || "", exclude: [...current.exclude] });
      if (r.ok && r.draft && needsGloss()) r.gloss = await fetchGloss(r.draft, null).catch((error) => ({ ok: false, error: error.message }));
      current.letter = r;
    } catch (error) {
      current.letter = { kind, ok: false, error: `写下一封信失败：${error.message}` };
    }
    renderDeliverable();
  }

  // The platform's limits sit next to the copy. The checklist computes them; this only moves them up.
  function renderLimits() {
    const strip = $("#limits-strip", box);
    if (!strip) return;
    const item = current.checklist && (current.checklist.items || []).find((it) => it.id === "limits");
    strip.innerHTML = item ? item.rows.map((row) => `<span class="limit ${row.fits ? "" : "over"}"><b>${esc(row.name)}</b>${row.notes.map((n) => esc(n.replace(/ 字符$/, ""))).join(" · ")}</span>`).join("") : "";
    strip.hidden = !item;
  }

  // Which selling points to keep, lead with, add or drop: the mismatch card, where the copy is, instead of three
  // lines at the bottom of the report. Only 卖货 has a card; the thin scenarios go without.
  const homeName = (m) => (m.domestic_source && m.domestic_source.source === "zhihu" ? "知乎" : "国内");
  function renderPicks() {
    const section = $("#picks", box);
    const m = current.ev.views && current.ev.views.mismatch;
    if (!section) return;
    const market = current.ev.task.market_name;
    const home = m ? homeName(m) : "";
    const lists = m && m.method ? [["both_care", "两边都在意", "保留，放在前面"], ["only_overseas", `只有${market}在意`, "补上"], ["only_domestic", `只有${home}在意`, "收起来"]] : [];
    if (!lists.some(([key]) => (m[key] || []).length)) { section.hidden = true; return; }
    const known = new Set(knownEvidence());
    const row = (e) => `<div class="pick-row"><b>${esc(e.label_zh)}</b><span class="small muted">${esc(market)} ${pct(e.overseas_share)} · ${esc(home)} ${pct(e.domestic_share)}</span>${e.cell_id && known.has(e.cell_id) ? `<button type="button" class="cite-link" data-cite="${esc(e.cell_id)}">依据</button>` : ""}</div>`;
    section.hidden = false;
    section.innerHTML = `<header class="card-head"><h3>卖点怎么取舍</h3><span class="small muted">数字是两边提到这个方面的评论比例；点「依据」看两边的原话</span></header>
      <div class="picks-grid">${lists.map(([key, title, advice]) => `<div class="pick ${key}"><h4>${esc(title)}<small>${esc(advice)}</small></h4>${(m[key] || []).map(row).join("") || '<div class="muted small">无</div>'}</div>`).join("")}</div>`;
  }

  function wireDeliverable(card, hasDraft) {
    const on = (selector, event, handler) => { const el = $(selector, card); if (el) el.addEventListener(event, handler); };
    if (hasDraft) {
      on("#copy-plain", "click", async () => { await navigator.clipboard.writeText(plainText(version().draft)); flash($("#copy-plain", card), "已复制"); });
      on("#export-top", "click", exportMarkdown);
      on("#cite-toggle", "click", () => { showCites = !showCites; renderDeliverable(); });
      on("#copy-edit", "click", () => { current.editing = !current.editing; if (!current.editing) { current.reviseOpen = false; } renderDeliverable(); schedule(); });
      on("#copy-revise", "click", () => { current.reviseOpen = !current.reviseOpen; current.notice = ""; renderDeliverable(); });
      on("#gloss-toggle", "click", () => { showGloss = !showGloss; renderDeliverable(); });
      on("#copy-letter", "click", async () => { await navigator.clipboard.writeText(letterPlain(current.letter.draft)); flash($("#copy-letter", card), "已复制"); });
      $$("[data-letter]", card).forEach((b) => b.addEventListener("click", () => writeLetter(b.dataset.letter)));
      on("#copy-confirm", "click", () => {  // open the rewrite box with one line per aspect to fill in
        const asked = (version().draft.to_confirm || []).filter((t) => !current.facts.includes(t));
        current.facts = [current.facts.trim(), ...asked.map((t) => `${t}：`)].filter(Boolean).join("\n");
        if (!current.instruction.trim()) current.instruction = "把我补的产品事实写进稿子";
        current.reviseOpen = true; current.notice = ""; renderDeliverable();
        const box = $("#revise-facts", card); if (box) { box.focus(); box.setSelectionRange(box.value.length, box.value.length); }
      });
      $$(".ver", card).forEach((b) => b.addEventListener("click", () => { current.index = +b.dataset.version; current.editing = false; current.reviseOpen = false; current.notice = ""; current.exclude = new Set(version().exclude || []); current.letter = null; renderDeliverable(); schedule(); }));
      $$(".suggest", card).forEach((b) => b.addEventListener("click", () => { apply(b.dataset.term, String(b.dataset.suggest).split(/[、（]/)[0].trim()); }));
    } else {
      on("#copy-localize", "click", localize);
    }
    $$("[data-exclude]", card).forEach((b) => b.addEventListener("click", () => {
      const ids = b.dataset.exclude.split(",");
      const drop = ids.every((id) => current.exclude.has(id));
      ids.forEach((id) => (drop ? current.exclude.delete(id) : current.exclude.add(id)));
      renderDeliverable();
    }));
    $$("[data-edit]", card).forEach((el) => el.addEventListener("input", () => {
      const [key, index] = el.dataset.edit.split(".");
      const v = version();
      if (index === undefined) v.draft[key] = el.tagName === "INPUT" ? el.value.split(/\s+/).filter(Boolean).map((t) => t.replace(/^#/, "")) : el.value;
      else v.draft[key][+index] = el.value;
      v.dirty = true;
      schedule();
    }));
    const instruction = $("#revise-instruction", card), facts = $("#revise-facts", card);
    if (instruction) instruction.addEventListener("input", () => { current.instruction = instruction.value; });
    if (facts) facts.addEventListener("input", () => { current.facts = facts.value; });
    on("#revise-go", "click", revise);
  }

  function apply(find, replace) {
    if (!find) return;
    const draft = version().draft;
    for (const [key, , type] of FIELDS[artifact()]) {
      if (type === "tags") continue;
      if (type === "list") draft[key] = (draft[key] || []).map((item) => item.split(find).join(replace));
      else if (typeof draft[key] === "string") draft[key] = draft[key].split(find).join(replace);
    }
    version().dirty = true;
    renderDeliverable();
    schedule();
  }

  function flash(button, text) {
    const old = button.textContent;
    button.textContent = text;
    setTimeout(() => { button.textContent = old; }, 1400);
  }

  /* ---------- rewrite on request ---------- */
  // The outcome stays in the box across re-renders: a rewrite redraws the whole card, which would wipe a notice set only on the element.
  async function revise() {
    const button = $("#revise-go", box);
    const task = current.ev.task;
    if (!current.instruction.trim() && !current.facts.trim() && !current.exclude.size) { current.notice = '<div class="notice">写一句意见、填几条产品事实，或者至少把一条要点标成不适用。</div>'; $("#revise-result", box).innerHTML = current.notice; return; }
    button.disabled = true;
    current.notice = '<div class="loading">模型在改…</div>';
    $("#revise-result", box).innerHTML = current.notice;
    try {
      const r = await api("/api/copy/revise", { scenario: task.scenario, market: task.market, category: task.category, product_text: task.product_text || "", draft: version().draft,
        instruction: current.instruction, facts: current.facts, exclude: [...current.exclude], inquiry: task.inquiry || null });
      if (!r.ok || !r.draft) { current.notice = `<div class="notice">${esc(r.error || "这一版没有通过校验，稿子没有动：")}${r.validation ? esc(r.validation.problems.join("；")) : ""}</div>`; }
      else {
        current.versions.push({ draft: r.draft, label: `第 ${current.versions.length + 1} 版`, origin: "revise", validation: r.validation, exclude: [...current.exclude] });
        current.index = current.versions.length - 1;
        current.notice = `<div class="notice ok">重写完成，通过校验${r.validation.attempts > 1 ? "（第一版没过，重写了一次）" : ""}。</div>`;
        schedule();
      }
    } catch (error) {
      current.notice = `<div class="notice">改写失败：${esc(error.message)}</div>`;
    }
    renderDeliverable();
    const go = $("#revise-go", box);
    if (go) go.disabled = false;
  }

  async function localize() {
    const button = $("#copy-localize", box);
    button.disabled = true;
    button.textContent = "模型在写…";
    const task = current.ev.task;
    try {
      const r = await api("/api/copy/localize", { scenario: task.scenario, market: task.market, category: task.category, product_text: task.product_text || "", inquiry: task.inquiry || null });
      if (!r.ok || !r.draft) { button.textContent = "没有通过检查，稿子没有采用"; $("#localize-problem", box)?.remove(); $(".localize-offer", box).insertAdjacentHTML("beforeend", `<div class="notice" id="localize-problem">${esc(r.error || (r.validation.problems || []).join("；"))}</div>`); return; }
      current.versions.push({ draft: r.draft, alignment: r.alignment, added: r.added || 0, omitted: r.omitted || [], label: "语言本地化", origin: "localize", validation: r.validation, unsupported: true });
      current.index = current.versions.length - 1;
      renderDeliverable();
      schedule();
    } catch (error) {
      button.textContent = "失败";
      $(".localize-offer", box).insertAdjacentHTML("beforeend", `<div class="notice" id="localize-problem">${esc(error.message)}</div>`);
    }
  }

  /* ---------- the checklist ---------- */
  function schedule() {  // the list and the Chinese follow the draft: re-check a moment after the last keystroke
    clearTimeout(timer);
    timer = setTimeout(() => { recheck(); if (!current.editing) regloss(); }, 600);
  }

  async function recheck() {
    const task = current.ev.task, v = version();
    $("#checklist", box).innerHTML = '<div class="loading">检查中…</div>';
    const my = ++ticket;
    try {
      const r = await api("/api/preflight", { scenario: task.scenario, market: task.market, category: task.category, source_text: task.product_text || "", draft: v && v.draft ? v.draft : null,
        inquiry: task.inquiry || null, validation: v && v.origin === "agent" ? current.content.validation : (v && v.validation && !v.unsupported && !v.dirty ? v.validation : null),
        known_evidence: knownEvidence(), unsupported: !!(v && v.unsupported), facts: current.facts || (task.product_facts || null) });
      if (my !== ticket) return;
      current.checklist = r;
      renderChecklist();
      if (!current.editing && needsGloss() && (!v || !v.draft || v.glossKey !== JSON.stringify(v.draft))) renderDeliverable();  // the language is known now: the gloss switch and its state show before the glosses arrive
    } catch (error) {
      if (my === ticket) $("#checklist", box).innerHTML = `<div class="notice">检查失败：${esc(error.message)}</div>`;
    }
  }

  function renderChecklist() {
    const r = current.checklist;
    const item = (it) => {
      const [label, cls] = STATUS[it.status] || STATUS.na;
      const rows = (it.rows || []).map((row) => {
        const state = { kept: ["稿子里还在", "fail"], removed: ["稿子里已去掉", "pass"], new: ["写稿时带进来的", "fail"], open: ["没找到", "fail"], answered: ["已提到", "pass"], extra: ["原文没有", "warn"], problem: ["", "fail"], check: ["请核对", "warn"], note: ["提示", "warn"], suggest: ["建议", "warn"], cited: ["", "pass"], uncited: ["没有出处", "warn"],
          asked: ["问到了", "pass"], unasked: ["没问到", "warn"], cliche: ["套话", "warn"], subject: ["主题太空", "warn"], contact: ["导流", "warn"] }[row.state] || [];
        if (row.name) return `<li class="chk-row"><span class="pill ${row.fits ? "ok" : "degraded"}">${row.fits ? "放得下" : "超出"}</span><b>${esc(row.name)}</b><span class="muted small">${esc(row.notes.join("，"))}</span></li>`;
        return `<li class="chk-row">${state[0] ? `<span class="pill ${state[1]}">${state[0]}</span>` : ""}<b>${esc(row.shown || row.text || [row.value, row.unit].filter(Boolean).join("") + (row.label ? `（${row.label}）` : ""))}</b>${row.answer ? `<span class="small muted">稿子里写作「${esc(row.answer)}」</span>` : ""}${row.how ? `<span class="small muted">稿子里是「${esc(row.how)}」</span>` : ""}${row.note ? `<span class="small muted">${esc(row.note)}</span>` : ""}${row.context && row.state !== "asked" ? `<div class="small muted">${esc(row.from || "原文")}：${esc(row.context)}</div>` : ""}${row.cites && row.cites.length ? `<div>${row.cites.map((id) => `<span class="cite" data-cite="${esc(id)}">${esc(id)}</span>`).join("")}</div>` : ""}</li>`;
      }).join("");
      // A fix the page can carry out says how: "remove" the words found, or "replace" them with given ones. Anything else is for a person to do.
      const usable = (f) => f.find && (f.action === "remove" || (f.action === "replace" && f.replace));
      const fixes = (it.fixes || []).filter(usable).map((f) => `<div class="fix"><span>${esc(f.find)}${f.replace ? ` → <b>${esc(f.replace)}</b>` : " → 删掉"}</span><span class="small muted">${esc(f.note)}</span><button type="button" class="pill-btn" data-apply="${esc(f.find)}" data-replace="${esc(f.replace || "")}">${f.replace ? "替换" : "删掉"}</button></div>`).join("");
      const notes = (it.fixes || []).filter((f) => !usable(f)).map((f) => `<div class="fix">${f.find ? `<span>「${esc(f.find)}」</span>` : ""}<span class="small muted">${esc(f.note)}</span><span class="pill skipped">人工处理</span></div>`).join("");
      const details = rows ? `<details ${it.status === "pass" ? "" : "open"}><summary class="small muted">${(it.rows || []).length} 条明细</summary><ul class="plain chk-rows">${rows}</ul></details>` : "";
      const caveat = it.caveat ? `<div class="small muted chk-caveat">${esc(it.caveat)}</div>` : "";
      if (it.status === "pass" && !fixes && !notes) {  // a check that passed gets one line, so the ones that need a person stand out
        const more = [details, it.caveat ? `<details class="chk-more"><summary class="small muted">说明</summary><div class="small muted chk-caveat">${esc(it.caveat)}</div></details>` : ""].filter(Boolean).join("");
        return `<div class="chk pass" data-item="${esc(it.id)}"><div class="chk-line"><span class="pill ${cls}">${label}</span><b>${esc(it.title)}</b><span class="chk-detail">${esc(it.detail)}</span></div>${more}</div>`;
      }
      return `<div class="chk ${esc(it.status)}" data-item="${esc(it.id)}"><div class="chk-head"><span class="pill ${cls}">${label}</span><b>${esc(it.title)}</b></div><p>${esc(it.detail)}</p>
        ${fixes || notes ? `<div class="fixes">${fixes}${notes}</div>` : ""}${details}${caveat}</div>`;
    };
    $("#checklist", box).innerHTML = `<header class="card-head"><h3>发布前检查</h3><span class="small muted">${r.target === "source" ? "还没有稿子，先查原文" : "跟着稿子实时更新"}</span></header>
      <div class="chk-summary ${r.summary.fail ? "has-fail" : r.summary.warn ? "has-warn" : "all-pass"}"><b>${esc(r.summary.headline)}</b><span class="small">${r.summary.fail} 处需处理 · ${r.summary.warn} 处注意 · ${r.summary.pass} 处通过</span></div>
      ${r.items.map(item).join("")}<div class="small muted">${esc(r.caveat)}</div>`;
    renderLimits();
    $$("#checklist [data-apply]", box).forEach((b) => b.addEventListener("click", () => { apply(b.dataset.apply, b.dataset.replace); flash(b, b.dataset.replace ? "已替换" : "已删掉"); }));
  }

  /* ---------- what comes next ---------- */
  function renderNext() {
    const views = current.ev.views || {};
    const idea = views.distribution && views.distribution.zhihu_idea;
    const asked = wb.questionsList(views.distribution && views.distribution.zhihu_questions, true);
    $("#next", box).innerHTML = `<header class="card-head"><h3>接下来</h3></header>
      <div class="next-list">
        <button type="button" class="next-item" id="export-md"><b>导出 Markdown</b><small>稿子、中文意思、检查清单、依据和证据附录</small></button>
        <button type="button" class="next-item" id="open-history"><b>历史记录</b><small>打开以前跑过的结果</small></button>
        ${idea && idea.text ? `<button type="button" class="next-item" id="copy-idea"><b>带回知乎</b><small>把这次的两边对比写成想法草稿，复制后由你发布</small></button>` : ""}
      </div>
      ${asked ? `<header class="card-head"><h3>知乎上可以回答的问题</h3><span class="small muted">挑一个，用这次的结果写一封回答：每条事实带可回溯的出处，复制后由你发布</span></header><div class="card">${asked}<div id="answer-result">${answerHtml()}</div></div>` : ""}`;
    $("#export-md", box).addEventListener("click", exportMarkdown);
    $("#open-history", box).addEventListener("click", openHistory);
    if (idea && idea.text) $("#copy-idea", box).addEventListener("click", async () => { await navigator.clipboard.writeText(idea.text); flash($("#copy-idea", box), "已复制"); });
    $$("#next [data-answer]", box).forEach((b) => b.addEventListener("click", () => writeAnswer(b.dataset.answer, b.dataset.answerUrl || null)));
  }

  // 回到知乎: an answer to one of the listed questions, written from what this run established, every fact tied to
  // an evidence id and rendered into numbered references with links. One model call; the person publishes it.
  function answerHtml() {
    const a = current.answer;
    if (!a) return "";
    if (a.pending) return '<div class="loading">模型在写回答…</div>';
    if (!a.ok) return `<div class="notice">${esc(a.error || "没有给出回答：")}${a.validation ? esc((a.validation.problems || []).join("；")) : ""}</div>`;
    return `<div class="answer-box"><div class="answer-head"><b>回答草稿</b><span class="small muted">${esc(a.question.title || "")}</span></div><pre class="idea" id="answer-text">${esc(a.rendered)}</pre>
      <div class="answer-actions"><button type="button" class="pill-btn" id="copy-answer">复制回答</button><span class="small muted">${esc(a.note || "")}${a.validation && a.validation.attempts > 1 ? " 第一版没过检查，重写了一次。" : ""}</span></div></div>`;
  }
  async function writeAnswer(title, url) {
    const task = current.ev.task, ev = current.ev;
    current.answer = { pending: true, question: { title, url } };
    $("#answer-result", box).innerHTML = answerHtml();
    try {
      current.answer = await api("/api/zhihu/answer-draft", { scenario: task.scenario, market: task.market, question_title: title, question_url: url, task: ev.task, evidence: ev.evidence || [], views: ev.views || {} });
    } catch (error) {
      current.answer = { ok: false, error: `写回答失败：${error.message}`, question: { title, url } };
    }
    $("#answer-result", box).innerHTML = answerHtml();
    const copy = $("#copy-answer", box);
    if (copy) copy.addEventListener("click", async () => { await navigator.clipboard.writeText(current.answer.rendered); flash(copy, "已复制"); });
  }

  function markdown() {
    const ev = current.ev, task = ev.task, v = version(), r = current.checklist;
    const lines = [`# ${task.market_name}${(r && r.artifact_label) || ""}：${task.scenario_name}`, "", `运行编号 ${ev.run_id} · ${ev.seconds}s · ${ev.stats.citations} 处引用 / ${ev.stats.evidence} 条证据`, "", `> 任务：${task.task}`, ""];
    if (v && v.draft) {
      lines.push("## 稿子", "", plainText(v.draft), "", v.unsupported ? "> 只做了语言和用语本地化，没有顾客一侧的证据支撑，发布前请逐句核对。" : "", "");
      const g = showGloss && glossOf(v);  // 对照稿: the Chinese under each sentence, for reading; the copy above is what gets published
      if (g && (g.units || []).some((u) => u.ok)) {
        lines.push("## 稿子的中文意思（读稿用，发布用外文）", "");
        for (const [key, label, type] of FIELDS[artifact()]) {
          const units = g.units.filter((u) => u.field === key);
          if (units.length) lines.push(`**${label}**`, ...units.map((u) => `- ${u.ok ? u.zh : `（没通过核对：${u.problem || ""}）`}${u.orig && u.orig.length ? `（改自原文第 ${u.orig.join("、")} 句）` : ""}`), "");
        }
      }
    }
    if (current.letter && current.letter.ok) lines.push("## 下一封信：" + current.letter.label, "", letterPlain(current.letter.draft), "");
    if (r) lines.push("## 发布前检查", "", r.summary.headline, "", ...r.items.map((it) => `- [${(STATUS[it.status] || STATUS.na)[0]}] ${it.title}：${it.detail}`), "", `> ${r.caveat}`, "");
    lines.push("## 依据", "");
    for (const section of ev.report.sections) lines.push(`### ${section.title}`, "", ...section.paragraphs.map((p) => p.text), "");
    const used = new Set(ev.report.sections.flatMap((s) => s.paragraphs).flatMap((p) => citesOf(p.text)));
    if (v && v.draft) for (const text of Object.values(v.draft).flat()) citesOf(text).forEach((id) => used.add(id));
    if (used.size) lines.push("## 证据", "", ...[...used].map((id) => { const e = (ev.evidence || []).find((x) => x.id === id); return e ? `- **${id}**（${e.kind}）${e.title || ""}${e.text ? `：${String(e.text).replace(/\s+/g, " ").slice(0, 200)}` : ""}${e.url ? ` ${e.url}` : ""}` : `- **${id}**`; }), "");
    return lines.filter((line) => line !== undefined).join("\n");
  }

  function exportMarkdown() {
    const blob = new Blob([markdown()], { type: "text/markdown;charset=utf-8" });
    const link = document.createElement("a");
    link.href = URL.createObjectURL(blob);
    link.download = `Ocean go_${current.ev.task.market}_${current.ev.task.category}_${current.ev.run_id}.md`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  }

  async function openHistory() {
    const drawer = $("#drawer");
    $("#drawer-title").textContent = "历史记录";
    $("#drawer-body").innerHTML = '<div class="loading">读取中…</div>';
    drawer.classList.add("open");
    drawer.setAttribute("aria-hidden", "false");
    try {
      const data = await (await fetch("/api/agent/runs?limit=30")).json();
      const rows = data.runs || [];
      $("#drawer-body").innerHTML = rows.length ? `<div class="small muted">共 ${rows.length} 条。点开一条，页面显示那次的结果；就地改过的稿子不会保存在这里，要用导出留底。</div>` + rows.map((run, i) => `<button type="button" class="run-row" data-run="${esc(run.run_id)}"><b>${esc(run.scenario)} · ${esc(run.market)} · ${esc(run.category)}</b><span class="small">${esc(run.task)}</span><span class="small muted">${esc(run.started_at.replace("T", " "))} · ${run.writer === "llm" ? "大模型撰写" : "模板撰写"} · ${run.ok ? "校验通过" : "校验未通过"} · ${esc(run.seconds)}s</span></button>`).join("") : '<div class="notice off">还没有跑过。</div>';
      $$("#drawer-body [data-run]").forEach((b) => b.addEventListener("click", async () => {
        b.disabled = true;
        try {
          const trace = await (await fetch(`/api/agent/runs/${encodeURIComponent(b.dataset.run)}`)).json();
          $("#drawer-close").click();
          wb.showRun(trace);
        } catch (error) {
          b.disabled = false;
          b.insertAdjacentHTML("beforeend", `<div class="error">${esc(error.message)}</div>`);
        }
      }));
    } catch (error) {
      $("#drawer-body").innerHTML = `<div class="notice">读取失败：${esc(error.message)}</div>`;
    }
  }

  /* ---------- one run, start to finish ---------- */
  function show(ev) {
    disposeRelease?.();
    disposeRelease = null;
    current.ev = ev;
    current.content = (ev.views && ev.views.content) || null;
    current.checklist = null;
    current.editing = false;
    current.reviseOpen = false;
    current.exclude = new Set();
    current.instruction = "";
    current.facts = (ev.task && ev.task.product_facts) || "";
    current.notice = "";
    current.letter = null;
    current.answer = null;
    const draft = current.content && current.content.draft;
    const localized = current.content && current.content.localized;
    current.versions = draft ? [{ draft: JSON.parse(JSON.stringify(draft)), label: "第 1 版", origin: "agent" }]
      : localized && localized.ok && localized.draft  // the run itself fell back to language-only: no receiver side to write from
        ? [{ draft: JSON.parse(JSON.stringify(localized.draft)), alignment: localized.alignment, added: localized.added || 0, omitted: localized.omitted || [], label: "语言本地化", origin: "localize", validation: localized.validation, unsupported: true }]
        : [];
    current.index = 0;
    box.hidden = false;
    const details = `<section class="card deliverable" id="deliverable"></section>
      <section class="card picks" id="picks" hidden></section>
      <div class="result-row"><section class="card checklist-wrap" id="checklist"><div class="loading">检查中…</div></section><aside class="card next" id="next"></aside></div>`;
    const release = window.workbenchRelease;
    if (release?.available(ev)) {
      box.innerHTML = `<div id="release-workflow"></div>
        <details class="card release-details"><summary>商品页精修、发布前检查与知乎经验</summary>
          <div class="release-details-content">${details}</div>
        </details>`;
      disposeRelease = release.mount($("#release-workflow", box), ev);
    } else {
      box.innerHTML = details;
    }
    renderDeliverable();
    renderPicks();
    renderNext();
    if (current.content) { recheck().then(regloss); }
    else $("#checklist", box).innerHTML = '<header class="card-head"><h3>发布前检查</h3></header><div class="notice off">这次没有给文案，没有可检查的稿子。</div>';
  }

  document.addEventListener("workbench:final", (event) => show(event.detail));
  // Past runs are reachable from the chrome at any time, not only from the result of the run in front of you.
  const historyButton = $("#history-btn");
  if (historyButton) historyButton.addEventListener("click", openHistory);
  // A new run empties the report first; the result goes with it.
  new MutationObserver(() => {
    if ($("#agent-report .report-section")) return;
    box.hidden = true;
    disposeRelease?.();
    disposeRelease = null;
  }).observe($("#agent-report"), { childList: true });
})();
