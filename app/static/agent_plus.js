/* Ocean go · 泛化与追问（2026-12-04）；第三轮（12-04 晚）加多市场对比、落地成本、开放市场出稿三块
   1. OceanPlus.studyHtml(ev): the brief for an open market, a free-text product, a pricing or a compliance question.
      research.js hands such a study over; every [id] is a button into the evidence drawer.
   2. The follow-up panel under every finished run: how the plan changed on the way (边做边调整), suggested
      follow-ups, and a box to ask one. POST /api/agent/followup streams either an answer or a `rerun` with the
      inputs to run again (another market or product), which the workbench then runs as a normal task. */
(() => {
  const wb = () => window.workbench;
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
  const num = (n) => (n == null ? "–" : Number(n).toLocaleString("zh-CN"));
  const cites = (text) => (wb() ? wb().withCites(text) : esc(text));
  const citeButton = (id, label = "查看依据") => id ? `<button type="button" class="pill-btn" data-cite="${esc(id)}">${esc(label)}</button>` : "";
  const link = (url, label = "官方入口") => /^https?:\/\//i.test(url || "") ? `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(label)}</a>` : "";
  const CURRENCY_DIGITS = { JPY: 0, KRW: 0, IDR: 0, VND: 0 };
  const money = (value, currency, name) => value == null ? "–" : `${Number(value).toLocaleString("zh-CN", { maximumFractionDigits: (CURRENCY_DIGITS[currency] ?? (value >= 100 ? 0 : 2)) })} ${esc(name || currency)}`;
  const VOICE_NOTE = { local: "当地语言页：可能是当地买家或当地媒体", en: "英文页：多是测评和购买指南", zh: "中文行业与卖家页：国内卖家和行业的看法", b2b: "批发与供应商页：进货渠道，不计入方面统计", other: "其他语言页" };

  function openBlock(found) {
    if (!found) return "";
    const by = found.by_voice || {};
    const pages = found.pages || [];
    const groups = ["local", "en", "zh", "other", "b2b"].filter((voice) => by[voice]);
    const aspects = (found.aspects || []).slice(0, 6);
    const widest = Math.max(1, ...aspects.map((row) => row.pages));
    return `<section class="card research-stage plus-open">
      <h2>现查：${esc(found.market_name)} · ${esc(found.subject)}</h2>
      <p class="small muted">全网搜索 ${num((found.queries || []).length)} 个查询 · ${esc((found.queries || []).join(" / "))}${found.terms?.source === "大模型翻译" ? " · 当地叫法由大模型翻译" : ""}</p>
      ${pages.length ? `<div class="plus-voices">${["local", "en", "zh", "b2b"].filter((voice) => voice !== "b2b" || by.b2b).map((voice) => `<span class="plus-voice ${voice} ${by[voice] ? "" : "none"}"><b>${num(by[voice] || 0)}</b> ${esc({ local: "当地语言页", en: "英文页", zh: "中文行业与卖家页", b2b: "批发与供应商页" }[voice])}</span>`).join("")}</div>
        ${by.local ? "" : '<p class="notice off">没有找到当地语言、讲到这件商品的页面。下面是英文测评和中文行业、卖家视角，<b>不是当地买家原话</b>，只能当线索。</p>'}` : '<p class="notice off">没有找到同时讲到这件商品和这个市场的页面。可以换当地叫法、品牌或型号再查。</p>'}
      ${aspects.length ? `<h3>页面里讲到的方面</h3><p class="small muted">按场景词典数页面，${num(found.readable)} 个页面可读。一个页面可以讲到多个方面。</p>
        <ul class="plus-bars">${aspects.map((row) => `<li><span>${esc(row.label_zh)}</span><i style="width:${Math.round(row.pages / widest * 100)}%"></i><b>${num(row.pages)}/${num(found.readable)}</b>${citeButton(row.examples[0], "例页")}</li>`).join("")}</ul>` : ""}
      ${(found.findings || []).length ? `<h3>带摘录的发现</h3>${found.findings.map((row) => `<article class="research-action"><h3>${esc(row.observation)}</h3>
        <p class="small muted">${esc(row.voice_label || "")} · 摘录：「${esc(row.quote)}」</p>${row.next ? `<p>${esc(row.next)}</p>` : ""}${citeButton(row.source_id, "看原页")}</article>`).join("")}` : ""}
      ${groups.length ? `<details><summary>全部页面 · ${num(pages.length)} 个</summary>${groups.map((voice) => `<h3 class="small">${esc(VOICE_NOTE[voice])}</h3><ul class="plain">${pages.filter((p) => p.voice === voice).map((p) => `<li>${link(p.url, p.title || p.host)} <span class="small muted">${esc(p.language)} · ${esc(p.host)}</span> ${citeButton(p.id, p.id)}</li>`).join("")}</ul>`).join("")}</details>` : ""}
    </section>`;
  }

  function priceBlock(prices) {
    if (!prices) return "";
    const retail = prices.retail, b2b = prices.b2b;
    const rows = (prices.prices || []).slice(0, 12);
    const row = (label, band) => band ? `<div class="plus-band"><span>${label}</span><b>${money(band.p25, prices.currency, prices.currency_name)} – ${money(band.p75, prices.currency, prices.currency_name)}</b><small>中位 ${money(band.median, prices.currency, prices.currency_name)} · ${num(band.n)} 个价格${band.dropped ? ` · 去掉 ${num(band.dropped)} 个离群值` : ""}</small></div>` : "";
    return `<section class="card research-stage plus-price">
      <h2>当地标价 · ${esc(prices.currency_name || "")}</h2>
      ${retail || b2b ? row("零售与测评页", retail) + row("批发与供应商页（进货价）", b2b) : `<p class="notice off">没有读到以${esc(prices.currency_name)}标价、又讲这件商品的页面。直接在目标平台按同款搜，记 10 个以上标价再定测试价。</p>`}
      <p class="small muted">${esc(prices.caveat)}</p>
      ${rows.length ? `<details><summary>读到的价格 · ${num((prices.prices || []).length)} 个</summary><table class="small"><thead><tr><th class="num">价格</th><th>原文</th><th>来源</th></tr></thead><tbody>
        ${rows.map((r) => `<tr><td class="num">${money(r.value, prices.currency, prices.currency_name)}${r.b2b ? ' <span class="tag">批发</span>' : ""}</td><td>${esc(r.window)}</td><td>${citeButton(r.source_id, "页面")}</td></tr>`).join("")}</tbody></table></details>` : ""}
    </section>`;
  }

  function complianceBlock(rules) {
    if (!rules) return "";
    const items = rules.items || [];
    return `<section class="card research-stage plus-compliance">
      <h2>上架前合规清单 · ${esc(rules.market_name)}</h2>
      <p class="small muted">${esc(rules.caveat)}</p>
      ${items.length ? `<ol class="plus-checks">${items.map((row) => `<li><label><input type="checkbox"> <b>${esc(row.name)}</b> <span class="tag">${esc(row.scope)}</span></label>
        <p>${esc(row.what)}</p><p class="small muted">主管：${esc(row.who)} ${link(row.url)} ${citeButton(row.id, row.id)}</p></li>`).join("")}</ol>` : ""}
      ${(rules.fallback || []).length ? `<p class="notice off">还没有收录${esc(rules.market_name)}这个品类的具体条目。先从这几处查：</p><ul>${rules.fallback.map((row) => `<li><b>${esc(row.name)}</b>：${esc(row.what)}</li>`).join("")}</ul>` : ""}
      ${(rules.claims || []).length ? `<h3>文案里的宣称风险</h3><ul>${rules.claims.map((f) => `<li>「${esc(f.match)}」${esc(f.title)}（${esc(f.severity)}）${citeButton("RULE-" + f.rule_id)}</li>`).join("")}</ul>` : ""}
    </section>`;
  }

  // ---------------------------------------------------------------- round 3: which market first, landed cost, a draft without a card
  const pct0 = (v) => v == null ? "–" : `${Math.round(v * 100)}%`;
  const yuan = (v) => v == null ? "–" : `${Math.round(v).toLocaleString("zh-CN")} 元`;

  function compareBlock(compare) {
    if (!compare || !(compare.rows || []).length) return "";
    const dims = compare.dimensions || {};
    const keys = Object.keys(dims);
    const by = Object.fromEntries(compare.rows.map((row) => [row.market, row]));
    const order = compare.ranking.map((m) => by[m]);
    const cell = (row, key) => {
      const v = row.scores[key];
      const id = row.evidence?.[key];
      if (v == null) return `<td class="num muted" title="没查到，不打分">–</td>`;
      return `<td class="num"><span class="plus-score" style="--v:${v}">${v}</span>${id ? citeButton(id, "依据") : ""}</td>`;
    };
    const verdict = compare.decided ? `先做 <b>${esc(by[compare.leader].name)}</b>` : compare.close ? `<b>${esc(by[compare.leader].name)}</b> 只高 ${num(compare.gap)} 分，和第二名难分先后` : "证据不够，暂时排不出先后";
    return `<section class="card research-stage plus-compare">
      <h2>先去哪：${esc(compare.subject)} · ${num(compare.rows.length)} 个候选市场</h2>
      <p>${verdict}。<span class="small muted">${esc(compare.caveat)}</span></p>
      <div class="table-wrap"><table class="small plus-compare-table"><thead><tr><th>市场</th><th class="num">综合</th>${keys.map((k) => `<th class="num" title="权重 ${dims[k].weight}${dims[k].higher_better ? "" : "，越低越好"}">${esc(dims[k].label)}<br><small class="muted">×${dims[k].weight}</small></th>`).join("")}<th>查到了什么</th></tr></thead>
      <tbody>${order.map((row, i) => `<tr class="${i === 0 && compare.decided ? "lead" : ""}"><th>${esc(row.name)}${row.open ? ' <span class="tag">开放市场</span>' : ""}</th>
        <td class="num"><b>${row.total ?? "–"}</b><br><small class="muted">覆盖 ${pct0(row.coverage)}</small> ${citeButton("MKT-" + row.market, "明细")}</td>
        ${keys.map((k) => cell(row, k)).join("")}<td><ul class="plain small">${(row.facts || []).map((f) => `<li>${esc(f)}</li>`).join("")}</ul></td></tr>`).join("")}</tbody></table></div>
      <p class="small muted">讨论热度、${esc(dims.money?.label || "毛利空间")}、合规门槛、过来人经验是候选之间的相对分；当地证据是绝对档（评论库 100、当地语言页 3 个以上 60、有 30、无 0）。「–」是没查到，不算 0。${(compare.flat || []).length ? `「${(compare.flat || []).map((k) => dims[k]?.label).join("、")}」各市场一样，不分高下。` : ""}${compare.has_cost ? "" : " 没填单件成本，毛利空间只按标价高低比。"}</p>
    </section>`;
  }

  function costBlock(cost) {
    if (!cost) return "";
    const range = (pair) => pair ? `${money(Math.min(...pair), cost.currency, CURRENCY_NAME[cost.currency])} – ${money(Math.max(...pair), cost.currency, CURRENCY_NAME[cost.currency])}` : "–";
    const share = (pair) => pair[0] === pair[1] ? pct0(pair[0]) : `${pct0(pair[0])}–${pct0(pair[1])}`;
    const rows = cost.optimistic ? [["乐观", cost.optimistic], ["保守", cost.pessimistic]] : [];
    return `<section class="card research-stage plus-cost">
      <h2>落地成本 · ${esc(cost.market_name)}</h2>
      <p class="small muted">${esc(cost.platform?.name || "")} · 税 ${share(cost.tax)}${cost.price_includes_tax ? "（标价含税）" : "（标价不含税）"} · 关税 ${share(cost.duty)}${cost.duty_group ? `（${esc(cost.duty_group)}）` : ""} · 佣金 ${share(cost.platform?.commission || [0, 0])} ${citeButton(cost.cost_id, "假设")}</p>
      ${cost.unit_cost == null ? '<p class="notice off">没有单件成本，算不出毛利。在任务里写「成本 35 元、重 0.3kg」再跑一次。</p>' : `
      <div class="plus-band"><span>盈亏平衡售价</span><b>${range(cost.break_even_local)}</b><small>单件成本 ${yuan(cost.unit_cost)} · ${cost.weight_kg}kg${cost.weight_assumed ? "（默认）" : ""}</small></div>
      <div class="plus-band"><span>留 ${pct0(cost.target_margin)} 毛利要卖到</span><b>${range(cost.target_price_local)}</b><small>按税、佣金、小包运费、关税的参考区间</small></div>
      ${cost.margin_range ? `<div class="plus-band ${cost.margin_rate_range[1] < 0 ? "bad" : ""}"><span>按${esc(cost.price_source)} ${money(cost.price_local, cost.currency, CURRENCY_NAME[cost.currency])}</span><b>毛利率 ${pct0(cost.margin_rate_range[0])} – ${pct0(cost.margin_rate_range[1])}</b><small>单件 ${yuan(cost.margin_range[0])} – ${yuan(cost.margin_range[1])}${cost.price_id ? " " + citeButton(cost.price_id, "标价来源") : ""}</small></div>` : '<p class="small muted">没有当地售价：只给盈亏平衡价。</p>'}
      ${rows.length ? `<details><summary>逐项拆开</summary><table class="small"><thead><tr><th></th><th class="num">运费</th><th class="num">关税</th>${cost.margin_range ? '<th class="num">税</th><th class="num">佣金</th><th class="num">毛利</th>' : ""}</tr></thead><tbody>
        ${rows.map(([label, c]) => `<tr><th>${label}</th><td class="num">${yuan(c.freight)}</td><td class="num">${yuan(c.duty)}</td>${cost.margin_range ? `<td class="num">${yuan(c.tax)}</td><td class="num">${yuan(c.commission)}</td><td class="num">${yuan(c.margin)}</td>` : ""}</tr>`).join("")}</tbody></table></details>` : ""}`}
      <p class="small muted">${esc(cost.caveat || "")}${cost.note ? " " + esc(cost.note) : ""}</p>
    </section>`;
  }

  function draftBlock(draft) {
    if (!draft || !(draft.lines || []).length) return "";
    const llm = draft.mode === "llm";
    return `<section class="card research-stage plus-draft">
      <h2>${llm ? `目标语言稿 · ${esc(draft.language_name)}` : "出稿提纲（未配置大模型）"}</h2>
      <p class="small muted">${esc(draft.caveat)}</p>
      <ol class="plus-draft-lines">${draft.lines.map((line) => `<li class="${line.status === "ok" ? "" : "check"}">
        <p lang="${esc(draft.language)}">${line.role === "title" ? "<b>" : ""}${esc(line.text)}${line.role === "title" ? "</b>" : ""}</p>
        ${line.zh ? `<p class="small muted">${esc(line.zh)}</p>` : ""}
        <p class="small">${line.status === "ok" ? "" : `<span class="tag warn">待核</span> ${esc((line.problems || []).join("；"))} `}${(line.cites || []).map((id) => citeButton(id, id)).join(" ")}</p></li>`).join("")}</ol>
      ${(draft.facts || []).length ? `<details><summary>用到的产品事实 · ${num(draft.facts.length)} 条</summary><ul class="plain small">${draft.facts.map((f) => `<li>[${esc(f.id)}] ${esc(f.text)} <span class="muted">${esc(f.source)}</span></li>`).join("")}</ul></details>` : ""}
    </section>`;
  }
  const CURRENCY_NAME = { JPY: "日元", EUR: "欧元", USD: "美元", GBP: "英镑", KRW: "韩元", BRL: "雷亚尔", MXN: "墨西哥比索", THB: "泰铢", IDR: "印尼盾", MYR: "令吉", PHP: "菲律宾比索", SAR: "沙特里亚尔", AED: "迪拉姆", AUD: "澳元", CAD: "加元", PLN: "兹罗提", TRY: "土耳其里拉", RUB: "卢布", VND: "越南盾", HKD: "港元", MOP: "澳门元" };

  function veteranBlock(ev) {
    const vet = ev.views?.veterans;
    if (!vet) return "";
    const lines = (vet.advice || "").split("\n").map((line) => line.replace(/^[-•]\s*/, "").trim()).filter(Boolean);
    const by = { zhida: "知乎直答按召回的回答归纳，每条带出处", llm: "大模型按召回的知乎回答归纳（非直答），每条带出处" }[vet.mode];
    return `<details class="card research-stage research-zhihu" open><summary>知乎过来人${vet.focus ? `：重点问「${esc(vet.focus)}」` : ""}</summary>
      <p class="small muted">召回 ${num((vet.evidence || []).length)} 条知乎内容${by ? ` · ${by}` : ""}。经验来自国内卖家，适用性需按本商品核实。</p>
      ${lines.length ? `<ul class="research-veterans">${lines.map((line) => `<li>${cites(line)}</li>`).join("")}</ul>` : `<p class="small muted">本次没有可引用的建议${(vet.evidence || []).length ? "，召回的内容可在证据里查看" : ""}。</p>`}
    </details>`;
  }

  const OceanPlus = {
    handles: (study) => !!study && ["open", "pricing", "compliance", "market_select"].includes(study.goal),
    studyHtml(ev) {
      const study = ev.views.research;
      if (study.goal === "market_select") {
        return `<section class="card research-stage research-recommendation">
          <p class="small muted">${esc(study.market_name)} · ${esc(study.subject)} · ${esc(study.question)}</p>
          <h2 id="research-recommendation" tabindex="-1">${esc(study.actions?.[0]?.title || study.decision)}</h2>
          ${(study.actions || []).length > 1 ? `<p>${esc(study.actions[0].text)} ${citeButton(study.actions[0].evidence_id)}</p><ol class="plus-actions">${study.actions.slice(1).map((row) => `<li><b>${esc(row.title)}</b><p>${esc(row.text)} ${citeButton(row.evidence_id)}</p></li>`).join("")}</ol>` : ""}
          <p class="small muted">下一步怎么验证 · ${esc(study.experiment)}（看 ${esc(study.metric)}）</p>
        </section>` + compareBlock(study.compare) + veteranBlock(ev);
      }
      const tags = [study.open_market ? "开放市场：没有评论库，证据现查" : "", study.open_subject ? "词典外商品：按商品名现查" : ""].filter(Boolean);
      const order = study.goal === "pricing" ? [priceBlock(study.price_scan), openBlock(study.open_research), complianceBlock(study.compliance)]
        : study.goal === "compliance" ? [complianceBlock(study.compliance), openBlock(study.open_research), priceBlock(study.price_scan)]
        : [openBlock(study.open_research), draftBlock(study.open_draft), priceBlock(study.price_scan), complianceBlock(study.compliance)];
      if (study.goal === "pricing") order.splice(1, 0, costBlock(study.landed_cost)); else order.push(costBlock(study.landed_cost));
      if (study.goal !== "open") order.push(draftBlock(study.open_draft));
      return `<section class="card research-stage research-recommendation">
          <p class="small muted">${esc(study.market_name)} · ${esc(study.subject)} · ${esc(study.question)}</p>
          <h2 id="research-recommendation" tabindex="-1">${esc(study.decision)}</h2>
          ${tags.length ? `<p>${tags.map((tag) => `<span class="tag">${esc(tag)}</span>`).join(" ")}</p>` : ""}
          ${(study.actions || []).length ? `<ol class="plus-actions">${study.actions.map((row) => `<li><b>${esc(row.title)}</b><p>${esc(row.text)} ${citeButton(row.evidence_id)}</p></li>`).join("")}</ol>` : '<p class="notice off">这次没有拿到能支撑结论的证据，见下面各步的说明。</p>'}
          <p class="small muted">下一步怎么验证 · ${esc(study.experiment)}（看 ${esc(study.metric)}）</p>
        </section>` + order.join("") + veteranBlock(ev);
    },
  };
  window.OceanPlus = OceanPlus;

  // ---------------------------------------------------------------- the follow-up panel
  const demo = () => !!window.researchDemo;
  let mounted = null;  // {ev, el}

  function reflectionsHtml(rows) {
    if (!rows || !rows.length) return "";
    return `<div class="plus-reflect"><h3>边做边调整 <small class="muted">智能体看了前一步的结果后改了计划</small></h3>
      <ul>${rows.map((row) => `<li>${cites(row.reason)} → <b>${row.action === "add" ? "加一步" : "调整"}「${esc(row.title)}」</b></li>`).join("")}</ul></div>`;
  }

  function panelHtml(ev) {
    const chips = ev.views?.followups || [];
    return `<section class="card plus-panel" aria-labelledby="plus-title">
      ${reflectionsHtml(ev.views?.reflections)}
      <h3 id="plus-title">继续追问 <small class="muted">带着这次的市场、商品和证据</small></h3>
      <p class="small muted">换市场或换商品：同样的输入重跑一遍。几个市场比一比：按同一套方法打分排序。问依据：只从这次的证据里找，不再调用工具。新问题：只补跑它需要的工具（价格、毛利、合规、现查或问过来人）。可以用「它」「这个」接着上一轮问。</p>
      ${chips.length ? `<div class="plus-chips">${chips.map((chip) => `<button type="button" class="pill-btn" data-plus-ask="${esc(chip.text)}" title="${esc(chip.text)}">${esc(chip.label)}</button>`).join("")}</div>` : ""}
      <form class="plus-ask"><input name="text" aria-label="追问内容" maxlength="300" autocomplete="off" ${demo() ? "readonly" : ""}
        placeholder="${demo() ? "已录制的追问会自动填在这里" : "例如：那德国呢？ / 和韩国比先做哪个 / 卖 2980 日元能赚多少 / 要办哪些认证？"}"><button type="submit" class="primary" ${demo() ? "disabled" : ""}>追问</button></form>
      <div class="plus-thread" aria-live="polite"></div>
    </section>`;
  }

  function host(ev) {
    const research = !!ev.views?.research && ev.task.scenario === "ecommerce" && document.querySelector("#research-report");
    const anchor = research ? document.querySelector("#research-report") : document.querySelector("#agent-audit");
    if (!anchor) return null;
    const id = research ? "research-plus" : "agent-plus";
    let el = document.getElementById(id);
    if (!el) { el = document.createElement("div"); el.id = id; anchor.insertAdjacentElement("afterend", el); }
    for (const other of ["research-plus", "agent-plus"]) if (other !== id) document.getElementById(other)?.replaceChildren();
    return el;
  }

  async function stream(body, onEvent) {
    const response = await fetch("/api/agent/followup", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    if (!response.ok) { const detail = (await response.json().catch(() => ({}))).detail; throw new Error(typeof detail === "string" ? detail : "这次追问没有完成，请重试。"); }
    const reader = response.body.getReader(), decoder = new TextDecoder();
    let buffer = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let cut;
      while ((cut = buffer.indexOf("\n")) >= 0) { const line = buffer.slice(0, cut).trim(); buffer = buffer.slice(cut + 1); if (line) onEvent(JSON.parse(line)); }
    }
    if (buffer.trim()) onEvent(JSON.parse(buffer));
  }

  async function ask(ev, el, text) {
    const thread = el.querySelector(".plus-thread");
    const form = el.querySelector(".plus-ask");
    const buttons = [...el.querySelectorAll("[data-plus-ask]"), form.querySelector("button")];
    const turn = document.createElement("div");
    turn.className = "plus-turn";
    turn.innerHTML = `<p class="plus-q">${esc(text)}</p><p class="plus-status small muted" role="status">理解追问…</p><div class="plus-a"></div>`;
    thread.prepend(turn);
    const status = turn.querySelector(".plus-status"), out = turn.querySelector(".plus-a");
    buttons.forEach(button => { button.disabled = true; });
    let rerun = null;
    let completed = false;
    try {
      await stream({ run_id: ev.run_id, text, use_llm: !!wb()?.llmConfigured() }, (event) => {
        if (event.type === "followup_start") status.textContent = { rerun: "换条件重跑", compare: "多市场对比", explain: "从这次的证据里找", ask: "补跑需要的工具" }[event.intent] + " · " + event.reason + (event.by === "llm" ? "（大模型理解，已校验）" : event.by === "rules" ? "（规则理解）" : "");
        else if (event.type === "tool_start") status.textContent = `正在：${event.title}`;
        else if (event.type === "tool_end") out.insertAdjacentHTML("beforeend", `<p class="small muted">${esc(event.title)} · ${esc({ ok: "完成", degraded: "降级", skipped: "跳过", error: "失败" }[event.status] || event.status)}${event.note ? ` · ${esc(event.note)}` : ""}</p>`);
        else if (event.type === "answer") {
          completed = true;
          wb()?.addEvidence(event.evidence);
          status.textContent = event.writer === "llm" ? "大模型按工具结果作答，每句带出处，已校验" : "按证据逐条列出";
          out.insertAdjacentHTML("beforeend", `<ul class="plus-lines">${event.lines.map((line) => `<li>${cites(line)}</li>`).join("")}</ul>`);
        } else if (event.type === "rerun") { rerun = event; status.textContent = event.reason; }
        else if (event.type === "error") throw new Error(event.message);
      });
      if (rerun) {
        status.textContent = `${rerun.reason}。正在重跑…`;
        const final = await wb().rerun(rerun.payload, (event) => { if (event.type === "tool_start") status.textContent = `重跑中：${event.title}`; });
        if (final) {
          completed = true;
          status.textContent = `已重跑：${final.task.market_name} · ${final.task.category_name}。结果已替换上方内容。`;
          const heading = document.querySelector("#research-report h2");
          if (heading && heading.getClientRects().length) {
            heading.tabIndex = -1;
            heading.scrollIntoView({ block: "center" });
            heading.focus({ preventScroll: true });
          }
        }
      }
    } catch (error) {
      status.textContent = error.message;
    } finally {
      buttons.forEach(button => { button.disabled = false; });
    }
    return completed;
  }

  function mount(ev) {
    const el = host(ev);
    if (!el) return;
    el.innerHTML = panelHtml(ev);
    mounted = { ev, el };
    const form = el.querySelector(".plus-ask");
    const input = form.elements.text;
    const submit = form.querySelector("button");
    const chips = [...el.querySelectorAll("[data-plus-ask]")];
    let queue = [];
    if (demo()) {
      chips.forEach(button => { button.disabled = true; });
      window.researchDemoFollowups(ev.run_id).then(items => {
        if (mounted?.ev !== ev) return;
        queue = [...items];
        chips.forEach(button => { button.hidden = !items.includes(button.dataset.plusAsk); button.disabled = false; });
        input.value = queue[0] || "";
        submit.disabled = !input.value;
        if (!queue.length) input.placeholder = "此案例的回放已完成";
      });
    }
    chips.forEach(button => button.addEventListener("click", () => {
      if (demo()) { input.value = button.dataset.plusAsk; form.requestSubmit(); }
      else if (!submit.disabled) ask(ev, el, button.dataset.plusAsk);
    }));
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      const text = input.value.trim();
      if (!text || submit.disabled) return;
      if (!demo()) input.value = "";
      const completed = await ask(ev, el, text);
      if (demo() && mounted?.ev === ev) {
        if (completed) queue = queue.filter(item => item !== text);
        input.value = completed ? queue[0] || "" : text;
        submit.disabled = !input.value;
        if (!input.value) input.placeholder = "本轮已完成，可点上方问题再看";
      }
    });
  }

  document.addEventListener("workbench:final", (event) => mount(event.detail));
  OceanPlus.current = () => mounted;
})();
