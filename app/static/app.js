/* Ocean go workbench: the agent home plus the drill-down views. Vanilla JS, no build step, no CDN. Every piece of text that comes from data or
   an API goes through esc() before it reaches the page. */
(() => {
  const $ = (selector, root = document) => root.querySelector(selector);
  const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const pct = (x, digits = 1) => (x === null || x === undefined ? "–" : `${(x * 100).toFixed(digits)}%`);
  const num = (x) => (x === null || x === undefined ? "–" : Number(x).toLocaleString("zh-CN"));
  const evidenceTag = (id) => `<span class="tag evidence" data-evidence="${esc(id)}">${esc(id)}</span>`;
  const bar = (share, scale = 1, cls = "") => `<span class="bar share ${cls}"><span style="width:${Math.min(100, (share || 0) * 100 * scale).toFixed(1)}%"></span></span>`;

  const state = { market: "JP", category: "beauty", domestic: "auto", insight: null, health: null, catalog: null, compareMarkets: ["JP", "DE", "CN"], compareMarket: "JP", compareSort: "neg", compare: null, scenario: "ecommerce", scenarios: [], examples: [] };
  let ticket = 0;

  async function api(path, options) {
    const response = await fetch(path, options);
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(body.detail ? JSON.stringify(body.detail) : `${response.status} ${response.statusText}`);
    return body;
  }

  function fail(target, error) {
    $(`#${target}`).innerHTML = `<div class="notice">请求失败：${esc(error.message)}</div>`;
  }

  /* ---------- header ---------- */
  const PROVIDER_NAMES = { bailian: "阿里云百炼", zhipu: "智谱", zhihu: "知乎直答" };
  // One line in the chrome: is the model ready, is Zhihu connected. The counts sit behind it, for whoever wants them.
  function renderStatus() {
    const box = $("#status");
    const h = state.health;
    if (!box || !h) return;
    const models = Object.values(h.sentiment_models || {});
    const provider = h.llm.provider ? `（${PROVIDER_NAMES[h.llm.provider] || h.llm.provider}）` : "";
    const kind = h.llm.configured ? (h.zhihu.configured ? "on" : "part") : "off";
    let short = h.llm.configured ? `大模型已就绪 · ${h.zhihu.configured ? "知乎已连接" : "知乎未连接"}` : "大模型未配置 · 模板模式";
    // The public demo replays recorded runs: say so, and say what those runs really called.
    if (h.replay) short = "展示模式 · 已预填";
    const rows = [
      ...(h.replay ? [[true, "展示信息已填好。点击页面上的运行按钮，即可查看已录制的执行步骤、报告和原文。"]] : []),
      [h.built, h.built ? `评论数据 ${num(h.voice_rows)} 行` : "评论数据未构建"],
      [models.length > 0, `情感模型 ${models.length} 种语言`],
      [h.llm.configured, h.llm.configured ? `大模型 ${h.llm.model}${provider}` : "大模型未配置：只给中文策略稿，不出目标语言稿"],
      [h.zhihu.configured, h.zhihu.configured ? "知乎接口已配置" : "知乎接口未配置：「问过来人」这一步会跳过，报告里写明"],
      [true, `智能体 ${h.agent ? h.agent.tools : "–"} 个工具 · ${h.llm.configured ? "大模型规划" : "规则规划"}`],
    ];
    box.innerHTML = `<button type="button" class="chip status ${kind}" id="status-toggle" aria-expanded="false" title="运行环境">${esc(short)}</button>
      <div class="status-pop" id="status-pop" hidden>${rows.map(([on, text]) => `<div class="chip ${on ? "on" : "off"}">${esc(text)}</div>`).join("")}</div>`;
    $("#status-toggle").addEventListener("click", (event) => {
      event.stopPropagation();
      const pop = $("#status-pop");
      pop.hidden = !pop.hidden;
      $("#status-toggle").setAttribute("aria-expanded", String(!pop.hidden));
    });
  }

  const CATEGORY_LABELS = { beauty: "美妆", home: "家居", wireless: "无线与数码配件", book: "图书", sports: "运动户外", apparel: "服饰", toy: "玩具", pc: "电脑", home_improvement: "家装", kitchen: "厨具", drugstore: "药妆日用", electronics: "电器", shoes: "鞋靴", baby: "母婴", food: "食品", auto: "汽车用品", bags: "箱包", fashion: "时尚" };
  const categoryLabel = (code) => CATEGORY_LABELS[code] ? `${CATEGORY_LABELS[code]}（${code}）` : code;

  function fillSelects() {
    const names = { JP: "日本", DE: "德国", FR: "法国", ES: "西班牙", US: "美国", CN: "中国（对照）", VN: "越南", GLOBAL: "海外社媒样本" };
    $("#market").innerHTML = state.catalog.markets.map((m) => `<option value="${esc(m.market)}" ${m.market === state.market ? "selected" : ""}>${esc(names[m.market] || m.market)}（${num(m.rows)}）</option>`).join("");
    $("#category").innerHTML = state.catalog.categories.map((c) => `<option value="${esc(c.category)}" ${c.category === state.category ? "selected" : ""}>${esc(categoryLabel(c.category))}（${num(c.rows)}）</option>`).join("");
  }

  /* ---------- insights ---------- */
  async function loadInsight(refresh = false) {
    const my = ++ticket;
    $("#insight-body").innerHTML = '<div class="loading">计算中，首次请求这个组合需要几秒…</div>';
    try {
      const d = await api(`/api/insights?market=${encodeURIComponent(state.market)}&category=${encodeURIComponent(state.category)}&domestic=${encodeURIComponent(state.domestic)}${refresh ? "&refresh=1" : ""}`);
      if (my !== ticket) return;
      state.insight = d;
      $("#compute-time").textContent = `缓存于 ${d.generated_at}，计算耗时 ${d.seconds}s`;
      renderInsight(d);
      renderMismatch(d);
      loadDistribution();
    } catch (error) {
      if (my === ticket) fail("insight-body", error);
    }
  }

  let insightEvidenceButton;

  function renderInsight(data) {
    window.renderInsightDashboard($("#insight-body"), data, { esc, pct, num, openEvidence(title, html, opener) {
      insightEvidenceButton = opener;
      $("#drawer-title").textContent = title;
      $("#drawer-body").innerHTML = html;
      $("#drawer").classList.add("open");
      $("#drawer").setAttribute("aria-hidden", "false");
      $("#drawer-close").focus();
    } });
  }

  function renderMismatch(d) {
    const m = d.mismatch;
    if (!m || m.status === "unavailable" || !m.method) {
      $("#mismatch-body").innerHTML = `<div class="notice off">${m && m.reason ? esc(m.reason) : "没有做对照。在上方选择对照来源。"}</div>`;
      return;
    }
    const src = m.domestic_source || {};
    const home = src.source === "zhihu" ? "知乎" : "国内";
    const entries = [...m.both_care, ...m.only_overseas, ...m.only_domestic];
    const maxShare = Math.max(...entries.map((e) => Math.max(e.overseas_share, e.domestic_share)), 0.0001);
    const evid = (list, side) => (list || []).map((e) => `<div class="mm-ev">${side} · ${e.url ? `<a href="${esc(e.url)}" target="_blank" rel="noopener">${esc((e.title || e.excerpt || "").slice(0, 40))}</a>` : `“${esc((e.excerpt || "").slice(0, 60))}”`}${e.votes ? ` · ${num(e.votes)} 赞同` : ""} <span class="id">${esc(e.evidence_id)}</span></div>`).join("");
    const item = (e) => `<div style="margin:10px 0"><b>${esc(e.label_zh)}</b> <span class="id">${esc(e.aspect)}</span>${e.low_sample ? ` <span class="low">国内样本少（${num(e.domestic_mentions)} 条），仅供参考</span>` : ""}
        <div class="small cell-share">${esc(d.market_name)} ${bar(e.overseas_share, 1 / maxShare)} ${pct(e.overseas_share)}</div>
        <div class="small cell-share">${home} ${bar(e.domestic_share, 1 / maxShare)} ${pct(e.domestic_share)}</div>
        <div class="small muted">提及者的负面占比：${esc(d.market_name)} ${pct(e.overseas_neg_share)}，${home} ${pct(e.domestic_neg_share)}</div>
        ${evid((e.overseas_evidence || []).map((x) => ({ ...x, title: `${x.kind === "pain" ? "痛点" : "卖点"} ${x.evidence_id}` })), esc(d.market_name))}${evid(e.domestic_evidence, home)}</div>`;
    const column = (title, list, note) => `<div class="card"><h3>${title}</h3><div class="small muted">${note}</div>${list.length ? list.map(item).join("") : '<div class="muted" style="margin-top:8px">无</div>'}</div>`;
    const sourceNote = src.source === "zhihu"
      ? `<div class="notice ok">国内一端：<b>${esc(src.label)}</b>，${num(m.domestic_rows)} 条（${esc({ live: "实时", partial: "实时，部分查询失败", snapshot: "离线快照" }[src.status] || src.status)}）。两边文本长度不同，所以按声量占比比较。${src.zhihu && src.zhihu.reason ? esc(src.zhihu.reason) : ""}</div>`
      : `<div class="notice off">国内一端：<b>${esc(src.label || "中文亚马逊评论")}</b>，${num(m.domestic_rows)} 条。${src.fallback_reason ? `知乎一端未启用：${esc(src.fallback_reason)}` : ""}</div>`;
    $("#mismatch-body").innerHTML = `
      ${sourceNote}
      <div class="notice ok">${esc(m.method)}。数字是${esc(m.basis_label || "提及率")}。每格下面是两侧的证据，知乎内容可以点回原文。</div>
      <div class="cols3">
        ${column("双端都在意", m.both_care, "核心卖点，保留并前置")}
        ${column(`只有${esc(d.market_name)}在意`, m.only_overseas, "国内没讲，应该补上")}
        ${column(`只有${home}在意`, m.only_domestic, `${esc(d.market_name)}的用户无感，收起来`)}
      </div>
      <h2>负面占比差距最大的维度 <small>两边都至少有 30 条提及时才比较</small></h2>
      <div class="card">${(m.negative_share_gaps || []).length ? `<table><thead><tr><th>维度</th><th class="num">${esc(d.market_name)}负面占比</th><th class="num">${home}负面占比</th><th class="num">差距</th></tr></thead><tbody>
        ${m.negative_share_gaps.map((g) => `<tr><td>${esc(g.label_zh)}</td><td class="num">${pct(g.overseas_neg_share)}</td><td class="num">${pct(g.domestic_neg_share)}</td><td class="num ${g.gap > 0 ? "heat-neg" : ""}">${g.gap > 0 ? "+" : ""}${pct(g.gap)}</td></tr>`).join("")}</tbody></table>` : '<div class="muted">没有可比较的维度</div>'}</div>`;
  }

  /* ---------- agent ---------- */
  // Used only if /api/scenarios cannot be reached; otherwise every scenario, with its examples, comes from there.
  const FALLBACK = {
    id: "ecommerce", verb: "卖货", name: "卖货：跨境电商", official: "跨境电商", sender: "中小跨境卖家", receiver: "海外消费者", subject_label: "品类",
    markets: [{ id: "JP", name: "日本" }, { id: "DE", name: "德国" }, { id: "FR", name: "法国" }, { id: "ES", name: "西班牙" }, { id: "US", name: "美国" }, { id: "VN", name: "越南" }, { id: "GLOBAL", name: "海外社媒样本" }],
    subjects: [{ id: "beauty", name: "美妆" }, { id: "home", name: "家居" }, { id: "wireless", name: "无线与数码配件" }, { id: "apparel", name: "服饰" }],
    examples: [
      { label: "日本站精华上新", task: "我在为日本站准备面部精华上新，原文案「烟酰胺面部精华 30 mL，7 天见效，销量第一」。哪些日语用户反馈能帮我选卖点？请整理 Amazon 商品页和 Instagram Reels 的发布素材。" },
      { label: "越南美妆", task: "想把国货护肤品卖到越南，越南消费者在意什么？平台和物流怎么选？" },
    ],
  };
  const scenarioById = (id) => state.scenarios.find((s) => s.id === id);

  function renderScenarios() {
    const box = $("#agent-scenarios");
    if (!box) return;
    box.innerHTML = state.scenarios.map((s) => `<button type="button" data-scenario="${esc(s.id)}" class="${s.id === state.scenario ? "on" : ""}" aria-pressed="${s.id === state.scenario}" title="${esc(s.sender)} → ${esc(s.receiver)}"><b>${esc(s.verb)}</b>${esc(s.official)}</button>`).join("");
  }

  function selectScenario(id, fillTask = true) {
    const s = scenarioById(id);
    if (!s) return;
    state.scenario = id;
    state.examples = s.examples || [];
    renderScenarios();
    $("#agent-market").innerHTML = '<option value="">自动识别</option>' + (s.markets || []).map((m) => `<option value="${esc(m.id)}">${esc(m.name)}</option>`).join("");
    $("#agent-category").innerHTML = '<option value="">自动识别</option>' + (s.subjects || []).map((x) => `<option value="${esc(x.id)}">${esc(x.name)}</option>`).join("");
    $("#agent-category-label").textContent = s.subject_label || "主题";
    $("#agent-copy-label").textContent = s.copy_label || "文案";
    $("#agent-inquiry-field").hidden = id !== "foreign_trade";
    $("#agent-examples").innerHTML = state.examples.map((x, i) => `<button data-example="${i}">${esc(x.label)}</button>`).join("");
    if (fillTask) fillAgentExample(state.examples[0]);
    updateCompareGate();
    syncPasteHint();
  }

  function fillAgentExample(example) {
    const recorded = state.health?.replay ? example?.recorded : null;
    $("#agent-task").value = example?.task || "";
    $("#agent-question").value = recorded?.question || "";
    $("#agent-inquiry").value = recorded?.inquiry || "";
    $("#agent-copy").value = recorded?.product_text || "";
    $("#agent-facts").value = recorded?.product_facts || "";
    $("#agent-market").value = recorded?.market || "";
    $("#agent-category").value = recorded?.category || "";
  }

  /* ---------- two ways in: one sentence, or the copy in its own box ---------- */
  // Only the pane on screen is sent. The other keeps what was typed in it, so switching back and forth loses nothing;
  // the sentence stays as the task either way, so a question written in it is still read.
  let inputMode = "line";
  const paneValue = (selector) => { const el = $(selector); return el && el.value.trim() ? el.value.trim() : null; };

  function setMode(mode) {
    inputMode = mode;
    document.querySelectorAll("#input-modes .mode").forEach((b) => { const on = b.dataset.mode === mode; b.classList.toggle("on", on); b.setAttribute("aria-pressed", String(on)); });
    $("#pane-line").hidden = mode !== "line";
    $("#pane-paste").hidden = mode !== "paste";
    if (mode === "paste") prefillPaste();
    syncPasteHint();
  }

  // The example sentences put the copy, and for 接单 the inquiry, in 「」. A few characters before the opening quote say
  // which is which; without them, 接单's inquiry is the one written in Latin letters.
  function prefillPaste() {
    const parts = [];
    const pattern = /([^「」”]{0,14})[「“]([^」”]{6,})[」”]/g;
    let match;
    while ((match = pattern.exec($("#agent-task").value))) parts.push({ before: match[1], text: match[2] });
    if (!parts.length) return;
    const trade = state.scenario === "foreign_trade";
    let copyPart = parts.find((p) => /文案|草稿|开发信|推广/.test(p.before));
    let inquiryPart = parts.find((p) => /询盘|来信|邮件/.test(p.before));
    if (!copyPart && !inquiryPart && parts.length === 1 && !trade) copyPart = parts[0];
    if (trade && !inquiryPart) inquiryPart = parts.find((p) => p !== copyPart && /[A-Za-z]{4,}/.test(p.text)) || parts.find((p) => p !== copyPart);
    if (trade && !copyPart) copyPart = parts.find((p) => p !== inquiryPart && !/[A-Za-z]{4,}/.test(p.text));
    const copy = $("#agent-copy"), inquiry = $("#agent-inquiry");
    if (copy && !copy.value.trim() && copyPart) copy.value = copyPart.text;
    if (inquiry && !inquiry.value.trim() && inquiryPart) inquiry.value = inquiryPart.text;
  }

  // What the paste pane still needs before a run can start: the copy, or for 接单 the inquiry itself.
  function pasteMissing() {
    if (state.scenario === "foreign_trade") return paneValue("#agent-inquiry") ? "" : "先贴采购商的询盘，Ocean go 才知道要回什么。";
    return paneValue("#agent-copy") ? "" : "先贴一段要改的文案，Ocean go 才能改写它。";
  }
  function syncPasteHint() {
    const hint = $("#paste-hint");
    if (hint) hint.hidden = !(hint.classList.contains("shown") && inputMode === "paste" && pasteMissing());
  }
  function showPasteHint() {
    const hint = $("#paste-hint");
    if (!hint) return;
    hint.textContent = pasteMissing();
    hint.classList.add("shown");
    syncPasteHint();
  }
  const CITE = /\[([A-Za-z0-9_:\-]+(?:\s*[,，、]\s*[A-Za-z0-9_:\-]+)*)\]/g;
  const agent = { evidence: {}, running: false, last: null };
  const withCites = (text) => esc(text).replace(CITE, (_, group) => group.split(/\s*[,，、]\s*/).map((id) => `<span class="cite ${id.startsWith("ZH-") ? "zhihu" : ""} ${agent.evidence[id] || !agent.last ? "" : "bad"}" data-cite="${esc(id)}">${esc(id)}</span>`).join(""));
  const STATUS = { ok: "完成", degraded: "降级", skipped: "跳过", error: "失败", running: "进行中" };

  const clip = (text, n) => {
    if (text.length <= n) return text;
    const cut = text.slice(0, n);
    const open = cut.lastIndexOf("[");
    return (open > cut.lastIndexOf("]") ? cut.slice(0, open) : cut) + "…";
  };

  function stepHtml(e) {
    const summary = e.summary || "";
    const short = clip(summary, 220);
    const body = summary
      ? `<div class="sum" data-raw="${esc(short)}">${withCites(short)}</div>${short !== summary ? `<details><summary>展开全部</summary><div class="sum" data-raw="${esc(summary)}">${withCites(summary)}</div></details>` : ""}`
      : "";
    return `<div class="step ${esc(e.status)}" data-tool="${esc(e.tool)}"><div class="head">${esc(e.title)} <span class="pill ${esc(e.status)}">${STATUS[e.status] || esc(e.status)}</span>${e.zhihu ? '<span class="pill zhihu">知乎能力</span>' : ""}${e.seconds !== undefined ? `<span class="pill secs">${e.seconds}s</span>` : ""}</div>
      <div class="why">${esc(e.why || "")}</div>${body}${e.note ? `<div class="note">${esc(e.note)}</div>` : ""}</div>`;
  }

  function onEvent(ev) {
    const box = $("#agent-steps");
    $("#agent-clock").textContent = `${ev.t ?? ""}s`;
    if (ev.type === "task") {
      const r = ev.task.readings || {};
      $("#agent-brain").textContent = ev.brain_label;
      box.innerHTML = `<div class="step meta">识别：${esc(ev.task.scenario_name)}（${esc(r.scenario)}）· ${esc(ev.task.market_name)}（${esc(r.market)}）· ${esc(ev.task.category_name)}（${esc(r.category)}）· 文案${ev.task.product_text ? `（${esc(r.product_text)}）` : "未提供"}${ev.task.inquiry ? ` · 询盘（${esc(r.inquiry)}）` : ""}${ev.task.product_facts ? ` · 产品事实（${esc(r.product_facts)}）` : ""} · 问题（${esc(r.question)}）：${esc(ev.task.question)}</div>`;
    } else if (ev.type === "plan") {
      box.insertAdjacentHTML("beforeend", `<div class="step meta">${ev.mode === "llm" ? "大模型自主规划工具调用" : `规则规划 ${ev.steps.length} 步：${ev.steps.map((s) => esc(s.title)).join(" → ")}`}</div>`);
    } else if (ev.type === "tool_start") {
      box.insertAdjacentHTML("beforeend", stepHtml({ ...ev, status: "running" }));
    } else if (ev.type === "tool_end") {
      const running = [...box.querySelectorAll(".step.running")].find((el) => el.dataset.tool === ev.tool);
      if (running) running.outerHTML = stepHtml(ev); else box.insertAdjacentHTML("beforeend", stepHtml(ev));
    } else if (ev.type === "reflect") {  // the plan changed on what a step found (app/agent/reflect.py)
      box.insertAdjacentHTML("beforeend", `<div class="step meta reflect"><b>边做边调整</b>　${esc(ev.reason)} → ${ev.action === "add" ? "加一步" : "调整"}「${esc(ev.title)}」</div>`);
    } else if (["thought", "guardrail", "fallback", "compose", "tool_skip"].includes(ev.type)) {
      const label = { thought: "规划说明", guardrail: "护栏", fallback: "回退", compose: "撰写", tool_skip: "去重" }[ev.type];
      box.insertAdjacentHTML("beforeend", `<div class="step meta"><b>${label}</b>　${esc(ev.text || ev.message)}</div>`);
    } else if (ev.type === "validate") {
      const v = ev.validation;
      box.insertAdjacentHTML("beforeend", `<div class="step meta"><b>引用校验</b>　${v.ok ? `通过：${v.citations} 个引用全部可回溯` : `未通过：${esc(v.problems.join("；"))}`}${ev.fallback_reason ? `<br>${esc(ev.fallback_reason)}` : ""}</div>`);
    } else if (ev.type === "final") {
      renderFinal(ev);
    } else if (ev.type === "error") {
      box.insertAdjacentHTML("beforeend", `<div class="step error"><div class="head">出错</div><div class="sum">${esc(ev.message)}</div></div>`);
    }
    box.scrollTop = box.scrollHeight;
  }

  function renderFinal(ev) {
    agent.last = ev;
    agent.evidence = Object.fromEntries((ev.evidence || []).map((e) => [e.id, e]));
    document.querySelectorAll("#agent-steps .sum").forEach((el) => { el.innerHTML = withCites(el.dataset.raw || el.textContent); });
    // The generated copy in full is drawn by result.js; the one-line form the report carries is then left out.
    const fullDraft = !!(ev.views && ev.views.content && ev.views.content.draft);
    const paragraphs = (s) => s.paragraphs.filter((p) => !(fullDraft && s.id === "copy" && p.text.startsWith("目标语言草稿：")));
    const sections = ev.report.sections.filter(section => ev.views?.research?.goal !== "qualification" || section.id !== "copy")
      .map((s) => `<div class="card report-section ${esc(s.id)}"><h3>${esc(s.title)}</h3>${paragraphs(s).map((p) => `<p>${withCites(p.text)}</p>`).join("") || '<p class="muted">无</p>'}</div>`).join("");
    const writer = ev.report.writer === "llm" ? "大模型撰写，已通过引用校验" : "模板撰写（每句话都由工具结果生成）";
    $("#agent-report").innerHTML = `<div class="notice ${ev.validation.ok ? "ok" : ""}">${esc(ev.task.scenario_name)} · ${esc(ev.task.market_name)} · ${esc(ev.task.category_name)}　${writer}　·　${ev.stats.citations} 处引用 / ${ev.stats.evidence} 条证据 · ${ev.stats.tool_calls} 个工具步骤（其中 ${ev.stats.zhihu_calls} 个涉及知乎能力）· ${ev.seconds}s</div>${sections}`;
    const s = ev.stats;
    const drillable = ev.task.scenario === "ecommerce";  // the drill-down pages read the review table, which only 卖货 has
    $("#agent-audit").innerHTML = `<div class="card audit"><h3>审计</h3><dl>
      <dt>运行编号</dt><dd><code>${esc(ev.run_id)}</code>　<a href="/api/agent/runs/${encodeURIComponent(ev.run_id)}" target="_blank" rel="noopener">完整轨迹 JSON</a></dd>
      <dt>引用校验</dt><dd>${ev.validation.ok ? "通过" : esc(ev.validation.problems.join("；"))}（${ev.validation.resolved}/${ev.validation.citations} 可回溯）</dd>
      <dt>降级或跳过</dt><dd>${s.degraded.length ? s.degraded.map(esc).join("、") : "无"}</dd>
      <dt>下钻</dt><dd>${drillable ? '<a href="#mismatch" data-drill="mismatch">错位卡</a> · <a href="#insight" data-drill="insight">评论洞察</a> · <a href="#content" data-drill="content">改文案</a> · <a href="#distribution" data-drill="distribution">怎么发</a>' : '<span class="muted">下钻页面目前只覆盖卖货场景；这个场景的证据都在报告的方括号编号里。</span>'}</dd>
    </dl></div>`;
    $("#agent-audit").querySelectorAll("[data-drill]").forEach((a) => a.addEventListener("click", async (e) => {
      e.preventDefault();
      state.market = ev.task.market; state.category = ev.task.category;
      $("#market").value = state.market; $("#category").value = state.category;
      if (a.dataset.drill === "content" && ev.task.product_text) $("#product-text").value = ev.task.product_text;
      state.generatedOnce = false;
      showView(a.dataset.drill);
      await loadInsight();
    }));
    document.dispatchEvent(new CustomEvent("workbench:final", { detail: ev }));  // result.js draws the copy, the checks and what comes next
  }

  // What result.js needs from this file. showRun() opens a run saved under build/agent_runs as if it had just finished:
  // the trace on disk holds everything the final event did, except the final event itself.
  const finalEventOf = (trace) => ({ type: "final", run_id: trace.run_id, report: trace.report, validation: trace.validation, evidence: trace.evidence || [], stats: trace.stats, seconds: trace.seconds, views: trace.views || {}, task: trace.task });
  // The list of Zhihu questions this person could answer (distribution.zhihu_questions); each page wraps it in its own heading.
  // With `withButtons` every question gets a button that writes an answer from this run's evidence (result.js).
  const questionsList = (q, withButtons = false) => !(q && q.questions && q.questions.length) ? "" : `<ul class="plain questions">${q.questions.map((x) => `<li><a href="${esc(x.url)}" target="_blank" rel="noopener">${esc(x.title)}</a> <span class="muted small">${esc(x.votes ? `问过来人召回的回答有 ${num(x.votes)} 个赞同` : x.via)}</span>${withButtons ? `<button type="button" class="pill-btn answer-btn" data-answer="${esc(x.title)}" data-answer-url="${esc(x.url)}">用这次的结果写回答</button>` : ""}</li>`).join("")}</ul>`;
  const followups = (scenarioId) => { const s = scenarioById(scenarioId); return (s && s.followups) || []; };  // the next letter after a reply (接单)
  window.workbench = {
    esc, withCites, finalEventOf, questionsList, followups, num, pct,
    lastRun: () => agent.last,
    // evidence a follow-up found joins the run's, so its [ids] open in the same drawer
    addEvidence(items) { for (const item of items || []) agent.evidence[item.id] = item; },
    // a follow-up that changes the market or the product runs the task again (agent_plus.js)
    async rerun(payload, progress) {
      if (!payload.research_goal) showView("agent");
      return runAgent({ ...payload, use_llm: !!(state.health && state.health.llm && state.health.llm.configured) }, progress);
    },
    llmConfigured: () => !!(state.health && state.health.llm && state.health.llm.configured),  // the service, whatever a run was allowed to use
    resetDemoTask() {
      if (!state.health?.replay) return false;
      fillAgentExample(state.examples[0]);
      return true;
    },
    startOwnCopy() {
      if (state.health?.replay) {
        fillAgentExample(state.examples[0]);
        setMode("paste");
        return;
      }
      const task = $("#agent-task"), copy = $("#agent-copy"), facts = $("#agent-facts");
      const example = state.examples.find((item) => item.task === task.value);
      if (example) {
        task.value = "";
        if (copy.value === example.product_text) copy.value = "";
        if (facts.value === example.product_facts) facts.value = "";
      }
      setMode("paste");
    },
    showRun(trace) {
      const ev = finalEventOf(trace);
      agent.running = false; agent.last = null; agent.evidence = {};
      $("#agent-run").disabled = false;
      if (state.health?.replay && ev.views?.research) selectScenario(trace.task.scenario, true);
      else restoreForm(trace);
      const r = trace.task.readings || {};
      $("#agent-brain").textContent = (trace.llm && trace.llm.used) ? `大模型规划（${trace.llm.model || ""}）` : "规则规划";
      $("#agent-clock").textContent = `${trace.seconds ?? ""}s`;
      $("#agent-steps").innerHTML = `<div class="step meta">识别：${esc(trace.task.scenario_name)}（${esc(r.scenario)}）· ${esc(trace.task.market_name)}（${esc(r.market)}）· ${esc(trace.task.category_name)}（${esc(r.category)}）</div>` + (trace.steps || []).map(stepHtml).join("");
      renderFinal(ev);
      showView(ev.views?.research ? "insight" : "agent");
      window.scrollTo({ top: 0, behavior: "smooth" });
    },
  };

  // Opening a past run puts its inputs back into the ask panel, so it can be run again or tweaked from there.
  function restoreForm(trace) {
    const task = trace.task || {};
    if (scenarioById(task.scenario)) selectScenario(task.scenario, false);
    $("#agent-task").value = task.task || "";
    $("#agent-copy").value = task.product_text || "";
    $("#agent-inquiry").value = task.inquiry || "";
    $("#agent-question").value = task.question || "";
    $("#agent-facts").value = task.product_facts || "";
    const pick = (selector, value) => { const el = $(selector); if (el && value && [...el.options].some((o) => o.value === value)) el.value = value; };
    pick("#agent-market", task.market);
    pick("#agent-category", task.category);
    setMode(task.task ? "line" : "paste");
  }

  async function runAgent(override, progress) {
    if (agent.running) throw new Error("已有任务正在运行，请等待结束。");
    if (!override && inputMode === "paste" && pasteMissing()) {  // nothing to work on yet: say what is missing and put the cursor there
      showPasteHint();
      const first = state.scenario === "foreign_trade" ? $("#agent-inquiry") : $("#agent-copy");
      if (first) first.focus();
      return;
    }
    agent.running = true; agent.last = null; agent.evidence = {};
    const button = $("#agent-run");
    button.disabled = true;
    $("#agent-steps").innerHTML = '<div class="loading">理解任务…</div>';
    $("#agent-report").innerHTML = '<div class="card loading">智能体正在工作，报告会在所有步骤完成后出现…</div>';
    $("#agent-audit").innerHTML = "";
    const paste = inputMode === "paste";  // the hidden pane is not sent
    const body = override || { task: $("#agent-task").value, scenario: state.scenario, market: $("#agent-market").value || null, category: $("#agent-category").value || null, product_text: paste ? paneValue("#agent-copy") : null, product_facts: paneValue("#agent-facts"), question: paste ? paneValue("#agent-question") : null, inquiry: paste ? paneValue("#agent-inquiry") : null, use_llm: $("#agent-llm").checked };
    let final;
    const receive = (line) => {
      const event = JSON.parse(line);
      if (override && event.type === "error") throw new Error(event.message);
      if (event.type === "final") final = event;
      onEvent(event);
      progress?.(event);
    };
    try {
      const response = await fetch("/api/agent/stream", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      if (!response.ok) { const b = await response.json().catch(() => ({})); throw new Error(b.detail ? JSON.stringify(b.detail) : `${response.status}`); }
      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        let cut;
        while ((cut = buffer.indexOf("\n")) >= 0) {
          const line = buffer.slice(0, cut).trim();
          buffer = buffer.slice(cut + 1);
          if (line) receive(line);
        }
      }
      if (buffer.trim()) receive(buffer);
      if (override && !final) throw new Error("本次调研没有返回完整结果，请重试。");
      return final;
    } catch (error) {
      $("#agent-report").innerHTML = `<div class="notice">运行失败：${esc(error.message)}</div>`;
      if (override) throw error;
    } finally {
      agent.running = false;
      button.disabled = false;
    }
  }

  function openEvidence(id, evidence = agent.evidence) {
    const items = Object.values(evidence);
    if (!items.length) return;
    const card = (e) => `<div class="ev ${e.id === id ? "focus" : ""}" id="drawer-${esc(e.id)}"><div class="k">${esc({ audience: "同类商品评论摘录", cluster: "评论聚类", praise: "好评原话", quote: "评论原话", cell: "错位卡格子", zhihu: "知乎", web: "全网搜索", inquiry: "询盘原文", rule: "宣称规则", note: "用语提示", norm: "文化规范", platform: "分发规则", zhihu_question: "知乎问题", step: "步骤状态", seller_terms: "卖家文案高频词" }[e.kind] || e.kind)} · <span class="id">${esc(e.id)}</span>${e.votes ? ` · ${num(e.votes)} 赞同` : ""}${e.authority ? ` · 权威等级 ${esc(e.authority)}` : ""}</div>
      <div><b>${esc(e.title)}</b></div>${e.text ? `<div>${esc(e.text)}</div>` : ""}${e.voice_id ? `<div class="small muted">${esc(e.source)} · ${esc(e.voice_id)}</div>` : ""}${e.url ? `<div><a href="${esc(e.url)}" target="_blank" rel="noopener">打开原文</a></div>` : ""}${(e.refs || []).length ? `<div class="small muted">依据：${e.refs.map((r) => `<span class="cite" data-cite="${esc(r)}">${esc(r)}</span>`).join("")}</div>` : ""}</div>`;
    const target = evidence[id];
    $("#drawer-title").textContent = target ? "证据" : `找不到证据 ${id}`;
    const related = target && target.refs ? target.refs.map((r) => evidence[r]).filter(Boolean) : [];
    $("#drawer-body").innerHTML = (target ? card(target) + related.map(card).join("") : `<div class="notice">编号 ${esc(id)} 不在本次运行的证据账本里。</div>`)
      + `<details><summary class="small muted">本次运行的全部 ${items.length} 条证据</summary>${items.map(card).join("")}</details>`;
    $("#drawer").classList.add("open");
    $("#drawer").setAttribute("aria-hidden", "false");
    if (state.health && state.health.llm && state.health.llm.configured) glossDrawer([target, ...related]);  // the Chinese under a quote in another language
  }

  // A quote in Japanese, German, English… is as unreadable to the person as the draft was: the same programme-checked
  // gloss, fetched for what the drawer shows and kept for the run.
  const looksForeign = (text) => /[\u3040-\u30ff]/.test(text) || ((String(text).match(/[A-Za-z\u00C0-\u024F]/g) || []).length > String(text).length * 0.3);
  const glossCache = new Map();
  async function glossDrawer(items) {
    const texts = [...new Set(items.filter((e) => e && e.text && looksForeign(e.text)).map((e) => e.text.slice(0, 600)))].filter((text) => !glossCache.has(text));
    if (texts.length) {
      try {
        const r = await (await fetch("/api/gloss/quotes", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ texts, language: "外文" }) })).json();
        texts.forEach((text, i) => glossCache.set(text, r.glosses && r.glosses[i + 1] && r.glosses[i + 1].ok ? r.glosses[i + 1].zh : ""));
      } catch (error) {
        texts.forEach((text) => glossCache.set(text, ""));
      }
    }
    $$("#drawer-body .ev").forEach((el) => {
      const e = agent.evidence[el.id.replace(/^drawer-/, "")];
      if (!e || !e.text || !looksForeign(e.text) || $(".zh", el)) return;
      const zh = glossCache.get(e.text.slice(0, 600));
      if (zh) el.insertAdjacentHTML("beforeend", `<div class="zh small">中文意思：${esc(zh)}</div>`);
    });
  }

  /* ---------- compare: the decision layer ----------
     The page answers only what the corpus can answer: within one market, where the negative voice
     concentrates; cross markets only ranks are compared, because MARC's balanced sampling flattens every
     market's absolute rates. 迎客 has no market decision to make and loses the entrance; 接单 keeps only
     the evidence drill-down. */
  const compareMode = () => (state.scenario === "gba_life" ? "off" : state.scenario === "foreign_trade" ? "evidence" : "decision");

  function updateCompareGate() {
    const tab = document.querySelector('button[data-view="compare"]');
    if (tab) tab.hidden = compareMode() === "off";
    const view = $("#view-compare");
    if (compareMode() === "off" && view && view.classList.contains("active")) showView("agent");
  }

  async function loadCompare() {
    const body = $("#compare-body");
    const markets = (state.catalog.markets || []).filter((m) => m.market !== "GLOBAL");
    const pickerTitle = compareMode() === "evidence" ? "选择市场（一次看一个）" : "选择要对比的市场";
    body.innerHTML = `<div class="card"><h3>${pickerTitle} <small class="muted">海外社媒样本（GLOBAL）不参与：混国籍样本</small></h3>
      <div class="mkt-pick">${markets.map((m) => `<button data-market="${esc(m.market)}" class="${state.compareMarkets.includes(m.market) ? "on" : ""}">${esc(m.market)}</button>`).join("")}</div>
      <div id="compare-table" class="small muted">加载中…</div></div>`;
    body.querySelectorAll("button[data-market]").forEach((b) => b.addEventListener("click", () => {
      const m = b.dataset.market;
      state.compareMarkets = state.compareMarkets.includes(m) ? state.compareMarkets.filter((x) => x !== m) : [...state.compareMarkets, m];
      b.classList.toggle("on");
      drawCompare();
    }));
    await drawCompare();
  }

  async function drawCompare() {
    const table = $("#compare-table");
    if (!table) return;
    const mode = compareMode();
    if (mode === "off") {
      table.innerHTML = '<div class="notice off">迎客场景没有多市场的选品决策：港澳顾客的一侧靠全网搜索，结论直接在错位卡里，这里不做对比。</div>';
      return;
    }
    if (!state.compareMarkets.length) { table.innerHTML = '<div class="muted">至少选一个市场</div>'; return; }
    try {
      const c = await api(`/api/compare?category=${encodeURIComponent(state.category)}&markets=${encodeURIComponent(state.compareMarkets.join(","))}`);
      state.compare = c;
      if (!c.markets.includes(state.compareMarket)) state.compareMarket = c.markets.find((m) => c.rows[m] > 0) || c.markets[0];
      if (mode === "evidence") renderEvidenceCompare(c);
      else renderDecisionCompare(c);
    } catch (error) {
      table.innerHTML = `<div class="error">${esc(error.message)}</div>`;
    }
  }

  const starBar = (dist) => {
    const colors = { 1: "var(--neg)", 2: "var(--neg)", 3: "var(--neu)", 4: "var(--pos)", 5: "var(--pos)" };
    const cells = dist.stars;
    return `<div class="stack" title="${Object.keys(cells).map((s) => `${s} 星 ${pct(cells[s].p)}`).join("，")}">
      ${Object.keys(cells).sort().map((s) => `<span style="width:${((cells[s].p || 0) * 100).toFixed(2)}%;background:${colors[s]}" title="${s} 星 ${num(cells[s].n)} 条"></span>`).join("")}</div>
      <div class="legend">${Object.keys(cells).sort().map((s) => `<span><i style="background:${colors[s]}"></i>${s}星 ${pct(cells[s].p)}</span>`).join("")}</div>`;
  };

  function renderDecisionCompare(c) {
    const dropped = Object.entries(c.dropped_markets || {}).map(([m, why]) => `${esc(m)}（${esc(why)}）`).join("，");
    const banner = `<div class="notice warn"><b>先说清口径。</b>${esc(c.sampling_note)} 维度词典是 v${esc(c.dict_version)}（${esc(c.dict_note)}）${dropped ? `。不进对比：${dropped}` : ""}</div>`;

    const starCards = c.markets.filter((m) => c.meta[m].star_dist).map((m) => {
      const meta = c.meta[m];
      const flag = meta.mixed_sample ? '<span class="low">混了多个来源，口径不一致</span>' : "";
      return `<div class="card slim"><h3>${esc(meta.name)} <span class="muted small">${num(meta.n)} 条有评分</span> ${flag}</h3>
        ${starBar(meta.star_dist)}
        <div class="small muted">各星级对 20% 的最大偏差 ${pct(meta.star_deviation, 1)}${meta.balanced_sample ? "：接近拉平，平衡采样的直接证据" : ""}</div></div>`;
    }).join("");
    const starsEmpty = c.markets.filter((m) => c.meta[m].star_dist).length ? "" : '<div class="muted">选中的市场没有带评分的语料</div>';
    const stars = `<h2>星级分布实证 <small>1–2 星都在 20% 附近，说明语料被平衡采样拉平——这就是跨市场不比绝对负面率的原因</small></h2><div class="grid two">${starCards}${starsEmpty}</div>`;

    const rankBlock = c.markets.filter((m) => c.rows[m] > 0).map((m) => {
      const w = c.within_market[m];
      const chosen = m === state.compareMarket;
      return `<button class="cmp-mkt ${chosen ? "on" : ""}" data-rankmkt="${esc(m)}">${esc(c.market_names[m])}</button>${chosen ? renderRankList(c, m) : ""}`;
    }).join("");

    const hyp = c.hypotheses[state.compareMarket] || [];
    const hypCards = hyp.map((h, i) => `<div class="card cmp-hyp">
        <h3><span class="tag">${i + 1}</span> ${esc(h.label_zh)}${h.low_sample ? ' <span class="low">样本少</span>' : ""} ${h.evidence_id ? `<button class="pill-btn cmp-quote" data-hyp="${i}">看原话</button>` : ""}</h3>
        <div class="cmp-part"><span class="cmp-k">语料信号</span><div>${esc(h.signal)}</div></div>
        <div class="cmp-part"><span class="cmp-k">机会假设</span><div>${esc(h.hypothesis)}</div></div>
        <div class="cmp-part"><span class="cmp-k">验证与停止线</span><div>${esc(h.verify)}<br><b>停止条件：</b>若${esc(h.stop.trigger)}（${esc(h.stop.threshold)}），则${esc(h.stop.action)}。</div></div>
      </div>`).join("") || '<div class="muted">这个市场没有负面信号可展开</div>';

    const flags = `<div class="card"><ul class="plain">${(c.red_flags || []).map((f) => `<li class="cmp-flag ${esc(f.level)}"><i></i>${esc(f.text)}</li>`).join("")}</ul></div>`;

    const labelOf = {};
    c.markets.forEach((m) => ((c.within_market[m] || {}).rank || []).forEach((r) => { labelOf[r.aspect] = labelOf[r.aspect] || r.label_zh; }));
    const matrixRows = c.rank_matrix.aspects.map((aspect) => `<tr><td>${esc(labelOf[aspect] || aspect)}</td>${c.markets.map((m) => {
      const cell = c.rank_matrix.cells[aspect][m];
      return `<td class="num">${cell ? `<span class="cmp-ranknum">${cell.neg_rank}</span><span class="cmp-ranknum dim">提${cell.mention_rank ?? "–"}</span>${cell.low_sample ? '<span class="low">*</span>' : ""}` : "—"}</td>`;
    }).join("")}</tr>`).join("");
    const matrix = `<h2>跨市场位次并排 <small>只比每个市场内部的位次（负 = 负面声音位次，提 = 提及位次；1 = 最靠前），不比绝对百分比。* = 负面提及 &lt; 30 条，位次不稳</small></h2>
      <div class="card"><table class="cmp-matrix"><thead><tr><th>维度</th>${c.rank_matrix.columns.map((col) => `<th class="num">${esc(col.name)}</th>`).join("")}</tr></thead><tbody>${matrixRows}</tbody></table>
      <div class="small muted" style="margin-top:6px">${esc(c.rank_matrix.note)}</div></div>`;

    $("#compare-table").innerHTML = `${banner}${stars}<h2 id="cmp-rank-head"></h2>${rankBlock}<h2>机会假设三段式 <small>语料只给信号和方向；假设要人验证，每条都带停止线</small></h2>${hypCards}<h2>数据可靠性红旗 <small>这个页面答不了的，都摊在这里</small></h2>${flags}${matrix}
      <div class="small muted" style="margin-top:8px">每个市场分析的文本数：${c.markets.map((m) => `${esc(c.market_names[m])} ${num(c.rows[m])}`).join("，")}。${esc(c.meta[state.compareMarket] ? c.meta[state.compareMarket].time_note : "")}</div>`;

    $("#compare-table").querySelectorAll("[data-rankmkt]").forEach((b) => b.addEventListener("click", () => { state.compareMarket = b.dataset.rankmkt; renderDecisionCompare(c); }));
    $("#compare-table").querySelectorAll(".cmp-sort").forEach((b) => b.addEventListener("click", () => { state.compareSort = b.dataset.sort; renderDecisionCompare(c); }));
    $("#compare-table").querySelectorAll(".cmp-quote-btn").forEach((b) => b.addEventListener("click", () => {
      const entry = c.within_market[state.compareMarket].rank[+b.dataset.entry];
      openCompareEvidence(`${c.market_names[state.compareMarket]} · ${entry.label_zh}`, entry.examples);
    }));
    $("#compare-table").querySelectorAll(".cmp-quote").forEach((b) => b.addEventListener("click", () => {
      const h = c.hypotheses[state.compareMarket][+b.dataset.hyp];
      const entry = (c.within_market[state.compareMarket].rank || []).find((r) => r.aspect === h.aspect);
      openCompareEvidence(`${h.market_name} · ${h.label_zh}`, entry ? entry.examples : []);
    }));
    renderRankHead(c);
  }

  const COMPARE_SORTS = { neg: "负面提及数", share: "提及率", neg_share: "负面占比（市场内）" };

  function renderRankHead(c) {
    const head = $("#cmp-rank-head");
    if (!head) return;
    const w = c.within_market[state.compareMarket] || {};
    head.innerHTML = `${esc(w.title || "")} <small>${esc(w.method || "")}</small>`;
  }

  function renderRankList(c, market) {
    const w = c.within_market[market];
    const sorts = Object.entries(COMPARE_SORTS).map(([k, label]) => `<button class="cmp-sort ${state.compareSort === k ? "on" : ""}" data-sort="${k}">${label}</button>`).join("");
    const sorted = [...w.rank].sort((a, b) => (b[state.compareSort] ?? -1) - (a[state.compareSort] ?? -1));
    const max = Math.max(...sorted.map((r) => r[state.compareSort] || 0), 0.0001);
    if (!sorted.length) return `<div class="cmp-panel"><div class="notice off">${esc(w.reason || "这个市场没有负面信号")}</div></div>`;
    const shown = sorted.slice(0, 8);
    const rest = sorted.slice(8);
    const row = (r) => `<div class="cmp-row">
        <span class="cmp-ranknum big">${r.rank}</span>
        <div class="cmp-row-main">
          <b>${esc(r.label_zh)}</b>${r.low_sample ? '<span class="low">负面提及 < 30 条，位次不稳</span>' : ""}${r.negated ? `<span class="muted small">已排除夸奖式否定 ${num(r.negated)} 条</span>` : ""}
          <div class="small cell-share">${bar(r[state.compareSort], 1 / max, state.compareSort === "neg_share" ? "neg" : "")} <b>${state.compareSort === "neg" ? num(r.neg) : pct(r[state.compareSort])}</b> ${state.compareSort === "neg" ? "条负面提及" : COMPARE_SORTS[state.compareSort]} · 占全部负面提及 ${pct(r.neg_of_all_neg)}</div>
        </div>
        ${r.examples.length ? `<button class="pill-btn cmp-quote-btn" data-entry="${w.rank.indexOf(r)}">看原话 ${r.examples.length}</button>` : ""}
      </div>`;
    return `<div class="cmp-panel">
        <div class="cmp-meta small muted">${esc(c.signal_label)} · ${num(w.n)} 条文本，其中负面 ${num(w.neg_rows)} 条 · ${esc(c.meta[market].time_note)}</div>
        <div class="cmp-sorts">${sorts}</div>
        ${shown.map(row).join("")}
        ${rest.length ? `<details><summary class="small muted">其余 ${rest.length} 个维度</summary>${rest.map(row).join("")}</details>` : ""}
      </div>`;
  }

  function renderEvidenceCompare(c) {
    const market = state.compareMarket;
    const w = c.within_market[market] || { rank: [] };
    const chips = w.rank.length
      ? w.rank.map((r) => `<button class="cmp-aspect" data-aspect="${esc(r.aspect)}">${esc(r.label_zh)} <span class="muted small">${num(r.mentions)}</span></button>`).join("")
      : '<div class="muted">这个市场没有消费者评论语料，只有商品文案。</div>';
    $("#compare-table").innerHTML = `
      <div class="notice warn"><b>口径。</b>这里只有证据查询，没有排行：语料按星级平衡采样，跨市场比较绝对负面率不可比。${esc(c.meta[market] ? c.meta[market].time_note : "")}</div>
      <div class="cmp-mkt-row">${c.markets.filter((m) => c.rows[m] > 0).map((m) => `<button class="cmp-mkt ${m === market ? "on" : ""}" data-rankmkt="${esc(m)}">${esc(c.market_names[m])}</button>`).join("")}</div>
      <h2>这个市场的买家在谈什么 <small>${esc(c.category_name)} · 点一个维度看原话与链接，回复询盘时逐条核对</small></h2>
      <div class="card"><div class="tags cmp-chips">${chips}</div></div>`;
    $("#compare-table").querySelectorAll("[data-rankmkt]").forEach((b) => b.addEventListener("click", () => { state.compareMarket = b.dataset.rankmkt; renderEvidenceCompare(c); }));
    $("#compare-table").querySelectorAll("[data-aspect]").forEach((b) => b.addEventListener("click", () => {
      const entry = (w.rank || []).find((r) => r.aspect === b.dataset.aspect);
      if (entry) openCompareEvidence(`${c.market_names[market]} · ${entry.label_zh}`, entry.examples);
    }));
  }

  function openCompareEvidence(title, examples) {
    $("#drawer-title").textContent = `${title} · 评论原话`;
    const card = (e) => `<div class="ev"><div class="k">${esc(e.source || "评论")} · ${e.rating ? `${esc(String(e.rating))} 星` : "未评分"}</div>
      <div>“${esc(e.excerpt)}”</div>
      ${e.url ? `<div><a href="${esc(e.url)}" target="_blank" rel="noopener">打开原文</a></div>` : ""}
      <div class="small muted id">${esc(e.evidence_id || "")}</div></div>`;
    $("#drawer-body").innerHTML = `<div class="small muted" style="margin-bottom:8px">语料信号，非用户优先级调研。原话只证明"有人这么提过"，不代表优先级。</div>${(examples || []).map(card).join("") || '<div class="notice off">这个维度没有长度足够的负面原话可展示。</div>'}`;
    $("#drawer").classList.add("open");
    $("#drawer").setAttribute("aria-hidden", "false");
  }

  /* ---------- content ---------- */
  async function generate() {
    const button = $("#generate");
    button.disabled = true;
    $("#content-body").innerHTML = '<div class="loading">生成中…</div>';
    try {
      const r = await api("/api/content/generate", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ market: state.market, category: state.category, product_text: $("#product-text").value }) });
      renderContent(r);
    } catch (error) {
      fail("content-body", error);
    } finally {
      button.disabled = false;
    }
  }

  function strategyList(items, kind) {
    if (!items.length) return '<div class="muted">证据不足</div>';
    if (kind === "pain") return `<ul class="plain">${items.map((i) => `<li><b>${esc(i.label)}</b>（${num(i.rows)} 条）${i.terms.length ? `<span class="tags">${i.terms.map((t) => `<span class="tag">${esc(t)}</span>`).join("")}</span>` : ""} ${evidenceTag(i.insight_id)}</li>`).join("")}</ul>`;
    return `<ul class="plain">${items.map((i) => `<li><b>${esc(i.label_zh)}</b> <span class="muted small">提及 ${pct(i.share ?? i.overseas_share)}${i.neg_share !== undefined ? `，负面占比 ${pct(i.neg_share)}` : ""}${i.in_copy !== undefined ? `，文案${i.in_copy ? "已" : "未"}提到` : ""}</span> ${(i.evidence || []).map(evidenceTag).join(" ")}</li>`).join("")}</ul>`;
  }

  function renderContent(r) {
    $("#generate-note").textContent = `耗时 ${r.seconds}s`;
    const flags = (r.claim_flags || []).map((f) => `<div class="flag ${esc(f.severity)}"><span class="sev">${f.severity === "high" ? "高" : "中"}</span><b>${esc(f.title)}</b> 命中 <mark>${esc(f.match)}</mark> <span class="id">${esc(f.rule_id)}</span><div class="small">${esc(f.note)}</div></div>`).join("") || '<div class="muted">未命中任何规则</div>';
    const c = r.culture || {};
    const culture = c.status === "ok"
      ? `<ul class="plain">${(c.norms || []).map((n) => `<li>${esc(n.norm)} <span class="id">${esc(n.norm_id)}</span> <span class="small muted">${esc(n.topic_zh)}</span></li>`).join("")}</ul><div class="small muted">这个市场共有 ${num(c.market_norms_total)} 条规范，以上是与文案主题相关的。</div>`
      : `<div class="muted">未发现依据：${esc(c.reason || "")}</div>`;
    const s = r.strategy || {};
    const template = r.template || {};
    const draft = r.mode === "llm" ? r.draft : null;
    const validation = r.validation;
    const llmBlock = r.llm.configured
      ? `<div class="notice ok">大模型已配置：${esc(r.llm.model)}。${draft ? "下面的草稿通过了引用校验和语言检查。" : validation && validation.ok === false ? `模型输出未通过校验，已退回模板：${(validation.problems || []).map(esc).join("；")}` : ""}</div>`
      : `<div class="notice off">未配置大模型，当前是模板模式：给出中文的内容策略和依据，不生成目标语言文案。配置方法见 README（.env 里的 LLM_BASE_URL、LLM_API_KEY、LLM_MODEL）。</div>`;
    const draftBlock = draft ? `<div class="card"><h3>目标语言草稿 <span class="tag pos">LLM</span></h3><div class="small muted">引用的证据：${(validation.cited || []).map(evidenceTag).join(" ")}</div>
        <p><b>${esc(draft.title)}</b></p><ul class="plain">${(draft.bullets || []).map((b) => `<li>${esc(b)}</li>`).join("")}</ul><p>${esc(draft.description)}</p><div class="tags">${(draft.hashtags || []).map((t) => `<span class="tag">#${esc(String(t).replace(/^#/, ""))}</span>`).join("")}</div>${draft.notes ? `<div class="small muted">模型说明：${esc(draft.notes)}</div>` : ""}${(validation.claim_flags_on_output || []).length ? `<div class="notice">模型输出里仍有宣称风险提示：${validation.claim_flags_on_output.map((f) => esc(f.match)).join("、")}</div>` : ""}</div>` : "";
    const templateBlock = `<div class="card"><h3>内容策略稿 <span class="tag">模板</span></h3><div class="small muted">${esc(template.note)}</div><p><b>${esc(template.working_title)}</b></p>
        <h3>前置卖点</h3>${strategyList(s.lead_with || [], "aspect")}
        <h3>需要补上的卖点</h3>${strategyList(s.add_points || [], "aspect")}
        <h3>要回应的痛点</h3>${strategyList(s.address_pain_points || [], "pain")}
        <h3>收起来的卖点</h3>${strategyList(s.de_emphasize || [], "aspect")}
        ${s.copy_touches_complained_aspects && s.copy_touches_complained_aspects.length ? `<div class="notice">文案强调的方面里，有这个市场抱怨较多的：${s.copy_touches_complained_aspects.map((x) => `${esc(x.label_zh)}（负面占比 ${pct(x.neg_share)}）${(x.evidence || []).map(evidenceTag).join(" ")}`).join("；")}</div>` : ""}</div>`;
    const kindLabel = (kind) => ({ pain: "痛点", sell: "卖点" }[kind] || kind);
    const evidence = Object.entries(r.evidence || {}).map(([id, e]) => `<div class="quote" id="ev-${esc(id)}"><span class="tag ${e.kind === "pain" ? "neg" : "pos"}">${esc(kindLabel(e.kind))}</span> <b>${esc(e.label)}</b> <span class="id">${esc(id)}</span><div class="tags">${e.terms.map((t) => `<span class="tag">${esc(t)}</span>`).join("")}</div>${e.quotes.map((q) => `<div>“${esc(q.text)}”</div>`).join("")}</div>`).join("");
    $("#content-body").innerHTML = `
      <h2>检测结果 <small>宣称风险与文化提示都能指回规则编号或规范原文</small></h2>
      <div class="grid two">
        <div class="card"><h3>宣称风险</h3>${flags}<div class="small muted" style="margin-top:6px">${esc(r.claim_caveat)}</div></div>
        <div class="card"><h3>文化提示</h3>${culture}<div class="small muted" style="margin-top:6px">${esc(c.source || "")}</div></div>
      </div>
      <h2>草稿与策略</h2>
      ${llmBlock}
      <div class="grid two">${draftBlock}${templateBlock}</div>
      <h2>证据 <small>内容策略引用的每一个编号都在这里，附代表原话</small></h2>
      <div class="card">${evidence || '<div class="muted">这个市场品类还没有检出痛点或卖点</div>'}</div>`;
  }

  /* ---------- distribution ---------- */
  async function loadDistribution() {
    try {
      const p = await api(`/api/distribution?market=${encodeURIComponent(state.market)}&category=${encodeURIComponent(state.category)}&scenario=${encodeURIComponent(state.scenario)}`);
      const limits = (pl) => Object.entries(pl).filter(([k]) => /max|bullets$|hashtags/.test(k)).map(([k, v]) => `${{ title_max_chars: "标题字符上限", highlights_max_chars: "商品亮点字符上限", subject_max_chars: "主题字符上限", caption_max_chars: "文案字符上限", text_max_chars: "正文字符上限", body_max_chars: "正文字符上限", body_max_words: "正文词数上限", bullets: "五点描述条数", bullet_max_chars: "每点字符上限", hashtags: "标签数量" }[k] || k} ${typeof v === "object" ? `${v.min}–${v.max}` : v}`).join("，");
      $("#distribution-body").innerHTML = `
        <div class="grid two"><div class="card"><h3>平台与形式</h3><ul class="plain">${p.platforms.map((pl) => `<li><b>${esc(pl.name)}</b> <span class="muted small">${esc(pl.kind)}${limits(pl) ? `，${esc(limits(pl))}` : ""}</span>${pl.note ? `<div class="small muted">${esc(pl.note)}</div>` : ""}</li>`).join("") || "<li>这个市场不作出海分发目标</li>"}</ul></div>
        <div class="card"><h3>本地化提示</h3><ul class="plain">${p.local_notes.map((n) => `<li>${esc(n)}</li>`).join("") || "<li>无</li>"}</ul><h3>标签候选</h3><div class="tags">${p.hashtag_candidates.tags.map((t) => `<span class="tag">#${esc(t)}</span>`).join("") || "<span class='muted'>无</span>"}</div><div class="small muted">${esc(p.hashtag_candidates.caveat)} ${esc(p.hashtag_candidates.source)}</div></div></div>
        <h2>发布前检查</h2>
        <div class="card"><ul class="plain">${p.checks.map((c) => `<li><b>${esc(c.title)}</b>　<span class="muted">${esc(c.detail)}</span></li>`).join("")}</ul></div>
        <h2>知乎想法草稿 <small>${esc(p.zhihu_idea.note)}。把洞察带回社区，发布由人完成</small></h2>
        <div class="card"><button id="copy-idea">复制</button><pre class="idea" id="idea-text">${esc(p.zhihu_idea.text)}</pre></div>
        ${questionsList(p.zhihu_questions) ? `<h2>知乎上可以回答的问题 <small>把这次的结论带回社区：挑一个你去答</small></h2><div class="card">${questionsList(p.zhihu_questions)}</div>` : ""}
        <div class="small muted">${p.caveats.map(esc).join("；")}</div>`;
      $("#copy-idea").addEventListener("click", async () => { await navigator.clipboard.writeText(p.zhihu_idea.text); $("#copy-idea").textContent = "已复制"; });
    } catch (error) {
      fail("distribution-body", error);
    }
  }

  /* ---------- loop ---------- */
  async function loadLoop() {
    try {
      const loop = await api("/api/loop");
      $("#loop-body").innerHTML = `<div class="notice ok"><b>${esc(loop.product.name)}</b>　${esc(loop.product.one_liner)}</div>` + loop.stages.map((s) => `
        <div class="loop-stage"><h3>${esc(s.name)} <span class="id">${esc(s.owner)}</span></h3><div class="body">
          <div class="col"><b>输入</b><ul class="plain">${s.input.map((x) => `<li>${esc(x)}</li>`).join("")}</ul></div>
          <div class="col"><b>处理</b><ul class="plain">${s.process.map((x) => `<li>${esc(x)}</li>`).join("")}</ul></div>
          <div class="col"><b>输出</b><ul class="plain"><li>${esc(s.output.detail)}</li><li>${s.output.artifact ? `产物：<code>${esc(s.output.artifact)}</code>` : ""}</li><li>接口：<code>${esc(s.output.api)}</code></li></ul></div>
        </div></div>`).join("");
    } catch (error) {
      fail("loop-body", error);
    }
  }

  /* ---------- zhihu ---------- */
  function renderZhihuItems(r) {
    if (!r.configured) return `<div class="notice off">知乎接口未配置。${esc(r.next_step)}</div>`;
    if (r.error) return `<div class="notice">知乎接口返回错误：${esc(JSON.stringify(r.error))}。${esc(r.hint || "")}</div>`;
    const items = (r.data && r.data.Items) || [];
    return `<div class="small muted">${items.length} 条结果${r.cached ? "（来自缓存）" : ""}${r.data && r.data.EmptyReason ? `，${esc(r.data.EmptyReason)}` : ""}</div>` + items.map((it) => `<div class="zhihu-item"><div class="t"><a href="${esc(it.Url)}" target="_blank" rel="noopener">${esc(it.Title)}</a></div><div class="s">${esc((it.ContentText || "").replace(/<\/?em>/g, ""))}</div><div class="m">${esc(it.AuthorName)} · ${num(it.VoteUpCount)} 赞同 · ${num(it.CommentCount)} 评论 · 权威等级 ${esc(it.AuthorityLevel)} · <a href="${esc(it.Url)}" target="_blank" rel="noopener">原文</a></div></div>`).join("");
  }

  async function zhihuCall(url) {
    $("#zhihu-body").innerHTML = '<div class="loading">请求中…</div>';
    try {
      $("#zhihu-body").innerHTML = renderZhihuItems(await api(url));
    } catch (error) {
      $("#zhihu-body").innerHTML = `<div class="error">${esc(error.message)}</div>`;
    }
  }

  /* ---------- wiring ---------- */
  function showView(name) {
    document.body.classList.toggle("on-agent", name === "agent");
    document.body.classList.toggle("on-research", name === "insight");
    const controls = $("#controls");
    const controlsHost = name === "insight" ? $("#research-category-controls") : $(".chrome .toolbar");
    if (controlsHost && controls.parentElement !== controlsHost) controlsHost.append(controls);
    document.querySelectorAll("nav.tabs button").forEach((b) => b.classList.toggle("active", b.dataset.view === name));
    document.querySelectorAll("section.view").forEach((s) => s.classList.toggle("active", s.id === `view-${name}`));
    if (location.hash.slice(1) !== name) history.replaceState(null, "", `#${name}`);
    if (name === "content" && !state.generatedOnce) { state.generatedOnce = true; generate(); }
  }

  document.addEventListener("click", (event) => {
    if (event.target.closest("[data-insight-dashboard]")) {
      const task = agent.last?.task;
      if (task && [...$("#market").options].some(option => option.value === task.market)
        && [...$("#category").options].some(option => option.value === task.category)
        && (state.market !== task.market || state.category !== task.category)) {
        $("#market").value = state.market = task.market;
        $("#category").value = state.category = task.category;
        loadInsight();
        drawCompare();
      }
      showView("insight");
      $("#view-insight").scrollIntoView({ block: "start" });
      $("#insight-page-title").focus({ preventScroll: true });
      return;
    }
    const cite = event.target.closest("[data-cite]");
    if (cite) { openEvidence(cite.dataset.cite); return; }
    const tag = event.target.closest("[data-evidence]");
    if (!tag) return;
    const target = document.getElementById(`ev-${tag.dataset.evidence}`);
    if (!target) return;
    document.querySelectorAll(".flash").forEach((el) => el.classList.remove("flash"));
    if (target.tagName === "DETAILS") target.open = true;
    target.scrollIntoView({ behavior: "smooth", block: "center" });
    tag.classList.add("flash");
    target.style.outline = "2px solid var(--accent)";
    setTimeout(() => { target.style.outline = ""; }, 1600);
  });

  $("#tabs").addEventListener("click", (event) => {
    const button = event.target.closest("button[data-view]");
    if (!button) return;
    const tab = button.dataset.view;
    const target = !document.body.classList.contains("agent-running") && agent.last?.task.scenario === "ecommerce"
      && ["content", "distribution"].includes(tab) && $("#release-" + tab);
    if (!target) {
      showView(tab);
      if (tab === "insight") $("#view-insight").scrollIntoView({ block: "start" });
      return;
    }
    showView("agent");
    target.scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "start" });
    const heading = target.querySelector("h2");
    if (heading) {
      heading.tabIndex = -1;
      heading.focus({ preventScroll: true });
    }
  });

  $("#market").addEventListener("change", (e) => { state.market = e.target.value; loadInsight(); });
  $("#category").addEventListener("change", (e) => { state.category = e.target.value; loadInsight(); drawCompare(); });
  $("#domestic").addEventListener("change", (e) => { state.domestic = e.target.value; loadInsight(); });
  $("#refresh").addEventListener("click", () => loadInsight(true));
  $("#generate").addEventListener("click", generate);
  $("#agent-run").addEventListener("click", () => { if (!agent.running) runAgent(); });
  $("#drawer-close").addEventListener("click", () => {
    $("#drawer").classList.remove("open");
    $("#drawer").setAttribute("aria-hidden", "true");
    insightEvidenceButton?.focus();
    insightEvidenceButton = undefined;
  });
  $("#drawer").addEventListener("keydown", (event) => {
    if (event.key === "Escape" && insightEvidenceButton) $("#drawer-close").click();
  });
  $("#agent-examples").addEventListener("click", (e) => { const b = e.target.closest("[data-example]"); if (b) { setMode("line"); fillAgentExample(state.examples[+b.dataset.example]); } });
  $("#agent-scenarios").addEventListener("click", (e) => { const b = e.target.closest("[data-scenario]"); if (b) selectScenario(b.dataset.scenario); });
  $("#input-modes").addEventListener("click", (e) => { const b = e.target.closest("[data-mode]"); if (b) setMode(b.dataset.mode); });
  $("#pane-paste").addEventListener("input", syncPasteHint);
  // The environment details go away on a click anywhere else.
  document.addEventListener("click", (e) => { const pop = $("#status-pop"); if (pop && !pop.hidden && !e.target.closest(".status")) { pop.hidden = true; $("#status-toggle").setAttribute("aria-expanded", "false"); } });
  $("#zhihu-search").addEventListener("click", () => { const q = $("#zhihu-q").value.trim(); if (q) zhihuCall(`/api/zhihu/search?q=${encodeURIComponent(q)}`); });
  $("#zhihu-quota").addEventListener("click", () => zhihuCall("/api/zhihu/quota"));

  (async function init() {
    try {
      [state.health, state.catalog] = await Promise.all([api("/api/health"), api("/api/catalog")]);
      state.scenarios = ((await api("/api/scenarios").catch(() => ({ scenarios: [] }))).scenarios || []).map((s) => ({ ...s, examples: s.examples || [] }));
      if (!state.scenarios.length) state.scenarios = [FALLBACK];
      const query = new URLSearchParams(location.search);  // deep links: ?scenario=gba_life opens that scenario with its first example; &run=1 also starts it
      const demoCase = state.health.replay && ({ listing: "ecommerce", "buyer-reply": "foreign_trade", "hong-kong": "gba_life" })[query.get("case")];
      const requestedScenario = query.get("scenario") || demoCase;
      selectScenario(scenarioById(requestedScenario) ? requestedScenario : state.scenario, true);
      if (state.health.replay) {
        const copy = scenarioById("ecommerce")?.examples[0]?.recorded?.product_text;
        if (copy) $("#product-text").value = copy;
      }
      if (state.health.sentiment_models) {
        const table = `<details style="margin-top:6px"><summary class="small muted">情感模型在留出测试集上的表现</summary><table class="small"><thead><tr><th>语言</th><th class="num">明确判断准确率</th><th class="num">明确判断覆盖率</th><th class="num">三星评论落入混合区</th></tr></thead><tbody>${Object.entries(state.health.sentiment_models).map(([l, m]) => `<tr><td>${esc(l)}</td><td class="num">${pct(m.accuracy_on_decisive)}</td><td class="num">${pct(m.decisive_share)}</td><td class="num">${pct(m.three_star)}</td></tr>`).join("")}</tbody></table></details>`;
        $("#compute-time").insertAdjacentHTML("afterend", table);
      }
      renderStatus();
      fillSelects();
      const ecommerce = scenarioById("ecommerce");
      if (ecommerce) window.mountResearch($("#research-workflow"), {
        scenario: ecommerce, tradeScenario: scenarioById("foreign_trade"), catalog: state.catalog, esc, num, pct, openEvidence,
        run: (context, progress) => runAgent({ ...context, use_llm: window.workbench.llmConfigured() }, progress),
        handoff(runId, id, stage) {
          if (agent.last?.run_id !== runId) return false;
          if (stage === "reply") {
            const target = $("#deliverable");
            if (!target || target.hidden) return false;
            showView("agent");
            target.scrollIntoView({ block: "start" });
            return true;
          }
          const input = [...document.querySelectorAll('input[name="release-insight-choice"]')].find(option => option.value === id);
          const target = $("#release-" + stage);
          if (!input || !target) return false;
          if (!input.checked) input.click();
          showView("agent");
          target.scrollIntoView({ block: "start" });
          target.querySelector("h2").tabIndex = -1;
          target.querySelector("h2").focus({ preventScroll: true });
          return true;
        },
      });
      const initial = location.hash.slice(1);
      const defaultView = demoCase || query.get("run") === "1" || (query.has("scenario") && state.scenario !== "ecommerce") ? "agent" : "insight";
      showView(initial && document.getElementById(`view-${initial}`) ? initial : defaultView);
      await Promise.all([loadInsight(), loadCompare(), loadLoop()]);
      if (!state.health.replay && query.get("run") === "1" && $("#agent-task").value.trim()) runAgent();
      // ?replay=<run_id> opens a saved run (the landing page links each scenario tab to the run it quotes).
      const replay = query.get("replay");
      if (replay && /^[0-9A-Za-z-]+$/.test(replay)) {
        try {
          const trace = await api(`/api/agent/runs/${encodeURIComponent(replay)}`);
          if (scenarioById(trace.task.scenario)) selectScenario(trace.task.scenario, true);
          showView("agent");
          window.workbench.showRun(trace);
        } catch { /* an unknown run leaves the page as it opened */ }
      }
    } catch (error) {
      document.querySelector("main").innerHTML = `<div class="notice">服务还没有准备好：${esc(error.message)}。先运行 <code>python -m app.pipeline build</code>。</div>`;
    }
  })();
})();
