/* 上新任务：一个商品从「调研买家」走到「测试复盘」，一次只面对一个决定。
   任务、版本、审批和复盘由服务端记着（/api/launch/*），隔几天回来能接着做。页面上只画现在这一个决定点：一句结论、
   一个主按钮、默认折叠的明细；走过的步骤列在页面顶上的任务轨道里，点开能回看。
   线上演示（demo.js）回放录好的同一条任务。选品调研、卖点调研的结论通过 O.use("launcher").start(fields) 带过来，直接新建一个任务。 */
(() => {
  "use strict";
  const O = window.Ocean;
  const esc = O.esc;
  const num = O.num;
  const pct = O.pct;
  const $ = (selector, root = document) => root.querySelector(selector);
  const metricNumber = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 12 });
  const LANG = { JP: "ja", US: "en", DE: "de", FR: "fr", ES: "es" };  // 有评论库、也有 Amazon 商品页模板的站点
  const TASK_KEY = "ocean-go:task";  // 上次在做的新任务
  const RECENT_DAYS = 14;  // 隔得太久的任务不再把人带回它那一页
  const STEPS = [
    { id: "research", name: "调研买家", stage: "buyer", decide: "当地买家在意什么" },
    { id: "choose", name: "选卖点", stage: "buyer", decide: "先测哪个卖点" },
    { id: "write", name: "准备测试要点", stage: "write", decide: "这条测试要点能不能拿去测" },
    { id: "start", name: "登记测试", stage: "ship", decide: "怎么测、看什么指标" },
    { id: "result", name: "回填并决定", stage: "ship", decide: "采用测试版，还是保留原版" },
  ];
  const EXAMPLE = {
    product_text: "烟酰胺面部精华 30 mL，7 天见效，销量第一", market: "JP", category: "beauty",
    question: "日本站面部精华上新，商品页应该先讲质地，还是性价比？",
    product_facts: "商品名称：烟酰胺面部精华\n容量：30 mL\n质地：水状", current_lead: "30 mLのナイアシンアミド配合美容液。",
  };
  const BASELINE_EXAMPLES = { JP: EXAMPLE.current_lead, US: "30 mL facial serum with niacinamide.",
    DE: "Gesichtsserum mit Niacinamid, 30 ml.", FR: "Sérum visage à la niacinamide, 30 mL.", ES: "Sérum facial con niacinamida, 30 ml." };
  const state = { meta: null, projects: [], current: null, busy: false, booting: null, pending: null, sub: null, demo: {} };
  const glosses = new Map();  // 测试要点的中文意思：同一句只问一次

  const demo = () => O.demo();
  const stageName = (id) => O.stage(id)?.name || id;
  const stepOf = (p) => (p.block === "needs_facts" || p.status === "review" ? "write"
    : { research: "research", choose: "choose", execute: "start" }[p.status] || "result");
  const shortName = (text) => String(text || "").split(/[，,。；;]/)[0].slice(0, 30);
  const day = (text) => esc(String(text || "").replace("T", " ").slice(5, 16));
  const latest = (p) => p.revisions[p.revisions.length - 1] || null;
  const metricOf = (id) => (state.meta?.metrics || {})[id];
  const exampleButton = (name, label = "填入示例") => (demo() ? "" : `<button type="button" class="link" data-launch-example="${name}">${label}</button>`);

  /* ---------- 启动：岗位、测试方式和任务列表 ---------- */
  function boot() {
    if (!state.booting) state.booting = (async () => {
      const [meta, list] = await Promise.all([O.api("/api/launch/roles"), O.api("/api/launch/projects")]);
      state.meta = meta;
      state.projects = list.projects || [];
      state.demo = demo() ? { preset: meta.demo_preset, experiment: meta.demo_experiment, observation: meta.demo_observation } : {};
    })().catch((error) => { state.booting = null; throw error; });
    return state.booting;
  }
  const remembered = () => { try { return localStorage.getItem(TASK_KEY) || ""; } catch { return ""; } };
  const remember = (id) => { try { localStorage.setItem(TASK_KEY, id); } catch { /* storage is optional */ } };
  // 流程条上的小圆点指着一条任务：那条任务已经不在了（删掉了、换了数据、演示刷新了），圆点就撤掉
  const clearStaleMark = () => {
    const id = remembered();
    if (!id || state.projects.some((row) => row.id === id)) return;
    O.markStage(null);
    try { localStorage.removeItem(TASK_KEY); } catch { /* storage is optional */ }
  };
  O.on("navigate", () => { if (O.state.task) boot().then(clearStaleMark).catch(() => {}); });

  /* ---------- 路由：#/launch 没写打开哪个任务时接着上次的，没有就新建；?project= 打开指定的；?new=1 新建；?step= 回看走过的某一步 ---------- */
  async function route(params) {
    try { await boot(); } catch (error) { failPage(error); return; }
    // 线上演示：这一页里刚走过的任务还在，就回到它；没有才用示例新建
    if (demo() && !state.current) {
      const existing = state.projects.find((row) => row.id === remembered()) || state.projects[0];
      if (!existing) return renderForm({ ...(state.demo.preset || EXAMPLE) });
      await accept(existing);
      return renderTask(params.get("step"));
    }
    if (params.get("new")) return renderForm(state.pending || {});
    const wanted = params.get("project");
    if (!state.current || (wanted && wanted !== state.current.id)) {
      const project = wanted
        ? state.projects.find((row) => row.id === wanted) || await O.api(`/api/launch/projects/${encodeURIComponent(wanted)}`).catch(() => null)
        : state.projects.find((row) => row.id === remembered()) || state.projects[0];
      if (!project) return renderForm(state.pending || {});
      await accept(project);
    }
    return renderTask(params.get("step"));
  }
  // 打开工作台先落在哪：有上新任务停在半路（且是最近两周动过的），就回到它
  const entry = async () => {
    const id = remembered();
    if (!id) return null;
    try { await boot(); } catch { return null; }
    const project = state.projects.find((row) => row.id === id);
    const age = project ? Date.now() - Date.parse(project.updated_at) : Infinity;
    if (!project || project.status === "done" || !(age < RECENT_DAYS * 86400000)) return null;
    return { id: "launch" };
  };

  function failPage(error) {
    $("#track").hidden = true;
    $("#stage").dataset.stage = "launch";
    $("#stage").innerHTML = `<header class="stage-head"><p class="eyebrow">上新任务</p><h1 tabindex="-1">上新任务</h1></header>
      <section class="cap"><div class="cap-body">${O.ui.fail(error, '<button type="button" class="ghost" onclick="location.reload()">重新加载</button>')}</div></section>
      <details class="advanced" id="advanced"><summary>高级</summary><div class="advanced-body" id="advanced-body"></div></details>`;
    O.debug.clear();
    O.addReferences();
    O.report(error);
  }

  async function accept(project) {
    state.current = project;
    remember(project.id);
    const index = state.projects.findIndex((row) => row.id === project.id);
    if (index >= 0) state.projects[index] = project; else state.projects.unshift(project);
    // 买家原话、知乎原文都在这次调研的记录里：先取来，页面上的「原话」按钮才点得开
    if (project.run_id && O.run.current?.run_id !== project.run_id) await O.run.open(project.run_id).catch(() => {});
  }
  // 往前走一步：带着版本号提交。别人（或另一个窗口）改过这个任务时，服务端会拒绝，页面说人话
  async function act(action, body, status) {
    if (state.busy || !state.current) return;
    state.busy = true;
    const button = O.result.host().querySelector('[data-act="primary"]');
    if (button) button.disabled = true;
    if (status) status.textContent = "正在保存…";
    try { await accept(await O.api(`/api/launch/projects/${encodeURIComponent(state.current.id)}/${action}`, { body: { version: state.current.version, ...body } })); state.sub = null; renderTask(); }
    catch (error) { O.report(error); if (status?.isConnected) status.textContent = O.say(error); else O.toast(O.say(error)); }
    finally { state.busy = false; if (button) button.disabled = false; }
  }

  /* ---------- 页面骨架：和别的步骤页同一个样子（页头、结果区、高级区），外加顶上的任务轨道 ---------- */
  function shell({ eyebrow, step, title, decision, gain }) {
    O.result.hide();
    O.debug.clear();
    const stage = $("#stage");
    stage.dataset.stage = "launch";
    stage.innerHTML = `<header class="stage-head">
        <p class="eyebrow">${eyebrow}</p>
        <h1 tabindex="-1">${esc(title || stageName(step.stage))}</h1>
        <p class="decision">这一步要定：<span>${esc(decision)}</span></p>
        <p class="gain">做完能拿到：<span>${esc(gain)}</span></p>
      </header>
      <section class="cap"><div class="cap-body" id="cap-body"></div><div class="cap-live" id="cap-live" hidden></div></section>
      <section class="result" id="result" hidden></section>
      <details class="advanced" id="advanced" hidden><summary>高级</summary><div class="advanced-body" id="advanced-body"></div></details>`;
    O.live.host = $("#cap-live");
    O.addReferences();
    O.renderFlow(step.stage);
    document.title = `${title || stageName(step.stage)} · Ocean go`;
    $("#stage h1").focus({ preventScroll: true });
    window.scrollTo({ top: 0 });
  }
  const kicker = (step) => `上新任务 · ${esc(step.name)} · 第 ${STEPS.indexOf(step) + 1} 步，共 ${STEPS.length} 步`;

  function renderTrack() {
    const p = state.current;
    const now = stepOf(p);
    const index = STEPS.findIndex((row) => row.id === now);
    const track = $("#track");
    track.hidden = false;
    track.innerHTML = `<div><span class="name">${esc(shortName(p.product_text))}</span><span class="where">${esc(p.market_name)}站 · 上新任务${p.demo ? " · 示例任务" : ""}</span>
      <ol class="track-steps">${STEPS.map((step, i) => `<li class="${i < index ? "done" : i === index ? "now" : ""}">${i <= index
        ? `<button type="button" data-step="${step.id}" ${i === index ? 'aria-current="step"' : ""} title="${i === index ? "正在这一步" : "回看这一步的结果"}">${esc(step.name)}</button>`
        : `<span>${esc(step.name)}</span>`}</li>`).join("")}</ol>
      <span class="actions"><button type="button" class="ghost" data-tasks>我的上新任务${state.projects.length > 1 ? ` · ${state.projects.length}` : ""}</button></span></div>`;
    track.querySelectorAll("[data-step]").forEach((button) => button.addEventListener("click", () => {
      const step = button.dataset.step;
      O.go("launch", step === now ? { project: p.id } : { project: p.id, step });
    }));
    track.querySelector("[data-tasks]").addEventListener("click", openTasks);
    O.markStage(STEPS[index].stage, `上新任务停在这一步：${STEPS[index].name}`);
  }

  // 我的上新任务：抽屉里一个列表，点一条就打开
  function openTasks() {
    const rows = state.projects;
    O.drawer.open("我的上新任务", rows.length
      ? `<ol class="history">${rows.map((row) => `<li><button type="button" class="run-row" data-open="${esc(row.id)}">
          <b>${esc(shortName(row.product_text))}</b><span>${esc(row.market_name)}站 · ${esc(stageName(STEPS.find((item) => item.id === stepOf(row)).stage))} · ${esc(STEPS.find((item) => item.id === stepOf(row)).name)}${row.demo ? " · 示例任务" : ""}</span>
          <small class="muted">${day(row.updated_at)}${row.status === "done" ? " · 已做完" : ""}</small></button></li>`).join("")}</ol>`
      : O.ui.empty("还没有别的任务。", "这个页面上的任务就是全部。"));
    for (const node of document.querySelectorAll("#drawer-body [data-open]")) {
      node.addEventListener("click", () => { O.drawer.close(); O.go("launch", { project: node.dataset.open }); });
    }
  }

  /* ---------- 画现在这一个决定点 ---------- */
  function renderTask(step) {
    const p = state.current;
    if (!p) return route(new URLSearchParams());
    const now = stepOf(p);
    const back = STEPS.some((row) => row.id === step) && step !== now ? step : null;  // 回看走过的某一步
    const at = STEPS.find((row) => row.id === (back || now));
    const point = POINT[p.status](p);
    const main = STEPS.find((row) => row.id === now);
    if (back) {
      shell({ eyebrow: `上新任务 · 回看：${esc(at.name)}（现在停在「${esc(main.name)}」）`, step: at, decision: at.decide, gain: "这一步当时的结果" });
      renderTrack();
      BACK[back](p);
    } else {
      state.sub = state.sub && state.sub.step === now ? state.sub : null;
      const view = state.sub ? state.sub.view : point;
      shell({ eyebrow: kicker(at), step: at, decision: view.decision, gain: view.gain });
      renderTrack();
      view.draw(p);
      if (state.sub) O.result.host().insertAdjacentHTML("beforeend", '<section class="next"><div class="next-list"><button type="button" class="next-item" data-sub-back><b>不改了，回到这一步</b></button></div></section>');
      O.result.host().querySelector("[data-sub-back]")?.addEventListener("click", () => { state.sub = null; renderTask(); });
    }
    advanced(p);
  }
  // 每个决定点：要定什么、做完拿到什么、怎么画
  const POINT = {
    research: (p) => (p.block === "needs_evidence"
      ? { decision: "买家证据不够，怎么办", gain: "缺了什么、换个说法还是换方向", draw: evidenceCard }
      : { decision: "当地买家最在意什么", gain: "几个有买家原话支撑的候选卖点", draw: p.buyer ? findingsCard : startCard }),
    choose: (p) => (p.block === "needs_facts"
      ? { decision: "这个卖点要靠哪些商品事实来写", gain: "一条重新生成的测试要点", draw: factsCard }
      : { decision: "先测哪个卖点", gain: "一条照着这个卖点写的测试要点", draw: chooseCard }),
    review: (p) => ({ decision: { needs_baseline: "现在在售的第一条要点是什么", same_baseline: "两版要点一样，换哪个卖点", risky_baseline: "原版要点里哪些说法要先改掉" }[p.block] || "这条测试要点能不能拿去测",
      gain: "一版核对过、批准了可以去测的要点", draw: { needs_baseline: baselineCard, same_baseline: sameCard, risky_baseline: (x) => baselineCard(x, "risky") }[p.block] || approveCard }),
    execute: () => ({ decision: "怎么测、看什么指标", gain: "一份登记好的测试计划，等数据回来", draw: startCard }),
    observe: (p) => (awaiting(p)
      ? { decision: "采用测试版，还是保留原版", gain: "一个记下来的运营决定", draw: decideCard }
      : { decision: "两版的数据各是多少", gain: "数据读出来的结论：支持、反向，还是证据不够", draw: observeCard }),
    done: () => ({ decision: "这一轮之后做什么", gain: "一份留底的复盘，和下一轮从哪个卖点开始", draw: doneCard }),
  };
  // 回看走过的步骤：只看结果，不改
  const BACK = { research: findingsCard, choose: chooseCard, write: approvedCard, start: startCard };
  const awaiting = (p) => { const last = p.observations[p.observations.length - 1]; return !!last && !p.decisions.some((row) => row.observation === last.id); };

  // 主按钮旁边的一行状态：「正在保存」「没存上，因为…」
  function statusLine() {
    const host = O.result.host();
    let node = host.querySelector(".result-actions [role=status]");
    if (!node) { host.querySelector(".result-actions")?.insertAdjacentHTML("beforeend", '<span role="status" class="small"></span>'); node = host.querySelector(".result-actions [role=status]"); }
    return node || { textContent: "", isConnected: true };
  }
  // 画结论的固定样子：页头留在屏幕上，不滚到结果
  const show = (spec) => O.result.show(spec, { scroll: false });

  /* ---------- 第 1 步：调研买家 ---------- */
  const brief = (p) => `<dl class="kv"><dt>要决定</dt><dd>${esc(p.question)}</dd><dt>商品</dt><dd>${esc(p.product_text)}</dd>
    <dt>商品事实</dt><dd>${p.product_facts ? esc(p.product_facts).replace(/\n/g, "；") : '<span class="muted">还没填，之后可以补</span>'}</dd>
    <dt>在售的第一条要点</dt><dd>${p.current_lead ? esc(p.current_lead) : '<span class="muted">还没填</span>'}</dd></dl>`;

  function startCard(p) {
    show({
      title: "先听当地买家怎么说",
      verdict: `<p>会读${esc(p.market_name)}站同类商品的评论，看买家最常提什么；再翻一遍知乎上做过这个站点的人的提醒。通常要一两分钟。</p>`,
      primary: { label: "开始调研", onClick: () => research() },
      sections: [{ title: "这个任务定了什么", fold: true, html: brief(p) }],
    });
  }

  function evidenceCard(p) {
    const b = p.buyer || {};
    show({
      title: "买家证据还不够，先别急着定卖点",
      verdict: `<p>${esc(b.next || "当地同类评论不够，提不出能测的卖点。")}</p>`,
      primary: { label: "再调研一次", onClick: () => research() },
      sections: [
        { title: "缺了什么", html: (b.gaps || []).length ? `<ul class="plain">${b.gaps.map((gap) => `<li>${esc(gap)}</li>`).join("")}</ul>` : '<p class="muted">没有写明缺什么。</p>' },
        zhihuSection(p),
        { title: "这次读到了什么", fold: true, html: findingsHtml(p) },
      ],
      next: [{ label: "换个说法，新建一个任务", hint: "把商品或问题写得更具体，证据会更准", onClick: () => renderForm({ product_text: p.product_text, market: p.market, category: p.category, question: p.question, product_facts: p.product_facts, current_lead: p.current_lead }) }],
    });
  }

  const findingsHtml = (p) => {
    const b = p.buyer;
    if (!b) return '<p class="muted">还没有调研结果。</p>';
    return `<p>${esc(b.scope || "")} · ${esc(b.source || "")} · ${num(b.scope_rows)} 条同类评论</p>
      <ul class="plain">${(b.candidates || []).map((row) => `<li><b>${esc(row.label)}</b>${row.recommended ? ' <span class="tag">建议先测</span>' : ""}
        <span class="small muted">${num(row.mentions)} / ${num(b.scope_rows)} 条同类评论提到${row.comparison ? ` · 和国内比：${esc(row.comparison.label)}（当地 ${pct(row.comparison.target)}，国内 ${pct(row.comparison.domestic)}）` : ""}</span>
        ${row.quote ? `<q lang="${esc(LANG[p.market] || "")}">${esc(row.quote)}</q>` : ""}
        <span class="small muted">${row.question ? `还要核实：${esc(row.question)}` : ""}${row.action ? ` ${esc(row.action)}` : ""}</span>
        ${row.evidence_id ? `<button type="button" class="src" data-cite="${esc(row.evidence_id)}">买家原话</button>` : ""}</li>`).join("") || "<li>没有提出候选卖点。</li>"}</ul>
      ${(b.gaps || []).length ? `<p class="small muted"><b>证据缺口</b> · ${b.gaps.map(esc).join("；")}</p>` : ""}`;
  };
  function findingsCard(p) {
    const b = p.buyer || {};
    show({ title: esc(b.title || "这次读到了什么"), verdict: `<p>${num(b.scope_rows)} 条同类评论${b.experiment ? `。${esc(b.experiment)}` : ""}</p>`,
      sections: [{ html: findingsHtml(p) }, zhihuSection(p)],
      next: [{ label: "回到当前这一步", onClick: () => O.go("launch", { project: p.id }) }] });
  }

  // 做过的人怎么说：每条提醒都能点回知乎原文
  function zhihuSection(p) {
    const z = p.zhihu;
    if (!z) return null;
    const tips = (z.tips || []).map((tip) => `<li>${esc(tip.text)} ${(tip.sources || []).map((source) => source.url ? O.link(source.url, "知乎原文") : `<button type="button" class="src" data-cite="${esc(source.id)}">知乎原文</button>`).join(" ")}</li>`).join("");
    return { title: "做过的人怎么说", note: `${num((z.tips || []).length)} 条提醒，来自知乎`, fold: true,
      html: `${tips ? `<ul class="plain">${tips}</ul>` : `<p class="muted">${esc(z.summary || "这次没有找到能引用的知乎回答。")}</p>`}
        ${(z.gaps || []).length ? `<p class="small muted">知乎上没讲到：${z.gaps.map(esc).join("、")}。这些要另找来源。</p>` : ""}
        <p class="small muted">经验来自国内卖家，适不适合你的商品，要你自己判断。</p>` };
  }

  /* ---------- 第 2 步：选卖点 ---------- */
  function chooseCard(p) {
    const b = p.buyer || {};
    const can = ["choose", "review"].includes(p.status);  // 写要点之前都还能换
    const chosen = p.hypothesis?.aspect || b.aspect;
    const choices = (b.candidates || []).map((row) => `<label class="choice${row.recommended ? " rec" : ""}">${can ? `<input type="radio" name="launch-aspect" value="${esc(row.aspect)}" ${row.aspect === chosen ? "checked" : ""}>` : ""}
        <div><b>${esc(row.label)}</b>${row.recommended ? ' <span class="tag">建议先测</span>' : ""}
          <small>${num(row.mentions)} / ${num(b.scope_rows)} 条同类评论提到${row.comparison ? ` · 和国内比：${esc(row.comparison.label)}（当地 ${pct(row.comparison.target)}，国内 ${pct(row.comparison.domestic)}）` : ""}</small>
          ${row.quote ? `<q lang="${esc(LANG[p.market] || "")}">${esc(O.clip(row.quote, 90))}</q>` : ""}</div>
        ${row.evidence_id ? `<button type="button" class="src" data-cite="${esc(row.evidence_id)}">买家原话</button>` : ""}</label>`).join("");
    show({
      kicker: `${num(b.scope_rows)} 条同类评论${b.source ? ` · ${esc(O.source(b.source))}` : ""}`,
      title: p.hypothesis ? `你选了「${esc(p.hypothesis.label)}」` : esc(b.title || "从这几个卖点里选一个去测"),
      verdict: `<div class="decide choices">${choices}</div>${p.hypothesis ? `<p>${p.hypothesis.recommended ? "和建议一致。" : "和建议不同，已按你选的记下。"}</p>` : can ? '<p>点一个。拿不准就用标了「建议先测」的那个。</p>' : ""}`,
      primary: can ? { label: p.status === "review" ? "换这个卖点，生成新一版" : "就测这个卖点", onClick: () => {
        const picked = O.result.host().querySelector('input[name="launch-aspect"]:checked');
        if (!picked) { statusLine().textContent = "先选一个卖点。"; return; }
        act("choose", { aspect: picked.value }, statusLine());
      } } : null,
      sections: [zhihuSection(p), { title: "每个卖点的依据和还要核实的事", fold: true, html: findingsHtml(p) }],
      next: p.status === "choose" ? [] : [{ label: "回到当前这一步", onClick: () => O.go("launch", { project: p.id }) }],
    });
  }

  /* ---------- 第 3 步：准备测试要点 ---------- */
  const factsForm = (p) => `<form class="decide" id="launch-facts"><label class="field">已确认的商品事实<span class="help">一行一条。测试要点里关于商品的说法只用这里写的</span>
      <textarea name="product_facts" rows="4" maxlength="2000" placeholder="商品名称：…&#10;容量：…&#10;质地：…" ${demo() ? "readonly" : ""}>${esc(p.product_facts)}</textarea></label>
      <div class="form-actions">${exampleButton("facts")}</div></form>`;
  function factsCard(p) {
    show({
      kicker: `选的卖点：${esc(p.hypothesis?.label || "")}`, title: "还缺商品事实，写不了测试要点",
      verdict: `<p>${esc((p.listing_notes || [])[0] || "缺能支撑这个卖点的商品事实。")}</p>${demo() ? '<p class="small muted">线上演示的任务已经带了示例事实。</p>' : factsForm(p)}`,
      primary: demo() ? null : { label: "保存，重新写测试要点", onClick: () => act("facts", { product_facts: $("#launch-facts").product_facts.value }, statusLine()) },
      sections: [{ title: "为什么不替你编", fold: true, html: `<p>选的是「${esc(p.hypothesis?.label || "")}」。质地、外观、容量、价格这些关于商品的话，没有你给的事实就不写进测试要点。</p>${findingsHtml(p)}` }],
      next: [{ label: "换个卖点", onClick: () => O.go("launch", { project: p.id, step: "choose" }) }],
    });
    wireExamples(p);
  }

  // 改前、改后：外文在上，下面写这句用了哪些商品事实
  function diffHtml(p, rev, { before = true } = {}) {
    const lang = esc(rev.language || LANG[p.market] || "");
    const baseline = rev.diagnosis ? rev.baseline : p.current_lead;
    return `<div class="diff">${before ? `<div><span class="d-label">改前 · 原版第一条要点</span>${baseline ? `<p lang="${lang}" class="foreign">${esc(baseline)}</p>` : '<p class="muted">还没填原版</p>'}</div>` : ""}
      <div class="variant"><span class="d-label">改后 · 测试版第一条要点</span><p lang="${lang}" class="foreign">${esc(rev.lead)}</p><div class="gloss-slot"></div>
        ${(rev.lead_facts || []).length ? `<p class="zh small">这句用到的商品事实：${rev.lead_facts.map((fact) => esc(fact.text)).join("；")}</p>` : ""}</div></div>`;
  }
  // 读不懂这门语言的人，也要知道自己批准的是什么：接上了 AI 写稿，就给测试要点补一行中文意思
  function gloss(node, text) {
    if (!node || !text || !O.ready("llm")) return;
    if (glosses.has(text)) { if (glosses.get(text)) node.innerHTML = `<p class="zh small">中文意思：${esc(glosses.get(text))}</p>`; return; }
    O.api("/api/gloss/quotes", { body: { texts: [text], language: "外文" } }).then((reply) => {
      const zh = reply.glosses?.[1]?.ok ? reply.glosses[1].zh : "";
      glosses.set(text, zh);
      if (zh && node.isConnected) node.innerHTML = `<p class="zh small">中文意思：${esc(zh)}</p>`;
    }).catch(() => glosses.set(text, ""));
  }

  const baselineForm = (p, lang) => `<form class="decide" id="launch-baseline"><label class="field">现在在售的第一条商品要点<span class="help">贴在售文案或上新原稿里的完整一句，作为改前对照</span>
      <textarea name="current_lead" rows="2" maxlength="500" lang="${esc(lang)}" placeholder="${esc(BASELINE_EXAMPLES[p.market] || "")}"></textarea></label>
      <div class="form-actions">${exampleButton("baseline")}</div></form>`;
  function baselineCard(p, kind = "needs") {
    const rev = latest(p);
    const risk = p.baseline_check || {};
    const risks = [...(risk.remove || []), ...(risk.current_lead_risks || [])];
    const copy = {
      needs: { title: "测试要点写好了，贴上原版才能比", button: "保存，去核对两版",
        body: `${rev ? diffHtml(p, rev, { before: false }) : ""}<p>把现在商品页的第一条要点贴在下面。两版只改这一条，测出来的差别才说得清是哪句话带来的。</p>` },
      again: { title: "改一下原版的第一条要点", button: "保存，去核对两版",
        body: `${rev ? diffHtml(p, rev) : ""}<p>原版要点如果贴错了，改成现在在售的那一句。</p>` },
      risky: { title: "原版要点里有要先改掉的说法", button: "保存修订后的原版",
        body: `<p>原版里这些说法有风险。两版都要先去掉，否则测出来的差别分不清是哪句话带来的。</p>
          <ul class="plain">${[...new Map(risks.map((row) => [row.text, row])).values()].map((row) => `<li>「${esc(row.text)}」<span class="small muted">${esc(String(row.why || "").split("：")[0])}</span></li>`).join("")}</ul><p class="small muted">${esc(risk.note || "")}</p>` },
    }[kind];
    show({
      kicker: rev ? `${esc(rev.id)} · ${esc(rev.change)}` : "", title: copy.title,
      verdict: `${copy.body}${baselineForm(p, LANG[p.market])}`,
      primary: { label: copy.button, onClick: () => {
        const value = $("#launch-baseline").current_lead.value.trim();
        if (!value) { statusLine().textContent = "先贴上原版的第一条要点。"; $("#launch-baseline").current_lead.focus(); return; }
        act("baseline", { current_lead: value }, statusLine());
      } },
    });
    wireExamples(p);
  }
  // 两版要点相同：换个卖点（在审核之前都还能换）
  function sameCard(p) {
    show({
      title: "两版要点没有区别，测不出差别",
      verdict: `<p>原版和测试版的第一条要点是同一句。换一个卖点重新写，或者看看原版要点是不是贴错了。</p>${diffHtml(p, latest(p))}`,
      primary: { label: "换一个卖点", onClick: () => O.go("launch", { project: p.id, step: "choose" }) },
      sections: [{ title: "每个卖点的依据", fold: true, html: findingsHtml(p) }, zhihuSection(p)],
      next: [{ label: "原版要点填错了，改一下", onClick: () => { state.sub = { step: "write", view: { decision: "现在在售的第一条要点到底是什么", gain: "一版能和原版对比的测试要点", draw: (x) => baselineCard(x, "again") } }; renderTask(); } }],
    });
  }

  // 上新任务交出去的东西：这个任务定下的卖点，带着去写一份完整的商品页稿
  const toListing = (p, rev) => () => {
    O.handoff.offer({ kind: "selling_point", label: rev.label, from: "launch", payload: { market: p.market, market_name: p.market_name, category: p.category,
      category_name: O.categoryName(p.category), product_text: p.product_text, product_facts: p.product_facts } });
    O.go("listing", { accept: "selling_point" });
  };

  function approveCard(p) {
    const rev = latest(p);
    const diagnosis = rev?.diagnosis || {};
    const items = (rev?.preflight?.items || []).map((item) => `<li class="${esc(item.status)}"><b>${esc(item.title)}</b> ${esc(item.detail)}</li>`).join("");
    const buyer = diagnosis.buyer || {};
    show({
      kicker: rev ? `${esc(rev.id)} · ${esc(rev.change)}` : "",
      title: "这版测试要点，批不批",
      verdict: `${rev ? diffHtml(p, rev) : ""}${diagnosis.reason ? `<p><b>为什么这样改</b> · ${esc(diagnosis.reason)}</p>` : ""}
        <form class="decide" id="launch-approve"><div class="row">
          <label class="field">审核人<input name="reviewer" maxlength="40" required placeholder="你的名字" ${demo() ? 'value="小林" readonly' : ""}></label>
          <label class="field">意见<span class="help">选填</span><input name="note" maxlength="500" placeholder="比如：已核对首条要点和商品事实" ${demo() ? "readonly" : ""}></label>
        </div><div class="form-actions">${exampleButton("approve")}</div></form>`,
      primary: { label: `批准，去登记测试`, onClick: () => {
        const form = $("#launch-approve");
        if (!form.reportValidity()) return;
        act("approve", { revision: rev.id, reviewer: form.reviewer.value, note: form.note.value, approved: true }, statusLine());
      } },
      actions: [{ label: "退回，重新选卖点", onClick: () => {
        const form = $("#launch-approve");
        if (!form.reviewer.value.trim()) { statusLine().textContent = "退回也要写上审核人。"; form.reviewer.focus(); return; }
        act("approve", { revision: rev.id, reviewer: form.reviewer.value, note: form.note.value, approved: false }, statusLine());
      } }],
      sections: [
        { title: "发布前检查", note: esc(rev?.preflight?.headline || ""), fold: true, html: `<ul class="checks">${items}</ul><ul class="plain small">${[...(rev?.checks || []), ...(rev?.assets || [])].map((row) => `<li>${esc(row)}</li>`).join("")}</ul>` },
        zhihuSection(p),
        { title: "买家原话和还要核实的事", fold: true, html: `${buyer.quote ? `<blockquote lang="${esc(rev.language || LANG[p.market])}">${esc(buyer.quote)}</blockquote>` : ""}${buyer.source ? `<p class="small muted">${esc(buyer.source)}${buyer.evidence_id ? ' <button type="button" class="src" data-cite="' + esc(buyer.evidence_id) + '">看原话</button>' : ""}</p>` : ""}${findingsHtml(p)}` },
      ],
      next: [
        { label: "改商品事实（会生成新一版）", onClick: () => { state.sub = { step: "write", view: { decision: "这个卖点要靠哪些商品事实来写", gain: "一条重新生成的测试要点", draw: factsCard } }; renderTask(); } },
        { label: "换个卖点", onClick: () => O.go("launch", { project: p.id, step: "choose" }) },
        { label: "带着这个卖点去写完整的商品页稿", onClick: toListing(p, rev) },
      ],
    });
    wireExamples(p);
    gloss(O.result.host().querySelector(".diff .gloss-slot"), rev?.lead);
  }
  // 回看：批准过的那一版
  function approvedCard(p) {
    const rev = latest(p);
    const approval = p.approvals.filter((row) => row.revision === rev?.id).at(-1);
    const items = (rev?.preflight?.items || []).map((item) => `<li class="${esc(item.status)}"><b>${esc(item.title)}</b> ${esc(item.detail)}</li>`).join("");
    show({
      kicker: rev ? `${esc(rev.id)} · ${esc(rev.change)}` : "", title: approval ? `${approval.approved ? "已批准" : "已退回"} · ${esc(approval.reviewer)} · ${day(approval.at)}` : "测试要点",
      verdict: rev ? diffHtml(p, rev) : '<p class="muted">还没有生成测试要点。</p>',
      sections: [{ title: "发布前检查", note: esc(rev?.preflight?.headline || ""), fold: true, html: `<ul class="checks">${items}</ul><ul class="plain small">${[...(rev?.checks || []), ...(rev?.assets || [])].map((row) => `<li>${esc(row)}</li>`).join("")}</ul>` },
        ...(p.revisions.length > 1 ? [{ title: "历史版本", fold: true, html: `<ul class="plain small">${p.revisions.slice(0, -1).reverse().map((row) => `<li>${esc(row.id)} · ${esc(row.label)} · 已过期</li>`).join("")}</ul>` }] : [])],
      next: [{ label: "回到当前这一步", onClick: () => O.go("launch", { project: p.id }) }],
    });
    gloss(O.result.host().querySelector(".diff .gloss-slot"), rev?.lead);
  }

  /* ---------- 第 4 步：登记测试 ---------- */
  const planHtml = (p) => {
    const exp = p.experiment || {};
    const metric = metricOf(exp.metric_id);
    return `<div class="diff">${[["control", "原版"], ["variant", "测试版"]].map(([id, label]) => `<div class="${id}"><span class="d-label">${label}第一条要点</span><p lang="${esc(LANG[p.market] || "")}" class="foreign">${esc(String(exp[id] || "").replace(/^(原版|测试版)：/, ""))}</p></div>`).join("")}</div>
      <dl class="kv sub-head"><dt>测试方式</dt><dd>${esc((state.meta?.methods || {})[exp.method] || exp.method || "")}${exp.asin ? ` · 商品编号 ${esc(exp.asin)}` : ""}</dd>
      <dt>主指标</dt><dd>${esc(metric?.label || "加购率")}</dd>
      <dt>门槛</dt><dd>每版至少 ${num(exp.min_visits)} ${metric ? `个${esc(metric.sample_label)}` : "次访问"}，差别至少 ${metricNumber.format(exp.threshold_delta ?? exp.threshold_pp)} ${esc(metric?.unit || "个百分点")}</dd>
      ${exp.window ? `<dt>周期</dt><dd>${esc(exp.window)}</dd>` : ""}</dl>`;
  };
  const metricChoice = (method, selected) => {
    const choices = ((state.meta?.method_metrics || {})[method] || []).map((id) => [id, metricOf(id).label]);
    return choices.length ? `<label class="field">主指标<select name="metric_id" ${demo() ? "disabled" : ""}>${O.options(choices, selected)}</select></label>` : "";
  };
  const metricSettings = (exp, method, selected) => {
    const metric = metricOf(selected);
    const threshold = (exp.metric_id === selected && exp.threshold_delta) || metric?.threshold_delta || exp.threshold_pp;
    const guidance = method === "sequential"
      ? "记下改动前后各自的统计周期，并注明期间的改价、促销、库存和广告变化。"
      : "先在 Seller Central 确认商品可以做实验，再建两版随机分流的实验。";
    return `<div class="row">
        <label class="field">每版至少多少${esc(metric?.sample_label || "次访问")}<input name="min_visits" type="number" min="1" max="1000000" required value="${esc(exp.min_visits ?? 100)}" ${demo() ? "readonly" : ""}></label>
        <label class="field">差多少才算真的有差别<span class="help">${esc(metric?.unit || "个百分点")}</span><input name="threshold" type="number" min="0" ${metric?.max_value ? `max="${esc(metric.max_value)}"` : ""} step="any" required value="${esc(threshold)}" ${demo() ? "readonly" : ""}></label></div>
      <p class="small muted">${guidance} 开始之前先定好主指标和门槛，免得看到数据以后再改标准。</p>`;
  };
  function startCard(p, { readonly = false } = {}) {
    const exp = p.experiment || {};
    const approval = p.approvals.filter((row) => row.revision === exp.revision).at(-1);
    const methods = state.meta?.methods || {};
    if (readonly || p.status !== "execute") {
      show({ title: "登记过的测试计划",
        verdict: `${approval ? `<p class="small muted">已批准 · ${esc(approval.reviewer)} · ${day(approval.at)}</p>` : ""}${planHtml(p)}`,
        next: [{ label: "回到当前这一步", onClick: () => O.go("launch", { project: p.id }) }] });
      return;
    }
    const initial = demo() ? state.demo.experiment || exp : exp;
    const method = initial.method || "amazon_mye";
    const selected = initial.metric_id || (state.meta?.method_metrics || {})[method]?.[0];
    show({
      title: "要点批准了，定一下怎么测",
      verdict: `${approval ? `<p class="small muted">已批准 · ${esc(approval.reviewer)} · ${day(approval.at)}</p>` : ""}<div data-plan>${planHtml({ ...p, experiment: { ...exp, method, metric_id: selected } })}</div>
        <form class="decide" id="launch-start"><div class="row">
          <label class="field">测试方式<select name="method" ${demo() ? "disabled" : ""}>${O.options(Object.entries(methods), method)}</select></label>
          <label class="field">商品编号（ASIN）<span class="help">选填</span><input name="asin" maxlength="20" value="${esc(initial.asin || "")}" ${demo() ? "readonly" : ""}></label></div>
          <div data-metric-choice>${metricChoice(method, selected)}</div>
          <div data-metric-settings>${metricSettings(initial, method, selected)}</div>
          <div class="form-actions">${exampleButton("start")}</div></form>`,
      primary: { label: "登记，开始测试", onClick: () => {
        const form = $("#launch-start");
        if (!form.reportValidity()) return;
        const threshold = Number(form.threshold.value);
        if (!(threshold > 0)) { statusLine().textContent = "差多少才算有差别，要填一个大于 0 的数。"; return; }
        const metric = form.elements.metric_id?.value;
        act("experiment", { asin: form.asin.value || "", method: form.elements.method.value, min_visits: Number(form.min_visits.value),
          ...(metric ? { metric_id: metric, threshold_delta: threshold } : { threshold_pp: threshold }) }, statusLine());
      } },
      sections: [{ title: "这两项怎么定", fold: true, html: `<p>${esc(methods.amazon_mye || "")}：平台把流量随机分给两版，结论最可靠；每版样本、差别门槛按平台建议填。</p>
        <p>${esc(methods.sequential || "")}：没法做实验时用。只能看方向，流量构成和同期活动都可能影响结果。</p>` }],
    });
    wireExamples(p);
    $("#launch-start").addEventListener("change", (event) => {
      const form = event.currentTarget;
      const next = form.elements.method.value;
      if (event.target.name === "method") O.result.host().querySelector("[data-metric-choice]").innerHTML = metricChoice(next, (state.meta?.method_metrics || {})[next]?.[0]);
      if (["method", "metric_id"].includes(event.target.name)) O.result.host().querySelector("[data-metric-settings]").innerHTML = metricSettings({ ...exp, min_visits: form.min_visits.value }, next, form.elements.metric_id?.value);
    });
  }

  /* ---------- 第 5 步：回填数据、做决定 ---------- */
  // 回填表单。ownSubmit：折在「再做一次」里时自带一个按钮；放在页面主位时，主按钮就是它的提交
  function observationForm(p, { ownSubmit = false } = {}) {
    const exp = p.experiment;
    const metric = metricOf(exp.metric_id);
    const preset = demo() ? state.demo.observation || {} : {};
    const readonly = demo() ? "readonly" : "";
    const native = !!metric;
    const sequential = exp.method === "sequential";
    const numberInput = (name, label, min, max) => `<label class="field">${esc(label)}<input name="${name}" type="number" min="${min}" ${max ? `max="${esc(max)}"` : ""} step="${name.endsWith("value") ? "any" : "1"}" required value="${esc(preset[name] ?? "")}" ${readonly}></label>`;
    const periodInput = (name, label, required = native) => `<label class="field">${label}<input name="${name}" maxlength="120" value="${esc(preset[name] ?? "")}" placeholder="例如 12 月 8 日至 21 日" ${required ? "required" : ""} ${readonly}></label>`;
    const arms = [["control", "原版"], ["variant", "测试版"]].map(([id, label]) => `<fieldset class="arm"><legend>${label}</legend>
      ${native ? `${numberInput(`${id}_sample`, `${metric.sample_label}数`, 1)}${numberInput(`${id}_value`, `${metric.label}（${metric.value_unit}）`, 0, metric.max_value)}`
        : `${numberInput(`${id}_visits`, "访问次数", 1)}${numberInput(`${id}_adds`, "加购的访问次数", 0)}`}
      ${native && sequential ? periodInput(`${id}_period`, "统计周期") : ""}</fieldset>`).join("");
    const platform = !sequential ? `<label class="field">平台实验结论<select name="platform_result" ${native ? "required" : ""} ${demo() ? "disabled" : ""}>
      ${O.options([["", "请选择"], ...Object.entries(state.meta?.platform_results || {})], preset.platform_result || "")}</select></label>` : "";
    const confounders = sequential ? `<fieldset class="arm"><legend class="small">观察期间发生的变化</legend>
      <span class="checks">${["改价", "促销", "断货", "广告预算变动"].map((name) => `<label class="check"><input type="checkbox" name="confounders" value="${name}" ${demo() ? "disabled" : ""}> ${name}</label>`).join("")}</span></fieldset>` : "";
    return `<form id="launch-observe" class="decide">${ownSubmit ? "" : "<p>把两版的数据填进来，读出结论。</p>"}<div class="arms">${arms}</div>
      <div class="row"><label class="field">数据来源<input name="source" maxlength="120" value="${esc(preset.source ?? metric?.source ?? "")}" ${native ? "required" : ""} ${readonly}></label>
      ${sequential && native ? "" : periodInput("period", "统计周期")}${platform}</div>${confounders}
      <label class="field">补充说明<span class="help">选填</span><input name="note" maxlength="1200" value="${esc(preset.note ?? "")}" ${readonly}></label>
      ${demo() ? "" : '<label class="check"><input type="checkbox" name="simulated"> 这是演示用的模拟数据</label>'}
      <div class="form-actions">${ownSubmit ? '<button type="submit" class="ghost">读结果</button>' : ""}${exampleButton("observe")}</div></form>`;
  }
  function readObservation(form) {
    const data = Object.fromEntries(new FormData(form));
    const body = { source: data.source, period: data.period, control_period: data.control_period, variant_period: data.variant_period,
      note: data.note, simulated: demo() || form.elements.simulated?.checked === true, platform_result: form.elements.platform_result?.value || "",
      confounders: [...form.querySelectorAll('[name="confounders"]:checked')].map((box) => box.value) };
    const fields = metricOf(state.current.experiment.metric_id) ? ["control_sample", "control_value", "variant_sample", "variant_value"] : ["control_visits", "control_adds", "variant_visits", "variant_adds"];
    for (const name of fields) body[name] = data[name] ? Number(data[name]) : null;
    return body;
  }
  function observeCard(p) {
    const exp = p.experiment;
    const last = p.observations[p.observations.length - 1];
    const decision = last && p.decisions.findLast((row) => row.observation === last.id);
    show({
      title: last ? "上一轮读完了，有新数据再填一次" : "测试跑起来了，有数据就填回来",
      verdict: `${planHtml(p)}${observationForm(p)}`,
      primary: { label: last ? "读新一轮的结果" : "读结果", onClick: () => {
        const form = $("#launch-observe");
        if (!form.reportValidity()) return;
        act("observations", readObservation(form), statusLine());
      } },
      sections: [
        ...(last ? [{ title: `上一次的结论 · ${esc(last.id)}`, html: assessmentHtml(last) + decisionHtml(decision) }] : []),
        ...(p.observations.length > 1 ? [{ title: "更早的回填", fold: true, html: p.observations.slice(0, -1).reverse().map((row) => assessmentHtml(row)).join("") }] : []),
        { title: "怎么读这些数", fold: true, html: `<p>${metricOf(exp.metric_id) ? "" : "加购率 = 发生加购的访问次数 ÷ 访问次数。"}两版都要过登记的样本量和差别门槛，才算有结论；模拟数据只用来看结论会怎么变。</p>` },
      ],
      // 上一次选的是「继续测试」：测试还在跑。数据还没更新、又想现在收尾的，回到刚才的结论换一个决定
      next: decision?.decision === "continue" ? [{ label: "数据还没更新，改上一次的决定", hint: "回到刚才的结论，重新选「采用测试版」或「保留原版」", onClick: () => {
        state.sub = { step: stepOf(p), view: { decision: "采用测试版，还是保留原版", gain: "一个记下来的运营决定", draw: decideCard } };
        renderTask();
      } }] : [],
    });
    wireExamples(p);
  }
  // 读出来的结论：两版各是多少、为什么这么判、建议怎么做
  function assessmentHtml(record) {
    const result = record.assessment || {};
    const metric = metricOf(result.metric_id);
    const metricValue = (value) => `${metricNumber.format(value)}${metric?.value_unit === "%" ? "%" : ` ${esc(metric?.value_unit || "")}`}`;
    const arms = [["control", "原版"], ["variant", "测试版"]].map(([id, label]) => `<div><dt>${label}${record[`${id}_period`] ? ` · ${esc(record[`${id}_period`])}` : ""}</dt>
      <dd>${metric ? metricValue(result[`${id}_value`]) : pct(result[`${id}_rate`])}</dd>
      <dd class="small muted">${metric ? `${num(record[`${id}_sample`])} ${esc(metric.sample_label)}` : `${num(record[`${id}_adds`])} / ${num(record[`${id}_visits`])} 次访问加购`}</dd></div>`).join("");
    const platformLabel = (state.meta?.platform_results || {})[record.platform_result];
    const platform = platformLabel && !(result.reasons || []).some((reason) => reason.includes(platformLabel)) ? platformLabel : "";
    const provenance = [record.revision, record.simulated && "模拟数据", record.source, record.period].filter(Boolean).map(esc).join(" · ");
    return `<div class="reading ${esc({ supported: "ok", reversed: "bad", insufficient: "warn" }[result.verdict] || "")}"><p class="small muted">${provenance}</p>
      <h3>${esc(result.headline || "")}</h3><dl class="result-grid">${arms}</dl>
      ${platform ? `<p class="small">平台结果 · ${esc(platform)}</p>` : ""}
      ${(record.confounders || []).length ? `<p class="small">期间发生了 ${esc(record.confounders.join("、"))}</p>` : ""}
      ${record.note ? `<p class="small">${esc(record.note)}</p>` : ""}
      <ul class="plain small">${(result.reasons || []).map((reason) => `<li>${esc(reason)}</li>`).join("")}</ul>
      <p><b>建议</b> ${esc(result.next || "")}</p></div>`;
  }
  const decisionHtml = (decision) => decision ? `<p class="reading-final"><b>你的决定：${esc(decision.label)}</b><span class="small muted"> · 系统判断：${esc(decision.system)}${decision.differs ? "（和系统判断不同，已记下）" : ""}${decision.note ? ` · ${esc(decision.note)}` : ""}</span></p>` : "";
  function decideCard(p) {
    const last = p.observations[p.observations.length - 1];
    const suggested = { supported: "adopt", reversed: "revert", insufficient: "continue" }[last.assessment.verdict];
    const decisions = state.meta?.decisions || {};
    const previous = p.decisions.at(-1);
    show({
      title: "数据读出来了，你来定",
      verdict: `${assessmentHtml(last)}
        <form class="decide" id="launch-decision"><div class="choices">
          ${Object.entries(decisions).map(([id, label]) => `<label class="choice${id === suggested ? " rec" : ""}"><input type="radio" name="decision" value="${esc(id)}" ${id === suggested ? "checked" : ""} required><div><b>${esc(label)}</b>${id === suggested ? ' <span class="tag">和数据的建议一致</span>' : ""}</div></label>`).join("")}</div>
          <label class="field">理由<span class="help">选填。和数据建议不一样时，写一句为什么</span><input name="note" maxlength="1200" value="${esc(previous?.note || "")}" ${demo() ? "readonly" : ""}></label>
          <div class="form-actions">${exampleButton("decision")}</div></form>`,
      primary: { label: "记下这个决定", onClick: () => {
        const form = $("#launch-decision");
        const picked = form.querySelector('input[name="decision"]:checked');
        if (!picked) { statusLine().textContent = "先选一个决定。"; return; }
        act("decision", { decision: picked.value, note: form.note.value || "" }, statusLine());
      } },
      sections: [{ title: "数据有更新，再填一次", fold: true, html: "", mount: (node) => {
        const body = node.querySelector(".more-body");
        body.innerHTML = planHtml(p) + observationForm(p, { ownSubmit: true });
        const status = document.createElement("span");
        status.className = "small";
        status.setAttribute("role", "status");
        body.append(status);
        wireExamples(p);
        body.querySelector("form").addEventListener("submit", (event) => { event.preventDefault(); if (event.currentTarget.reportValidity()) act("observations", readObservation(event.currentTarget), status); });
      } }],
    });
    wireExamples(p);
  }
  function doneCard(p) {
    const last = p.observations[p.observations.length - 1];
    const decision = p.decisions.findLast((row) => row.observation === last?.id) || p.decisions.at(-1);
    const adopted = decision?.decision === "adopt";
    show({
      title: adopted ? "这一轮定了：采用测试版" : decision?.decision === "revert" ? "这一轮定了：保留原版" : "这一轮结束了",
      verdict: `${decisionHtml(decision)}${last ? assessmentHtml(last) : ""}`,
      primary: { label: "用另一个卖点再来一轮", onClick: () => nextRound(p) },
      actions: [{ label: "起草一篇知乎分享", onClick: share }],
      sections: [{ title: "这一轮测的是什么", fold: true, html: planHtml(p) + (latest(p) ? diffHtml(p, { ...latest(p), baseline: p.revisions.find((row) => row.id === p.experiment?.revision)?.baseline || p.current_lead }) : "") }],
      next: [{ label: "新建一个任务", onClick: () => renderForm({}) }, { label: "带着这个卖点去写完整的商品页稿", onClick: toListing(p, latest(p) || { label: p.hypothesis?.label || "" }) }],
    });
  }
  function nextRound(p) {
    if (demo()) return renderForm();  // 演示只录了一组任务：再走一遍
    const other = (p.buyer?.candidates || []).find((row) => row.aspect !== p.hypothesis?.aspect);
    const adopted = p.decisions.at(-1)?.decision === "adopt" && p.revisions.find((row) => row.id === p.experiment.revision);
    renderForm({ product_text: p.product_text, market: p.market, category: p.category, product_facts: p.product_facts, current_lead: adopted ? adopted.lead : p.current_lead,
      question: other ? `上一轮测了「${p.hypothesis?.label}」，这一轮测「${other.label}」值得吗？` : p.question });
  }
  // 脱敏后的分享草稿：只写做法和方向，不带店铺数据；发布由人完成
  async function share(event) {
    const button = event?.currentTarget || O.result.host().querySelector('[data-act="action-0"]');
    if (button) button.disabled = true;
    try {
      const draft = await O.api(`/api/launch/projects/${encodeURIComponent(state.current.id)}/share`);
      let box = O.result.host().querySelector("#launch-share");
      if (!box) { box = document.createElement("section"); box.id = "launch-share"; box.className = "block"; O.result.host().querySelector(".next")?.before(box) || O.result.host().append(box); }
      box.innerHTML = `<h3>知乎分享草稿</h3><p class="small muted">${esc(draft.note)} 已去掉：${esc((draft.removed || []).join("、"))}。</p>
        <div class="paper" style="white-space: pre-wrap">${esc(draft.text)}</div>
        ${draft.question?.url ? `<p class="small">可以回答：<a href="${esc(draft.question.url)}" target="_blank" rel="noopener noreferrer">${esc(draft.question.title || "知乎上的这个问题")}</a></p>` : ""}
        <div class="form-actions"><button type="button" class="ghost" id="launch-share-copy">复制草稿</button></div>`;
      $("#launch-share-copy").addEventListener("click", (event2) => O.copy(draft.text, event2.currentTarget, "已复制"));
      box.scrollIntoView({ block: "nearest" });
    } catch (error) { O.report(error); O.toast(O.say(error)); }
    finally { if (button) button.disabled = false; }
  }

  // 表单里的「填入示例」：填的是演示值，保存前请换成自己的
  function wireExamples(p) {
    for (const button of O.result.host().querySelectorAll("[data-launch-example]")) button.addEventListener("click", () => fillExample(p, button));
  }
  function fillExample(p, button) {
    const form = button.closest("form");
    const last = p.observations[p.observations.length - 1];
    const values = {
      approve: () => ({ reviewer: "演示审核员", note: "示例：已核对首条要点、商品事实和买家原话，同意进入测试。" }),
      baseline: () => ({ current_lead: BASELINE_EXAMPLES[p.market] }),
      facts: () => ({ product_facts: p.product_facts || EXAMPLE.product_facts }),
      start: () => ({ asin: "", min_visits: 1000, threshold: metricOf(form.elements.metric_id?.value)?.threshold_delta || 1 }),
      decision: () => ({ decision: { supported: "adopt", reversed: "revert", insufficient: "continue" }[last?.assessment.verdict], note: `示例：${last?.assessment.next || "按这次读出的结果记下下一步。"}` }),
      observe: () => sampleObservation(p.experiment),
    }[button.dataset.launchExample]?.();
    if (!values) return;
    for (const [name, value] of Object.entries(values)) {
      const input = form.elements.namedItem(name);
      if (input && value != null) input.value = value;
    }
    if (button.dataset.launchExample === "observe") {
      if (form.elements.simulated) form.elements.simulated.checked = true;
      form.querySelectorAll('[name="confounders"]').forEach((box) => { box.checked = false; });
    }
    const status = form.querySelector('[role="status"]') || statusLine();
    status.textContent = ["baseline", "facts"].includes(button.dataset.launchExample) ? "已填入示例，请换成你的商品实际内容再保存。" : "示例已填入，检查一下再继续。";
  }
  const sampleObservation = (exp) => {
    const sequential = exp.method === "sequential";
    const values = exp.metric_id === "units_per_visitor" ? [0.084, 0.108] : [8.4, 10.8];
    const visits = 1250;
    return {
      source: sequential ? "演示业务报告" : "演示 Amazon 管理实验报告",
      period: sequential ? "11 月 2–15 日" : "11 月 2–29 日（4 周）",
      control_period: "11 月 2–8 日", variant_period: "11 月 9–15 日",
      platform_result: "variant", note: "模拟数据：仅替换商品要点第一条，示例期间无价格、促销或库存变化。",
      control_sample: visits, variant_sample: visits, control_value: values[0], variant_value: values[1],
      control_visits: visits, variant_visits: visits, control_adds: 105, variant_adds: 135,
    };
  };

  /* ---------- 调研：一条流，页面上只说做到哪了 ---------- */
  async function research() {
    if (state.busy || !state.current) return;
    const project = state.current;
    state.busy = true;
    O.result.hide();
    O.live.start("正在准备调研…");
    let received = null;
    try {
      await O.stream(`/api/launch/projects/${encodeURIComponent(project.id)}/research${project.demo && !demo() ? "?use_llm=false" : ""}`, {}, (event) => {
        if (event.type === "error") throw O.failure(String(event.message || "这次调研没有完成"), { status: Number(event.status) || 422 });
        if (event.type === "tool_start") O.live.note(`正在${O.DOING[event.tool] || "处理"}`);
        else if (event.type === "tool_end") O.live.tick(O.PROGRESS[event.tool] || event.title || "一步");
        else if (event.type === "project") received = event.project;
      });
      if (!received) throw O.failure("调研没有返回结果，请再试一次。", 422);
      O.live.hide();
      await accept(received);
      state.busy = false;
      renderTask();
    } catch (error) {
      renderTask();  // 这一步重画一遍，失败提示盖在上面：「返回」就是回到「开始调研」
      O.live.fail(error, { onRetry: () => research(), onBack: () => renderTask() });
    } finally { state.busy = false; }
  }

  /* ---------- 高级区：谁在做、任务记录、编号 ---------- */
  function advanced(p) {
    O.debug.add("上新小组是怎么分工的", `<p class="small muted">后台按一支运营团队的样子分工：每个岗位有固定的输入、做法和交付，岗位之间只交接交付物，每段交付以后由人拍板。</p>
      <dl class="kv">${(state.meta?.roles || []).map((role) => `<dt>${esc(role.name)}</dt><dd>${esc(role.duty)}<br><span class="small muted">交付：${esc(role.output)} · 谁定：${esc(role.owner)}${role.tools?.length ? ` · 用到：${role.tools.map((tool) => esc(O.TOOL_NAMES[tool] || tool)).join("、")}` : ""}</span></dd>`).join("")}</dl>`);
    const history = O.debug.add("任务记录", '<p class="small muted">展开后读取…</p>');
    history.addEventListener("toggle", async () => {
      if (!history.open) return;
      try {
        const full = await O.api(`/api/launch/projects/${encodeURIComponent(p.id)}`);
        const names = { create: "建任务", research: "调研", choose: "选卖点", baseline: "改原版要点", facts: "改商品事实", approve: "审核", experiment: "登记测试", observe: "回填数据", decide: "做决定" };
        history.querySelector(".debug-body").innerHTML = `<ol class="trace">${(full.history || []).map((row) => `<li><b>${day(row.at)}</b> ${esc(names[row.kind] || row.kind)}${row.payload?.aspect ? ` · ${esc(row.payload.aspect)}` : ""}${row.payload?.decision ? ` · ${esc(row.payload.decision)}` : ""}${row.payload?.approved === false ? " · 退回" : ""}</li>`).join("")}</ol>`;
      } catch (error) { history.querySelector(".debug-body").innerHTML = OceanFail(error); }
    });
    const trace = O.run.current?.run_id === p.run_id ? O.run.current : null;
    if (trace?.events?.length) O.trace(trace.events);
    O.debug.add("任务编号与版本", `<dl class="kv"><dt>任务</dt><dd>${esc(p.id)}</dd><dt>版本</dt><dd>${num(p.version)}</dd><dt>状态</dt><dd>${esc(p.status)}${p.block ? ` · ${esc(p.block)}` : ""}</dd>
      <dt>调研记录</dt><dd>${esc(p.run_id || "—")}</dd><dt>版本号</dt><dd>${(p.revisions || []).map((row) => `${esc(row.id)}${row.stale ? "（已过期）" : ""}`).join("、") || "—"}</dd></dl>`);
  }
  const OceanFail = (error) => `<p class="small bad">${esc(O.say(error))}</p>`;

  /* ---------- 新建任务 ---------- */
  function renderForm(values = {}) {
    const from = values.source?.kind === "selection" ? values.source : null;
    const blank = { product_text: "", question: "", product_facts: "", current_lead: "" };
    const v = { ...EXAMPLE, ...(demo() ? state.demo.preset || {} : blank), ...values };
    const subjects = (O.scenario("ecommerce")?.subjects || []).map((row) => [row.id, row.name]);
    if (v.category && !subjects.some(([id]) => id === v.category)) subjects.push([v.category, values.category_name || O.categoryName(v.category) || v.category]);
    state.current = null;
    O.markStage(null);
    shell({ eyebrow: "上新任务 · 新建", step: STEPS[0], title: "新建一个上新任务", decision: "这次上新，商品页的第一条要点该讲什么", gain: "一个从调研带到测试复盘的任务，每一步替你记着做到哪了" });
    $("#track").hidden = true;
    $("#cap-body").innerHTML = `<p class="lead">先说清三件事：卖什么、去哪个站、这次要决定什么。其余可以之后补。</p>
      ${from ? `<p class="note info">来自选品调研${from.price_text && from.price_text !== "不限价格" ? ` · 价格带 ${esc(from.price_text)}` : ""} · ${(from.directions || []).length
        ? `想验证的方向：${esc(from.directions.map((direction) => String(direction).split("（")[0].split("、")[0]).join("、"))}<span class="small muted"> 方向是待验证的机会，接下来的调研会用当地同类评论核对它能不能当卖点。</span>`
        : '这次没有算出方向<span class="small muted"> 调研会从当地同类评论里找能当卖点的问题。</span>'}</p>` : ""}
      <form id="launch-form">
        <label class="field">商品或原文案<input name="product_text" maxlength="2000" required value="${esc(v.product_text)}" placeholder="例如：烟酰胺面部精华 30 mL，7 天见效，销量第一"></label>
        <div class="row">
          <label class="field">站点<select name="market">${O.options(Object.keys(LANG).map((code) => [code, O.marketName(code)]), v.market)}</select></label>
          <label class="field">品类<select name="category">${O.options(subjects, v.category)}</select></label>
        </div>
        <label class="field">这次要决定什么<input name="question" maxlength="300" required value="${esc(v.question)}" placeholder="例如：商品页第一条应该先讲质地，还是性价比？"></label>
        <details class="intake" ${v.product_facts || v.current_lead ? "open" : ""}><summary>补充商品事实和在售的第一条要点<span class="muted">可以之后填</span></summary>
          <label class="field">已确认的商品事实<span class="help">一行一条。测试要点里关于商品的说法只用这些</span><textarea name="product_facts" rows="3" maxlength="2000" placeholder="商品名称：…&#10;容量：…&#10;质地：…">${esc(v.product_facts)}</textarea></label>
          <label class="field">现在在售的第一条商品要点<span class="help">贴在售文案或上新原稿里的完整一句，作为改前对照</span><textarea name="current_lead" rows="2" maxlength="500" lang="${esc(LANG[v.market] || "")}">${esc(v.current_lead)}</textarea></label>
        </details>
        <div class="form-actions"><button type="submit" class="primary">${demo() ? "用示例任务走一遍" : "建任务，开始调研"}</button>
          ${demo() ? "" : '<button type="button" class="ghost" id="launch-example">填入示例 · 日本精华</button>'}
          <span role="status"></span></div>
      </form>
      ${state.projects.length ? '<p><button type="button" class="link" id="launch-back">← 回到我的上新任务</button></p>' : ""}
      <p class="small muted">上新任务支持有评论库的站点：日本、美国、德国、法国、西班牙。其他市场用「调研买家」里的卖点调研现查。</p>`;
    const form = $("#launch-form");
    const status = form.querySelector('[role="status"]');
    if (demo()) for (const field of form.querySelectorAll("input, textarea, select")) { field.readOnly = true; if (field.tagName === "SELECT") field.disabled = true; }
    $("#launch-example")?.addEventListener("click", () => renderForm({ ...EXAMPLE, demo: true }));
    $("#launch-back")?.addEventListener("click", () => { state.pending = null; O.go("launch"); });
    form.elements.market.addEventListener("change", () => { form.elements.current_lead.lang = LANG[form.elements.market.value] || ""; });
    let busy = false;
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      if (busy) return;
      busy = true;
      const data = Object.fromEntries(new FormData(form));
      if (demo()) Object.assign(data, { market: v.market, category: v.category });
      if (values.demo) data.demo = true;
      if (from) data.source = from;
      status.textContent = "正在建任务…";
      try {
        const project = await O.api("/api/launch/projects", { body: data });
        await accept(project);
        history.replaceState(null, "", `#/launch?project=${encodeURIComponent(project.id)}`);
        renderTask();
        await research();
      } catch (error) { O.report(error); status.textContent = O.say(error); }
      finally { busy = false; }
    });
    O.debug.add("上新小组是怎么分工的", `<p class="small muted">建好任务以后，后台按一支运营团队的样子接力：调研买家、翻知乎经验、准备测试要点，每段交付以后由你拍板。</p>`);
    O.addReferences();
  }

  /* ---------- 登记 ---------- */
  O.capability("launch", {
    route,
    entry,
    // 上一步（选品调研、卖点调研）把商品、站点和方向带过来：直接新建一个任务，表单里填好
    accept: async (artifact) => launcher.start(artifact.payload),
  });
  const launcher = {
    async start(fields = {}) {
      try { await boot(); } catch (error) { O.toast(O.say(error)); return false; }
      if (!(fields.market in LANG)) { O.toast(`上新任务目前只支持日本、美国、德国、法国、西班牙，${O.marketName(fields.market) || "这个市场"}请用「调研买家」里的卖点调研。`); return false; }
      if (demo()) { O.go("launch"); return true; }
      state.pending = { product_text: fields.product_text || "", market: fields.market, category: fields.category || "home", category_name: fields.category_name || "",
        question: fields.question || "", product_facts: fields.product_facts || "", current_lead: fields.current_lead || "", source: fields.source || null };
      if (location.hash.replace(/^#\/?/, "").split("?")[0] === "launch") { history.replaceState(null, "", "#/launch?new=1"); renderForm(state.pending); } else O.go("launch", { new: "1" });
      return true;
    },
  };
  O.part("launcher", launcher);
})();
