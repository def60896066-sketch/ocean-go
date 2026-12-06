/* 「调研买家」这一步里的三个看一眼的工具：买家评论、中外卖点对照、市场对比。
   都读同一份评论数据（/api/insights、/api/compare），按市场和品类筛。结论在上面，排行、主题、原话默认折叠；
   想深挖就点主按钮，把看到的那个问题带去卖点调研或写稿。 */
(() => {
  "use strict";
  const O = window.Ocean;
  const esc = O.esc;
  const num = O.num;
  const pct = O.pct;
  const $ = (selector, root = document) => root.querySelector(selector);
  const SENTIMENT = { pos: "好评", neu: "中性", neg: "差评", mixed: "混合", unlabelled: "未标注" };
  const state = { ticket: 0, sort: "neg", market: "JP", compare: null, compareMarket: "JP", picked: ["JP", "DE", "CN"] };

  // 筛选项：市场和品类（评论类的工具共用）。线上演示只录了日本 · 美妆
  function filters(host, { domestic = false } = {}) {
    if (O.demo()) { O.state.market = "JP"; O.state.category = "beauty"; }
    host.innerHTML = `${O.filterBar({ domestic })}<div class="tool-body"></div>`;
    if (O.demo()) for (const select of host.querySelectorAll("select[data-filter]")) { select.disabled = true; select.title = "线上演示只录了日本 · 美妆"; }
    return $(".tool-body", host);
  }
  const query = (extra = "") => `market=${encodeURIComponent(O.state.market)}&category=${encodeURIComponent(O.state.category)}${extra}`;
  // 读数据：读的时候说在读，没读到说人话，并且能再试一次
  async function load(body, path, draw, { refresh = false } = {}) {
    const mine = ++state.ticket;
    O.result.hide();
    body.innerHTML = O.ui.loading("正在读这个市场、这个品类的买家评论，第一次要几秒…");
    try {
      const data = await O.api(`${path}${path.includes("?") ? "&" : "?"}${query(refresh ? "&refresh=1" : "")}`);
      if (mine !== state.ticket || !body.isConnected) return;
      body.innerHTML = "";
      draw(data);
    } catch (error) {
      if (mine !== state.ticket || !body.isConnected) return;
      O.report(error);
      body.innerHTML = O.ui.fail(error, '<button type="button" class="ghost" data-retry>再试一次</button>');
      body.querySelector("[data-retry]").addEventListener("click", () => load(body, path, draw));
    }
  }
  // 交给下一步的东西：在评论里看到的那个问题
  const focus = (data, row) => O.handoff.offer({ kind: "review_focus", label: `${data.market_name} · ${row.label_zh}`, payload: { market: data.market, market_name: data.market_name,
    category: data.category, category_name: data.category_name, title: row.label_zh,
    question: `在${data.market_name}卖${data.category_name}，「${row.label_zh}」是买家提到最多的问题，商品页该怎么讲？` } });
  const toResearch = (data, row) => () => { focus(data, row); O.go("research", { accept: "review_focus" }); };
  const toListing = (data, row) => () => { focus(data, row); O.go("listing", { accept: "review_focus" }); };
  // 原话都放进依据抽屉：正文里只留一个很轻的按钮（接上了 AI 写稿，抽屉里的外文原话会补一行中文意思）
  const register = (ledger, reset = false) => { if (reset || !O.run.evidence) O.run.evidence = ledger; else Object.assign(O.run.evidence, ledger); };
  const citeOf = (ids, label = "看原话") => (ids.length ? `<button type="button" class="src" data-cite="${esc(ids.join(","))}">${label}</button>` : "");

  /* ---------- 买家评论 ---------- */
  function mountReviews(host) {
    const body = filters(host);
    const go = (refresh) => load(body, "/api/insights", drawReviews, { refresh });
    O.wireFilters(host, (changed) => go(changed === "refresh"));
    go(false);
  }
  function drawReviews(data) {
    const overview = data.overview || {};
    const count = overview.rows_consumer || 0;
    const aspects = data.aspects || [];
    const region = `${esc(data.market_name)} · ${esc(data.category_name)}`;
    if (!count) {
      O.result.show({ kicker: region, title: "这里还没有可用的买家评论", verdict: `<p>${overview.rows_listing ? `找到了 ${num(overview.rows_listing)} 条商品文案，但还没有买家评论。` : "换一个市场或品类试试。"}</p>`,
        next: [{ label: "做一次卖点调研，现查这个市场", onClick: () => O.go("research") }] });
      return;
    }
    const leaders = [...aspects].filter((row) => row.neg > 0).sort((a, b) => b.neg - a.neg || b.mentions - a.mentions).slice(0, 3);
    const ledger = {};
    for (const row of aspects) (row.examples || []).forEach((quote, index) => { ledger[`${row.aspect}-${index}`] = { id: `${row.aspect}-${index}`, kind: "quote", title: `${row.label_zh} · ${quote.rating ? `${quote.rating} 星` : "未评分"}`, text: quote.text, url: quote.url }; });
    for (const cluster of [...(data.pain_points || []), ...(data.selling_points || [])]) (cluster.quotes || []).forEach((quote, index) => { ledger[`${cluster.insight_id}-${index}`] = { id: `${cluster.insight_id}-${index}`, kind: "quote", title: `${SENTIMENT[quote.sentiment] || ""}${quote.rating ? ` · ${quote.rating} 星` : ""}`, text: quote.text, url: quote.url }; });
    register(ledger, true);
    const top = leaders[0];
    const clusterRow = (cluster) => `<li><details class="finding" id="${esc(cluster.insight_id)}"><summary><b>${(cluster.aspects || []).map((row) => esc(row.label_zh)).join("、") || "其他表达"}</b><span class="small muted">${num(cluster.rows)} 条 · ${pct(cluster.share)}</span></summary>
        <div class="tags small">${(cluster.terms || []).slice(0, 8).map((term) => `<span class="tag">${esc(term)}</span>`).join("")}</div></details>
        ${citeOf((cluster.quotes || []).map((_, index) => `${cluster.insight_id}-${index}`), "原话")}</li>`;
    const topicList = (clusters) => (clusters || []).length ? `<ul class="plain cluster-list">${clusters.map(clusterRow).join("")}</ul>` : '<p class="muted">样本不够，暂时分不出主题。</p>';
    O.result.show({
      kicker: `${region} · ${num(count)} 条买家评论`,
      title: `买家抱怨最多的是：${leaders.map((row) => esc(row.label_zh)).join("、")}`,
      verdict: `<p>${num(top.mentions)} 条评论提到「${esc(top.label_zh)}」，其中 ${num(top.neg)} 条是在抱怨。下面的原话都能点开看。</p>`,
      primary: { label: `针对「${esc(top.label_zh)}」调研卖点`, onClick: toResearch(data, top) },
      sections: [
        { title: "买家在骂什么", note: "把措辞相近的评论归成一组", html: topicList(data.pain_points) },
        { title: "买家在夸什么", html: topicList(data.selling_points) },
        { title: "每个方面有多少人提", note: "可以搜、可以换排序", fold: true, html: "", mount: (node) => rankTable(node, data) },
        (data.seller_terms || []).length ? { title: "卖家文案里的常用词", fold: true, html: `<div class="tags">${data.seller_terms.map((row) => `<span class="tag">${esc(row.term)} · ${num(row.docs)} 条</span>`).join("")}</div>` } : null,
      ],
      next: [{ label: "看看国内是不是也这么在意", onClick: () => O.go("mirror") }, { label: "和别的市场比一比", onClick: () => O.go("compare") }],
    });
    const sample = overview.sample || {};
    const sentiments = overview.sentiment || {};
    const decisive = (sentiments.pos || 0) + (sentiments.neg || 0) + (sentiments.neu || 0);
    const models = O.state.health?.sentiment_models || {};
    O.debug.add("样本是怎么来的", `<p>原始消费者文本 ${num(sample.input_rows)} 条，排除太短的 ${num(sample.excluded_short)} 条、同语言同评分的重复文本 ${num(sample.excluded_duplicate)} 条。</p>
      <p>分析来源：${Object.entries(overview.analysis_sources || {}).map(([key, n]) => `${esc({ amazon: "亚马逊", tiktok: "TikTok" }[key] || key)} ${num(n)} 条`).join(" · ") || "未提供"}。情绪标签来源：${Object.entries(overview.sentiment_sources || {}).map(([key, n]) => `${esc({ rating: "评论评分", model: "语言模型", none: "无标签" }[key] || key)} ${num(n)} 条`).join(" · ") || "未提供"}。</p>
      <p>样本情绪分布：好评 ${num(sentiments.pos)}、中性 ${num(sentiments.neu)}、差评 ${num(sentiments.neg)}（负面占明确标签的 ${pct(overview.neg_share_of_rated)}，分母 ${num(decisive)}）。命中至少一个方面的 ${num(overview.aspect_coverage)} 条，占 ${pct(overview.aspect_coverage == null ? null : overview.aspect_coverage / count)}。</p>
      <p>生成时间 ${esc(data.generated_at || "")}，计算耗时 ${num(data.seconds)} 秒。版本 ${esc(data.version || "")}。</p>
      ${Object.keys(models).length ? `<p>情绪判断模型在留出样本上的表现：</p><div class="table-wrap"><table><thead><tr><th>语言</th><th class="num">明确判断准确率</th><th class="num">明确判断覆盖率</th><th class="num">三星评论落入混合区</th></tr></thead>
        <tbody>${Object.entries(models).map(([lang, model]) => `<tr><td>${esc(lang)}</td><td class="num">${pct(model.accuracy_on_decisive)}</td><td class="num">${pct(model.decisive_share)}</td><td class="num">${pct(model.three_star)}</td></tr>`).join("")}</tbody></table></div>` : ""}
      <ul class="plain small">${(data.limitations || []).map((note) => `<li>${esc(note)}</li>`).join("")}</ul>`);
  }
  // 方面排行：一条评论可以提到几个方面
  function rankTable(node, data) {
    const root = node.querySelector(".more-body");
    const aspects = data.aspects || [];
    const count = data.overview?.rows_consumer || 0;
    root.innerHTML = `<div class="row"><label class="field">找一个方面<input type="search" data-rank-search placeholder="例如：气味、价格"></label>
        <label class="field">按什么排<select data-rank-sort><option value="share">有多少人提</option><option value="neg" selected>有多少人在抱怨</option><option value="pos">有多少人在夸</option></select></label>
        <label class="check"><input type="checkbox" data-rank-min> 只看提到 30 条以上的</label></div>
      <div data-rank-rows></div>`;
    const search = root.querySelector("[data-rank-search]");
    const sort = root.querySelector("[data-rank-sort]");
    const minimum = root.querySelector("[data-rank-min]");
    const target = root.querySelector("[data-rank-rows]");
    const draw = () => {
      const text = search.value.trim().toLocaleLowerCase();
      const shown = aspects.filter((row) => (!minimum.checked || row.mentions >= 30) && `${row.label_zh} ${row.aspect}`.toLocaleLowerCase().includes(text))
        .sort((a, b) => (b[sort.value] ?? -1) - (a[sort.value] ?? -1) || b.mentions - a.mentions);
      target.innerHTML = `<p class="small muted" role="status">${num(shown.length)} / ${num(aspects.length)} 个方面</p>${shown.length ? `<div class="table-wrap"><table><thead><tr>
          <th>方面</th><th class="num">有多少人提</th><th class="num">在抱怨</th><th class="num">在夸</th><th class="num">提到的人里在抱怨的</th><th>原话</th></tr></thead>
        <tbody>${shown.map((row) => `<tr><th>${esc(row.label_zh)}${row.mentions < 30 ? ' <span class="tag tiny">样本少</span>' : ""}</th>
          <td class="num">${pct(row.share)}<small class="muted"> ${num(row.mentions)} 条</small></td><td class="num">${num(row.neg)}</td><td class="num">${num(row.pos)}</td>
          <td class="num">${pct(row.neg_share)}</td><td>${citeOf((row.examples || []).map((_, index) => `${row.aspect}-${index}`))}</td></tr>`).join("")}</tbody></table></div>` : '<p class="muted">没有符合条件方面。</p>'}`;
    };
    for (const field of [search, sort, minimum]) field.addEventListener(field === search ? "input" : "change", draw);
    draw();
  }

  /* ---------- 中外卖点对照 ---------- */
  function mountMirror(host) {
    const body = filters(host, { domestic: true });
    const go = (refresh) => load(body, "/api/insights", drawMirror, { refresh });
    O.wireFilters(host, (changed) => go(changed === "refresh"));
    go(false);
  }
  function drawMirror(data) {
    const m = data.mismatch;
    const region = `${esc(data.market_name)} · ${esc(data.category_name)}`;
    if (!m || m.status === "unavailable" || !m.method) {
      O.result.show({ kicker: region, title: "这次没有做成对照", verdict: `<p>${esc(m?.reason || "没有拿到国内这一边的讨论。")}</p>`,
        next: [{ label: "先看当地的买家评论", onClick: () => O.go("reviews") }] });
      return;
    }
    const src = m.domestic_source || {};
    const home = src.source === "zhihu" ? "知乎上的国内讨论" : "国内的买家评论";
    const names = (list) => (list || []).map((row) => esc(row.label_zh)).join("、") || "无";
    const ledger = {};
    const cell = (row) => {
      const bars = [row.overseas_share, row.domestic_share];
      const overseas = (row.overseas_evidence || []).map((item, index) => { const id = `${row.cell_id}-o${index}`; ledger[id] = { id, kind: "quote", title: `${item.kind === "pain" ? "差评" : "好评"}原话`, text: item.excerpt }; return id; });
      const domestic = (row.domestic_evidence || []).map((item, index) => { const id = `${row.cell_id}-d${index}`; ledger[id] = { id, kind: item.source === "zhihu" ? "zhihu" : "quote", title: item.title || "国内的原话", text: item.excerpt, url: item.url, votes: item.votes }; return id; });
      return `<div class="finding"><b>${esc(row.label_zh)}</b>${row.low_sample ? ` <span class="tag warn">国内样本少（${num(row.domestic_mentions)} 条），仅供参考</span>` : ""}
        <div class="pair"><span>${esc(data.market_name)}</span>${O.bar(bars[0], 1 / maxShare, "wide")}<b>${pct(bars[0])}</b></div>
        <div class="pair"><span>${esc(home)}</span>${O.bar(bars[1], 1 / maxShare, "wide")}<b>${pct(bars[1])}</b></div>
        <span class="small muted">提到它的人在抱怨的比例：${esc(data.market_name)} ${pct(row.overseas_neg_share)}，国内 ${pct(row.domestic_neg_share)}</span><br>
        ${citeOf(overseas, `${data.market_name}原话`)}${domestic.length ? `<button type="button" class="src" data-cite="${esc(domestic.join(","))}">国内原话</button>` : ""}</div>`;
    };
    const entries = [...(m.both_care || []), ...(m.only_overseas || []), ...(m.only_domestic || [])];
    const maxShare = Math.max(...entries.map((row) => Math.max(row.overseas_share, row.domestic_share)), 0.0001);
    const add = (m.only_overseas || [])[0];
    register(ledger, true);
    const status = { live: "实时取的", partial: "实时取的，有一部分没取到", snapshot: "之前存下来的一份" }[src.status] || "";
    O.result.show({
      kicker: `${region} · 对照的是${home}`,
      title: `该补上的是：${names(m.only_overseas)}`,
      verdict: `<p><b>两边都在意，保留并放前面：</b>${names(m.both_care)}</p>
        <p><b>只有国内在意，可以收起来：</b>${names(m.only_domestic)}</p>
        <p class="small muted">国内一边：${esc(src.label || home)}，${num(m.domestic_rows)} 条${status ? `（${status}）` : ""}。两边文本长短不同，所以比的是「提到的人占多少」。</p>`,
      primary: add ? { label: `把「${esc(add.label_zh)}」带去写稿`, onClick: toListing(data, add) } : { label: "做一次卖点调研", onClick: () => O.go("research") },
      sections: [
        { title: `只有${esc(data.market_name)}在意：国内没讲，应该补上`, html: (m.only_overseas || []).map(cell).join("") || '<p class="muted">无</p>' },
        { title: "两边都在意：核心卖点，保留并放前面", note: `${num((m.both_care || []).length)} 个方面`, fold: true, html: (m.both_care || []).map(cell).join("") || '<p class="muted">无</p>' },
        { title: `只有国内在意：${esc(data.market_name)}的买家不太提，可以收起来`, note: `${num((m.only_domestic || []).length)} 个方面`, fold: true, html: (m.only_domestic || []).map(cell).join("") || '<p class="muted">无</p>' },
        { title: "抱怨程度差得最多的方面", note: "两边都至少有 30 条提及时才比", fold: true, html: (m.negative_share_gaps || []).length ? `<div class="table-wrap"><table><thead><tr><th>方面</th><th class="num">${esc(data.market_name)}在抱怨</th><th class="num">国内在抱怨</th><th class="num">差距</th></tr></thead>
            <tbody>${m.negative_share_gaps.map((gap) => `<tr><th>${esc(gap.label_zh)}</th><td class="num">${pct(gap.overseas_neg_share)}</td><td class="num">${pct(gap.domestic_neg_share)}</td><td class="num">${gap.gap > 0 ? "+" : ""}${pct(gap.gap)}</td></tr>`).join("")}</tbody></table></div>` : '<p class="muted">没有可比较的方面。</p>' },
      ],
      next: [{ label: "看看当地的买家原话", onClick: () => O.go("reviews") }],
    });
    O.debug.add("对照是怎么算的", `<p>${esc(m.method)}。数字是${esc(m.basis_label || "提及率")}。</p><p>国内来源：${esc(src.label || "")} · ${esc(src.status || "")}${src.zhihu?.reason ? ` · ${esc(src.zhihu.reason)}` : ""}${src.fallback_reason ? ` · ${esc(src.fallback_reason)}` : ""}</p>
      <p>查过的说法：${esc((src.zhihu?.queries || []).join(" / "))}</p>`);
  }

  /* ---------- 市场对比 ---------- */
  function mountCompare(host) {
    const all = (O.state.catalog?.markets || []).map((row) => row.market).filter((market) => market !== "GLOBAL")
      .sort((a, b) => O.marketName(a).localeCompare(O.marketName(b), "zh"));
    state.picked = state.picked.filter((market) => all.includes(market));
    if (!state.picked.length) state.picked = all.filter((market) => ["JP", "DE", "CN"].includes(market)).slice(0, 3);
    if (O.demo()) { state.picked = ["JP", "DE", "CN"]; O.state.category = "beauty"; }
    host.innerHTML = `<p class="lead">选两三个市场，按同一套办法比。位次只在每个市场内部有意义。</p>
      <div class="filters"><label>品类<select data-filter="category">${O.options((O.state.catalog?.categories || []).map((row) => [row.category, O.categoryName(row.category)]), O.state.category)}</select></label>
        <button type="button" class="primary" id="compare-run">${esc(O.cap("compare")?.verb || "开始对比")}</button>
        <button type="button" class="link" data-filter="refresh">重新计算</button></div>
      <fieldset class="field"><legend>要比的市场<span class="help">至少选一个，最多五个</span></legend>
        <div class="chips" data-pick>${all.map((market) => `<button type="button" class="chip${state.picked.includes(market) ? " on" : ""}" data-market="${esc(market)}" aria-pressed="${state.picked.includes(market)}">${esc(O.marketName(market))}</button>`).join("")}</div>
        <p class="small muted">海外社媒样本混了多个国家，不参与对比。</p></fieldset>
      <div class="tool-body"></div>`;
    const body = $(".tool-body", host);
    const run = $("#compare-run", host);
    if (O.demo()) for (const field of host.querySelectorAll("select, button.chip")) field.disabled = true;
    host.querySelector("[data-pick]").addEventListener("click", (event) => {
      const button = event.target.closest("[data-market]");
      if (!button) return;
      const market = button.dataset.market;
      state.picked = state.picked.includes(market) ? state.picked.filter((item) => item !== market) : [...state.picked, market].slice(-5);
      for (const chip of host.querySelectorAll("[data-market]")) { const on = state.picked.includes(chip.dataset.market); chip.classList.toggle("on", on); chip.setAttribute("aria-pressed", String(on)); }
    });
    const go = (refresh) => {
      if (!state.picked.length) { body.innerHTML = O.ui.empty("先选至少一个市场。", "上面的按钮点一下就是选中。"); return; }
      load(body, `/api/compare?markets=${encodeURIComponent(state.picked.join(","))}`, drawCompare, { refresh });
    };
    host.querySelector('select[data-filter="category"]').addEventListener("change", (event) => { O.state.category = event.target.value; go(false); });
    host.querySelector('[data-filter="refresh"]').addEventListener("click", () => go(true));
    run.addEventListener("click", () => go(false));
    go(false);
  }
  const SORTS = { neg: "有多少人在抱怨", share: "有多少人提", neg_share: "提到的人里在抱怨的" };
  function drawCompare(compare, { redraw = false } = {}) {
    state.compare = compare;
    const names = compare.market_names || {};
    const markets = (compare.markets || []).filter((market) => (compare.within_market?.[market]?.rank || []).length);
    if (!markets.length) {
      O.result.show({ kicker: esc(compare.category_name), title: "这几个市场都没有可用的买家评论", verdict: '<p>换一两个市场，或者换一个品类。</p>' });
      return;
    }
    if (!markets.includes(state.compareMarket)) state.compareMarket = markets[0];
    const ledger = {};
    for (const market of markets) for (const row of compare.within_market[market].rank) (row.examples || []).forEach((example) => { ledger[example.evidence_id] = { id: example.evidence_id, kind: "quote", title: `${row.label_zh} · ${example.rating ? `${example.rating} 星` : "未评分"}`, text: example.excerpt, url: example.url }; });
    register(ledger, true);
    const first = (compare.hypotheses?.[state.compareMarket] || [])[0];
    O.result.show({
      kicker: `${esc(compare.category_name)} · ${markets.map((market) => esc(names[market])).join("、")}`,
      title: `差评最集中的地方：${markets.map((market) => `${esc(names[market])}是「${esc(compare.within_market[market].rank[0]?.label_zh || "数据不够")}」`).join("，")}`,
      verdict: `<p>这是每个市场自己内部的排行。评论样本按星级均衡抽过，不能拿来比「哪个市场差评更多」。</p>
        <div class="chips" role="group" aria-label="看哪个市场">${markets.map((market) => `<button type="button" class="chip${market === state.compareMarket ? " on" : ""}" data-show="${esc(market)}" aria-pressed="${market === state.compareMarket}">${esc(names[market])}</button>`).join("")}</div>`,
      primary: first ? { label: `在${esc(names[state.compareMarket])}针对「${esc(first.label_zh)}」调研卖点`, onClick: toResearch({ market: state.compareMarket, market_name: names[state.compareMarket], category: compare.category, category_name: compare.category_name }, first) } : null,
      sections: [
        { title: `${esc(names[state.compareMarket])}：差评集中在哪`, html: "", mount: (node) => rankBlock(node, compare) },
        { title: "可以试的机会：怎么验证、什么时候停", html: "", mount: (node) => hypotheses(node, compare) },
        (markets.length > 1) ? { title: "几个市场的位次并排", note: "1 是最靠前；只比位次，不比百分比", fold: true, html: matrixHtml(compare) } : null,
      ],
      next: [{ label: "看这个市场的买家原话", onClick: () => O.go("reviews") }],
    }, { scroll: !redraw });
    O.result.host().querySelectorAll("[data-show]").forEach((button) => button.addEventListener("click", () => { state.compareMarket = button.dataset.show; drawCompare(compare, { redraw: true }); }));
    const stars = markets.map((market) => `<p class="small"><b>${esc(names[market])}</b> · 星级分布 ${Object.keys(compare.meta[market]?.star_dist?.stars || {}).sort().map((star) => `${star} 星 ${pct(compare.meta[market].star_dist.stars[star].p, 0)}`).join("，")}${compare.meta[market]?.balanced_sample ? "（接近拉平，是均衡抽样的结果）" : ""}</p>`).join("");
    const dropped = Object.entries(compare.dropped_markets || {}).map(([market, why]) => `${esc(names[market] || market)}（${esc(why)}）`).join("，");
    O.debug.set("这份对比能回答什么、不能回答什么", `<p>${esc(compare.sampling_note || "")}</p><p>${esc(compare.signal_label || "")} · 词典 ${esc(compare.dict_version || "")}：${esc(compare.dict_note || "")}</p>${stars}
      ${dropped ? `<p>没有进对比的市场：${dropped}</p>` : ""}${markets.filter((market) => compare.meta[market]?.mixed_sample).length ? `<p>混了多个来源的市场：${markets.filter((market) => compare.meta[market]?.mixed_sample).map((market) => esc(names[market])).join("、")}（口径不一致，只看位次）</p>` : ""}
      <ul class="plain small">${(compare.red_flags || []).map((flag) => `<li>[${esc(flag.kind)} · ${esc(flag.level)}] ${esc(flag.text)}</li>`).join("")}</ul>
      <p>${markets.map((market) => `${esc(names[market])} ${num(compare.rows[market])} 条`).join("，")}。${esc(compare.meta[state.compareMarket]?.time_note || "")}</p>`);
  }
  // 一块的结果画在标题下面：重画时只换这一块的内容
  const slot = (node) => { const host = document.createElement("div"); node.append(host); return host; };
  function rankBlock(node, compare) {
    const within = compare.within_market[state.compareMarket];
    const host = slot(node);
    const draw = () => {
      const sorted = [...within.rank].sort((a, b) => (b[state.sort] ?? -1) - (a[state.sort] ?? -1));
      const max = Math.max(...sorted.map((row) => row[state.sort] || 0), 0.0001);
      const row = (item) => `<li><span class="no">${item.rank}</span><div class="main"><b>${esc(item.label_zh)}</b>${item.low_sample ? ' <span class="tag warn">提到的人少，位次不稳</span>' : ""}
          ${O.bar(item[state.sort], 1 / max, state.sort === "neg_share" ? "neg" : "")}<span class="small"><b>${state.sort === "neg" ? num(item.neg) : pct(item[state.sort])}</b> ${SORTS[state.sort]} · 一共 ${num(item.mentions)} 条提到</span></div>
          ${citeOf((item.examples || []).map((example) => example.evidence_id), `原话 ${num((item.examples || []).length)}`)}</li>`;
      host.innerHTML = `<p class="small muted">${num(within.n)} 条评论，其中 ${num(within.neg_rows)} 条在抱怨。</p>
        <div class="chips">${Object.entries(SORTS).map(([key, label]) => `<button type="button" class="chip${state.sort === key ? " on" : ""}" data-sort="${key}" aria-pressed="${state.sort === key}">${label}</button>`).join("")}</div>
        ${sorted.length ? `<ol class="rank">${sorted.slice(0, 8).map(row).join("")}</ol>${sorted.length > 8 ? `<details class="chk-more"><summary>其余 ${sorted.length - 8} 个方面</summary><ol class="rank">${sorted.slice(8).map(row).join("")}</ol></details>` : ""}` : `<p class="muted">${esc(within.reason || "这个市场没有可用的负面信号。")}</p>`}`;
      host.querySelectorAll("[data-sort]").forEach((button) => button.addEventListener("click", () => { state.sort = button.dataset.sort; draw(); }));
    };
    draw();
  }
  function hypotheses(node, compare) {
    const market = state.compareMarket;
    const ledger = {};
    const rank = compare.within_market[market]?.rank || [];
    const rows = compare.hypotheses?.[market] || [];
    const firstQuote = (aspect) => (rank.find((item) => item.aspect === aspect)?.examples || [])[0];
    for (const row of rows) if (row.evidence_id && firstQuote(row.aspect)) ledger[row.evidence_id] = { id: row.evidence_id, kind: "quote", title: `${row.label_zh} · 买家原话`, text: firstQuote(row.aspect).excerpt, url: firstQuote(row.aspect).url };
    register(ledger);
    slot(node).innerHTML = `<p class="small muted">这些是待验证的方向，不是打出来的分：要你核实过才算数。</p>${rows.length ? rows.map((row) => `<div class="finding"><b>${esc(row.label_zh)}</b>${row.low_sample ? ' <span class="tag warn">样本少</span>' : ""}
        <p><b>可以试：</b>${esc(row.hypothesis)}</p><p><b>怎么验证：</b>${esc(row.verify)}</p>
        <p class="small muted"><b>先停的条件：</b>如果${esc(row.stop.trigger)}（${esc(row.stop.threshold)}），就${esc(row.stop.action)}。</p>${citeOf(row.evidence_id ? [row.evidence_id] : [])}</div>`).join("") : '<p class="muted">这个市场暂时没有给出可以试的方向。</p>'}`;
  }
  function matrixHtml(compare) {
    const matrix = compare.rank_matrix;
    if (!matrix?.aspects?.length) return "";
    const labelOf = {};
    for (const market of compare.markets) for (const row of compare.within_market[market]?.rank || []) labelOf[row.aspect] = row.label_zh;
    return `<div class="table-wrap"><table><thead><tr><th>方面</th>${matrix.columns.map((column) => `<th class="num">${esc(column.name)}</th>`).join("")}</tr></thead>
      <tbody>${matrix.aspects.map((aspect) => `<tr><th>${esc(labelOf[aspect] || aspect)}</th>${compare.markets.map((market) => { const cell = matrix.cells[aspect]?.[market]; return cell ? `<td class="num">抱怨第 ${cell.neg_rank} · 提及第 ${cell.mention_rank ?? "–"}${cell.low_sample ? "*" : ""}</td>` : '<td class="num muted">–</td>'; }).join("")}</tr>`).join("")}</tbody></table></div>
      <p class="small muted">${esc(matrix.note || "")} * 提到的人少，位次不稳。</p>`;
  }

  O.capability("reviews", { mount: mountReviews });
  O.capability("mirror", { mount: mountMirror });
  O.capability("compare", { mount: mountCompare });
})();
