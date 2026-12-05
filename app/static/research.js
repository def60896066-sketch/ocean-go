/* Decision brief, evidence-backed buyer profiles, and the next release experiment. */
window.mountResearch = function (root, { scenario, tradeScenario, catalog, esc, num, pct, run, handoff, openEvidence }) {
  if (!root) return;
  const $ = selector => root.querySelector(selector);
  const goals = [ ["positioning", "选本地卖点"], ["friction", "降低购买顾虑"], ["distribution", "选渠道表达"], ["pricing", "定价参考区间"], ["compliance", "上架前合规清单"], ["market_select", "先去哪个市场（多市场对比）"] ];
  const options = (items, selected) => items.map(([id, name]) => `<option value="${esc(id)}" ${id === selected ? "selected" : ""}>${esc(name)}</option>`).join("");
  const demo = !!window.researchDemo;
  // open markets (韩国、巴西、英国…) have no review library: the agent researches them live (agent_plus.js renders the brief)
  const markets = scenario.markets.map(row => [row.id, row.open ? `${row.name}（开放市场·现查）` : row.name]);
  const categoryNames = new Map(catalog.categories.map(row => [row.category, row.category]));
  scenario.subjects.forEach(row => categoryNames.set(row.id, row.name));
  categoryNames.delete("other");
  const categories = [["other", "其他品类"], ...categoryNames];
  root.innerHTML = `${tradeScenario ? `<div class="research-lines" role="group" aria-label="调研分析线">
    <button type="button" class="pill-btn" data-line="retail" aria-pressed="true">跨境上新</button>
    <button type="button" class="pill-btn" data-line="trade" aria-pressed="false">外贸报价</button>
  </div>` : ""}<div id="retail-research"><section class="card research-brief" aria-labelledby="research-title">
    <h2 id="research-title">你的商品要先讲什么？</h2>
    <form id="research-form"><div class="research-fields">
      <label>目标市场<select name="market">${options(markets, "JP")}</select></label>
      <label>品类<select name="category">${options(categories, "other")}</select></label>
      <label>出海决策<select name="research_goal">${options(goals, "positioning")}</select></label>
    </div><fieldset class="research-candidates" hidden><legend>候选市场 <small class="muted">选 2 到 5 个，按同一套方法打分排序</small></legend>
      ${scenario.markets.map(row => `<label class="check"><input type="checkbox" name="candidate" value="${esc(row.id)}" ${["JP", "KR", "US"].includes(row.id) ? "checked" : ""}> ${esc(row.name)}</label>`).join("")}
    </fieldset>
    <div class="research-fields research-cost"><label>单件成本（元）<small class="muted">选填，算毛利用</small><input name="unit_cost" type="number" min="0" step="0.1" inputmode="decimal" placeholder="例如 35"></label>
      <label>单件重量（kg）<small class="muted">选填</small><input name="weight_kg" type="number" min="0" step="0.01" inputmode="decimal" placeholder="例如 0.3"></label></div>
    <label>商品或原文案<input name="product_text" maxlength="2000" required placeholder="例如：烟酰胺面部精华 30 mL"></label>
    <label>想解决的问题<textarea name="question" rows="2" maxlength="300" required placeholder="例如：商品页应该先讲质地，还是性价比？"></textarea></label>
    <label>已确认的商品事实 <small class="muted">选填。需要起草测试稿时，每行填写一项事实。</small>
      <textarea name="product_facts" rows="3" maxlength="2000" placeholder="商品名称：烟酰胺面部精华&#10;容量：30 mL&#10;质地：水状"></textarea></label>
    <div class="research-actions"><button type="submit" class="primary" ${demo ? "disabled" : ""}>开始调研</button>
    <button type="button" class="pill-btn" data-research-example="serum">运行日本精华示例</button>
    <button type="button" class="pill-btn" data-research-example="kindle">运行 Kindle 示例</button>
    <button type="button" class="pill-btn" data-research-example="open">运行韩国宠物烘干箱示例（开放市场）</button>
    <button type="button" class="pill-btn" data-research-example="compare">运行蓝牙耳机三市场对比示例</button>
    <span id="research-progress" role="status">${demo ? "正在载入示例…" : ""}</span></div></form>
  </section><div id="research-report"></div></div>${tradeScenario ? `<div id="trade-research" hidden>
    <section class="card research-brief" aria-labelledby="trade-research-title"><h2 id="trade-research-title">报价前的采购商调研</h2>
    <p>从一封询盘找出买家的采购要求，梳理谁需要确认什么，再准备英文回复。</p>
    <form id="trade-research-form"><div class="research-fields">
      <label>采购商市场<select name="market">${options(tradeScenario.markets.map(row => [row.id, row.name]), "DE")}</select></label>
      <label>产品线<select name="category">${options(tradeScenario.subjects.map(row => [row.id, row.name]), "appliance")}</select></label>
      </div><label>采购商询盘<textarea name="inquiry" maxlength="4000" rows="3" required></textarea></label>
      <label>现有回复草稿<textarea name="product_text" maxlength="2000" rows="2" placeholder="可留空"></textarea></label>
      <label>研究问题<textarea name="question" maxlength="300" rows="2" required></textarea></label>
      <div class="research-actions"><button type="submit" class="primary" ${demo ? "disabled" : ""}>分析报价准备度</button><span id="trade-research-progress" role="status"></span></div>
    </form></section><div id="trade-research-report"></div></div>` : ""}`;
  const form = $("#research-form");
  const report = $("#research-report");
  const progress = $("#research-progress");
  const submit = form.querySelector('[type="submit"]');
  if (demo) {
    for (const element of form.querySelectorAll("select")) element.disabled = true;
    for (const element of form.querySelectorAll("input, textarea")) element.readOnly = true;
    for (const element of form.querySelectorAll('[name="candidate"]')) element.disabled = true;
  }
  const readFields = (target, names) => Object.fromEntries(names.map(name => [name, target.elements.namedItem(name).value.trim()]));
  const candidates = $(".research-candidates");
  const syncGoal = () => {
    const select = form.elements.namedItem("research_goal").value === "market_select";
    candidates.hidden = !select;
    form.elements.namedItem("market").closest("label").hidden = select;
  };
  form.elements.namedItem("research_goal").addEventListener("change", syncGoal);
  let loadingPreset = false;
  let current;
  let busy = false;
  let line = "retail";
  const records = new Map();
  const selectLine = (next) => {
    if (next === "trade" && !tradeScenario) return;
    line = next;
    $("#retail-research").hidden = line === "trade";
    if (tradeScenario) $("#trade-research").hidden = line !== "trade";
    root.querySelectorAll("[data-line]").forEach(button => button.setAttribute("aria-pressed", String(button.dataset.line === line)));
    const category = document.querySelector("#insight-body")?.closest("details");
    if (category) category.hidden = line === "trade";
  };
  root.querySelectorAll("[data-line]").forEach(button => button.addEventListener("click", () => selectLine(button.dataset.line)));
  const query = new URLSearchParams(location.search);
  if (query.get("case") === "trade" || query.get("research") === "trade") selectLine("trade");
  const field = name => form.elements.namedItem(name);
  const fill = values => {
    for (const [key, value] of Object.entries(values)) {
      if (key === "markets" && Array.isArray(value)) {
        form.querySelectorAll('[name="candidate"]').forEach(box => { box.checked = value.includes(box.value); });
        continue;
      }
      const input = field(key);
      if (input && !(input instanceof RadioNodeList)) input.value = value ?? "";
    }
    syncGoal();
  };
  const loadPreset = async (id, thenRun = false) => {
    if (busy || loadingPreset) return;
    loadingPreset = submit.disabled = true;
    try {
      fill({ unit_cost: "", weight_kg: "", ...await window.researchDemo(id) });
      progress.textContent = "展示信息已填好，点「开始调研」即可体验。";
      submit.disabled = false;
    } catch {
      progress.textContent = "暂时无法读取这个案例，请重试。";
    } finally {
      loadingPreset = false;
    }
    if (thenRun && !submit.disabled) form.requestSubmit();
  };
  form.querySelectorAll("[data-research-example]").forEach(button => button.addEventListener("click", () => {
    if (busy || loadingPreset) return;
    const id = button.dataset.researchExample;
    if (demo) { loadPreset(id, true); return; }
    fill(id === "kindle"
      ? { market: "JP", category: "other", research_goal: "positioning", product_facts: "",
          product_text: "Kindle Paperwhite 电子书阅读器", question: "在日本站介绍这款阅读器时，应该先讲屏幕阅读体验还是便携性？" }
      : id === "open"
      ? { market: "KR", category: "other", research_goal: "positioning", product_facts: "容量 50L\n噪音 40dB\n自动控温", unit_cost: "380", weight_kg: "6",
          product_text: "宠物烘干箱 静音 自动控温 50L", question: "在韩国卖宠物烘干箱，商品页先讲什么？上架前要查什么？" }
      : id === "compare"
      ? { market: "JP", markets: ["JP", "KR", "US"], category: "wireless", research_goal: "market_select", product_facts: "", unit_cost: "60", weight_kg: "0.2",
          product_text: "蓝牙耳机 主动降噪 续航 30 小时", question: "蓝牙耳机出海，日本、韩国、美国先做哪个市场？" }
      : { market: "JP", category: "beauty", research_goal: "positioning",
          product_text: scenario.examples[0]?.product_text || "烟酰胺面部精华 30 mL",
          product_facts: "商品名称：烟酰胺面部精华\n容量：30 mL\n质地：水状",
          question: "日本站面部精华上新，商品页应该先讲质地，还是性价比？" });
    form.requestSubmit();
  }));
  if (demo) loadPreset(["kindle", "open", "compare"].includes(query.get("case")) ? query.get("case") : "serum");

  function recordKey(runId, aspect) { return `ocean-go:research:${runId}:${aspect}`; }
  function readRecord(key) {
    try { return JSON.parse(localStorage.getItem(key)) || records.get(key); }
    catch { return records.get(key); }
  }
  function link(quote) {
    return /^https?:\/\//i.test(quote.url || "") ? `<a href="${esc(quote.url)}" target="_blank" rel="noopener noreferrer">打开来源</a>` : "";
  }
  function productSources(study) {
    const product = study.product_research;
    if (!product) return "";
    const sources = product.sources || [];
    return `<section class="card research-stage">
      <h2>${esc(product.market)} · ${esc(product.product)}</h2>
      ${product.queries?.length ? `<p class="small muted">检索词 · ${esc(product.queries.join(" / "))}</p>` : ""}
      ${product.reason ? `<p>${esc(product.reason)}</p>` : ""}
      ${sources.length ? '<p class="small muted">以下发现基于公开网页摘要。买家评价、媒体测评和商家说明需按来源核对。</p>' : ""}
      ${sources.length && !sources.some(row => row.target_language) ? '<p class="small muted">检索到了商品背景资料，仍需补充目标市场语言的来源。</p>' : ""}
      ${(product.findings || []).map(row => `<article class="research-action">
        <h3>${esc(row.observation)}</h3><p>${esc(row.next)}</p>
        <button type="button" class="pill-btn" data-cite="${esc(row.source_id)}">查看依据</button>
      </article>`).join("")}
      ${sources.length ? `<details ${product.findings?.length ? "" : "open"}><summary>公开来源 · ${num(sources.length)} 条</summary>
        ${sources.map(row => `<blockquote><strong>${esc(row.title)}</strong><p>${esc(row.quote)}</p><footer>${link(row)}</footer></blockquote>`).join("")}
      </details>` : ""}
    </section>`;
  }
  async function post(path, data) {
    const response = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(data) });
    const result = await response.json().catch(() => ({}));
    if (!response.ok) {
      const detail = result.detail;
      const message = typeof detail === "string" ? detail : detail?.[0]?.msg?.replace(/^Value error, /, "");
      throw new Error(message || "操作未完成，请重试。");
    }
    return result;
  }

  // 知乎过来人: the advice lines keep their [ZH-…] markers as buttons into the same evidence drawer.
  function veteranBlock(ev) {
    const vet = ev.views?.veterans;
    if (!vet) return "";
    const step = (ev.events || []).find(event => event.type === "tool_end" && event.tool === "ask_veterans");
    const cite = text => esc(text).replace(/\[(ZH-[\w-]+)\]/g, (_, id) => ` <button type="button" class="pill-btn" data-cite="${id}">知乎原文</button>`);
    const lines = (vet.advice || "").split("\n").map(line => line.replace(/^[-•]\s*/, "").trim()).filter(Boolean);
    const gaps = lines.filter(line => line.startsWith("知乎内容没有覆盖"));
    const tips = lines.filter(line => !gaps.includes(line));
    const by = { zhida: "知乎直答按召回的回答归纳，每条带出处", llm: "大模型按召回的知乎回答归纳（非直答），每条带出处" }[vet.mode];
    const body = tips.length
      ? `<ul class="research-veterans">${tips.map(line => `<li>${cite(line)}</li>`).join("")}</ul>${gaps.map(line => `<p class="small muted">${esc(line)}。这些需要另找来源。</p>`).join("")}`
      : `<p class="small muted">${esc(step?.summary || "本次没有召回可引用的知乎回答。")}</p>`;
    return `<details class="card research-stage research-zhihu" open>
      <summary>知乎过来人：上新前先核对什么</summary>
      <p class="small muted">召回 ${num((vet.evidence || []).length)} 条知乎内容${by ? ` · ${by}` : ""}。经验来自国内卖家，适用性需按本商品核实。</p>
      ${body}
    </details>`;
  }
  function renderPositioning(ev, study, evidence) {
    const decision = study.recommendation;
    const focus = study.findings.find(row => row.aspect === decision.aspect);
    const alternative = study.findings.find(row => row.aspect === decision.alternative);
    const canDraft = decision.status === "ready_for_test";
    const canRecord = canDraft || decision.status === "manual_test";
    const metrics = [["control_visits", "原版访问", 1], ["control_adds", "原版加购", 0],
      ["variant_visits", "测试版访问", 1], ["variant_adds", "测试版加购", 0]];
    const key = canRecord ? recordKey(ev.run_id, focus.aspect) : null;
    const previous = key ? readRecord(key) : null;
    report.innerHTML = `<section class="card research-stage research-recommendation">
        <p class="small muted">${esc(study.product_research?.product || study.scope)} · ${esc(study.question)}</p>
        <h2 id="research-recommendation" tabindex="-1">${esc(decision.title)}</h2>
        ${focus ? `<p>${num(focus.mentions)} / ${num(study.scope_rows)} 条同类评论提到这一点。${study.date_range ? "" : " 历史样本，适合提出测试假设。"}
          <button type="button" class="pill-btn" data-research-jump="${esc(focus.aspect)}">看买家原话</button></p>` : ""}
        ${decision.fact ? `<p><strong>已确认的商品事实</strong> · ${esc(decision.fact)}</p>` : ""}
        <p>${esc(decision.next)}</p>
        ${alternative ? `<p class="small muted">下一项可核实「${esc(alternative.label)}」 · ${esc(alternative.question)}</p>` : ""}
        ${canDraft ? '<button type="button" class="primary" id="research-draft-btn">生成 Amazon 测试稿</button>' : ""}
        <button type="button" class="pill-btn" id="research-edit-facts" ${decision.status !== "needs_facts" || demo ? "hidden" : ""}>补充商品事实</button>
        <p id="research-draft-status" role="status" hidden></p>
        <div id="research-draft"></div>
      </section>
      ${productSources(study)}
      ${veteranBlock(ev)}
      ${canRecord ? `<details class="card research-stage research-validation" id="research-validation" ${previous ? "open" : ""}>
        <summary>回填测试结果</summary>
        <p>${esc(study.experiment)}</p>
        <form id="research-feedback">
          <div class="research-fields research-feedback-inputs">
            <label>观察结果<select name="outcome">${options([["pending", "待验证"], ["supported", "初步支持"], ["mixed", "结果不明确"], ["rejected", "需要调整"]], "pending")}</select></label>
            <label>观察周期<input name="period" maxlength="120" placeholder="例如：12 月 4 日至 10 日"></label>
          </div>
          <details ${previous?.control_visits != null ? "open" : ""}><summary>填写两版数据（选填）</summary>
          <p class="small muted">加购按发生加购的访问次数填写。</p>
          <div class="research-fields research-feedback-inputs">
            ${metrics.map(([name, label, min]) => `<label>${label}<input name="${name}" type="number" min="${min}" step="1" inputmode="numeric"></label>`).join("")}
          </div></details>
          <label>补充观察<input name="note" maxlength="1200" placeholder="例如：两版流量来源不同"></label>
          <div class="research-actions"><button type="submit" class="primary">保存并更新建议</button><span id="research-feedback-status" role="status"></span></div>
        </form>
        <div id="research-update" aria-live="polite"></div>
      </details>` : ""}
      <details class="card research-stage research-category" id="research-evidence">
        <summary>样本、原话与国内对照</summary>
        <p>${esc(study.source || "暂无评论来源")} · ${num(study.scope_rows)} 条${study.scoped ? "同类评论" : "品类评论"}${study.domestic ? ` · 国内背景：${esc(study.domestic)}` : ""}</p>
        ${study.method ? `<p class="small muted">${esc(study.method)}</p>` : ""}
        ${evidence || '<p class="small muted">当前样本没有可展示的对应原话。</p>'}
      </details>`;

    const editFacts = $("#research-edit-facts");
    editFacts.addEventListener("click", () => field("product_facts").focus());
    const draftButton = $("#research-draft-btn");
    draftButton?.addEventListener("click", async () => {
      const status = $("#research-draft-status");
      const output = $("#research-draft");
      draftButton.disabled = true;
      status.hidden = false;
      status.textContent = "正在根据商品事实生成测试稿…";
      try {
        const result = await post("/api/distribution/package", { run_id: ev.run_id, insight_id: decision.release_id,
          facts: ev.task.product_facts || "", use_llm: window.workbench.llmConfigured(), channel: "amazon_listing" });
        if (result.status !== "ready_for_review") {
          status.textContent = result.notes.join(" ");
          editFacts.hidden = demo;
          return;
        }
        const draft = result.channels.find(item => item.id === "amazon_listing");
        const lead = draft.sections.find(section => section.label === "商品要点")?.text;
        status.hidden = true;
        output.innerHTML = `<div class="research-action"><h3>Amazon 商品页测试稿</h3>
          <p>只将「${esc(focus.label)}」放到商品要点首位，其余内容沿用原版。</p>
          <pre lang="${esc(result.language)}">${esc(lead)}</pre>
          <ul>${draft.checks.map(check => `<li>${esc(check)}</li>`).join("")}</ul>
          <button class="pill-btn" type="button">复制这一条要点</button></div>`;
        output.querySelector("button").addEventListener("click", async () => {
          status.hidden = false;
          try {
            await navigator.clipboard.writeText(lead);
            status.textContent = "已复制。";
          } catch {
            status.textContent = "剪贴板不可用，可以选中文本复制。";
          }
        });
        draftButton.hidden = true;
        if (current === ev) $("#research-validation").open = true;
      } catch (error) {
        status.textContent = error.message;
      } finally {
        draftButton.disabled = false;
      }
    });

    const feedback = $("#research-feedback");
    if (!feedback) return;
    const status = $("#research-feedback-status");
    const update = $("#research-update");
    const renderUpdate = (record) => {
      if (!record.result) return;
      const rates = record.control_visits == null ? "" :
        `原版 ${pct(record.control_adds / record.control_visits)} · 测试版 ${pct(record.variant_adds / record.variant_visits)}`;
      update.innerHTML = `<div class="research-action"><h3>${esc(record.result.title)}</h3><p>${esc(record.result.action)}</p>
        ${rates ? `<p class="small muted">${esc(rates)} · ${esc(record.period || "未填观察周期")}</p>` : ""}</div>`;
    };
    if (previous) {
      for (const input of feedback.elements) {
        if (input.name && previous[input.name] != null) input.value = previous[input.name];
      }
      renderUpdate(previous);
    }
    feedback.addEventListener("submit", async event => {
      event.preventDefault();
      const fields = Object.fromEntries(new FormData(feedback));
      const record = { ...fields, aspect: focus.aspect };
      for (const [name] of metrics) record[name] = fields[name] === "" ? null : Number(fields[name]);
      const supplied = metrics.filter(([name]) => record[name] !== null).length;
      if (supplied && supplied !== metrics.length) {
        status.textContent = "请同时填写两版的访问数和加购数。";
        return;
      }
      if (record.control_adds > record.control_visits || record.variant_adds > record.variant_visits) {
        status.textContent = "加购数应为加购的访问次数，不能超过该版访问数。";
        return;
      }
      const save = feedback.querySelector('[type="submit"]');
      save.disabled = true;
      status.textContent = "正在更新建议…";
      try {
        record.result = await post(`/api/agent/runs/${encodeURIComponent(ev.run_id)}/research-feedback`, record);
        records.set(key, record);
        try {
          localStorage.setItem(key, JSON.stringify(record));
          status.textContent = "已保存到本浏览器。";
        } catch {
          status.textContent = "本页已保存。浏览器无法持久保存这条记录。";
        }
        renderUpdate(record);
      } catch (error) {
        status.textContent = error.message;
      } finally {
        save.disabled = false;
      }
    });
  }
  function renderTrade(ev) {
    const study = ev.views.research;
    const area = $("#trade-research-report");
    const ledger = Object.fromEntries(ev.evidence.map(item => [item.id, item]));
    const source = (id, text = "看原话") => `<button class="pill-btn" type="button" data-trade-cite="${esc(id)}">${text}</button>`;
    const stage = (title, markup) => `<section class="card research-stage"><h2>${title}</h2>${markup}</section>`;
    const items = (rows, renderer, empty) => rows.length ? `<ul class="research-trade-list">${rows.map(row => `<li>${renderer(row)}</li>`).join("")}</ul>` : `<p class="muted">${empty}</p>`;
    const mail = (draft, key) => draft ? `<article class="research-action"><h3>${esc(draft.subject)}</h3><p lang="en">${esc(draft.greeting)}</p>
      ${draft.body.map(paragraph => `<p lang="en">${esc(paragraph).replace(/\[(INQ-[\w-]+)\]/g, (_, id) => source(id, "原话"))}</p>`).join("")}
      <button type="button" class="pill-btn" data-trade-copy="${key}">复制英文草稿</button></article>` : "";
    const key = recordKey(ev.run_id, "qualification");
    const note = readRecord(key);
    area.innerHTML = stage("研究问题与采购商画像", `<p><strong>${esc(ev.task.market_name)} · ${esc(ev.task.category_name)}</strong>　${esc(study.question)}</p>
      ${study.grade ? `<p><b>${esc(study.grade)} 级 · ${esc(study.grade_label)}</b>　${esc(study.grade_reason)}</p><p class="small muted">准备度按本封询盘的信息完整度评估。</p>` : ""}
      ${items(study.requirements, row => `<b>${esc(row.label)}</b> ${esc(row.value)}　${source(row.id, "看询盘原文")}`, "本封询盘未识别出明确数量、贸易条款或认证要求。")}`) +
      stage("采购决策缺口", `<p>把买家问到的方面与当前回复逐项对齐。提过某项仍需核对具体承诺。</p>
        ${items(study.requested, row => `<b>${esc(row.label)}</b> <span class="tag">${row.covered ? "原稿已提及" : "原稿未覆盖"}</span><p>${esc(row.next)}</p>${source(row.evidence_id)}`, "暂未找到可归类的询盘要点。")}
        <h3>报价前向买家确认</h3>${items(study.clarifications, row => `<b>${esc(row.label)}</b><p lang="en">${esc(row.ask_en)}</p>`, "询盘已覆盖当前规则可识别的必问项，请人工核对。")}`) +
      stage("目标市场与国内对照", `${study.context.length ? `<p>${esc(study.target_source || "海外搜索")} ${num(study.target_rows)} 条，${esc(study.domestic_source || "国内讨论")} ${num(study.domestic_rows)} 条。${esc(study.basis || "")}，用于补充沟通线索。</p>` : ""}
        ${items(study.context, row => `<b>${esc(row.label)}</b> ${esc(ev.task.market_name)} ${pct(row.target)} · 国内 ${pct(row.domestic)}　${source(row.evidence_id, "查看两侧原话")}`, "本次没有可引用的海外与国内对照。仍可按询盘原文准备回复。")}`) +
      stage("英文回复与跟进", `<p>审核后可复制给外贸业务员。认证、报价、交期和付款条件留待团队确认。</p>
        <h3>首次回复</h3>${mail(study.reply, "reply")}${study.reply ? '<button type="button" class="pill-btn" data-trade-handoff>进入询盘回复工作区</button>' : ""}${study.followup ? `<h3>未收到回复时的跟进</h3>${mail(study.followup, "followup")}` : ""}<p id="trade-copy-status" role="status"></p>
        <form id="trade-feedback" class="research-brief"><h3>记录接单进展</h3><label>当前阶段<select name="outcome">${options([["pending", "待回复"], ["clarifying", "确认规格中"], ["quoted", "已报价"], ["sample", "进入样品阶段"], ["closed", "已结束"]], note?.outcome)}</select></label>
        <label>结果和待确认事项<textarea name="note" rows="2" maxlength="1200" placeholder="例如：确认了容量，预计交货日仍待回复">${esc(note?.note || "")}</textarea></label>
        <div class="research-actions"><button type="submit" class="pill-btn">保存接单进展</button>${demo ? "" : '<button type="button" class="pill-btn" data-trade-next>带入下一轮调研</button>'}<span role="status">记录保存在本浏览器。</span></div></form>`);
    area.querySelectorAll("[data-trade-cite]").forEach(button => button.addEventListener("click", () => openEvidence(button.dataset.tradeCite, ledger)));
    area.querySelector("[data-trade-handoff]")?.addEventListener("click", () => {
      if (!handoff(ev.run_id, null, "reply")) $("#trade-copy-status").textContent = "工作台已切换任务。请从历史记录打开本次调研。";
    });
    area.querySelectorAll("[data-trade-copy]").forEach(button => button.addEventListener("click", async () => {
      const draft = study[button.dataset.tradeCopy];
      const status = $("#trade-copy-status");
      try {
        const plain = [`Subject: ${draft.subject}`, draft.greeting, ...draft.body].join("\n\n").replace(/\s*\[INQ-[\w-]+\]/g, "");
        await navigator.clipboard.writeText(plain);
        status.textContent = "已复制，可粘贴到邮件草稿。";
      } catch { status.textContent = "剪贴板不可用，请选择草稿文字复制。"; }
    }));
    const feedback = $("#trade-feedback");
    feedback.querySelector("[data-trade-next]")?.addEventListener("click", () => {
      const form = $("#trade-research-form");
      const observation = feedback.elements.note.value.trim();
      form.elements.market.value = ev.task.market;
      form.elements.category.value = ev.task.category;
      form.elements.inquiry.value = ev.task.inquiry || "";
      form.elements.product_text.value = ev.task.product_text || "";
      form.elements.question.value = `根据本次询盘和最新跟进，报价前还有哪些条件要确认？${observation ? `进展记录：${observation}` : ""}`.slice(0, 300);
      form.elements.question.focus();
    });
    feedback.addEventListener("submit", event => {
      event.preventDefault();
      const record = { outcome: feedback.elements.outcome.value, note: feedback.elements.note.value.trim() };
      records.set(key, record);
      const status = feedback.querySelector('[role="status"]');
      try { localStorage.setItem(key, JSON.stringify(record)); status.textContent = "已保存本次接单进展。"; }
      catch { status.textContent = "当前浏览器无法持久保存，本页内仍可查看记录。"; }
    });
  }
  function render(ev) {
    const study = ev.views?.research;
    if (!study) return;
    current = ev;
    const background = document.querySelector("#insight-body")?.closest("details");
    if (window.OceanPlus?.handles(study)) {  // open market, free-text product, pricing or compliance brief
      if (background) background.hidden = true;  // the category tables are about a review market, not this one
      report.innerHTML = window.OceanPlus.studyHtml(ev);
      return;
    }
    if (background && line !== "trade") background.hidden = false;
    const findings = study.findings || [];
    const scopeLabel = study.scoped ? "同类商品评论" : "品类评论";
    const block = (title, content, id = "") => `<section class="card research-stage" ${id ? `id="${id}"` : ""}><h2>${title}</h2>${content}</section>`;
    const task = ev.task;
    const profile = findings.slice(0, 3).map(row => `<article class="research-profile">
      <h3>关注${esc(row.label)}的买家</h3><p>样本中有 ${num(row.mentions)} 条评论提到这一维度。</p>
      <p class="small muted">选购信息待核实 · ${esc(row.question)}</p>
      <a href="#research-evidence" data-research-jump="${esc(row.aspect)}">查看对应证据 ↓</a></article>`).join("");
    const evidence = findings.map(row => `<details class="research-finding" data-research-row="${esc(row.aspect)}">
      <summary><strong>${esc(row.label)}</strong><span>${num(row.mentions)} / ${num(study.scope_rows)} 条提及 · ${pct(study.scope_rows ? row.mentions / study.scope_rows : null)}${row.question_match ? " · 研究问题涉及" : ""}</span></summary>
      ${row.denominator ? `<p>${esc(row.negative_label)}出现在 ${num(row.negative)} / ${num(row.denominator)} 条有相应标签的评论中。情绪和评分都对应整条评论。</p>` : ""}
      ${row.mentions < 30 ? '<p class="small muted">提及样本少，适合补样后再评估。</p>' : ""}
      ${row.quote ? `<blockquote>${esc(row.quote)}<footer>${esc(row.voice_id || "")} ${link(row)}</footer></blockquote>` : ""}
      ${row.comparison ? `<p>品类对照 · ${esc(row.comparison.label)}。${esc(task.market_name)} ${pct(row.comparison.target)}，国内 ${pct(row.comparison.domestic)}。${row.comparison.small_sample ? "国内样本少。" : ""}${row.comparison.evidence_id ? ` <button class="pill-btn" type="button" data-cite="${esc(row.comparison.evidence_id)}">查看对照原话</button>` : ""}</p>` : ""}
      </details>`).join("");
    if (study.recommendation) {
      renderPositioning(ev, study, evidence);
      return;
    }
    const action = findings.slice(0, 5).map(row => `<article class="research-action">
      <h3>${esc(row.hypothesis)}</h3><p>${esc(row.action)}</p><p class="small muted">先核实 · ${esc(row.question)}</p>
      <div class="research-actions">${row.release_id && document.getElementById("release-content") ? `<button type="button" class="pill-btn" data-research-handoff="content" data-release-id="${esc(row.release_id)}">用此洞察写渠道稿</button><button type="button" class="pill-btn" data-research-handoff="distribution" data-release-id="${esc(row.release_id)}">查看分发素材与审核</button>` : '<span class="small muted">可先记录验证，补齐本地证据与商品事实后再起草。</span>'}
        <button type="button" class="pill-btn" data-research-validate="${esc(row.aspect)}">记录验证</button></div></article>`).join("");
    report.innerHTML = block("研究计划", `<p><strong>${esc(task.market_name)} · ${esc(study.decision)}</strong>　${esc(study.question)}</p><ol>${study.questions.map(question => `<li>${esc(question)}</li>`).join("")}</ol>`) +
      productSources(study) +
      block(study.scoped ? "目标市场受众画像" : "目标市场品类背景", `<p>${esc(study.scope)} · ${num(study.scope_rows)} 条${scopeLabel}。按样本中的选购关注点划分，同一评论可进入多个维度。</p>${profile ? `<div class="research-profiles">${profile}</div>` : '<p class="notice off">本次可用评论不足。先收集当地语言的用户反馈，再建立画像。</p>'}`) +
      block("证据与国内对照", `<p>${esc(study.source || "暂无评论来源")}${study.scanned == null ? "" : ` · 筛查 ${num(study.scanned)} 条候选文本`}。${study.scoped ? `用于画像的同类样本与 ${num(study.category_rows)} 条品类背景分开统计。` : "当前使用品类样本，请用同类商品的原话进一步核实。"}</p>${study.method ? `<p class="small muted">${esc(study.method)}</p>` : ""}${study.domestic ? `<p class="small muted">国内对照来源 · ${esc(study.domestic)}。${esc(study.basis || "")}，比较范围为品类样本。</p>` : ""}${evidence}`, "research-evidence") +
      block("行动与验证", `${action || '<p class="notice off">待补证据。可在真实产品中调整市场、商品类型或研究问题后重新调研。</p>'}${findings.length ? `<form id="research-feedback"><h3>跟踪验证结果</h3><label>要验证的维度<select name="aspect">${options(findings.map(row => [row.aspect, row.label]))}</select></label>
      <p><strong>${esc(study.metric)}</strong> · ${esc(study.experiment)}</p><div class="research-fields"><label>结果<select name="outcome">${options([["pending", "待验证"], ["supported", "初步支持"], ["mixed", "结果不明确"], ["rejected", "需要调整"]])}</select></label></div>
      <label>验证记录<textarea name="note" rows="2" maxlength="1200" placeholder="填写观察周期、实验组与对照组数据及结论"></textarea></label><div class="research-actions"><button type="submit" class="pill-btn">保存验证记录</button>${demo ? "" : '<button type="button" class="pill-btn" data-research-next>带入下一轮问题</button>'}<span id="research-feedback-status" role="status">记录保存在本浏览器。</span></div></form>` : ""}`);
    const feedback = $("#research-feedback");
    if (!feedback) return;
    const key = () => recordKey(ev.run_id, feedback.elements.aspect.value);
    const restore = () => {
      const record = readRecord(key());
      feedback.elements.outcome.value = record?.outcome || "pending";
      feedback.elements.note.value = record?.note || "";
      $("#research-feedback-status").textContent = record ? "已读取此维度的验证记录。" : "记录保存在本浏览器。";
    };
    feedback.elements.aspect.addEventListener("change", restore);
    feedback.addEventListener("submit", event => {
      event.preventDefault();
      const record = { outcome: feedback.elements.outcome.value, note: feedback.elements.note.value.trim() };
      records.set(key(), record);
      try {
        localStorage.setItem(key(), JSON.stringify(record));
        $("#research-feedback-status").textContent = "已保存此维度的验证记录。";
      } catch { $("#research-feedback-status").textContent = "当前浏览器无法持久保存，本页内仍可使用这条记录。"; }
    });
    restore();
  }

  report.addEventListener("click", event => {
    const jump = event.target.closest("[data-research-jump]");
    if (jump) {
      event.preventDefault();
      const row = [...report.querySelectorAll("[data-research-row]")].find(el => el.dataset.researchRow === jump.dataset.researchJump);
      if (!row) return;
      const source = row.closest("#research-evidence");
      if (source instanceof HTMLDetailsElement) source.open = true;
      row.open = true;
      row.scrollIntoView({ block: "center" });
      row.querySelector("summary").focus({ preventScroll: true });
    }
    const button = event.target.closest("[data-research-handoff]");
    if (button && !handoff(current.run_id, button.dataset.releaseId, button.dataset.researchHandoff)) {
      progress.textContent = "当前工作台已切换任务。请从历史记录打开此调研，或重新开展调研。";
      progress.scrollIntoView({ block: "center" });
    }
    const feedback = $("#research-feedback");
    const validate = event.target.closest("[data-research-validate]");
    if (validate && feedback) {
      feedback.elements.aspect.value = validate.dataset.researchValidate;
      feedback.elements.aspect.dispatchEvent(new Event("change"));
      feedback.elements.aspect.focus();
    }
    if (event.target.closest("[data-research-next]") && feedback) {
      const study = current.views.research;
      const row = study.findings.find(item => item.aspect === feedback.elements.aspect.value);
      const note = feedback.elements.note.value.trim();
      fill({ ...current.task, research_goal: study.goal, question: `${current.task.market_name}站的「${row.label}」是否仍应优先？${note ? `上一轮验证记录：${note}` : "请找更多同类评论，复核选购顾虑。"}`.slice(0, 300) });
      field("question").focus();
    }
  });

  document.addEventListener("workbench:final", event => {
    const ev = event.detail;
    if (ev.views?.research?.goal === "qualification" && tradeScenario) {
      selectLine("trade");
      fillTrade(ev.task);
      renderTrade(ev);
      return;
    }
    if (ev.views?.research && ev.task.scenario === "ecommerce") {
      selectLine("retail");
      fill({ unit_cost: "", weight_kg: "", ...ev.task, ...ev.task.cost_inputs, markets: ev.task.candidate_markets, research_goal: ev.views.research.goal });
      render(ev);
    } else if (current) {
      current = undefined;
      report.replaceChildren();
    }
  });
  function fillTrade(values) {
    const tradeForm = $("#trade-research-form");
    for (const [name, value] of Object.entries(values)) {
      const input = tradeForm.elements.namedItem(name);
      if (input) input.value = value ?? "";
    }
  }
  if (tradeScenario) {
    const tradeForm = $("#trade-research-form");
    const tradeStatus = $("#trade-research-progress");
    const tradeSubmit = tradeForm.querySelector('[type="submit"]');
    const defaultInquiry = (tradeScenario.examples[0]?.task || "").match(/「([^」]+)」/g) || [];
    if (demo) {
      tradeStatus.textContent = "正在读取德国询盘样例…";
      tradeForm.querySelectorAll("select").forEach(element => element.disabled = true);
      tradeForm.querySelectorAll("textarea").forEach(element => element.readOnly = true);
      window.researchDemo("trade").then(value => {
        fillTrade(value);
        tradeSubmit.disabled = false;
        tradeStatus.textContent = "展示信息已填好，点「分析报价准备度」即可体验。";
      }).catch(() => { tradeStatus.textContent = "预置询盘暂不可用，请刷新后重试。"; });
    } else {
      fillTrade({ inquiry: defaultInquiry[0]?.slice(1, -1), product_text: defaultInquiry[1]?.slice(1, -1), question: "报价前我需要向德国采购商和工厂确认什么？" });
    }
    tradeForm.addEventListener("submit", async event => {
      event.preventDefault();
      if (busy || tradeSubmit.disabled) return;
      const inputs = readFields(tradeForm, ["market", "category", "inquiry", "product_text", "question"]);
      const task = { ...inputs, scenario: "foreign_trade", research_goal: "qualification", task: inputs.question };
      if (!task.inquiry || !task.question) { tradeStatus.textContent = "请填写询盘原文与研究问题。"; return; }
      busy = tradeSubmit.disabled = true;
      tradeStatus.textContent = "正在核对采购商的报价要求…";
      try {
        await run(task, event => { if (event.type === "tool_start") tradeStatus.textContent = event.title; });
        tradeStatus.textContent = "分析完成，可查看报价缺口和英文回复。";
      } catch (error) { tradeStatus.textContent = error.message; }
      finally { busy = tradeSubmit.disabled = false; }
    });
  }
  form.addEventListener("input", () => {
    if (current?.views?.research?.recommendation) {
      current = undefined;
      report.replaceChildren();
      progress.textContent = "条件已更新，可以重新调研。";
    }
  });
  form.addEventListener("submit", async event => {
    event.preventDefault();
    if (busy || submit.disabled) return;
    const inputs = readFields(form, ["market", "category", "research_goal", "product_text", "product_facts", "question", "unit_cost", "weight_kg"]);
    const task = { ...inputs, scenario: "ecommerce", task: `研究问题：${inputs.question}` };
    for (const key of ["unit_cost", "weight_kg"]) { if (task[key]) task[key] = Number(task[key]); else delete task[key]; }
    if (task.research_goal === "market_select") {
      task.markets = [...form.querySelectorAll('[name="candidate"]:checked')].map(box => box.value).slice(0, 5);
      if (task.markets.length < 2) { progress.textContent = "多市场对比请至少选两个候选市场。"; return; }
      task.market = task.markets[0];
    }
    if (!task.question || !task.product_text) { progress.textContent = "请填写商品与研究问题。"; return; }
    current = undefined;
    report.replaceChildren();
    busy = submit.disabled = true;
    progress.textContent = "正在读取目标市场样本…";
    try {
      const stepLabels = { market_insight: "正在筛查当地评论和商品来源…", mismatch_card: "正在核对国内背景…" };
      await run(task, event => {
        if (event.type === "tool_start") progress.textContent = stepLabels[event.tool] || event.title;
      });
      progress.textContent = "调研完成";
      const heading = $("#research-recommendation") || report.querySelector("h2");
      if (heading && heading.getClientRects().length) {
        heading.tabIndex = -1;
        heading.scrollIntoView({ block: "center" });
        heading.focus({ preventScroll: true });
      }
    } catch (error) { progress.textContent = error.message; }
    finally { busy = submit.disabled = false; }
  });
};
