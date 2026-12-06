/* 卖点调研：说清卖什么、去哪个站、想弄明白什么，帮你找出该先讲的卖点；也能问购买顾虑、渠道、价位、合规、先去哪个市场。
   结论在上面，下一步是带着这个卖点去写稿；样本、原话和国内对照默认折叠。
   同一个文件里还放着调研结果共用的几块（当地背景、售价、合规、多市场对比、落地成本、出稿、知乎过来人），报价前调研也用它们。 */
(() => {
  "use strict";
  const O = window.Ocean;
  const esc = O.esc;
  const num = O.num;
  const pct = O.pct;
  const pct0 = O.pct0;
  const moneyValue = (value, currency, name) => (value == null ? "–" : `${Number(value).toLocaleString("zh-CN", { maximumFractionDigits: ({ JPY: 0, KRW: 0, IDR: 0, VND: 0 }[currency] ?? (value >= 100 ? 0 : 2)) })} ${esc(name || currency)}`);
  const CURRENCY_NAME = { JPY: "日元", EUR: "欧元", USD: "美元", GBP: "英镑", KRW: "韩元", BRL: "雷亚尔", MXN: "墨西哥比索", THB: "泰铢", IDR: "印尼盾", MYR: "令吉", PHP: "菲律宾比索", SAR: "沙特里亚尔", AED: "迪拉姆", AUD: "澳元", CAD: "加元", PLN: "兹罗提", TRY: "土耳其里拉", RUB: "卢布", VND: "越南盾", HKD: "港元", MOP: "澳门元" };
  const yuan = (value) => (value == null ? "–" : `${Math.round(value).toLocaleString("zh-CN")} 元`);
  const src = (id, label = "依据") => (id ? `<button type="button" class="src" data-cite="${esc(id)}">${esc(label)}</button>` : "");
  const GOALS = [["positioning", "该先讲哪个卖点"], ["friction", "买家最担心什么"], ["distribution", "先做哪个渠道、怎么讲"], ["pricing", "卖什么价位"], ["compliance", "上架前要办什么"], ["market_select", "先去哪个市场"]];
  const FIELDS = ["market", "category", "research_goal", "unit_cost", "weight_kg", "product_text", "product_facts", "question"];
  const VOICE_NOTE = { local: "当地语言的页面：可能是当地买家或当地媒体", en: "英文页面：多是测评和购买指南", zh: "中文的行业和卖家页面", b2b: "批发和供应商页面：进货渠道，不计入方面统计", other: "其他语言的页面" };

  /* ---------- 共用：做过的人怎么说（知乎过来人） ---------- */
  function veteransSection(final) {
    const vet = final.views?.veterans;
    if (!vet) return null;
    const lines = (vet.advice || "").split("\n").map((line) => line.replace(/^[-•]\s*/, "").trim()).filter(Boolean);
    const gaps = lines.filter((line) => line.startsWith("知乎内容没有覆盖"));
    const tips = lines.filter((line) => !gaps.includes(line));
    const body = tips.length
      ? `<ul class="plain">${tips.map((line) => `<li>${O.evidence.cited(line, O.run.evidence, "知乎原文")}</li>`).join("")}</ul>${gaps.map((line) => `<p class="small muted">${esc(line)}。这些要另找来源。</p>`).join("")}`
      : `<p class="small muted">这次没有找到能引用的知乎回答。</p>`;
    return { title: "做过的人怎么说", note: `${num(tips.length)} 条经验，来自知乎；适不适合你的商品，要你自己判断`, html: body, fold: true };
  }
  O.part("veterans", { section: veteransSection });

  /* ---------- 共用：各类调研结果里的一块块 ---------- */
  const openBlock = (found) => {
    if (!found) return "";
    const by = found.by_voice || {};
    const pages = found.pages || [];
    const aspects = (found.aspects || []).slice(0, 6);
    const widest = Math.max(1, ...aspects.map((row) => row.pages));
    const voiceName = { local: "当地语言的页面", en: "英文页面", zh: "中文的行业和卖家页面", b2b: "批发和供应商页面" };
    return `<section><h4>${esc(found.market_name)} · ${esc(found.subject)}</h4>
      <p class="small muted">网上查了 ${num((found.queries || []).length) } 个说法${found.terms?.source === "大模型翻译" ? "，当地的叫法是 AI 翻译的" : ""}。</p>
      ${pages.length ? `<p class="small">${["local", "en", "zh", "b2b"].filter((voice) => voice !== "b2b" || by.b2b).map((voice) => `<span class="tag">${num(by[voice] || 0)} 个${esc(voiceName[voice])}</span>`).join(" ")}${found.readable ? ` · ${num(found.readable)} 个页面能读` : ""}</p>` : ""}
      ${by.local ? "" : pages.length ? '<p class="note warn">没有找到当地语言、讲到这件商品的页面。下面是英文测评和中文行业、卖家的视角，<b>不是当地买家原话</b>，只能当线索。</p>' : '<p class="note warn">没有找到同时讲到这件商品和这个市场的页面。可以换当地的叫法、品牌或型号再查。</p>'}
      ${aspects.length ? `<h4>页面里讲到的方面</h4><ul class="bars">${aspects.map((row) => `<li><span>${esc(row.label_zh)}</span>${O.bar(row.pages / widest, 1)}<b>${num(row.pages)}/${num(found.readable)}</b>${src(row.examples[0], "例页")}</li>`).join("")}</ul><p class="small muted">一个页面可以讲到几个方面。</p>` : ""}
      ${(found.findings || []).length ? `<h4>带摘录的发现</h4>${found.findings.map((row) => `<div class="finding"><b>${esc(row.observation)}</b><p class="small muted">${esc(row.voice_label || "")} · 摘录：「${esc(row.quote)}」</p>${row.next ? `<p>${esc(row.next)}</p>` : ""}${src(row.source_id, "看原页")}</div>`).join("")}` : ""}
      ${pages.length ? `<details class="chk-more"><summary>全部页面 · ${num(pages.length)} 个</summary>${["local", "en", "zh", "other", "b2b"].filter((voice) => pages.some((p) => p.voice === voice)).map((voice) => `<p class="small muted">${esc(VOICE_NOTE[voice])}</p><ul class="plain small">${pages.filter((p) => p.voice === voice).map((p) => `<li>${O.link(p.url, p.title || p.host)} <span class="muted">${esc(p.host)}</span> ${src(p.id, p.id)}</li>`).join("")}</ul>`).join("")}</details>` : ""}</section>`;
  };
  const priceBlock = (prices) => {
    if (!prices) return "";
    const retail = prices.retail, b2b = prices.b2b;
    const rows = (prices.prices || []).slice(0, 12);
    const band = (label, item) => (item ? `<div class="band"><span>${label}</span><b>${moneyValue(item.p25, prices.currency, prices.currency_name)} – ${moneyValue(item.p75, prices.currency, prices.currency_name)}</b><small>中位 ${moneyValue(item.median, prices.currency, prices.currency_name)} · ${num(item.n)} 个价格</small></div>` : "");
    return `<section><h4>当地卖多少钱 · ${esc(prices.currency_name || "")}</h4>
      ${retail || b2b ? band("零售和测评页面", retail) + band("批发和供应商页面（进货价）", b2b) : `<p class="note warn">没有读到以${esc(prices.currency_name)}标价、又讲这件商品的页面。直接在目标平台按同款搜，记 10 个以上标价再定测试价。</p>`}
      <p class="small muted">${esc(prices.caveat)}</p>
      ${rows.length ? `<details class="chk-more"><summary>读到的价格 · ${num((prices.prices || []).length)} 个</summary><div class="table-wrap"><table class="small"><thead><tr><th class="num">价格</th><th>原文</th><th>来源</th></tr></thead><tbody>
        ${rows.map((r) => `<tr><td class="num">${moneyValue(r.value, prices.currency, prices.currency_name)}${r.b2b ? ' <span class="tag">批发</span>' : ""}</td><td>${esc(r.window)}</td><td>${src(r.source_id, "页面")}</td></tr>`).join("")}</tbody></table></div></details>` : ""}</section>`;
  };
  const complianceBlock = (rules) => {
    if (!rules) return "";
    const items = rules.items || [];
    return `<section><h4>上架前要办什么 · ${esc(rules.market_name)}</h4><p class="small muted">${esc(rules.caveat)}</p>
      ${items.length ? `<ol class="plain checks-list">${items.map((row) => `<li><b>${esc(row.name)}</b> <span class="tag">${esc(row.scope)}</span><p>${esc(row.what)}</p><p class="small muted">找谁办：${esc(row.who)} ${O.link(row.url)} ${src(row.id, row.id)}</p></li>`).join("")}</ol>` : ""}
      ${(rules.fallback || []).length ? `<p class="note warn">还没有收录${esc(rules.market_name)}这个品类的具体条目，先从这几处查：</p><ul>${rules.fallback.map((row) => `<li><b>${esc(row.name)}</b>：${esc(row.what)}</li>`).join("")}</ul>` : ""}
      ${(rules.claims || []).length ? `<h4>文案里有风险的说法</h4><ul class="plain">${rules.claims.map((f) => `<li>「${esc(f.match)}」${esc(f.title)}${src("RULE-" + f.rule_id, "规则")}</li>`).join("")}</ul>` : ""}</section>`;
  };
  const compareBlock = (compare) => {
    if (!compare || !(compare.rows || []).length) return "";
    const dims = compare.dimensions || {};
    const keys = Object.keys(dims);
    const by = Object.fromEntries(compare.rows.map((row) => [row.market, row]));
    const order = compare.ranking.map((m) => by[m]);
    const cell = (row, key) => { const v = row.scores[key]; return v == null ? '<td class="num muted">–</td>' : `<td class="num"><b>${v}</b>${row.evidence?.[key] ? src(row.evidence[key], "依据") : ""}</td>`; };
    const verdict = compare.decided ? `先做 <b>${esc(by[compare.leader].name)}</b>` : compare.close ? `<b>${esc(by[compare.leader].name)}</b> 只高 ${num(compare.gap)} 分，和第二名难分先后` : "证据不够，暂时排不出先后";
    return `<section><h4>先去哪：${esc(compare.subject)} · ${num(compare.rows.length)} 个候选市场</h4><p>${verdict}。<span class="small muted">${esc(compare.caveat)}</span></p>
      <div class="table-wrap"><table class="small"><thead><tr><th>市场</th><th class="num">综合</th>${keys.map((k) => `<th class="num">${esc(dims[k].label)}</th>`).join("")}<th>查到了什么</th></tr></thead>
      <tbody>${order.map((row, i) => `<tr class="${i === 0 && compare.decided ? "lead" : ""}"><th>${esc(row.name)}${row.open ? ' <span class="tag">没有评论库</span>' : ""}</th>
        <td class="num"><b>${row.total ?? "–"}</b><br><small class="muted">查到 ${O.pct0(row.coverage)}</small> ${src("MKT-" + row.market, "明细")}</td>
        ${keys.map((k) => cell(row, k)).join("")}<td><ul class="plain small">${(row.facts || []).map((f) => `<li>${esc(f)}</li>`).join("")}</ul></td></tr>`).join("")}</tbody></table></div>
      <p class="small muted">讨论热度、${esc(dims.money?.label || "毛利空间")}、合规门槛、过来人经验是候选市场之间的相对分；当地证据是绝对档。「–」是没查到，不算 0。${(compare.flat || []).length ? `「${(compare.flat || []).map((k) => dims[k]?.label).join("、")}」各市场一样，不分高下。` : ""}${compare.has_cost ? "" : " 没填单件成本，毛利空间只按标价高低比。"}</p></section>`;
  };
  const costBlock = (cost) => {
    if (!cost) return "";
    const name = CURRENCY_NAME[cost.currency];
    const range = (pair) => (pair ? `${moneyValue(Math.min(...pair), cost.currency, name)} – ${moneyValue(Math.max(...pair), cost.currency, name)}` : "–");
    const share = (pair) => (pair[0] === pair[1] ? pct0(pair[0]) : `${pct0(pair[0])}–${pct0(pair[1])}`);
    const rows = cost.optimistic ? [["乐观", cost.optimistic], ["保守", cost.pessimistic]] : [];
    return `<section><h4>卖到${esc(cost.market_name)}赚不赚钱</h4>
      <p class="small muted">${esc(cost.platform?.name || "")} · 税 ${share(cost.tax)}（标价${cost.price_includes_tax ? "含" : "不含"}税）· 关税 ${share(cost.duty)} · 平台佣金 ${share(cost.platform?.commission || [0, 0])} ${src(cost.cost_id, "假设")}</p>
      ${cost.unit_cost == null ? '<p class="note warn">没有单件成本，算不出毛利。在输入里补上成本和重量再调研一次。</p>' : `
      <div class="band"><span>不亏本的售价</span><b>${range(cost.break_even_local)}</b><small>单件成本 ${yuan(cost.unit_cost)} · ${cost.weight_kg}kg${cost.weight_assumed ? "（默认）" : ""}</small></div>
      <div class="band"><span>要留 ${pct0(cost.target_margin)} 毛利，得卖到</span><b>${range(cost.target_price_local)}</b><small>按税、佣金、小包运费、关税的参考区间</small></div>
      ${cost.margin_range ? `<div class="band${cost.margin_rate_range[1] < 0 ? " bad" : ""}"><span>按${esc(cost.price_source)} ${moneyValue(cost.price_local, cost.currency, name)} 卖</span><b>毛利率 ${pct0(cost.margin_rate_range[0])} – ${pct0(cost.margin_rate_range[1])}</b><small>单件 ${yuan(cost.margin_range[0])} – ${yuan(cost.margin_range[1])}${cost.price_id ? " " + src(cost.price_id, "标价来源") : ""}</small></div>` : '<p class="small muted">没有当地售价，只给了不亏本的售价。</p>'}
      ${rows.length ? `<details class="chk-more"><summary>逐项拆开</summary><div class="table-wrap"><table class="small"><thead><tr><th></th><th class="num">运费</th><th class="num">关税</th>${cost.margin_range ? '<th class="num">税</th><th class="num">佣金</th><th class="num">毛利</th>' : ""}</tr></thead><tbody>
        ${rows.map(([label, c]) => `<tr><th>${label}</th><td class="num">${yuan(c.freight)}</td><td class="num">${yuan(c.duty)}</td>${cost.margin_range ? `<td class="num">${yuan(c.tax)}</td><td class="num">${yuan(c.commission)}</td><td class="num">${yuan(c.margin)}</td>` : ""}</tr>`).join("")}</tbody></table></div></details>` : ""}`}
      <p class="small muted">${esc(cost.caveat || "")}${cost.note ? " " + esc(cost.note) : ""}</p></section>`;
  };
  const draftBlock = (draft) => {
    if (!draft || !(draft.lines || []).length) return "";
    return `<section><h4>${draft.mode === "llm" ? `当地语言的稿子 · ${esc(draft.language_name)}` : "出稿提纲（还没接上 AI 写稿）"}</h4><p class="small muted">${esc(draft.caveat)}</p>
      <div class="paper">${draft.lines.map((line) => `<div class="unit"><div class="foreign${line.role === "title" ? " is-title" : ""}">${esc(O.plain(line.text))}</div>${line.zh ? `<div class="zh">${esc(line.zh)}</div>` : ""}
        ${line.status === "ok" ? "" : `<div class="small"><span class="tag warn">待核</span> ${esc((line.problems || []).join("；"))}</div>`}${(line.cites || []).length ? `<div>${line.cites.map((id) => src(id, "依据")).join(" ")}</div>` : ""}</div>`).join("")}</div>
      ${(draft.facts || []).length ? `<details class="chk-more"><summary>用到的商品事实 · ${num(draft.facts.length)} 条</summary><ul class="plain small">${draft.facts.map((f) => `<li>${esc(f.text)} <span class="muted">${esc(f.source)}</span></li>`).join("")}</ul></details>` : ""}</section>`;
  };
  const experimentNote = (study) => `<p class="small muted">怎么验证 · ${esc(study.experiment || "")}${study.metric ? `（看${esc(study.metric)}）` : ""}</p>`;
  O.part("study-blocks", { open: openBlock, price: priceBlock, compliance: complianceBlock, compare: compareBlock, cost: costBlock, draft: draftBlock, experiment: experimentNote });

  /* ---------- 这件商品在当地的背景（全网搜索到的公开资料） ---------- */
  function productSources(study) {
    const product = study.product_research;
    if (!product) return null;
    const sources = product.sources || [];
    return { title: `${esc(product.market)} · ${esc(product.product)}：这件商品的背景`, fold: true, html: `
      ${product.queries?.length ? `<p class="small muted">查了这些说法：${esc(product.queries.join(" / "))}</p>` : ""}
      ${product.reason ? `<p>${esc(product.reason)}</p>` : ""}
      ${sources.length ? '<p class="small muted">下面的发现来自公开网页的摘要。买家评价、媒体测评和商家说明，要按来源核对。</p>' : ""}
      ${sources.length && !sources.some((row) => row.target_language) ? '<p class="small muted">查到了商品背景资料，但还缺目标市场语言的来源。</p>' : ""}
      ${(product.findings || []).map((row) => `<div class="finding"><b>${esc(row.observation)}</b><p>${esc(row.next)}</p>${src(row.source_id, "查看依据")}</div>`).join("")}
      ${sources.length ? `<details class="chk-more" ${product.findings?.length ? "" : "open"}><summary>公开来源 · ${num(sources.length)} 条</summary>${sources.map((row) => `<blockquote><b>${esc(row.title)}</b><p>${esc(row.quote)}</p>${O.link(row.url)}</blockquote>`).join("")}</details>` : ""}` };
  }

  /* ---------- 结论：该先讲哪个卖点 ---------- */
  const METRICS = [["control_visits", "原版访问", 1], ["control_adds", "原版加购", 0], ["variant_visits", "测试版访问", 1], ["variant_adds", "测试版加购", 0]];
  function positioning(final, study) {
    const decision = study.recommendation;
    const task = final.task;
    const focus = study.findings.find((row) => row.aspect === decision.aspect);
    const alternative = study.findings.find((row) => row.aspect === decision.alternative);
    const canDraft = decision.status === "ready_for_test";
    const canRecord = canDraft || decision.status === "manual_test";
    const label = focus?.label || decision.title;
    // 没有买家评论支撑时（比如只查了公开来源），交给下一步的是一个方向，不是一个卖点
    const offer = () => O.handoff.offer({ kind: "selling_point", label, payload: { market: task.market, market_name: task.market_name, category: task.category, category_name: task.category_name,
      product_text: task.product_text, product_facts: task.product_facts, question: study.question, point: focus?.label || null } });
    const toWrite = () => { offer(); O.go("listing", { accept: "selling_point" }); };
    const evidence = (study.findings || []).map((row) => `<details class="finding" data-aspect="${esc(row.aspect)}"><summary><b>${esc(row.label)}</b><span class="small muted">${num(row.mentions)} / ${num(study.scope_rows)} 条提到${row.question_match ? " · 和你的问题有关" : ""}</span></summary>
        ${row.denominator ? `<p class="small">${esc(row.negative_label)}出现在 ${num(row.negative)} / ${num(row.denominator)} 条有相应标签的评论里。</p>` : ""}
        ${row.mentions < 30 ? '<p class="small muted">提到的样本少，最好补样后再评估。</p>' : ""}
        ${row.quote ? `<blockquote lang="${esc(row.language || "")}">${esc(row.quote)}<footer class="small muted">${esc(row.voice_id || "")} ${O.link(row.url)}</footer></blockquote>` : ""}
        ${row.comparison ? `<p class="small">和国内比 · ${esc(row.comparison.label)}：${esc(task.market_name)} ${pct(row.comparison.target)}，国内 ${pct(row.comparison.domestic)}${row.comparison.small_sample ? "（国内样本少）" : ""} ${row.comparison.evidence_id ? src(row.comparison.evidence_id, "看两边的原话") : ""}</p>` : ""}
      </details>`).join("");
    O.result.show({ kicker: `${esc(study.product_research?.product || task.product_text || study.scope)} · ${esc(study.question)}`, title: decision.title,
      verdict: `${focus ? `<p>${num(focus.mentions)} / ${num(study.scope_rows)} 条同类评论提到这一点${study.date_range ? "" : "（历史样本，适合用来提出要试的卖点）"}。</p>` : ""}
        <p>${esc(decision.next)}</p>${decision.fact ? `<p><b>用到的商品事实</b> · ${esc(decision.fact)}</p>` : ""}
        ${alternative ? `<p class="small muted">下一个可以核实「${esc(alternative.label)}」· ${esc(alternative.question)}</p>` : ""}`,
      primary: { label: focus ? "带着这个卖点去写稿" : "带着这个方向去写稿", onClick: toWrite },
      actions: canDraft ? [{ label: "只生成一行测试要点", onClick: () => testDraft(final, study, decision) }] : [],
      sections: [
        { title: "做成两份渠道稿", note: "Amazon 商品页 + 短视频", fold: true, html: "", mount: (node) => O.use("release")?.mount(node.querySelector(".more-body"), final, { pick: decision.release_id }) },
        productSources(study),
        veteransSection(final),
        { title: "样本、买家原话和国内对照", fold: true, html: `<p>${esc(O.source(study.source) || "暂无评论来源")} · ${num(study.scope_rows)} 条${study.scoped ? "同类商品评论" : "品类评论"}${study.domestic ? ` · 国内背景：${esc(study.domestic)}` : ""}</p>
          ${study.method ? `<p class="small muted">${esc(study.method)}</p>` : ""}${evidence || '<p class="small muted">当前样本没有可展示的原话。</p>'}` },
        canRecord ? { title: "回填测试结果", fold: true, html: "", mount: (node) => feedbackForm(node, final, study, focus) } : null,
        { title: "接着问", note: "换个卖点、问句依据都行", fold: true, html: "", mount: (node) => O.use("ask")?.mount(node.querySelector(".more-body"), final, { rerunTo: rerun }) },
      ],
      next: [{ label: "带去上新任务", onClick: async () => { await O.use("launcher")?.start({ product_text: task.product_text, market: task.market, category: task.category, question: study.question, product_facts: task.product_facts }); } },
        { label: "换个问题再调研", onClick: () => O.panel.unfold() }] });
    if (decision.status === "needs_facts") O.result.host().querySelector(".verdict").insertAdjacentHTML("afterend", O.ui.note("还缺商品事实，补上以后才能起草测试稿。<button type=\"button\" class=\"link\" id=\"need-facts\">去补</button>", "warn"));
    O.result.host().querySelector("#need-facts")?.addEventListener("click", () => { O.panel.unfold(); document.querySelector('#cap-body [name="product_facts"]')?.focus(); });
  }

  // 只把选中的卖点放到商品要点第一位，其余沿用原版：一行能拿去测的要点
  async function testDraft(final, study, decision) {
    const host = O.result.host();
    let box = host.querySelector("#test-draft");
    if (!box) { box = document.createElement("div"); box.id = "test-draft"; box.className = "block"; host.querySelector(".result-actions").after(box); }
    box.innerHTML = O.ui.loading("正在生成测试要点…");
    const focus = study.findings.find((row) => row.aspect === decision.aspect);
    try {
      const result = await O.api("/api/distribution/package", { body: { run_id: final.run_id, insight_id: decision.release_id, facts: final.task.product_facts || "", use_llm: O.ready("llm"), channel: "amazon_listing" } });
      if (result.status !== "ready_for_review") { box.innerHTML = O.ui.note((result.notes || []).map(esc).join(" "), "warn"); return; }
      const draft = result.channels.find((item) => item.id === "amazon_listing");
      const lead = draft.sections.find((section) => section.label === "商品要点")?.text;
      box.innerHTML = `<h3>Amazon 商品页的测试要点</h3><p class="small muted">只把「${esc(focus?.label || "")}」放到商品要点第一位，其余沿用原版。</p>
        <div class="paper"><div class="foreign">${esc(lead)}</div></div><ul class="plain small">${draft.checks.map((check) => `<li>${esc(check)}</li>`).join("")}</ul>
        <div class="form-actions"><button type="button" class="ghost" id="copy-lead">复制这一条要点</button></div>`;
      box.querySelector("#copy-lead").addEventListener("click", (event) => O.copy(lead, event.currentTarget));
    } catch (error) { box.innerHTML = O.ui.fail(error); }
  }

  // 测过了就把结果填回来：建议会跟着更新。记录留在本浏览器。
  function feedbackForm(node, final, study, focus) {
    const key = `ocean-go:research:${final.run_id}:${focus.aspect}`;
    const read = (slot) => { try { return JSON.parse(localStorage.getItem(slot)); } catch { return null; } };
    const previous = read(key) || read(`${key}:example`);
    const root = node.querySelector(".more-body");
    root.innerHTML = `<p>${esc(study.experiment)}</p>
      <form class="feedback">
        <div class="row">
          <label class="field">结果<select name="outcome">${O.options([["pending", "还没结论"], ["supported", "支持这个卖点"], ["mixed", "结果不明确"], ["rejected", "要调整"]], "pending")}</select></label>
          <label class="field">观察了多久<input name="period" maxlength="120" placeholder="例如：12 月 4 日至 10 日"></label>
        </div>
        <details><summary>填两版的数据（选填）</summary><p class="small muted">加购按发生加购的访问次数填。</p>
          <div class="row">${METRICS.map(([name, label, min]) => `<label class="field">${label}<input name="${name}" type="number" min="${min}" step="1" inputmode="numeric"></label>`).join("")}</div></details>
        <label class="field">补充观察<input name="note" maxlength="1200" placeholder="例如：两版流量来源不同"></label>
        <label class="check"><input type="checkbox" name="simulated"> 这是演示用的模拟数据</label>
        <div class="form-actions"><button type="button" class="link" data-example>填入示例</button><button type="submit" class="btn ghost strong">保存并更新建议</button><span role="status"></span></div>
      </form><div class="feedback-result" aria-live="polite"></div>`;
    const form = root.querySelector("form");
    const status = form.querySelector('[role="status"]');
    const update = root.querySelector(".feedback-result");
    const renderUpdate = (record) => {
      if (!record?.result) return;
      const rates = record.control_visits == null ? "" : `原版 ${pct(record.control_adds / record.control_visits)} · 测试版 ${pct(record.variant_adds / record.variant_visits)}`;
      update.innerHTML = `<div class="finding"><b>${esc(record.result.title)}</b><p>${esc(record.result.action)}</p>${record.simulated ? '<p class="small muted">模拟数据，只用来看建议会怎么变。</p>' : ""}${rates ? `<p class="small muted">${esc(rates)} · ${esc(record.period || "没填观察了多久")}</p>` : ""}</div>`;
    };
    if (previous) {
      for (const input of form.elements) if (input.type !== "checkbox" && input.name && previous[input.name] != null) input.value = previous[input.name];
      form.elements.simulated.checked = !!previous.simulated;
      renderUpdate(previous);
    }
    form.querySelector("[data-example]").addEventListener("click", () => {
      const fill = { outcome: "supported", period: "示例 · 11 月 2 日至 15 日", control_visits: 1240, control_adds: 99, variant_visits: 1260, variant_adds: 126, note: `模拟：只把「${focus.label}」放到第一条要点，两版价格和配送条件一致。` };
      for (const [name, value] of Object.entries(fill)) form.elements.namedItem(name).value = value;
      form.elements.simulated.checked = true;
      form.querySelector("details").open = true;
      status.textContent = "填的是演示数据，保存后能看到建议怎么变。";
    });
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      const fields = Object.fromEntries(new FormData(form));
      const record = { ...fields, aspect: focus.aspect, simulated: form.elements.simulated.checked };
      for (const [name] of METRICS) record[name] = fields[name] === "" ? null : Number(fields[name]);
      const supplied = METRICS.filter(([name]) => record[name] !== null).length;
      if (supplied && supplied !== METRICS.length) { status.textContent = "两版的访问数和加购数要一起填。"; return; }
      if (record.control_adds > record.control_visits || record.variant_adds > record.variant_visits) { status.textContent = "加购数不能超过这一版的访问数。"; return; }
      const save = form.querySelector('[type="submit"]');
      save.disabled = true;
      status.textContent = "正在更新建议…";
      try {
        record.result = await O.api(`/api/agent/runs/${encodeURIComponent(final.run_id)}/research-feedback`, { body: record });
        const slot = record.simulated ? `${key}:example` : key;
        try { localStorage.setItem(slot, JSON.stringify(record)); status.textContent = record.simulated ? "模拟的复盘存在了这个浏览器里。" : "存好了。"; }
        catch { status.textContent = "本页已经记下，但这个浏览器存不住，关掉就没了。"; }
        renderUpdate(record);
      } catch (error) { status.textContent = O.say(error); }
      finally { save.disabled = false; }
    });
  }

  /* ---------- 结论：价位、合规、先去哪个市场、没有评论库的市场 ---------- */
  function plus(final, study) {
    const blocks = O.use("study-blocks");
    const task = final.task;
    const lead = (title, body) => `<section>${title ? `<h4>${title}</h4>` : ""}${body}</section>`;
    if (study.goal === "market_select") {
      const first = (study.actions || [])[0];
      const leader = study.compare.rows.find((row) => row.market === study.compare.leader);
      O.result.show({ kicker: `${esc(study.market_name)} · ${esc(study.subject)}`, title: first?.title || study.decision,
        verdict: `${(study.actions || []).length > 1 ? `<p>${esc(study.actions[0].text)} ${src(study.actions[0].evidence_id)}</p><ol class="plain">${study.actions.slice(1).map((row) => `<li><b>${esc(row.title)}</b><p>${esc(row.text)} ${src(row.evidence_id)}</p></li>`).join("")}</ol>` : ""}
          ${blocks.experiment(study)}`,
        primary: { label: `在${esc(leader?.name || "")}接着调研卖点`, onClick: () => prefill({ market: leader?.market, research_goal: "positioning", question: `在${leader?.name || ""}，商品页应该先讲什么？` }) },
        sections: [{ html: blocks.compare(study.compare) }, veteransSection(final), { title: "接着问", fold: true, html: "", mount: (node) => O.use("ask")?.mount(node.querySelector(".more-body"), final, { rerunTo: rerun }) }],
        next: [{ label: "换个问题再调研", onClick: () => prefill({}) }] });
      return;
    }
    const tags = [study.open_market ? "这个市场没有评论库，依据是现查的" : "", study.open_subject ? "这个词典外商品，按商品名现查" : ""].filter(Boolean);
    const order = study.goal === "pricing" ? [blocks.price(study.price_scan), blocks.open(study.open_research), blocks.compliance(study.compliance)]
      : study.goal === "compliance" ? [blocks.compliance(study.compliance), blocks.open(study.open_research), blocks.price(study.price_scan)]
      : [blocks.open(study.open_research), blocks.draft(study.open_draft), blocks.price(study.price_scan), blocks.compliance(study.compliance)];
    if (study.goal === "pricing") order.splice(1, 0, blocks.cost(study.landed_cost)); else order.push(blocks.cost(study.landed_cost));
    if (study.goal !== "open") order.push(blocks.draft(study.open_draft));
    O.result.show({ kicker: `${esc(study.market_name)} · ${esc(study.subject)}`, title: study.decision,
      verdict: `${tags.length ? `<p>${tags.map((tag) => `<span class="tag">${esc(tag)}</span>`).join(" ")}</p>` : ""}
        ${(study.actions || []).length ? `<ol class="plain">${study.actions.map((row) => `<li><b>${esc(row.title)}</b><p>${esc(row.text)} ${src(row.evidence_id)}</p></li>`).join("")}</ol>` : '<p class="note warn">这次没有拿到能支撑结论的依据，下面各块写了原因。</p>'}${blocks.experiment(study)}`,
      sections: [{ html: order.join("") }, veteransSection(final), { title: "接着问", fold: true, html: "", mount: (node) => O.use("ask")?.mount(node.querySelector(".more-body"), final, { rerunTo: rerun }) }],
      next: [{ label: "换个问题再调研", onClick: () => prefill({}) }] });
  }

  /* ---------- 没有明确推荐时：画像、依据和要验证的事 ---------- */
  function general(final, study) {
    const task = final.task;
    const findings = study.findings || [];
    const scopeLabel = study.scoped ? "同类商品评论" : "品类评论";
    const profile = findings.slice(0, 3).map((row) => `<div><h4>在意「${esc(row.label)}」的买家</h4><p>有 ${num(row.mentions)} 条评论提到这一点。</p><p class="small muted">还要核实 · ${esc(row.question)}</p></div>`).join("");
    const evidence = findings.map((row) => `<details class="finding" data-aspect="${esc(row.aspect)}"><summary><b>${esc(row.label)}</b><span class="small muted">${num(row.mentions)} / ${num(study.scope_rows)} 条提到</span></summary>
        ${row.quote ? `<blockquote>${esc(row.quote)}<footer class="small muted">${esc(row.voice_id || "")} ${O.link(row.url)}</footer></blockquote>` : ""}
        ${row.comparison ? `<p class="small">和国内比 · ${esc(row.comparison.label)}：${esc(task.market_name)} ${pct(row.comparison.target)}，国内 ${pct(row.comparison.domestic)}${row.comparison.evidence_id ? src(row.comparison.evidence_id, "看两边的原话") : ""}</p>` : ""}</details>`).join("");
    const action = findings.slice(0, 5).map((row) => `<div class="finding"><b>${esc(row.hypothesis)}</b><p>${esc(row.action)}</p><p class="small muted">先核实 · ${esc(row.question)}</p>
        <div class="form-actions">${row.release_id ? `<button type="button" class="ghost" data-handoff="content" data-release-id="${esc(row.release_id)}">用这个洞察写渠道稿</button><button type="button" class="ghost" data-handoff="distribution" data-release-id="${esc(row.release_id)}">看分发素材和审核</button>` : '<span class="small muted">先记下要验证什么，补齐当地依据和商品事实后再起草。</span>'}
          <button type="button" class="ghost" data-validate="${esc(row.aspect)}">记录验证</button></div></div>`).join("");
    O.result.show({ kicker: `${esc(task.market_name)} · ${esc(study.decision)}`, title: study.decision || "这次调研的发现",
      verdict: `<p>${esc(study.question)}</p><ol>${(study.questions || []).map((question) => `<li>${esc(question)}</li>`).join("")}</ol>`,
      sections: [
        productSources(study),
        { title: study.scoped ? "当地买家在意什么" : "这个品类在当地的情况", html: `<p>${esc(study.scope)} · ${num(study.scope_rows)} 条${scopeLabel}。按买家选购时关心的点来分，一条评论可以进几个点。</p>${profile ? `<div class="cols">${profile}</div>` : '<p class="note warn">这次能用的评论不够。先收一些当地语言的买家反馈，再来看画像。</p>'}` },
        { title: "依据和国内对照", fold: true, html: `<p>${esc(O.source(study.source) || "暂无评论来源")}${study.scanned == null ? "" : ` · 筛了 ${num(study.scanned)} 条候选文本`}。${study.scoped ? `同类商品的样本和 ${num(study.category_rows)} 条品类背景分开算。` : "现在用的是整个品类的样本，请用同类商品的原话进一步核实。"}</p>${study.domestic ? `<p class="small muted">国内对照 · ${esc(study.domestic)}</p>` : ""}${evidence}` },
        { title: "可以试什么、怎么验证", html: (action || '<p class="note warn">依据还不够。换个市场、商品类型或问题再调研一次。</p>') + (findings.length ? `<form class="feedback" id="research-feedback"><h4>跟踪验证结果</h4>
            <div class="row"><label class="field">验证哪个点<select name="aspect">${O.options(findings.map((row) => [row.aspect, row.label]))}</select></label>
              <label class="field">结果<select name="outcome">${O.options([["pending", "还没结论"], ["supported", "初步支持"], ["mixed", "结果不明确"], ["rejected", "要调整"]])}</select></label></div>
            <p class="small muted"><b>${esc(study.metric)}</b> · ${esc(study.experiment)}</p>
            <label class="field">验证记录<textarea name="note" rows="2" maxlength="1200" placeholder="写了观察了多久、两版的数据和结论"></textarea></label>
            <div class="form-actions"><button type="button" class="link" data-example>填入示例</button><button type="submit" class="btn ghost strong">保存验证记录</button><span role="status">记录存在这个浏览器里。</span></div></form>` : "") , mount: wireGeneral },
        veteransSection(final),
        { title: "接着问", fold: true, html: "", mount: (node) => O.use("ask")?.mount(node.querySelector(".more-body"), final, { rerunTo: rerun }) },
      ],
      next: [{ label: "换个问题再调研", onClick: () => prefill({}) }] });
    function wireGeneral(node) {
      node.querySelectorAll("[data-handoff]").forEach((button) => button.addEventListener("click", () => {
        const body = document.createElement("div");
        O.use("release")?.mount(body, final, { pick: button.dataset.releaseId });
        O.drawer.open(button.dataset.handoff === "content" ? "用这个洞察写渠道稿" : "分发素材与审核", "", { mount: (drawerBody) => drawerBody.append(body) });
      }));
      node.querySelectorAll("[data-validate]").forEach((button) => button.addEventListener("click", () => {
        const form = node.querySelector("#research-feedback");
        if (!form) return;
        form.elements.aspect.value = button.dataset.validate;
        form.elements.aspect.dispatchEvent(new Event("change"));
        form.elements.aspect.focus();
      }));
      const form = node.querySelector("#research-feedback");
      if (!form) return;
      const key = () => `ocean-go:research:${final.run_id}:${form.elements.aspect.value}`;
      const restore = () => {
        let record = null;
        try { record = JSON.parse(localStorage.getItem(key())); } catch { /* nothing saved */ }
        form.elements.outcome.value = record?.outcome || "pending";
        form.elements.note.value = record?.note || "";
        form.querySelector('[role="status"]').textContent = record ? "读过这个点以前的验证记录。" : "记录存在这个浏览器里。";
      };
      form.elements.aspect.addEventListener("change", restore);
      form.querySelector("[data-example]").addEventListener("click", () => {
        const label = form.elements.aspect.selectedOptions[0]?.textContent || "这个点";
        const byGoal = { friction: "11 月 2–15 日，原版收到 18 条同类问题（180 次访问），测试版 10 条（200 次访问）。", distribution: "11 月 2–15 日，同一个平台，原素材 26 次点击 / 2,000 次曝光，测试素材 39 次点击 / 2,100 次曝光。" };
        form.elements.outcome.value = "supported";
        form.elements.note.value = `模拟验证「${label}」：${byGoal[study.goal] || `${study.metric}，先记原版，再按同样的口径复测。`}`;
        form.querySelector('[role="status"]').textContent = "填的是示例，保存后留作记录。";
      });
      form.addEventListener("submit", (event) => {
        event.preventDefault();
        const record = { outcome: form.elements.outcome.value, note: form.elements.note.value.trim() };
        try { localStorage.setItem(key(), JSON.stringify(record)); form.querySelector('[role="status"]').textContent = "存好了。"; }
        catch { form.querySelector('[role="status"]').textContent = "这个浏览器存不住，本页里还能用这条记录。"; }
      });
      restore();
    }
  }

  function render(final) {
    const study = final.views?.research;
    if (!study) return;
    state.last = final;
    if (study.recommendation) positioning(final, study);
    else if (["open", "pricing", "compliance", "market_select"].includes(study.goal)) plus(final, study);
    else general(final, study);
    O.debug.add("文字版报告", (final.report?.sections || []).map((section) => `<h4>${esc(section.title)}</h4>${(section.paragraphs || []).map((p) => `<p>${O.evidence.withIds(p.text)}</p>`).join("")}`).join(""));
  }
  const rerun = (again) => { const page = O.run.pageOf(again.task, again.views); if (page === "research") render(again); else O.go(page, { replay: again.run_id }, { replace: true }); };

  /* ---------- 输入 ---------- */
  const state = { values: {}, last: null, busy: false };
  const SAMPLE_QUESTIONS = { friction: "日本站面部精华的买家最担心什么，商品页怎么提前说清？", distribution: "日本站面部精华先做商品页还是短视频，各渠道怎么讲质地？",
    pricing: "日本站 30 mL 面部精华卖什么价位合适，按示例成本如何评估？", compliance: "面部精华上架日本站前，7 天见效等说法、标签和资料要核对什么？" };
  const EXAMPLES = {
    kindle: { market: "JP", category: "other", research_goal: "positioning", product_facts: "", unit_cost: "", weight_kg: "", product_text: "Kindle Paperwhite 电子书阅读器", question: "在日本站介绍这款阅读器时，应该先讲屏幕阅读体验还是便携性？" },
    open: { market: "KR", category: "other", research_goal: "positioning", product_facts: "容量 50L\n噪音 40dB\n自动控温", unit_cost: "380", weight_kg: "6", product_text: "宠物烘干箱 静音 自动控温 50L", question: "在韩国卖宠物烘干箱，商品页先讲什么？上架前要查什么？" },
    compare: { market: "JP", markets: ["JP", "KR", "US"], category: "wireless", research_goal: "market_select", product_facts: "", unit_cost: "60", weight_kg: "0.2", product_text: "蓝牙耳机 主动降噪 续航 30 小时", question: "蓝牙耳机出海，日本、韩国、美国先做哪个市场？" },
    serum: (scenario) => ({ market: "JP", category: "beauty", research_goal: "positioning", product_text: scenario.examples[0]?.product_text || "烟酰胺面部精华 30 mL",
      product_facts: "商品名称：烟酰胺面部精华\n容量：30 mL\n质地：水状", unit_cost: "32", weight_kg: "0.08", question: "日本站面部精华上新，商品页应该先讲质地，还是性价比？" }),
  };

  function mount(host, ctx) {
    const params = ctx.params || new URLSearchParams();
    const scenario = O.scenario("ecommerce");
    const demo = O.demo();
    const $ = (selector) => host.querySelector(selector);
    const markets = (scenario.markets || []).map((row) => [row.id, row.open ? `${row.name}（没有评论库，上网现查）` : row.name]);
    const names = new Map((O.state.catalog?.categories || []).map((row) => [row.category, row.category]));
    for (const row of scenario.subjects || []) names.set(row.id, row.name);
    names.delete("other");
    host.innerHTML = `<p class="lead">${esc(ctx.cap.summary)}</p>
      <div class="row">
        <label class="field">目标市场<select name="market">${O.options(markets, "JP")}</select></label>
        <label class="field">品类<select name="category">${O.options([["other", "其他品类"], ...names], "other")}</select></label>
        <label class="field">想弄明白什么<select name="research_goal">${O.options(GOALS, "positioning")}</select></label>
      </div>
      <fieldset class="field" data-candidates hidden><legend>候选市场<span class="help">选 2 到 5 个，按同一套办法比</span></legend>
        <span class="checks">${(scenario.markets || []).map((row) => `<label class="check"><input type="checkbox" name="candidate" value="${esc(row.id)}" ${["JP", "KR", "US"].includes(row.id) ? "checked" : ""}> ${esc(row.name)}</label>`).join("")}</span></fieldset>
      <div class="row">
        <label class="field">单件成本（元）<span class="help">选填，算毛利用</span><input name="unit_cost" type="number" min="0" step="0.1" inputmode="decimal" placeholder="例如 35"></label>
        <label class="field">单件重量（kg）<span class="help">选填</span><input name="weight_kg" type="number" min="0" step="0.01" inputmode="decimal" placeholder="例如 0.3"></label>
      </div>
      <label class="field">商品或原文案<input name="product_text" maxlength="2000" placeholder="例如：烟酰胺面部精华 30 mL"></label>
      <label class="field">想解决的问题<textarea name="question" rows="2" maxlength="300" placeholder="例如：商品页应该先讲质地，还是性价比？"></textarea></label>
      <details class="intake"><summary>已确认的商品事实<span class="muted">选填；要起草测试稿时，一行写一条</span></summary>
        <textarea name="product_facts" rows="3" maxlength="2000" placeholder="商品名称：烟酰胺面部精华&#10;容量：30 mL&#10;质地：水状"></textarea></details>
      <div class="form-actions"><button type="submit" class="primary" id="research-run" ${demo ? "disabled" : ""}>${esc(ctx.cap.verb)}</button><span id="research-progress" role="status">${demo ? "正在载入示例…" : ""}</span></div>
      <div class="examples" id="research-examples"></div>`;
    const field = (name) => host.querySelector(`[name="${name}"]`);
    const run = $("#research-run");
    const progress = $("#research-progress");
    const candidates = $("[data-candidates]");
    const syncGoal = () => { const many = field("research_goal").value === "market_select"; candidates.hidden = !many; field("market").closest(".field").hidden = many; };
    field("research_goal").addEventListener("change", syncGoal);
    const fill = (values) => {
      for (const [key, value] of Object.entries(values)) {
        if (key === "markets" && Array.isArray(value)) { host.querySelectorAll('[name="candidate"]').forEach((box) => { box.checked = value.includes(box.value); }); continue; }
        const input = field(key);
        if (input) input.value = value ?? "";
      }
      syncGoal();
    };
    fillInto = fill;  // prefill() 用：结论里的「接着调研」往当前这块面板里填
    host.addEventListener("input", () => { for (const name of FIELDS) state.values[name] = field(name).value; });
    if (demo) for (const element of host.querySelectorAll("select, input, textarea")) { element.readOnly = true; if (element.tagName === "SELECT") element.disabled = true; }

    const go = async () => {
      if (state.busy) return;
      const inputs = Object.fromEntries(FIELDS.map((name) => [name, field(name).value.trim()]));
      const task = { ...inputs, scenario: "ecommerce", task: `研究问题：${inputs.question}` };
      for (const key of ["unit_cost", "weight_kg"]) { if (task[key]) task[key] = Number(task[key]); else delete task[key]; }
      if (task.research_goal === "market_select") {
        task.markets = [...host.querySelectorAll('[name="candidate"]:checked')].map((box) => box.value).slice(0, 5);
        if (task.markets.length < 2) { progress.textContent = "比几个市场，至少选两个。"; return; }
        task.market = task.markets[0];
      }
      if (!task.question || !task.product_text) { progress.textContent = "先写下商品和想弄明白的事。"; return; }
      state.values = { ...inputs };
      state.busy = true;
      try {
        const final = await O.run.live(task);
        progress.textContent = "";
        O.panel.fold(`调研的是：${O.clip(task.product_text, 40)} · ${O.clip(task.question, 40)}`, "换一个");
        render(final);
      } catch (error) { progress.textContent = O.say(error); }
      finally { state.busy = false; }
    };
    run.addEventListener("click", go);
    host.addEventListener("keydown", (event) => { if (event.key === "Enter" && event.target === field("product_text")) { event.preventDefault(); go(); } });

    // 示例：线上演示读录好的，本地直接填
    const loadPreset = async (line) => {
      run.disabled = true;
      try { fill({ unit_cost: "", weight_kg: "", ...(await window.researchDemo(line)) }); progress.textContent = "示例填好了，点「开始调研」就能看。"; run.disabled = false; }
      catch { progress.textContent = "这个案例暂时读不出来，请刷新再试。"; }
    };
    const examples = [["goal", "当前问题的示例"], ["serum", "日本精华"], ["kindle", "Kindle"], ["open", "韩国宠物烘干箱"], ["compare", "三个市场比一比"]];
    $("#research-examples").innerHTML = "<span>试试：</span>" + examples.filter(([id]) => !(demo && id === "goal")).map(([id, label]) => `<button type="button" data-example="${id}">填入示例 · ${label}</button>`).join("");
    $("#research-examples").addEventListener("click", (event) => {
      const button = event.target.closest("[data-example]");
      if (!button || state.busy) return;
      const goal = field("research_goal").value;
      const id = button.dataset.example === "goal" ? (goal === "market_select" ? "compare" : "serum") : button.dataset.example;
      if (demo) { loadPreset(id); return; }
      fill(id === "kindle" ? EXAMPLES.kindle : id === "open" ? EXAMPLES.open : id === "compare" ? EXAMPLES.compare : EXAMPLES.serum(scenario));
      if (button.dataset.example === "goal" && SAMPLE_QUESTIONS[goal]) fill({ research_goal: goal, question: SAMPLE_QUESTIONS[goal] });
      state.last = null;
      O.result.hide();
      progress.textContent = "示例填好了，可以改一改再开始。成本和重量是演示值。";
    });
    const query = params.get("case");
    // 点名要打开另一次运行的除外（线上演示里，「历史记录」就是这样打开录好的调研）
    const replay = params.get("replay");
    if (replay && /^[0-9A-Za-z-]+$/.test(replay)) {
      O.run.open(replay).then((final) => {
        if (!host.isConnected) return;
        const task = final.task;
        fill({ market: task.market, category: task.category, research_goal: final.views?.research?.goal || "positioning", product_text: task.product_text || "", product_facts: task.product_facts || "",
          question: task.question || "", unit_cost: task.unit_cost ?? "", weight_kg: task.weight_kg ?? "", markets: task.candidate_markets || task.markets || [] });
        O.panel.fold(`调研的是：${O.clip(task.product_text, 40)} · ${O.clip(task.question, 40)}`, "换一个");
        render(final);
      }).catch((error) => O.result.failed(error));
      return;
    }
    if (demo) { loadPreset(["kindle", "open", "compare"].includes(query) ? query : "serum"); return; }
    if (Object.keys(state.values).length && state.values.product_text) fill(state.values);
    // 跑过一次又切走再回来：输入还开着就接着填，否则直接回到刚才的结果
    if (state.last && !O.panel.wasOpen("research")) { O.panel.fold(`调研的是：${O.clip(state.last.task.product_text, 40)} · ${O.clip(state.last.task.question, 40)}`, "换一个"); render(state.last); }
  }
  let fillInto = () => {};
  // 结论里说「接着在这调研」：把输入面板打开，填上再让人改
  function prefill(values) {
    O.panel.unfold();
    O.result.hide();
    fillInto(values);
    document.querySelector('#cap-body [name="question"]')?.focus();
  }

  // 上一步的选品结论带进来：商品、站点和方向
  const accept = async (artifact) => {
    const p = artifact.payload || {};
    const known = [...document.querySelectorAll('#cap-body [name="category"] option')].some((option) => option.value === p.category);
    const direction = (p.directions || [])[0];
    fillInto({ unit_cost: "", weight_kg: "", ...(p.market ? { market: p.market } : {}), category: known ? p.category : "other", product_text: p.product_text || "",
      product_facts: p.product_facts || "", research_goal: "positioning", question: p.question || (direction ? `「${String(direction).split("（")[0]}」这个方向，当地的买家反馈支持吗？` : "这个商品，当地的买家最在意什么？") });
    document.querySelector('#cap-body [name="product_text"]')?.focus();
  };

  O.capability("research", { mount, accept });
})();
