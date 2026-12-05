/* Sample dashboard. The API defines every count; view filters only change which rows are shown. */
window.renderInsightDashboard = function (root, data, { esc, pct, num, openEvidence }) {
  const overview = data.overview || {};
  const sample = overview.sample || {};
  const count = overview.rows_consumer || 0;
  const sentiments = overview.sentiment || {};
  const labels = { pos: "正面", neu: "中性", neg: "负面", mixed: "混合", unlabelled: "未标注" };
  const aspects = data.aspects || [];
  const measure = (label, value, note) => `<div class="signal-metric"><span>${label}</span><strong>${value}</strong><small>${note}</small></div>`;
  const entries = (values, names) => Object.entries(values || {}).map(([key, n]) => `${esc(names[key] || key)} ${num(n)} 条`).join(" · ");
  const chart = Object.entries(labels).map(([key, label]) => {
    const n = sentiments[key] || 0;
    return n ? `<span data-tone="${key}" style="width:${100 * n / count}%" title="${label} ${num(n)} 条"></span>` : "";
  }).join("");
  const leaders = [...aspects].filter(row => row.neg > 0).sort((a, b) => b.neg - a.neg || b.mentions - a.mentions).slice(0, 3);
  const region = `${esc(data.market_name)} · ${esc(data.category_name)}`;
  const decisive = (sentiments.pos || 0) + (sentiments.neg || 0) + (sentiments.neu || 0);
  root.innerHTML = `<div class="signal-dash">
    <section class="signal-overview" aria-label="样本概览">
      <div class="signal-title"><div><p>${region}</p><h2>评论样本概览</h2></div>
        <span>${overview.date_range?.length ? overview.date_range.map(esc).join(" 至 ") : "暂无评论日期"}</span></div>
      ${count ? `<div class="signal-metrics">
        ${measure("纳入分析", num(count), "条消费者文本")}
        ${measure("词典覆盖率", pct(overview.aspect_coverage == null ? null : overview.aspect_coverage / count), `命中至少一个维度 · ${num(overview.aspect_coverage)} 条`)}
        ${measure("样本负面占比", pct(overview.neg_share_of_rated), `${num(sentiments.neg || 0)} 条负面 / ${num(decisive)} 条明确标签`)}
      </div><div class="signal-stack" aria-hidden="true">${chart}</div>
      <div class="signal-legend">${Object.entries(labels).map(([key, label]) => `<span><i data-tone="${key}"></i>${label} ${num(sentiments[key] || 0)}</span>`).join("")}</div>` : ""}
      <details class="signal-method"><summary>样本来源与计算口径</summary>
        ${sample.input_rows == null ? "" : `<p>原始消费者文本 ${num(sample.input_rows)} 条，排除低于 15 字符的文本 ${num(sample.excluded_short)} 条、同语言同评分的重复文本 ${num(sample.excluded_duplicate)} 条，抽样外 ${num(sample.sampled_out)} 条。</p>`}
        <p>分析来源 ${entries(overview.analysis_sources, { amazon: "亚马逊", tiktok: "TikTok" }) || "未提供"}。情绪标签来源 ${entries(overview.sentiment_sources, { rating: "评论评分", model: "语言模型", none: "无标签" }) || "未提供"}。</p>
        <ul>${(data.limitations || []).map(note => `<li>${esc(note)}</li>`).join("")}</ul>
      </details>
    </section>
    ${!count ? `<section class="card"><h2>${overview.rows_listing ? "卖家文案用词" : "暂无可分析的评论"}</h2><p>${overview.rows_listing ? `找到 ${num(overview.rows_listing)} 条商品文案，可查看卖家常用词。` : "试试其他市场或品类。"}</p>
      <div class="tags">${(data.seller_terms || []).map(row => `<span class="tag">${esc(row.term)} · ${num(row.docs)} 条</span>`).join("")}</div></section>` : `
    ${leaders.length ? `<section class="signal-block" aria-label="优先查看"><div class="signal-heading"><h2>优先查看的维度</h2><p>按提到该维度的负面评论条数排序。点开原话，判断具体在抱怨什么。</p></div>
      <div class="signal-priorities">${leaders.map(row => `<button type="button" data-signal-aspect="${esc(row.aspect)}"><strong>${esc(row.label_zh)}</strong><span><b>${num(row.neg)}</b> 条负面评论提到</span><span class="signal-link">查看原话 →</span></button>`).join("")}</div></section>` : ""}
    <section class="signal-block" aria-labelledby="signal-rank-title"><div class="signal-heading"><h2 id="signal-rank-title">维度排行</h2><p>提及率以全部分析文本为分母。同一条评论可以提到多个维度。</p></div>
      <div class="signal-filters">
        <label>搜索维度 <input type="search" placeholder="例如：气味、价格" data-signal-search></label>
        <label>排序 <select data-signal-sort><option value="share">提及率</option><option value="neg">负面评论提及数</option><option value="pos">正面评论提及数</option></select></label>
        <label class="signal-check"><input type="checkbox" data-signal-support> 至少 30 条提及</label>
      </div><div data-signal-rows></div>
      <p class="signal-caption">负面占比仅指提到该维度的评论中，整条评论标为负面的比例。混合和未标注评论不计入这个分母。按星级平衡抽取的样本不能用来估计市场差评率。</p>
    </section>
    <section class="signal-block" aria-labelledby="signal-topic-title"><div class="signal-heading"><h2 id="signal-topic-title">评论主题</h2><p>每组收录措辞相近的评论，可展开查看代表原话和主题词。</p></div>
      <div class="signal-topics">${[["负面评论主题", data.pain_points], ["正面评论主题", data.selling_points]].map(([label, clusters]) => `<div><h3>${label}</h3>${(clusters || []).map(cluster => `<details id="ev-${esc(cluster.insight_id)}">
        <summary><strong>${(cluster.aspects || []).map(row => esc(row.label_zh)).join("、") || "其他表达"}</strong><span>${num(cluster.rows)} 条 · ${pct(cluster.share)}</span></summary>
        <div class="tags">${(cluster.terms || []).map(term => `<span class="tag">${esc(term)}</span>`).join("")}</div>${(cluster.quotes || []).map(quoteMarkup).join("")}</details>`).join("") || '<p class="muted">样本不足，暂无主题。</p>'}</div>`).join("")}</div>
    </section>`}
  </div>`;

  function quoteMarkup(quote) {
    const url = /^https?:\/\//i.test(quote.url || "") ? quote.url : null;
    return `<div class="quote"><div>${esc(quote.text)}</div><div class="meta">${[labels[quote.sentiment], quote.rating ? `${quote.rating} 星` : null, quote.source, quote.voice_id].filter(Boolean).map(esc).join(" · ")}${url ? ` · <a href="${esc(url)}" target="_blank" rel="noopener noreferrer">打开原文</a>` : ""}</div></div>`;
  }

  const search = root.querySelector("[data-signal-search]");
  if (!search) return;
  const sort = root.querySelector("[data-signal-sort]");
  const support = root.querySelector("[data-signal-support]");
  const target = root.querySelector("[data-signal-rows]");
  const renderRows = () => {
    const query = search.value.trim().toLocaleLowerCase();
    const shown = aspects.filter(row => (!support.checked || row.mentions >= 30) &&
      `${row.label_zh} ${row.aspect}`.toLocaleLowerCase().includes(query));
    shown.sort((a, b) => b[sort.value] - a[sort.value] || b.mentions - a.mentions || a.aspect.localeCompare(b.aspect));
    target.innerHTML = `<p class="signal-count" role="status">${num(shown.length)} / ${num(aspects.length)} 个维度</p>${shown.length ? `<div class="signal-table" tabindex="0" aria-label="维度排行表"><table id="aspect-table"><thead><tr>
      <th scope="col">维度</th><th scope="col">提及率</th><th scope="col">正面评论提及数</th><th scope="col">负面评论提及数</th><th scope="col">其中负面占比</th><th scope="col">原话</th>
      </tr></thead><tbody>${shown.map(row => `<tr><th scope="row">${esc(row.label_zh)}${row.mentions < 30 ? '<small>样本少</small>' : ""}</th>
      <td><b>${pct(row.share)}</b><small>${num(row.mentions)} / ${num(count)} 条</small><div class="signal-bar" aria-hidden="true"><i style="width:${Math.max(0, Math.min(100, row.share * 100))}%"></i></div></td>
      <td>${num(row.pos)}</td><td>${num(row.neg)}</td><td>${pct(row.neg_share)}<small>${num(row.neg)} / ${num(row.decisive_rows ?? row.neg + row.pos + (row.neu || 0))} 条</small></td>
      <td><button type="button" class="pill-btn" data-signal-aspect="${esc(row.aspect)}" aria-label="查看${esc(row.label_zh)}评论原话">按维度查看</button></td></tr>`).join("")}</tbody></table></div>` : '<p class="notice off">没有符合筛选条件的维度。</p>'}`;
  };
  search.addEventListener("input", renderRows);
  sort.addEventListener("change", renderRows);
  support.addEventListener("change", renderRows);
  root.onclick = (event) => {
    const button = event.target.closest("[data-signal-aspect]");
    const row = aspects.find(item => item.aspect === button?.dataset.signalAspect);
    if (!row) return;
    const examples = row.examples || [];
    openEvidence(`${row.label_zh} · 评论原话`, `<p class="signal-caption">${region} · ${num(row.mentions)} 条提及。以下是命中该维度词典的样本片段，情绪标签对应整条评论。</p>${examples.map(quoteMarkup).join("") || '<p class="notice off">该维度暂无可展示的原话。</p>'}`, button);
  };
  renderRows();
};
