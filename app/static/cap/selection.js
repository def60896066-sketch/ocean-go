/* 选品调研：写一句话，看清一个类目值不值得做、从哪个点切进去。
   提交前先把这句话拆成 市场 / 商品 / 价格带 / 评论类目 / 分析重点 给人看，认错的就地改（改过的随任务一起交）。
   跑完给结论（可先验证的方向）、支撑它的差评和竞品数据，再把方向交给上新任务或卖点调研。
   每个数字都带着它怎么来的：实测 / 估算 / 未获取，查不到的格子不算 0。 */
(() => {
  "use strict";
  const O = window.Ocean;
  const esc = O.esc;
  const num = O.num;
  const compact = (value) => (value == null ? "–" : value >= 1e6 ? `${(value / 1e4).toFixed(0)} 万` : value >= 1e5 ? `${(value / 1e4).toFixed(1).replace(/\.0$/, "")} 万` : num(value));
  const CURRENCY = { USD: "美元", JPY: "日元", KRW: "韩元", EUR: "欧元", GBP: "英镑", TWD: "新台币", HKD: "港元", CAD: "加元", AUD: "澳元", MXN: "墨西哥比索", BRL: "雷亚尔" };
  const money = (value, currency) => { if (value == null) return "–"; const amount = Number(value); return `${num(Number.isInteger(amount) ? amount : amount.toFixed(2))} ${CURRENCY[currency] || ""}`.trim(); };
  const MARK = { real: "实测", est: "估算", na: "未获取", sampled: "抽样" };
  const mark = (kind) => (kind ? `<span class="tag tiny">${MARK[kind] || esc(kind)}</span>` : "");
  const src = (id, label = "依据") => (id ? `<button type="button" class="src" data-cite="${esc(id)}">${esc(label)}</button>` : "");
  const link = (url, label) => O.link(url, label);
  const short = (text) => String(text || "").split("（")[0].split("、")[0];
  const TABLE_NAMES = { Home_and_Kitchen: "家居厨房", Tools_and_Home_Improvement: "工具与家装", All_Beauty: "全美妆" };
  const SOURCES = { competitor_listings: "商品表快照（McAuley Lab, Amazon Reviews 2023）", market_structure: "由竞品清单计算", search_demand: "必应联想词（非官方接口，缓存 7 天）+ 竞品标题词频",
    review_pain_points: "本项目评论库（MARC 多语言亚马逊评论、亚马逊全美妆评论）", ask_veterans: "知乎搜索 + 知乎直答" };

  const state = { task: "", meta: null, brief: null, touched: {}, last: null, busy: false, open: false };

  /* ---------- 结果 ---------- */
  function leadHtml(study) {
    const b = study.brief || {};
    const open = (study.opportunities || []).filter((item) => ["gap", "entry"].includes(item.kind));
    const groups = ["gap", "entry"].map((kind) => { const rows = open.filter((item) => item.kind === kind); return rows.length ? `${rows.map((item) => short(item.direction)).join("、")}（${rows[0].label_kind}）` : ""; }).filter(Boolean);
    const top = (study.findings || [])[0];
    const heading = groups.length ? `可以先验证：${groups.join("；")}` : top ? `差评里最常提到「${top.label}」；哪些方向还没人讲，这次算不出` : "这次没有拿到能下判断的数据";
    const facts = (study.findings || []).slice(0, 3).map((row) => `「${row.label}」${num(row.count)} 条`).join("、");
    const noListings = !study.listings || ["unavailable", "empty"].includes(study.listings.status);
    const launch = study.handoff?.launch || {};
    return { heading, launch, html: `
      ${facts ? `<p>${esc(study.market_name)}的${esc(b.product || (b.subject_name ? `${b.subject_name}类目` : "这个类目"))}，差评里提到最多的是${esc(facts)}。</p>` : ""}
      ${groups.length ? '<p><span class="tag warn">这些是等着验证的方向，不是定论</span></p>' : ""}
      ${noListings && top ? `<p class="note warn">没有竞品清单，算不出哪些方向还没被讲透。${esc(study.listings?.reason || "")}</p>` : ""}
      ${!top ? `<p class="note warn">${esc(study.pains?.reason || study.pains?.scope_note || "差评里没有归出问题，先换一个商品或评论类目再试。")}</p>` : ""}
      <p class="small muted">${esc(study.scope || "")} · ${esc(b.price_text && b.price_text !== "不限价格" ? `价格带 ${b.price_text}` : "不限价格")}${(b.focus_labels || []).length ? ` · 重点看：${esc(b.focus_labels.join("、"))}` : ""}</p>
      ${launch.available ? "" : `<p class="small muted">暂时接不到上新任务：${esc(launch.unavailable_reason || "")}</p>`}
      <p class="small muted">怎么验证 · ${esc(study.experiment || "")}${study.metric ? `（看${esc(study.metric)}）` : ""}</p>` };
  }

  function opportunitiesHtml(study) {
    const all = study.opportunities || [];
    const rules = (study.pains || {}).opportunity_rules || {};
    const main = all.filter((item) => ["gap", "entry", "crowded"].includes(item.kind));
    const rest = all.filter((item) => !["gap", "entry", "crowded"].includes(item.kind));
    const shown = new Set((study.findings || []).map((row) => row.id));
    const KIND_TONE = { gap: "ok", entry: "warn", crowded: "bad" };
    const row = (item) => { const c = item.coverage || {}; return `<li class="opp ${esc(item.kind)}">
        <p><span class="tag ${KIND_TONE[item.kind] || ""}">${esc(item.label_kind)}</span><b>${esc(item.direction || item.label)}</b></p>
        <dl class="figures"><div><dt>差评里提到</dt><dd><b>${num(item.count)}</b> 条 <span class="small muted">${O.pct0(item.share)}</span></dd></div>
          <div><dt>头部竞品在讲</dt><dd><b>${num(c.claiming)}</b> / ${num(c.of)} ${O.bar(c.share, 1, "wide")}</dd></div></dl>
        <p class="small">${esc(item.note || "")}</p>
        ${item.verify ? `<details class="chk-more"><summary>怎么验证，什么情况下停</summary><p class="small"><b>怎么验证</b> ${esc(item.verify)}</p><p class="small"><b>停下来</b> ${esc(item.stop)}</p></details>` : ""}
        <p>${src(item.evidence_id, "看这类差评")}${shown.has(item.family) ? `<button type="button" class="src" data-jump-family="${esc(item.family)}">在下面看原话</button>` : ""}</p></li>`; };
    const how = rules.top
      ? `头部竞品指价格带里评论数前 ${num(rules.top)} 的商品；「在讲」指标题或卖点里有具体说法（写明承重值、免打孔等，泛泛的结实不算）。不到 ${O.pct0(rules.gap_below)} 在讲算空白点，${O.pct0(rules.gap_below)} 到 ${O.pct0(rules.crowded_above)} 算可切入，超过算红海。`
      : "「在讲」指标题或卖点里有具体说法；按头部竞品里有多少在讲，分成空白点、可切入、红海。";
    const REST_TITLE = { unknown: main.length ? "还没落到商品上的方向" : "差评里提到、还没法判断的方向", thin: "提得少、不进判断的方向" };
    const restHtml = ["unknown", "thin"].map((kind) => ({ kind, rows: rest.filter((item) => item.kind === kind) })).filter((group) => group.rows.length)
      .map((group) => `<h4>${esc(REST_TITLE[group.kind])}</h4>${group.rows[0].note ? `<p class="small muted">${esc(group.rows[0].note)}</p>` : ""}
        <ul class="plain">${group.rows.map((item) => `<li><span class="tag">${esc(item.label_kind)}</span> <b>${esc(item.direction || item.label)}</b> <span class="small muted">${num(item.count)} 条（${O.pct0(item.share)}）</span> ${src(item.evidence_id)}</li>`).join("")}</ul>`).join("");
    return `<section class="block" id="sel-opps"><h3>判断：哪里还有机会<small class="muted">${esc(how)}</small></h3>
      ${main.length ? `<ol class="opps">${main.map(row).join("")}</ol>` : '<p class="note warn">没有竞品清单，算不出哪些方向还没被讲透；下面只列差评里提到的问题。</p>'}${restHtml}</section>`;
  }

  function findingsHtml(study) {
    const rows = study.findings || [];
    const pains = study.pains || {};
    if (!rows.length) return `<section class="block"><h3>买家在骂什么</h3><p class="note warn">${esc(pains.reason || "这次差评里没有归出问题。")}</p></section>`;
    const widest = Math.max(1, ...rows.map((row) => row.count));
    const model = pains.model || {};
    const list = rows.map((row, index) => `<li class="family" data-family="${esc(row.id)}">
        <p class="family-head"><b>${esc(row.label)}</b><span><b>${num(row.count)}</b> 条 <span class="small muted">${O.pct0(row.share)}</span></span>${O.bar(row.count / widest, 1, "wide")}${src(row.evidence_id)}</p>
        <p class="small muted">常见的说法：${(row.terms || []).map(esc).join("、") || "–"}${row.llm_tagged ? ` · 其中 ${num(row.llm_tagged)} 条是 AI 帮着归类的，逐字核对过` : ""}${row.praise ? ` · 好评里也有 ${num(row.praise)} 条提到` : ""}</p>
        ${(row.quotes || []).length ? `<details class="chk-more" ${index < 1 ? "open" : ""}><summary>买家原话 · ${row.quotes.length} 条</summary>
          ${row.quotes.map((quote) => `<blockquote lang="${esc(quote.language || "")}">${esc(quote.text)}<footer class="small muted">${quote.rating != null ? `${esc(quote.rating)} 星` : ""} ${link(quote.url, "打开原文")} ${src(quote.evidence_id, "看出处")}</footer></blockquote>`).join("")}</details>` : ""}
      </li>`).join("");
    const untagged = pains.untagged ? `<details class="chk-more"><summary class="small muted">还有 ${num(pains.untagged)} 条差评没归到任何一类</summary>
      <ul class="plain small">${(pains.untagged_rows || []).slice(0, 8).map((quote) => `<li lang="${esc(quote.language || "")}">${esc(quote.text)} ${src(quote.evidence_id, "出处")}</li>`).join("")}</ul></details>` : "";
    const modelNote = model.offered ? `有 ${num(model.offered)} 条差评词库没认出来，交给 AI 归类：提出 ${num(model.kept + model.dropped)} 个叫法，逐字对得上的 ${num(model.kept)} 个收了进来，其余丢掉。` : "";
    return `<section class="block" id="sel-findings"><h3>买家在骂什么</h3>
      <p>${esc(study.scope || "")}${pains.sampled ? ` ${mark("sampled")} 差评太多，随机抽了一部分来归类` : ` 共 <b>${num(study.scope_rows)}</b> 条`}。一条差评会提到几个问题，各项相加会超过总数。</p>
      ${pains.scope_note ? `<p class="small muted">${esc(pains.scope_note)}</p>` : ""}
      <ol class="families">${list}</ol>${untagged}
      ${(modelNote || pains.caveat) ? `<p class="small muted">${esc(modelNote)}${esc(pains.caveat || "")}</p>` : ""}</section>`;
  }

  function listingsHtml(study) {
    const d = study.listings;
    if (!d || ["unavailable", "empty"].includes(d.status)) return `<section class="block"><h3>竞品清单</h3><p class="note warn"><b>没拿到</b> · ${esc(d?.reason || "这次没有运行竞品清单。")}</p></section>`;
    const rows = d.listed || [];
    const labels = d.claim_labels || {};
    const tables = (d.tables || []).map((note) => `${TABLE_NAMES[note.category] || esc(note.category)}（${note.coverage_share != null && note.coverage_share < 1 ? `取了文件前 ${O.pct0(note.coverage_share)}` : "全表"}，${num(note.rows)} 行）`).join("、");
    const title = (item) => { const text = String(item.title || item.asin || ""); return text.length > 88 ? `${text.slice(0, 86)}…` : text; };
    const row = (item, index) => `<tr><td class="num muted">${index + 1}</td>
        <td>${link(item.url, title(item))}<br><small class="muted">${esc(item.store || "")}</small></td>
        <td class="num">${money(item.price, d.currency)}</td>
        <td class="num">${item.rating ?? "–"} · ${num(item.reviews)}</td>
        <td class="num">${item.est_units ? `${compact(item.est_units[0])}–${compact(item.est_units[1])}` : "–"}</td>
        <td>${(item.claims || []).map((id) => `<span class="tag">${esc(labels[id] || id)}</span>`).join(" ") || '<span class="muted">–</span>'}</td>
        <td>${src(item.evidence_id)}</td></tr>`;
    const header = `<thead><tr><th class="num">#</th><th>商品</th><th class="num">售价</th><th class="num">评分 · 评论数</th><th class="num">预估累计销量 ${mark("est")}</th><th>标题里的卖点</th><th></th></tr></thead>`;
    return `<section class="block" id="sel-listings"><h3>竞品${d.status === "small" ? ' <span class="tag warn">样本少</span>' : ""}</h3>
      <p>价格带里有 <b>${num(d.rows)}</b> 个竞品 ${mark("real")}：标题同时提到 ${esc((d.words || []).join("、"))}，售价在 ${esc(d.price_text)}。没标价的商品判断不了，所以竞品数会偏少。${src(`LISTINGS-${d.market}`)}</p>
      ${d.coverage != null && d.coverage < 1 ? `<p class="small">按样本占类目文件的比例推算，全类目在这个价格带大约 ${num(study.structure?.implied_total)} 个商品 ${mark("est")}。</p>` : ""}
      ${d.status === "small" ? `<p class="note warn">${esc(d.reason || "")} 竞品太少，市场结构只列数字、不下判断。</p>` : ""}
      <div class="table-wrap"><table class="small">${header}<tbody>${rows.slice(0, 8).map(row).join("")}</tbody></table></div>
      ${rows.length > 8 ? `<details class="chk-more"><summary>再看 ${rows.length - 8} 个竞品</summary><div class="table-wrap"><table class="small">${header}<tbody>${rows.slice(8).map((item, index) => row(item, index + 8)).join("")}</tbody></table></div></details>` : ""}
      <p class="small muted">预估累计销量 = 评论数 ÷ 评论率（按 1%–5% 算），只是量级。${esc(d.estimate || "")} 商品表取自 ${esc(tables)}。</p></section>`;
  }

  function structureHtml(study) {
    const d = study.structure;
    if (!d || d.status === "unavailable") return `<section class="block"><h3>市场格局</h3><p class="note warn"><b>没拿到</b> · ${esc(d?.reason || "这次没有算市场格局。")}</p></section>`;
    if (d.status === "empty") return `<section class="block"><h3>市场格局</h3><p class="note warn">${esc(d.note || d.reason || "价格带里没有竞品。")}</p></section>`;
    const price = d.price || {}, rating = d.rating || {}, reviews = d.reviews || {}, top10 = d.top10 || {}, lead = d.leader_rating || {}, fresh = d.new_listings || {};
    const figures = [
      ["价格带里的竞品", num(d.n), d.implied_total ? `全类目约 ${num(d.implied_total)} 个（估算）` : (d.crowd || ""), d.n != null],
      ["一半商品的价格在", price.p25 != null ? `${money(price.p25, d.currency)} – ${money(price.p75, d.currency)}` : "–", `中位价 ${money(price.median, d.currency)}`, price.median != null],
      ["前十名占多少评论", O.pct0(top10.review_share), top10.concentration || "", top10.review_share != null],
      ["前十名平均评分", lead.mean ?? "–", lead.note || "", lead.mean != null],
      ["近 12 个月新上架的", O.pct0(fresh.share), `${num(fresh.dated)} 个有上架日期`, fresh.share != null],
    ];
    const hist = d.histogram || { edges: [], counts: [] };
    const trim = (value) => String(Number(Number(value).toFixed(2)));
    const tallest = Math.max(1, ...(hist.counts || []));
    const tiers = Object.entries(reviews.tiers || {});
    const total = tiers.reduce((sum, [, value]) => sum + value, 0) || 1;
    const leaders = (top10.leaders || []).map((row) => `<tr><td>${esc(row.title)}<br><small class="muted">${esc(row.store || "")}</small></td><td class="num">${num(row.reviews)}</td><td class="num">${row.rating ?? "–"}</td><td>${src(row.evidence_id)}</td></tr>`).join("");
    const brands = (d.brands || []).filter((row) => row.n >= 2).map((row) => `${esc(row.store)} ${row.n} 个`).join("、");
    return `<section class="block" id="sel-structure"><h3>市场格局${d.status === "small" ? ' <span class="tag warn">样本少</span>' : ""}</h3>
      <p>${esc(d.summary || "")}${src(d.evidence_id)}</p>
      <dl class="figures">${figures.map(([label, value, note, ok]) => `<div><dt>${esc(label)}</dt><dd><b>${esc(value)}</b>${ok ? "" : ' <span class="tag tiny">没拿到</span>'}<small>${esc(note || "")}</small></dd></div>`).join("")}</dl>
      <details class="chk-more"><summary>看分布：售价、评论数、评分、前十名</summary>
        <div class="cols">
          <div><h4>售价分布</h4><div class="hist" aria-hidden="true">${(hist.counts || []).map((value) => `<i style="height:${Math.max(3, Math.round(value / tallest * 100))}%" title="${num(value)} 个"></i>`).join("")}</div>
            <div class="hist-labels small muted">${(hist.counts || []).map((_, index) => `<span>${trim(hist.edges[index])}–${trim(hist.edges[index + 1])}</span>`).join("")}</div>
            <p class="small muted">每根柱子是一个价格区间里的竞品数，单位 ${esc(CURRENCY[d.currency] || d.currency || "")}。</p>
            <h4>评分</h4><p class="small">平均 ${rating.mean ?? "–"} 星（${num(rating.rated)} 个有评分）：4.5 星及以上 ${num(rating.high)} 个，4.0–4.4 星 ${num(rating.mid)} 个，4.0 星以下 ${num(rating.low)} 个。</p></div>
          <div><h4>评论数分层</h4><div class="stack" aria-hidden="true">${tiers.map(([name, value]) => `<i style="width:${(value / total) * 100}%" title="${esc(name)}：${num(value)} 个"></i>`).join("")}</div>
            <p class="small muted">${tiers.map(([name, value]) => `${esc(name)} 条评论：${num(value)} 个`).join("；")}。</p>
            <h4>前十名</h4>${leaders ? `<div class="table-wrap"><table class="small"><thead><tr><th>商品</th><th class="num">评论数</th><th class="num">评分</th><th></th></tr></thead><tbody>${leaders}</tbody></table></div>` : '<p class="muted">没有可列的头部竞品。</p>'}</div>
        </div>
        <p class="small muted">集中度用前十名的评论数占比代替市场份额（没有各家的销量）；评论数中位数 ${num(reviews.median)} 条，前 10% 的竞品有 ${num(reviews.p90)} 条以上。${brands ? ` 价格带里有 2 个以上竞品的店铺：${esc(brands)}。` : ""}</p></details></section>`;
  }

  function demandHtml(study) {
    const d = study.demand;
    const has = (d?.suggestions || []).length || (d?.title_terms || []).length;
    if (!d || !has) return `<section class="block"><h3>买家在搜什么</h3><p class="note warn"><b>没拿到</b> · ${esc(d?.note || d?.reason || "这次没有拿到搜索词。")}</p></section>`;
    const seeds = d.seeds || [];
    const groups = [...new Set(d.suggestions.map((row) => row.seed))];
    const suggestions = groups.map((seed) => `<div><h4>${esc(seed)}${seeds.includes(seed) ? "" : ' <span class="tag tiny">顺着第一个词往下查的</span>'}</h4>
      <p class="small">${d.suggestions.filter((row) => row.seed === seed).sort((a, b) => a.rank - b.rank).map((row) => esc(row.term)).join(" · ")}</p></div>`).join("");
    const widest = Math.max(1, ...(d.title_terms || []).map((row) => row.titles));
    const terms = (d.title_terms || []).map((row) => `<li><span>${esc(row.term)}</span>${O.bar(row.titles / widest, 1)}<b>${num(row.titles)}</b><small class="muted">${O.pct0(row.share)}</small></li>`).join("");
    return `<section class="block" id="sel-demand"><h3>买家在搜什么</h3>
      <p class="small muted">搜索量 ${mark("na")}：${esc(d.volume_note || "没有接入关键词工具")}</p>
      <div class="cols">
        <div><h4>输入时会联想出来的词<small class="muted"> 按必应给出的顺序</small></h4>${suggestions || '<p class="muted">没有拿到联想词。</p>'}${d.reason ? `<p class="small muted">${esc(d.reason)}</p>` : ""}</div>
        <div><h4>竞品标题里的高频词<small class="muted"> 评论数前 ${num(d.title_basis)} 的竞品</small></h4>${terms ? `<ol class="bars">${terms}</ol>` : '<p class="muted">没有竞品标题可统计。</p>'}</div>
      </div>
      <p class="small muted">${esc(d.note || "")} 来源：${esc(d.source || "")}${src(`KW-${d.market}`, "依据")}</p></section>`;
  }

  function render(final) {
    const study = final.views?.research;
    if (!study || study.goal !== "selection") return;
    state.last = final;
    const b = study.brief || {};
    const lead = leadHtml(study);
    const launch = study.handoff?.launch || {};
    const offer = () => O.handoff.offer({ kind: "selection_report", label: `${study.market_name} · ${b.product || b.subject_name || "类目"}`, payload: { ...launch, study } });
    const toResearch = () => { offer(); O.go("research", { accept: "selection_report" }); };
    const toLaunch = async () => { offer(); await O.use("launcher")?.start(launch); };
    const canLaunch = launch.available && O.enabled("launch");
    const gaps = study.gaps || [];
    O.result.show({ kicker: `${study.market_name} · ${b.product || (b.subject_name ? `${b.subject_name}类目` : "")}${b.price_text && b.price_text !== "不限价格" ? ` · ${b.price_text}` : ""}`,
      title: lead.heading, verdict: lead.html,
      primary: canLaunch ? { label: "带着方向去上新", onClick: toLaunch } : { label: "接着调研卖点", onClick: toResearch },
      actions: canLaunch ? [{ label: "先调研卖点", onClick: toResearch }] : [],
      sections: [
        { html: opportunitiesHtml(study) },
        { html: findingsHtml(study) },
        { title: "竞品、市场格局和买家在搜什么", note: "支撑上面判断的数据", html: listingsHtml(study) + structureHtml(study) + demandHtml(study), fold: true },
        { title: "数据是怎么来的、缺了什么", note: `${gaps.length} 条`, html: `<ol>${gaps.map((gap) => `<li>${esc(gap)}</li>`).join("")}</ol>`, fold: true },
        { title: "接着问", note: "换个价格带、问某个方向的依据都行", html: "", fold: true, mount: (node) => O.use("ask")?.mount(node.querySelector(".more-body"), final, { rerunTo: render }) },
      ],
      next: [{ label: "换一个类目再调研", onClick: prefill }] });
    for (const button of O.result.host().querySelectorAll("[data-jump-family]")) button.addEventListener("click", () => {
      const family = O.result.host().querySelector(`.family[data-family="${CSS.escape(button.dataset.jumpFamily)}"]`);
      if (!family) return;
      family.querySelectorAll("details").forEach((node) => { node.open = true; });
      family.scrollIntoView({ block: "center" });
    });
    O.debug.add("文字版报告", (final.report?.sections || []).map((section) => `<h4>${esc(section.title)}</h4>${(section.paragraphs || []).map((p) => `<p>${O.evidence.withIds(p.text)}</p>`).join("")}`).join("") || '<p class="muted">没有文字版报告。</p>');
    O.debug.add("数据来源", `<dl class="kv">${Object.entries(SOURCES).map(([tool, source]) => `<dt>${esc(tool)}</dt><dd>${esc(source)}</dd>`).join("")}</dl>`);
  }

  /* ---------- 输入：一句话任务，提交前先看懂 ---------- */
  function mount(host, ctx) {
    const params = ctx.params || new URLSearchParams();
    if (O.demo()) { host.innerHTML = O.ui.empty("线上演示没有录这个案例", "选品调研要在本地完整版里用。可以先看「调研买家」里的案例。"); return; }
    const replay = params.get("replay");
    host.innerHTML = `<p class="lead">${esc(ctx.cap.summary)}</p>
      <div class="field"><textarea id="selection-task" rows="3" maxlength="1000" placeholder="研究美国站壁挂置物架类目，筛选售价 15–35 美元的产品，重点看竞品多不多、买家在骂什么">${esc(state.task)}</textarea>
        <div class="examples" id="selection-examples"><span>试试：</span></div></div>
      <div id="selection-card" aria-live="polite"><p class="small muted">写上市场、商品和价格带，这里会逐项显示这句话是怎么被读懂的，认错了可以就地改。</p></div>
      <p class="small muted">竞品商品表目前只有美国站的家居厨房、工具与家装、全美妆；别的市场，竞品清单会写「没拿到」。</p>
      <div class="form-actions"><button type="button" class="primary" id="selection-run">${esc(ctx.cap.verb)}</button><span id="selection-progress" role="status"></span></div>`;
    const $ = (selector) => host.querySelector(selector);
    const form = { task: $("#selection-task") };
    const card = $("#selection-card");
    let timer = null, seq = 0;

    const valueOf = (key) => {
      const control = host.querySelector(`[name="sel-${key}"]`);
      if (!control) return "";
      if (key === "focus") return [...host.querySelectorAll('[name="sel-focus"]:checked')].map((box) => box.value);
      return control.value.trim();
    };
    const edits = () => Object.fromEntries(Object.keys(state.touched).map((key) => [key, valueOf(key)]).filter(([, value]) => value !== "" && !(Array.isArray(value) && !value.length)));

    function cardHtml() {
      const b = state.brief;
      const markets = (state.meta.markets || []).map((row) => [row.id, row.open ? `${row.name}（没有评论库）` : row.name]);
      const subjects = (state.meta.subjects || []).map((row) => [row.id, row.name]);
      const field = (key, label, control, reading) => `<div class="field ${state.touched[key] ? "touched" : ""}"><span class="label">${label}${state.touched[key] ? ' <button type="button" class="link" data-reset="${key}">按我写的句子</button>' : ""}</span>${control}
          <small class="muted">${esc(reading || "")}</small></div>`;
      return `<div class="read-card"><p class="small muted">这句话被读成了下面几项。不对的就改，改过的以你为准。</p>
        <div class="row">
          ${field("market", "市场", `<select name="sel-market">${O.options(markets, b.market)}</select>`, b.market_reading)}
          ${field("product", "商品", `<input name="sel-product" maxlength="80" value="${esc(b.product || "")}" placeholder="商品名">`, b.product_reading || (b.whole_category ? "研究的是整个类目" : "没认出商品：可以直接填"))}
          ${field("band", "价格带", `<input name="sel-band" maxlength="40" value="${esc(b.price_min == null ? "" : b.price_text)}" placeholder="例如 15–35 美元；留空不限">`, b.price_reading || "")}
          ${field("subject", "用哪个类目的评论", `<select name="sel-subject">${O.options(b.subject ? subjects : [["", "没认出来：请选一个"], ...subjects], b.subject || "")}</select>`, b.subject_reading || "")}
          <div class="field ${state.touched.focus ? "touched" : ""}"><span class="label">重点看什么${state.touched.focus ? ' <button type="button" class="link" data-reset="focus">按我写的句子</button>' : ""}</span>
            <span class="checks">${(state.meta.focus || []).map((item) => `<label class="check"><input type="checkbox" name="sel-focus" value="${esc(item.id)}" ${(b.focus || []).includes(item.id) ? "checked" : ""}> ${esc(item.label)}</label>`).join("")}</span>
            <small class="muted">${esc(b.focus_reading || "")}</small></div>
        </div>
        ${(b.min_reviews || b.currency_reading) ? `<p class="small muted">币种：${esc(b.currency || "")}。${b.min_reviews ? ` 只看 ${num(b.min_reviews)} 条评论以上的竞品。` : ""}</p>` : ""}
        ${(b.warnings || []).map((warning) => O.ui.note(esc(warning), "warn")).join("")}</div>`;
    }

    async function read() {  // 服务端读这句话（连同改过的字段），这里显示它是怎么读的。只用规则，不联网，不调模型
      const text = form.task.value.trim();
      const mine = ++seq;
      if (text.length < 2) { state.brief = null; card.innerHTML = '<p class="small muted">写上市场、商品和价格带，这里会逐项显示这句话是怎么被读懂的。</p>'; return; }
      try {
        const answer = await O.api("/api/selection/brief", { body: { task: text, scenario: "ecommerce", edits: edits() } });
        if (mine !== seq) return;  // 后面还有一次输入在读
        state.meta = state.meta || answer;
        state.brief = answer.brief;
        card.innerHTML = cardHtml();
      } catch (error) {
        if (mine !== seq) return;
        state.brief = null;
        card.innerHTML = O.ui.note(`这句话没读懂：${esc(O.say(error))}`, "warn");
      }
    }
    const schedule = () => { clearTimeout(timer); timer = setTimeout(() => { timer = null; read(); }, 350); };
    form.task.addEventListener("input", () => { state.task = form.task.value; schedule(); });
    card.addEventListener("input", (event) => {
      const key = event.target.name?.replace(/^sel-/, "");
      if (!key) return;
      state.touched[key] = true;
      schedule();
    });
    card.addEventListener("click", (event) => {
      const reset = event.target.closest("[data-reset]");
      if (!reset) return;
      delete state.touched[reset.dataset.reset];
      read();
    });

    $("#selection-run").addEventListener("click", async () => {
      if (state.busy) return;
      const text = form.task.value.trim();
      if (text.length < 2) { $("#selection-progress").textContent = "先写一句：研究哪个站、什么商品、什么价格带。"; form.task.focus(); return; }
      if (timer) { clearTimeout(timer); timer = null; await read(); }  // 最后一下输入还没读完
      if (!state.brief) { $("#selection-progress").textContent = "这句话还没读懂，先看下面的提示。"; return; }
      state.busy = true;
      state.task = text;
      try {
        const final = await O.run.live({ task: text, scenario: "ecommerce", research_goal: "selection", selection_edits: edits() });
        O.panel.fold(`调研的是：${O.clip(text, 70)}`, "换一个");
        render(final);
      } catch { /* 进度区已经说了没做成 */ }
      finally { state.busy = false; }
    });

    (async function init() {
      try {
        state.meta = await O.api("/api/selection/brief");
        if (!host.isConnected) return;
        $("#selection-examples").innerHTML = "<span>试试：</span>" + (state.meta.examples || []).map((example, index) => `<button type="button" data-example="${index}">填入示例 · ${esc(example.label)}</button>`).join("");
      } catch { $("#selection-examples").innerHTML = '<span class="small muted">任务拆解暂时没有回应：确认服务已经重启到最新代码。</span>'; }
    })();
    $("#selection-examples").addEventListener("click", (event) => {
      const button = event.target.closest("[data-example]");
      const example = button && state.meta?.examples?.[+button.dataset.example];
      if (!example) return;
      state.touched = {};
      form.task.value = example.task;
      state.task = example.task;
      read();
      $("#selection-run").focus();
    });
    if (state.task.trim()) read();
    // 点开以前的一次调研
    if (replay && /^[0-9A-Za-z-]+$/.test(replay)) {
      O.run.open(replay).then((final) => {
        if (!host.isConnected) return;
        state.task = final.task.task || "";
        form.task.value = state.task;
        O.panel.fold(`调研的是：${O.clip(state.task, 70)}`, "换一个");
        render(final);
      }).catch((error) => O.result.failed(error));
      return;
    }
    // 跑过一次又切走再回来：输入还开着就接着写，否则直接回到刚才的结果（表单照常画好，「换一个」时能用）
    if (state.last && !O.panel.wasOpen("selection")) { O.panel.fold(`调研的是：${O.clip(state.task || state.last.task.task, 70)}`, "换一个"); render(state.last); }
  }
  // 「换一个类目再调研」：输入面板打开，刚才的句子还在，改了再跑
  function prefill() {
    O.panel.unfold();
    O.result.hide();
  }

  O.capability("selection", { mount });
})();
