/* Ocean go 工作台内核。
   页面结构（顶栏、四步流程条、每一步的页面）只由能力清单生成：/api/capabilities，拿不到时用
   /static/capabilities.json。每个能力是 cap/ 下一个文件，向这里登记（Ocean.capability）。内核只管与具体业务无关的事：
     路由与阶段页、面板的「输入 / 进行中 / 折叠 / 没做成」、结果区、交接总线、依据抽屉、高级区、把技术错误说成人话。 */
(() => {
  "use strict";
  const Ocean = (window.Ocean = {});
  const $ = (selector, root = document) => root.querySelector(selector);

  /* ---------- 文字 ---------- */
  const esc = (Ocean.esc = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])));
  const blank = (value) => value === null || value === undefined || value === "" || (typeof value === "number" && Number.isNaN(value));
  const num = (Ocean.num = (value) => (blank(value) ? "–" : Number(value).toLocaleString("zh-CN")));
  const pct = (Ocean.pct = (value, digits = 1) => (blank(value) ? "–" : `${(value * 100).toFixed(digits)}%`));
  const pct0 = (Ocean.pct0 = (value) => pct(value, 0));
  Ocean.clip = (text, length) => { const s = String(text ?? ""); return s.length <= length ? s : `${s.slice(0, length)}…`; };
  // 数据来源的名字：去掉数据集的前缀，只说是什么评论
  Ocean.source = (text) => String(text ?? "").replace(/\bMARC\s*/i, "").trim();
  Ocean.bar = (share, scale = 1, cls = "") => `<span class="bar ${cls}" aria-hidden="true"><i style="width:${Math.max(0, Math.min(100, (share || 0) * 100 * scale)).toFixed(1)}%"></i></span>`;
  Ocean.link = (url, label = "打开原文") => (/^https?:\/\//i.test(url || "") ? `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(label)}</a>` : "");
  const CHINESE = /[\u4e00-\u9fff]/;
  const looksForeign = (text) => /[\u3040-\u30ff]/.test(text) || ((String(text).match(/[A-Za-z\u00C0-\u024F]/g) || []).length > String(text).length * 0.3);

  /* ---------- 状态 ---------- */
  const MARK_KEY = "ocean-go:stage-mark";  // 上新任务停在哪一步：换页面、重新打开都记得
  let savedMark = null;
  try { savedMark = JSON.parse(localStorage.getItem(MARK_KEY) || "null"); } catch { /* storage is optional */ }
  const state = (Ocean.state = { health: null, catalog: null, scenarios: [], registry: null, booted: false, market: "JP", category: "beauty", domestic: "auto", task: savedMark?.stageId ? savedMark : null });
  const cap = (Ocean.cap = (id) => (state.registry?.capabilities || []).find((row) => row.id === id) || null);
  const stageOf = (Ocean.stage = (id) => (state.registry?.stages || []).find((row) => row.id === id) || null);
  Ocean.demo = () => !!state.health?.replay;
  Ocean.enabled = (id) => !!cap(id)?.enabled;
  // 依赖的运行条件满足没有：reviews 评论数据 / llm AI 写稿 / zhihu 知乎经验
  const ready = (Ocean.ready = (need) => !!state.registry?.features?.[need]?.ready);
  const missing = (Ocean.missing = (id) => (cap(id)?.missing || []).filter((need) => !ready(need)));
  Ocean.scenario = (id) => state.scenarios.find((row) => row.id === id) || null;
  const MARKET_NAMES = (Ocean.MARKET_NAMES = { JP: "日本", DE: "德国", FR: "法国", ES: "西班牙", US: "美国", CN: "中国（对照）", VN: "越南", GLOBAL: "海外社媒样本", KR: "韩国", BR: "巴西", GB: "英国", HK: "香港", MO: "澳门" });
  const CATEGORY_LABELS = (Ocean.CATEGORY_LABELS = { beauty: "美妆", home: "家居", wireless: "无线与数码配件", book: "图书", sports: "运动户外", apparel: "服饰", toy: "玩具", pc: "电脑", home_improvement: "家装", kitchen: "厨具", drugstore: "药妆日用", electronics: "电器", shoes: "鞋靴", baby: "母婴", food: "食品", auto: "汽车用品", bags: "箱包", fashion: "时尚" });
  const allMarkets = () => state.scenarios.flatMap((row) => row.markets || []);
  const allSubjects = () => state.scenarios.flatMap((row) => row.subjects || []);
  Ocean.marketName = (code) => allMarkets().find((row) => row.id === code)?.name || MARKET_NAMES[code] || code || "";
  Ocean.categoryName = (code) => CATEGORY_LABELS[code] || allSubjects().find((row) => row.id === code)?.name || code || "";
  const options = (Ocean.options = (items, selected) => items.map(([id, name]) => `<option value="${esc(id)}" ${id === selected ? "selected" : ""}>${esc(name)}</option>`).join(""));

  /* ---------- 请求：技术错误在这里就说成人话 ---------- */
  class Failure extends Error {
    constructor(message, { status = 0 } = {}) { super(message); this.status = status; }
  }
  Ocean.failure = (message, status) => new Failure(message, { status });
  const detailOf = (body) => {
    const detail = body?.detail;
    if (typeof detail === "string") return detail;
    if (Array.isArray(detail)) return detail.map((item) => String(item?.msg || "").replace(/^Value error, /, "")).join("；");
    return "";
  };
  const TECHNICAL = /[A-Za-z]+Error\b|Traceback|parquet|KeyError|ValidationError|object at 0x|Exception/;
  function say(error) {
    const raw = String(error?.message ?? error ?? "").trim();
    const status = Number(error?.status) || 0;
    if (/pipeline build/.test(raw) || status === 503) return state.registry?.features?.reviews?.hint || "评论数据还没准备好。在项目目录运行 python -m app.pipeline build，大约 8 分钟。";
    if (status === 403 && Ocean.demo()) return "线上演示只能回放已经录好的示例。想用自己的商品试，请在本地打开完整版。";
    if (status === 404) return "这条记录找不到了，可能已经被清理。重新做一次就好。";
    if (/30001/.test(raw)) return "知乎那边说请求太频繁，或者今天的次数用完了。稍等一会儿再试。";
    if (status === 0 && error instanceof Failure) return "连不上工作台服务。确认服务已经启动，再刷新页面。";
    if (/timeout|timed out/i.test(raw) && !CHINESE.test(raw)) return "等了太久没有回应。可以再试一次。";
    if (CHINESE.test(raw) && !TECHNICAL.test(raw)) return raw.replace(/^[A-Za-z_.]+Error:\s*/, "");  // the service explained itself in words
    if (status === 429) return "操作有点快，工作台忙不过来。稍等一会儿再试。";
    if (status >= 500) return "工作台服务刚才出了点问题，没有拿到结果。可以再试一次；还不行的话，把页面底部「高级」里的错误信息发给管理员。";
    return "这一步没有做成。可以再试一次；还不行的话，把页面底部「高级」里的错误信息发给管理员。";
  }
  Ocean.say = say;
  // 一个没料到的页面错误：留给人一句话，把技术细节留给高级区和控制台。预期之中的失败（Failure）只进高级区
  Ocean.report = (error) => { if (!(error instanceof Failure)) console.error(error); debug.set("出错的技术信息", `<pre>${esc(String(error?.stack || error))}</pre>`); };

  async function api(path, { body, method, signal } = {}) {
    const hasBody = body !== undefined;
    let response;
    try {
      response = await fetch(path, { method: method || (hasBody ? "POST" : "GET"), headers: hasBody ? { "Content-Type": "application/json" } : {}, body: hasBody ? JSON.stringify(body) : undefined, signal });
    } catch (error) {
      if (error?.name === "AbortError") throw error;
      throw new Failure(String(error?.message || error), { status: 0 });
    }
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Failure(detailOf(data) || `HTTP ${response.status}`, { status: response.status });
    return data;
  }
  Ocean.api = api;

  // 一次智能体运行是一条一行一个事件的流；最后一个事件的 type 是 final
  async function stream(path, body, onEvent, signal) {
    let response;
    try {
      response = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body), signal });
    } catch (error) {
      if (error?.name === "AbortError") throw error;
      throw new Failure(String(error?.message || error), { status: 0 });
    }
    if (!response.ok) {
      const data = await response.json().catch(() => ({}));
      throw new Failure(detailOf(data) || `HTTP ${response.status}`, { status: response.status });
    }
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let last = null;
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let cut;
      while ((cut = buffer.indexOf("\n")) >= 0) {
        const line = buffer.slice(0, cut).trim();
        buffer = buffer.slice(cut + 1);
        if (line) { last = JSON.parse(line); onEvent(last); }
      }
    }
    if (buffer.trim()) { last = JSON.parse(buffer); onEvent(last); }
    return last;
  }
  Ocean.stream = stream;

  /* ---------- 事件与交接总线 ---------- */
  const listeners = new Map();
  Ocean.on = (type, handler) => {
    if (!listeners.has(type)) listeners.set(type, new Set());
    listeners.get(type).add(handler);
    return () => listeners.get(type)?.delete(handler);
  };
  Ocean.emit = (type, detail) => { for (const handler of listeners.get(type) || []) { try { handler(detail); } catch (error) { console.error(error); } } };
  // 上一步交给下一步的东西：{ kind, label, payload }。同一种只留最近一份；声明了 accepts 的能力，面板顶上会出现「带入」
  const handoff = (Ocean.handoff = { items: new Map() });
  handoff.offer = (artifact) => { if (!artifact?.kind) return; handoff.items.set(artifact.kind, { ...artifact, at: Date.now() }); Ocean.emit("handoff", artifact); };
  handoff.take = (kind) => handoff.items.get(kind) || null;
  handoff.drop = (kind) => handoff.items.delete(kind);
  handoff.name = (kind) => state.registry?.handoffs?.find((row) => row.id === kind)?.name || "上一步的结果";

  /* ---------- 一次运行 ---------- */
  // 运行过程中每一步在页面上说成人话：进行中一句（DOING），做完一句（PROGRESS）。工具名不上主界面，它们进高级区。
  const WORDS = {
    market_insight: ["读当地买家的评论", "读了当地买家的评论"], market_signals: ["看这个市场的风向", "看了这个市场的风向"],
    mismatch_card: ["和国内卖家的讲法做对照", "和国内卖家的讲法做了对照"], inquiry_gap: ["逐句核对这封询盘", "逐句核对了这封询盘"],
    ask_veterans: ["看知乎上过来人的经验", "看了知乎上过来人的经验"], claim_check: ["检查文案里的风险说法", "检查了文案里的风险说法"],
    culture_norms: ["核对当地的表达习惯", "核对了当地的表达习惯"], localize_copy: ["写外文稿", "写了外文稿"],
    distribution_plan: ["整理发布建议", "整理了发布建议"], open_research: ["在网上查这个市场的资料", "在网上查了这个市场的资料"],
    price_scan: ["看当地的售价", "看了当地的售价"], compliance_checklist: ["整理上架要办的手续", "整理了上架要办的手续"],
    landed_cost: ["算卖到当地赚不赚钱", "算了卖到当地赚不赚钱"], open_draft: ["起草稿子", "起草了稿子"],
    market_compare: ["把几个市场放在一起比", "把几个市场放在一起比了"], competitor_listings: ["整理竞品", "整理了竞品"],
    market_structure: ["看这个类目的格局", "看了这个类目的格局"], search_demand: ["看买家在搜什么", "看了买家在搜什么"],
    review_pain_points: ["读差评", "读了差评"], build_package: ["起草商品页", "起草了商品页"], preflight: ["做发布前检查", "做了发布前检查"],
  };
  const PROGRESS = (Ocean.PROGRESS = Object.fromEntries(Object.entries(WORDS).map(([tool, [, done]]) => [tool, done])));
  const DOING = (Ocean.DOING = Object.fromEntries(Object.entries(WORDS).map(([tool, [doing]]) => [tool, doing])));
  const TOOL_NAMES = (Ocean.TOOL_NAMES = { market_insight: "当地买家评论", market_signals: "市场风向", mismatch_card: "国内讲法对照", inquiry_gap: "询盘逐句核对",
    ask_veterans: "知乎过来人经验", claim_check: "宣称检查", culture_norms: "文化习惯", localize_copy: "外文写稿", distribution_plan: "发布建议",
    open_research: "全网搜索", price_scan: "售价扫描", compliance_checklist: "合规清单", landed_cost: "落地成本", open_draft: "开放市场出稿",
    market_compare: "多市场对比", competitor_listings: "竞品清单", market_structure: "市场结构", search_demand: "搜索需求", review_pain_points: "差评问题",
    build_package: "商品页起草", preflight: "发布前检查" });
  const STEP_STATUS = (Ocean.STEP_STATUS = { ok: "完成", degraded: "部分完成", skipped: "跳过", error: "失败" });
  const run = (Ocean.run = { current: null, evidence: {}, events: [] });
  const ledgerOf = (final) => Object.fromEntries((final?.evidence || []).map((item) => [item.id, item]));
  const finalOf = (trace) => ({ type: "final", run_id: trace.run_id, report: trace.report, validation: trace.validation, evidence: trace.evidence || [],
    stats: trace.stats, seconds: trace.seconds, views: trace.views || {}, task: trace.task, events: trace.events || [], trace });
  run.remember = (final) => { run.current = final; run.evidence = ledgerOf(final); run.events = final.events || []; Ocean.trace(run.events); Ocean.emit("run", final); };  // 刚跑完的和从历史记录打开的，执行过程都进高级区
  run.execute = async (body, { onEvent, signal } = {}) => {
    let final = null;
    const events = [];
    await stream("/api/agent/stream", body, (event) => {
      if (event.type === "error") throw new Failure(String(event.message || "这次运行没有完成"), { status: 422 });
      events.push(event);
      if (event.type === "final") final = event;
      onEvent?.(event, events);
    }, signal);
    if (!final) throw new Failure("这次没有拿到完整的结果，请再试一次。");
    final.events = events.slice(0, -1);
    run.remember(final);
    return final;
  };
  run.open = async (runId) => { const final = finalOf(await api(`/api/agent/runs/${encodeURIComponent(runId)}`)); run.remember(final); return final; };
  const nowText = (tool) => `正在${DOING[tool] || "处理"}`;
  // 带进度的一次运行：输入收起，页面上只说做到哪了；每一步的明细留给高级区
  run.live = async (body, { onEvent, title = "正在准备…" } = {}) => {
    live.start(title);
    try {
      const final = await run.execute(body, {
        onEvent: (event, events) => {
          if (event.type === "tool_start") live.note(nowText(event.tool));
          else if (event.type === "tool_end") live.tick(PROGRESS[event.tool] || event.title || "一步");
          onEvent?.(event, events);
        },
      });
      live.hide();
      return final;
    } catch (error) {
      live.fail(error);
      debug.add("出错的技术信息", `<pre>${esc(String(error?.message || error))}</pre>`);
      throw error;
    }
  };
  // 哪个页面打开这次运行：调研看目标，写稿看场景
  run.pageOf = (task, views = {}) => {
    const goal = views.research?.goal;
    if (goal) return { selection: "selection", qualification: "trade-research" }[goal] || "research";
    return { ecommerce: "listing", foreign_trade: "reply", gba_life: "post" }[task?.scenario] || "listing";
  };
  // 高级区里的执行过程：一步一行，工具名、状态、耗时都在这里
  const META_EVENT = { thought: "规划说明", guardrail: "护栏", fallback: "回退", compose: "撰写", tool_skip: "去重" };
  Ocean.trace = (events) => {
    const all = events || [];
    // 一步一步按先后排：做了什么、怎么安排的、中途怎么调整的、最后引用校验过没过
    const line = (event) => {
      if (event.type === "tool_end") return `<li class="${esc(event.status)}"><b>${esc(TOOL_NAMES[event.tool] || event.title || event.tool)}</b>
        <span class="muted small">${esc(event.tool)} · ${esc(STEP_STATUS[event.status] || event.status)}${event.seconds !== undefined ? ` · ${Number(event.seconds).toFixed(1)} 秒` : ""}</span>
        ${event.summary ? `<div class="small">${evidence.withIds(String(event.summary).slice(0, 400))}</div>` : ""}${event.note ? `<div class="small muted">${esc(String(event.note).slice(0, 300))}</div>` : ""}</li>`;
      if (event.type === "task") {  // 任务是怎么识别的，连同把握有多大：只放在高级区
        const task = event.task || {};
        const reading = task.readings || {};
        return `<li><b>识别</b> ${esc(task.scenario_name || "")}（${esc(reading.scenario ?? "–")}）· ${esc(task.market_name || "")}（${esc(reading.market ?? "–")}）· ${esc(task.category_name || "")}（${esc(reading.category ?? "–")}）· 文案${task.product_text ? `（${esc(reading.product_text ?? "–")}）` : "未提供"}${task.inquiry ? ` · 询盘（${esc(reading.inquiry ?? "–")}）` : ""}${task.research_goal ? ` · 调研目标 ${esc(task.research_goal)}` : ""}</li>`;
      }
      if (event.type === "plan") return `<li><b>怎么安排的</b> ${event.mode === "llm" ? "大模型自主规划工具调用" : `规则规划 ${num(event.steps?.length)} 步：${(event.steps || []).map((step) => esc(step.title)).join(" → ")}`}</li>`;
      if (event.type === "reflect") return `<li><b>边做边调整</b> ${esc(event.reason || "")} → ${event.action === "add" ? "加一步" : "调整"}「${esc(event.title || "")}」</li>`;
      if (event.type === "validate") {
        const check = event.validation || {};
        return `<li><b>引用校验</b> ${check.ok ? `通过：${num(check.citations)} 个引用全部可回溯` : `未通过：${esc((check.problems || []).join("；"))}`}${event.fallback_reason ? `<br>${esc(event.fallback_reason)}` : ""}</li>`;
      }
      return META_EVENT[event.type] ? `<li><b>${META_EVENT[event.type]}</b> ${esc(event.text || event.message || "")}</li>` : "";
    };
    const html = all.map(line).join("");
    if (!html) return;
    const ends = all.filter((event) => event.type === "tool_end");
    debug.set("执行过程", `<ol class="trace">${html}</ol>
      <p class="small muted">共 ${ends.length} 步${run.current?.seconds != null ? `，用时 ${run.current.seconds} 秒` : ""}。</p>`);
  };

  /* ---------- 依据：正文里不出现编号，想看再点 ---------- */
  const CITE = (Ocean.CITE = /\[([A-Za-z0-9_:\-]+(?:\s*[,，、]\s*[A-Za-z0-9_:\-]+)*)\]/g);
  const citeIds = (Ocean.citeIds = (text) => (String(text ?? "").match(CITE) || []).map((group) => group.slice(1, -1).split(/\s*[,，、]\s*/)).flat());
  const plain = (Ocean.plain = (text) => String(text ?? "").replace(CITE, "").replace(/\s+([。，、；：！？,.!?])/g, "$1").replace(/[ \t]{2,}/g, " ").trim());
  const KIND = { audience: "同类商品的买家评论", cluster: "评论归类", praise: "好评原话", quote: "评论原话", cell: "卖点对照的一格", zhihu: "知乎上的内容",
    web: "网上的公开资料", inquiry: "询盘原文", rule: "宣称规则", note: "用语提示", norm: "当地的表达习惯", platform: "平台规则", zhihu_question: "知乎上的问题",
    step: "这一步的记录", seller_terms: "卖家常用词", listings: "竞品清单", listing: "竞品商品", structure: "市场结构", keywords: "买家搜索词", pain: "差评里的问题",
    cost: "成本假设", price: "售价", market: "市场数据", keyword: "搜索词", hypothesis: "机会假设", rank: "排行" };
  const evidence = (Ocean.evidence = {
    // 带编号的写法，只用在高级区和抽屉里
    withIds(text, ledger = run.evidence) {
      return esc(text).replace(CITE, (_, group) => group.split(/\s*[,，、]\s*/).map((id) => `<button type="button" class="cite${ledger[id] ? "" : " lost"}" data-cite="${esc(id)}">${esc(id)}</button>`).join(""));
    },
    // 主界面上的写法：去掉编号，句末留一个很轻的「依据」
    cited(text, ledger = run.evidence, label = "依据") {
      const ids = citeIds(text);
      const known = ids.filter((id) => ledger[id]);
      const body = esc(plain(text));
      if (!ids.length) return body;
      return `${body}${known.length ? ` <button type="button" class="src" data-cite="${esc(known.join(","))}">${esc(label)}</button>` : ' <span class="src lost" title="这句话引用的依据没有带过来">依据未找到</span>'}`;
    },
  });
  const card = (item) => `<article class="ev">
    <p class="ev-kind">${esc(KIND[item.kind] || "资料")}${item.votes ? ` · ${num(item.votes)} 人赞同` : ""}</p>
    ${item.title ? `<b>${esc(item.title)}</b>` : ""}${item.text ? `<p>${esc(item.text)}</p>` : ""}
    ${item.url ? `<p>${Ocean.link(item.url)}</p>` : ""}
    <small class="ev-id">编号 ${esc(item.id)}</small></article>`;

  /* ---------- 抽屉：依据、历史记录、任务列表共用 ---------- */
  const glosses = new Map();
  async function glossForeign(root, items) {
    // 外文原话下面补一行中文意思，读不懂这门语言的人才知道依据说了什么
    const texts = [...new Set(items.filter((item) => item?.text && looksForeign(item.text)).map((item) => item.text.slice(0, 600)))].filter((text) => !glosses.has(text));
    if (texts.length && ready("llm")) {
      try {
        const reply = await api("/api/gloss/quotes", { body: { texts, language: "外文" } });
        texts.forEach((text, index) => glosses.set(text, reply.glosses?.[index + 1]?.ok ? reply.glosses[index + 1].zh : ""));
      } catch { texts.forEach((text) => glosses.set(text, "")); }
    }
    for (const node of root.querySelectorAll(".ev")) {
      const item = items.find((row) => row.id === node.dataset.ev);
      if (!item?.text || !looksForeign(item.text) || $(".zh", node)) continue;
      const zh = glosses.get(item.text.slice(0, 600));
      if (zh) node.insertAdjacentHTML("beforeend", `<p class="zh">中文意思：${esc(zh)}</p>`);
    }
  }
  const drawer = (Ocean.drawer = {
    justOpened: false,
    open(title, html, { items = [], mount } = {}) {
      $("#drawer-title").textContent = title;
      $("#drawer-body").innerHTML = html;
      $("#drawer").classList.add("open");
      $("#drawer").setAttribute("aria-hidden", "false");
      // 点一个按钮打开抽屉：这一下点击会接着冒泡到 document，不能被当成「点到了抽屉外面」而又关上
      this.justOpened = performance.now() - lastClickAt < 400;
      $("#drawer-close").focus();
      glossForeign($("#drawer-body"), items);
      mount?.($("#drawer-body"));
    },
    close() { $("#drawer").classList.remove("open"); $("#drawer").setAttribute("aria-hidden", "true"); },
    get open$() { return $("#drawer").classList.contains("open"); },
  });
  Ocean.openEvidence = (id, ledger = run.evidence, title = "依据") => {
    const ids = [...new Set(String(id).split(",").map((part) => part.trim()).filter(Boolean))];
    const items = ids.map((x) => ledger[x]).filter(Boolean);
    const lost = ids.filter((x) => !ledger[x]);
    drawer.open(title, (items.length ? items.map((item) => `<div class="ev-wrap" data-ev="${esc(item.id)}">${card(item)}</div>`).join("") : '<p class="state empty">这条依据没有随结果带过来。</p>')
      + (lost.length && items.length ? `<p class="small muted">另有 ${lost.length} 条依据的记录没有带过来（${lost.map(esc).join("、")}）。</p>` : ""), { items });
  };

  /* ---------- 提示 ---------- */
  let toastTimer = 0;
  Ocean.toast = (text) => {
    const node = $("#toast");
    node.textContent = text;
    node.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { node.hidden = true; }, 2800);
  };
  const flash = (Ocean.flash = (button, text) => {
    if (!button) return;
    const old = button.dataset.label || button.textContent;
    button.dataset.label = old;
    button.textContent = text;
    button.classList.add("flashed");
    setTimeout(() => { if (button.isConnected) { button.textContent = old; button.classList.remove("flashed"); } }, 1500);
  });
  Ocean.copy = async (text, button, done = "已复制") => {
    try { await navigator.clipboard.writeText(text); if (button) flash(button, done); else Ocean.toast(done); return true; }
    catch { Ocean.toast("浏览器没让自动复制，请选中文字手动复制。"); return false; }
  };
  const download = (Ocean.download = (text, filename) => {
    const blob = new Blob([text], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = filename;
    document.body.append(anchor);
    anchor.click();
    anchor.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  });

  /* ---------- 面板的四种状态：输入、进行中、折叠、没做成 ---------- */
  const live = (Ocean.live = {
    host: null,
    start(title) {
      const host = this.host;
      host.hidden = false;
      host.className = "live";
      $("#cap-body").hidden = true;
      if ($("#cap-fold")) $("#cap-fold").hidden = true;
      host.innerHTML = `<p class="live-now" role="status"><i class="spin" aria-hidden="true"></i><span>${esc(title)}</span></p><ol class="live-done"></ol>`;
    },
    note(text) { const node = this.host?.querySelector(".live-now span"); if (node) node.textContent = text; },
    tick(text) { const list = this.host?.querySelector(".live-done"); if (list && text) list.insertAdjacentHTML("beforeend", `<li>${esc(text)}</li>`); },
    hide() { if (this.host) this.host.hidden = true; },
    fail(error, { onRetry, onBack } = {}) {
      const host = this.host;
      host.hidden = false;
      host.className = "live failed";
      host.innerHTML = `<p class="live-now" role="alert"><i class="dot-bad" aria-hidden="true"></i><span>${esc(say(error))}</span></p>
        <div class="live-actions"><button type="button" class="ghost" data-live="back">返回修改</button>${onRetry ? '<button type="button" class="ghost" data-live="retry">再试一次</button>' : ""}</div>`;
      host.querySelector('[data-live="back"]').addEventListener("click", () => (onBack ? onBack() : panel.unfold()));
      host.querySelector('[data-live="retry"]')?.addEventListener("click", onRetry);
    },
  });
  const panel = (Ocean.panel = {
    last: null,  // { summary, editLabel }：上一次的结果，跑完以后输入只留一行
    isOpen: true,
    openBy: {},  // 每个能力上一次离开时，是停在输入（true）还是停在结果（false）
    showInput() {
      live.hide();
      $("#cap-body").hidden = false;
      this.isOpen = true;
      this.paint();
      const result = $("#result");
      result.classList.toggle("dimmed", !result.hidden && !!result.innerHTML);  // 改输入的时候上一次的结果退到后面，页面上只剩一个能点的按钮
    },
    // 跑出结果以后输入只留一行，页面上剩一个主行动：结果里的那个
    fold(summary, editLabel = "修改") {
      live.hide();
      this.last = { summary, editLabel };
      this.isOpen = false;
      $("#result").classList.remove("dimmed");
      $("#cap-body").hidden = true;
      this.paint();
    },
    unfold() { this.showInput(); $("#cap-body").scrollIntoView({ block: "start" }); },
    // 改到一半不想改了：回到刚才的结果
    refold() { if (this.last) this.fold(this.last.summary, this.last.editLabel); },
    // 表单下面那一行：停在结果上是一行摘要加「修改」；停在输入上、上一次的结果还在，是一个回去的入口
    paint() {
      const fold = $("#cap-fold");
      const folded = $("#cap-body")?.hidden;
      if (!this.last || (folded === undefined)) { if (fold) fold.hidden = true; return; }
      fold.hidden = false;
      if (folded) {
        fold.innerHTML = `<p class="fold-text">${esc(this.last.summary)}</p><button type="button" class="ghost" data-unfold>${esc(this.last.editLabel)}</button>`;
        fold.querySelector("[data-unfold]").addEventListener("click", () => this.unfold());
      } else {
        fold.innerHTML = '<p class="fold-text muted">上一次的结果还在。</p><button type="button" class="link" data-refold>不改了，回到刚才的结果</button>';
        fold.querySelector("[data-refold]").addEventListener("click", () => this.refold());
      }
    },
    // 某个能力上一次离开时是不是停在输入上：没离开过算停在输入
    wasOpen: (id) => panel.openBy[id] !== false,
  });

  /* ---------- 结果区：一句结论、一个主行动、建议的下一步、默认折叠的明细 ---------- */
  const button = (item, cls) => item.href
    ? `<a class="btn ${cls}" href="${esc(item.href)}" target="_blank" rel="noopener noreferrer">${item.label}</a>`
    : `<button type="button" class="btn ${cls}" data-act="${esc(item.key)}">${item.label}${item.hint ? `<small>${item.hint}</small>` : ""}</button>`;
  const result = (Ocean.result = {
    host: () => $("#result"),
    // 只画结果的头：一句结论和主行动。结果比这复杂的能力（稿子、调研报告）自己往后面画
    open({ kicker = "", title, verdict = "", tone = "", primary = null, actions = [] }) {
      const host = this.host();
      host.hidden = false;
      host.className = `result ${tone}`;
      const rest = actions.filter(Boolean);
      host.innerHTML = `<header class="result-head">
          ${kicker ? `<p class="kicker">${kicker}</p>` : ""}
          <h2 tabindex="-1" class="result-title">${title}</h2>
          ${verdict ? `<div class="verdict">${verdict}</div>` : ""}
          ${primary || rest.length ? `<div class="result-actions">${primary ? button({ ...primary, key: "primary" }, "primary") : ""}${rest.map((item, index) => button({ ...item, key: `action-${index}` }, "ghost")).join("")}</div>` : ""}
        </header>`;
      host.querySelector(".result-title").focus({ preventScroll: true });
      primary && host.querySelector('[data-act="primary"]')?.addEventListener("click", primary.onClick);
      rest.forEach((item, index) => host.querySelector(`[data-act="action-${index}"]`)?.addEventListener("click", item.onClick));
      return host;
    },
    // 结果的固定样子：一句结论、一个主行动、建议的下一步、默认折叠的明细。{ scroll: false }：页头必须留在屏幕上时不滚到结果
    show({ kicker = "", title, verdict = "", tone = "", primary = null, actions = [], sections = [], next = [] }, { scroll = true } = {}) {
      const host = this.open({ kicker, title, verdict, tone, primary, actions });
      const blocks = sections.filter(Boolean);  // a block that does not apply this time is simply left out
      if (scroll) host.scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "start" });
      host.insertAdjacentHTML("beforeend",
        blocks.map((section, index) => (section.fold
          ? `<details class="more" data-section="${index}" ${section.open ? "open" : ""}><summary>${section.title}${section.note ? ` <span class="muted small">${section.note}</span>` : ""}</summary><div class="more-body">${section.html || ""}</div></details>`
          : `<section class="block ${section.className || ""}" data-section="${index}">${section.title ? `<h3>${section.title}</h3>` : ""}${section.html || ""}</section>`)).join("")
        + (next.length ? `<section class="next"><h3>接下来</h3><div class="next-list">${next.map((item, index) => `<button type="button" class="next-item${item.primary ? " primary" : ""}" data-next="${index}"><b>${item.label}</b>${item.hint ? `<small>${item.hint}</small>` : ""}</button>`).join("")}</div></section>` : ""));
      blocks.forEach((section, index) => section.mount?.(host.querySelector(`[data-section="${index}"]`)));
      host.querySelectorAll("[data-next]").forEach((node) => node.addEventListener("click", () => next[+node.dataset.next]?.onClick?.()));
      return host;
    },
    // 结果撤掉了，就没有能回去的东西了
    hide() { panel.last = null; panel.paint(); const host = this.host(); if (!host) return; host.hidden = true; host.innerHTML = ""; host.className = "result"; },
    clear() { this.hide(); },
    // 结果没画出来：说一句人话，技术细节进高级区
    failed(error) { Ocean.report(error); const host = this.host(); host.hidden = false; host.className = "result"; host.innerHTML = Ocean.ui.fail(error); },
  });

  /* ---------- 高级区：原理、参数、过程都在这里，默认收起 ---------- */
  const debug = (Ocean.debug = {
    add(title, content, { open = false, first = false } = {}) {
      const host = $("#advanced-body");
      if (!host) return null;
      $("#advanced").hidden = false;
      const node = document.createElement("details");
      node.className = "debug-item";
      node.open = open;
      const body = document.createElement("div");
      body.className = "debug-body";
      if (content instanceof Node) body.append(content); else body.innerHTML = content;
      node.innerHTML = `<summary>${esc(title)}</summary>`;
      node.append(body);
      first ? host.prepend(node) : host.append(node);
      return node;
    },
    // 同一个标题只留一份：结果重画时用它，高级区不会越积越多
    set(title, content, options) {
      for (const node of [...(($("#advanced-body")?.children) || [])]) if (node.querySelector(":scope > summary")?.textContent === title) node.remove();
      return this.add(title, content, options);
    },
    clear() { const host = $("#advanced-body"); if (host) host.innerHTML = ""; if ($("#advanced")) $("#advanced").hidden = true; },
  });

  /* ---------- 状态文案：空、加载、没做成 ---------- */
  Ocean.ui = {
    loading: (text = "正在加载…") => `<div class="state loading" role="status"><i class="spin" aria-hidden="true"></i><span>${esc(text)}</span></div>`,
    empty: (title, text = "", action = "") => `<div class="state empty">${title ? `<b>${title}</b>` : ""}${text ? `<p>${text}</p>` : ""}${action ? `<div class="state-actions">${action}</div>` : ""}</div>`,
    fail: (error, retry = "") => `<div class="state fail" role="alert"><b>这一步没有做成</b><p>${esc(say(error))}</p>${retry ? `<div class="state-actions">${retry}</div>` : ""}</div>`,
    note: (text, tone = "info") => `<p class="note ${tone}">${text}</p>`,
  };

  /* ---------- 市场与品类的筛选：评论类的工具共用一份 ---------- */
  Ocean.filterBar = ({ domestic = false } = {}) => `<div class="filters">
      <label>市场<select data-filter="market">${options((state.catalog?.markets || []).map((row) => [row.market, Ocean.marketName(row.market)]), state.market)}</select></label>
      <label>品类<select data-filter="category">${options((state.catalog?.categories || []).map((row) => [row.category, Ocean.categoryName(row.category)]), state.category)}</select></label>
      ${domestic ? `<label>和谁对照<select data-filter="domestic">${options([["auto", "自动（优先知乎）"], ["zhihu", "知乎上的讨论"], ["amazon_cn", "中文亚马逊评论"], ["", "不做对照"]], state.domestic)}</select></label>` : ""}
      <button type="button" class="link" data-filter="refresh" title="数据更新了，点这里按最新的数据重算一遍">重新计算</button></div>`;
  Ocean.wireFilters = (root, onChange) => {
    for (const select of root.querySelectorAll("select[data-filter]")) {
      select.addEventListener("change", () => {
        const changed = select.dataset.filter;
        state[changed] = select.value;
        onChange(changed);
      });
    }
    root.querySelector('[data-filter="refresh"]')?.addEventListener("click", () => onChange("refresh"));
  };

  /* ---------- 路由 ---------- */
  const impls = (Ocean.impls = new Map());
  Ocean.capability = (id, impl) => { impls.set(id, impl); };
  // 能力之间共用的部件（结果页、追问、渠道发布包）：不是能力，不上导航，谁要用谁来取
  const parts = (Ocean.parts = new Map());
  Ocean.part = (name, impl) => { parts.set(name, impl); return impl; };
  Ocean.use = (name) => parts.get(name) || null;
  const legacyOf = () => Object.fromEntries(state.registry.capabilities.flatMap((row) => (row.legacy || []).map((name) => [name, row.id])));
  // 老版本的页面靠地址栏参数深链（展示站首页还链着它们）：换算成现在的能力页
  const OLD_LINKS = [
    [(q) => q.get("research") === "selection", "selection"],
    [(q) => q.get("research") === "trade" || q.get("case") === "trade", "trade-research"],
    [(q) => q.get("case") === "launch" || q.get("project"), "launch"],
    [(q) => q.get("case") === "buyer-reply", "reply"],
    [(q) => q.get("case") === "hong-kong", "post"],
    [(q) => ["compare", "open", "kindle", "serum"].includes(q.get("case")), "research"],
    [(q) => q.get("scenario") === "foreign_trade", "reply"],
    [(q) => q.get("scenario") === "gba_life", "post"],
    [(q) => q.get("scenario") || q.get("replay") || q.get("run") === "1", "listing"],
  ];
  function route() {
    const [path, query = ""] = location.hash.replace(/^#\/?/, "").split("?");
    const legacy = legacyOf();
    return { id: legacy[path] || path, params: new URLSearchParams(query) };
  }
  Ocean.params = () => route().params;
  Ocean.go = (id, params, { replace = false } = {}) => {
    const query = params instanceof URLSearchParams ? params.toString() : new URLSearchParams(Object.entries(params || {}).filter(([, value]) => value !== undefined && value !== null && value !== "")).toString();
    const hash = `#/${id}${query ? `?${query}` : ""}`;
    if (replace) { history.replaceState(null, "", hash); render(); }
    else if (location.hash === hash) render();
    else location.hash = hash;
  };

  /* ---------- 顶栏、流程条 ---------- */
  function renderChrome() {
    const registry = state.registry;
    const globals = registry.capabilities.filter((row) => row.enabled && row.kind === "global");
    const host = $("#global-tools");
    // 助手和知乎登录的按钮原本就写在 #global-tools 里，先取出来，否则下面的 innerHTML 会把它们一起抹掉
    const own = Object.fromEntries(["#ocean-assistant-toggle", "#zhihu-account"].map((selector) => [selector, $(selector)]));
    // 上新任务的入口在左侧栏（renderFlow），顶栏只放全局工具
    host.innerHTML = (globals.some((row) => row.id === "history") ? '<button type="button" class="ghost" id="history-btn">历史记录</button>' : "")
      + globals.filter((row) => !["history", "assistant", "account"].includes(row.id)).map((row) => `<button type="button" class="ghost" data-global="${esc(row.id)}">${esc(row.name)}</button>`).join("");
    for (const [id, selector] of [["assistant", "#ocean-assistant-toggle"], ["account", "#zhihu-account"]]) {  // 这两个有自己的脚本和 id
      const node = own[selector];
      if (!globals.some((row) => row.id === id)) node?.remove();
      else if (node) host.append(node);
    }
    $("#history-btn")?.addEventListener("click", openHistory);
    renderEnv();
  }
  function renderEnv() {
    const node = $("#env");
    if (!node) return;
    const line = Ocean.envLine();
    node.innerHTML = `<i class="dot ${line.tone}" aria-hidden="true"></i><span>${line.text}</span>`;
    node.title = line.detail;
  }
  Ocean.refreshEnv = renderEnv;
  // 顶栏一句话：AI 写稿和知乎接上了没有。数字和技术细节都不放这里。
  Ocean.envLine = () => {
    if (Ocean.demo()) return { tone: "on", text: "线上演示 · 已填好示例", detail: "点页面上的按钮就能看录好的运行、报告和原文。" };
    if (!state.registry) return { tone: "off", text: "正在连接工作台…", detail: "" };
    const off = ["reviews", "llm", "zhihu"].filter((need) => !ready(need));
    if (!off.length) return { tone: "on", text: "AI 写稿、知乎经验都已就绪", detail: "" };
    return { tone: off.includes("reviews") ? "off" : "part", text: `还没接上：${off.map((need) => state.registry.features[need].name).join("、")}`,
      detail: off.map((need) => state.registry.features[need].hint).join(" ") };
  };
  // 左侧栏：四步各一个图标和名字，一句话说明在页面头上；悬停时也看得到。上新任务贯穿几步，放在四步下面
  const STAGE_ICON = {
    select: '<circle cx="11" cy="11" r="6.5"/><path d="M20 20l-4.2-4.2"/><path d="M8.5 11h5M11 8.5v5"/>',
    buyer: '<path d="M5 20v-6M12 20V6M19 20V10"/><path d="M3 20h18"/>',
    write: '<path d="M15.5 4.5l4 4L8.5 19.5H4.5v-4z"/><path d="M13 7l4 4"/>',
    ship: '<path d="M21 3L10.5 13.5"/><path d="M21 3l-6.8 17.4-3.7-6.9L3.6 9.8z"/>',
  };
  const WORKFLOW_ICON = '<rect x="4" y="4" width="16" height="16" rx="3"/><path d="M8 9h8M8 13h5"/><path d="M14.5 16.5l1.5 1.5 3-3"/>';
  const icon = (paths) => `<svg class="ico" viewBox="0 0 24 24" aria-hidden="true">${paths}</svg>`;
  const renderFlow = (Ocean.renderFlow = (activeStage) => {
    const stages = state.registry.stages;
    const workflow = state.registry.capabilities.find((row) => row.enabled && row.kind === "workflow");
    const inWorkflow = !!workflow && route().id === workflow.id;
    const entry = Object.fromEntries(stages.map((stage) => [stage.id, state.registry.capabilities.find((row) => row.enabled && row.kind === "step" && row.stage === stage.id)?.id]));
    const steps = stages.map((stage, index) => {
      if (!entry[stage.id]) return "";
      const here = stage.id === activeStage;
      const cls = here ? (inWorkflow ? "here" : "on") : "";
      return `<li><a href="#/${esc(entry[stage.id])}" class="${cls}" ${here ? 'aria-current="step"' : ""} title="${esc(stage.decision)}">
        ${icon(STAGE_ICON[stage.id] || STAGE_ICON.buyer)}<span class="no">${index + 1}</span><b>${esc(stage.name)}</b><i class="dot" data-dot="${esc(stage.id)}" hidden></i></a></li>`;
    }).join("");
    const task = workflow ? `<li class="rail-task"><a href="#/${esc(workflow.id)}" class="${inWorkflow ? "on" : ""}" ${inWorkflow ? 'aria-current="page"' : ""} title="${esc(workflow.summary || workflow.name)}">
        ${icon(WORKFLOW_ICON)}<b>${esc(workflow.name)}</b></a></li>` : "";
    $("#flow").innerHTML = `<ol>${steps}${task}</ol>`;
    paintMarks();
  });
  // 流程条上的小圆点：有上新任务停在半路，那一步就亮着。换到别的页面、重新打开工作台，它都在
  const paintMarks = () => document.querySelectorAll("#flow [data-dot]").forEach((dot) => {
    const hit = state.task?.stageId === dot.dataset.dot;
    dot.hidden = !hit;
    dot.title = hit ? state.task.label : "";
    dot.closest("a").classList.toggle("waiting", !!hit);
  });
  Ocean.markStage = (stageId, label) => {
    state.task = stageId ? { stageId, label } : null;
    try { if (state.task) localStorage.setItem(MARK_KEY, JSON.stringify(state.task)); else localStorage.removeItem(MARK_KEY); } catch { /* storage is optional */ }
    paintMarks();
  };
  Ocean.clearStageMarks = () => Ocean.markStage(null);
  // 打开工作台先落在哪一步：默认是流程的第一步；线上演示落在清单里标了 demo_landing 的那一步（第一步没有录演示）
  const landing = () => state.registry.capabilities.find((row) => row.enabled && row.kind === "step" && (!Ocean.demo() || row.demo_landing))?.id
    || state.registry.capabilities.find((row) => row.enabled && row.kind === "step")?.id;
  // 「高级」区里常驻的一项：说明页从这里进，不占主界面
  function addReferences() {
    const pages = state.registry.capabilities.filter((row) => row.enabled && row.kind === "reference");
    if (pages.length) debug.set("说明", `<p class="references">${pages.map((row) => `<a href="#/${esc(row.id)}">${esc(row.name)}</a>`).join(" · ")}</p>`, { first: true });
  }
  Ocean.addReferences = addReferences;

  /* ---------- 历史记录 ---------- */
  const KIND_NAME = (Ocean.KIND_NAME = { ecommerce: "上新商品", foreign_trade: "回询盘", gba_life: "写推广帖" });
    const rowsHtml = (rows) => rows.map((row) => {  // 调研和写稿分属不同的页面，列表上先说清这一条是哪一种
      const kind = row.goal ? cap(run.pageOf({}, { research: { goal: row.goal } }))?.name : KIND_NAME[row.scenario_id];
      return `<li><button type="button" class="run-row" data-run="${esc(row.run_id)}">
          <b>${esc(kind || row.scenario)} · ${esc(row.market)} · ${esc(row.category)}</b><span>${esc(Ocean.clip(row.task, 70))}</span>
          <small class="muted">${esc(String(row.started_at || "").replace("T", " ").slice(0, 16))}${row.ok === false ? " · 上次没通过检查" : ""}</small></button></li>`;
    }).join("");
    async function openHistory() {
      Ocean.drawer.open("历史记录", Ocean.ui.loading("正在读取以前做过的…"));
      let rows;
      try { rows = (await api("/api/agent/runs?limit=40")).runs || []; }
      catch (error) { $("#drawer-body").innerHTML = Ocean.ui.fail(error); return; }
      $("#drawer-body").innerHTML = rows.length ? `<p class="small muted">共 ${rows.length} 条。点开一条，页面会显示那次的结果；当场改过的稿子不在这里，要用「导出」留底。</p>
        <ol class="history">${rowsHtml(rows)}</ol>`
      : Ocean.ui.empty("还没有做过。", "从上面四步里随便点一步开始，做完的结果会留在这里。");
    for (const node of document.querySelectorAll("#drawer-body [data-run]")) {
      node.addEventListener("click", async () => {
        node.disabled = true;
        try {
          const trace = await api(`/api/agent/runs/${encodeURIComponent(node.dataset.run)}`);
          drawer.close();
          const params = new URLSearchParams({ replay: trace.run_id });
          if (trace.task?.scenario) params.set("scenario", trace.task.scenario);
          Ocean.go(run.pageOf(trace.task, trace.views || {}), params, { replace: true });
        } catch (error) { node.insertAdjacentHTML("beforeend", `<small class="bad">${esc(say(error))}</small>`); node.disabled = false; }
      });
    }
  }

  /* ---------- 阶段页 ---------- */
  let mounted = null;  // { id, impl, ctx }
  function unmount() {
    if (!mounted) return;
    panel.openBy[mounted.id] = panel.isOpen;  // 回来的时候：停在输入就接着写，停在结果就直接回到结果
    try { mounted.impl.leave?.(); } catch (error) { Ocean.report(error); }
    mounted = null;
  }
  // 上一步的结果能带进这一步时，面板顶上出现一行「带入」
  function renderHandoffBar() {
    $("#handoff-bar")?.remove();
    if (!mounted?.impl.accept) return;
    const artifact = (mounted.ctx.cap.accepts || []).map((kind) => handoff.take(kind)).find(Boolean);
    if (!artifact || artifact.hidden) return;
    const bar = document.createElement("div");
    bar.id = "handoff-bar";
    bar.className = "handoff";
    bar.innerHTML = `<span>可以带上上一步的${esc(handoff.name(artifact.kind))}：<b>${artifact.label}</b></span>
      <button type="button" class="ghost" data-accept>用这个继续</button><button type="button" class="link" data-dismiss>不用</button>`;
    const body = $("#cap-body");
    if (!body) return;
    body.prepend(bar);
    bar.querySelector("[data-accept]").addEventListener("click", async (event) => {
      event.currentTarget.disabled = true;
      try { await mounted.impl.accept(artifact, mounted.ctx); bar.remove(); }
      catch (error) { event.currentTarget.disabled = false; Ocean.toast(say(error)); }
    });
    bar.querySelector("[data-dismiss]").addEventListener("click", () => { artifact.hidden = true; bar.remove(); });
  }
  Ocean.on("handoff", renderHandoffBar);

  async function mountCap(id, params) {
    const definition = cap(id);
    const impl = impls.get(id);
    unmount();
    $("#track").hidden = true;
    if (!definition) return;
    live.host = $("#cap-live");
    debug.clear();
    addReferences();
    panel.isOpen = panel.wasOpen(id);
    Ocean.result.hide();
    $("#cap-body").hidden = false;
    $("#cap-fold").hidden = true;
    live.hide();
    const body = $("#cap-body");
    for (const tab of document.querySelectorAll('#stage [role="tab"]')) { const on = tab.dataset.cap === id; tab.setAttribute("aria-selected", String(on)); tab.tabIndex = on ? 0 : -1; }
    const unavailable = missing(id);
    if (unavailable.length) {
      body.innerHTML = Ocean.ui.empty(`「${definition.name}」现在还用不了`, state.registry.features[unavailable[0]].hint);
      return;
    }
    if (!impl) {
      body.innerHTML = Ocean.ui.empty(`「${definition.name}」的页面暂时打不开`, "刷新一次还不行的话，请联系管理员。");
      return;
    }
    const ctx = { cap: definition, params, offer: (artifact) => handoff.offer({ ...artifact, from: id }) };
    body.innerHTML = "";
    try { impl.mount(body, ctx); } catch (error) { Ocean.report(error); body.innerHTML = Ocean.ui.fail(error); }
    mounted = { id, impl, ctx };
    renderHandoffBar();
    // 上一步点的是「带入」：到了这一步直接接上，不用再点一次；接上了，那行提示就撤掉
    const auto = params.get("accept");
    if (auto && impl.accept && handoff.take(auto)) {
      try { await impl.accept(handoff.take(auto), ctx); $("#handoff-bar")?.remove(); } catch (error) { Ocean.toast(say(error)); }
    }
    Ocean.emit("cap", { id, definition, params });
  }
  function renderStage(id, params) {
    const definition = cap(id);
    const stage = stageOf(definition.stage);
    const stages = state.registry.stages;
    const siblings = state.registry.capabilities.filter((row) => row.enabled && row.kind === "step" && row.stage === stage.id);
    const tabsStale = $("#stage [data-cap]") && document.querySelectorAll("#stage [data-cap]").length !== siblings.length;  // 清单里这一步的能力数变了：页签重画
    if ($("#stage").dataset.stage !== stage.id || tabsStale) {
      const index = stages.findIndex((row) => row.id === stage.id);
      $("#stage").dataset.stage = stage.id;
      $("#stage").innerHTML = `<header class="stage-head">
          <p class="eyebrow">第 ${index + 1} 步，共 ${stages.length} 步</p>
          <h1 tabindex="-1">${esc(stage.name)}</h1>
          <p class="decision">这一步要定：<span>${esc(stage.decision)}</span></p>
          <p class="gain">做完能拿到：<span>${esc(stage.output)}</span></p>
        </header>
        ${siblings.length > 1 ? `<nav class="tabs" role="tablist" aria-label="这一步可以做的事">${siblings.map((row) => `<button type="button" role="tab" aria-selected="false" tabindex="-1" data-cap="${esc(row.id)}">${esc(row.name)}${missing(row.id).length ? ' <i class="dot off" title="现在还用不了"></i>' : ""}</button>`).join("")}</nav>` : ""}
        <section class="cap" id="cap">
          <div class="cap-body" id="cap-body"></div>
          <div class="cap-live" id="cap-live" hidden></div>
          <div class="cap-fold" id="cap-fold" hidden></div>
        </section>
        <section class="result" id="result" hidden></section>
        <details class="advanced" id="advanced" hidden><summary>高级</summary><div class="advanced-body" id="advanced-body"></div></details>`;
      $("#stage .tabs")?.addEventListener("click", (event) => { const tab = event.target.closest("[role=tab]"); if (tab && tab.dataset.cap !== id) Ocean.go(tab.dataset.cap); });
      $("#stage h1").focus({ preventScroll: true });
    }
    renderFlow(stage.id);
    mountCap(id, params);
    document.title = `${stage.name} · Ocean go`;
  }
  function renderReference(id) {
    const definition = cap(id);
    unmount();
    live.host = null;
    $("#track").hidden = true;
    $("#stage").dataset.stage = "reference";
    $("#stage").innerHTML = `<header class="stage-head"><p class="eyebrow">说明</p><h1 tabindex="-1">${esc(definition.name)}</h1></header><section class="cap"><div class="cap-body" id="cap-body"></div></section>
      <p class="back"><button type="button" class="link" data-back>← 回到刚才的页面</button></p>`;
    $("#stage [data-back]").addEventListener("click", () => Ocean.go(previous || landing()));
    renderFlow(null);
    document.title = `${definition.name} · Ocean go`;
    debug.clear();
    impls.get(id)?.mount($("#cap-body"), { cap: definition, params: route().params });
    $("#stage h1").focus();
  }
  let previous = null;  // 从哪个页面进的说明页
  async function render() {
    if (!state.booted) return;
    let current = route();
    if (!current.id || !cap(current.id)?.enabled) {
      // 没指定时回到最该做的那一步：有上新任务停在半路就接着做，没有就从第一步开始
      const entry = await entryPoint();
      const id = entry?.id || landing();
      const hash = `#/${id}${entry?.params ? `?${new URLSearchParams(entry.params)}` : ""}`;
      history.replaceState(null, "", hash);
      current = route();
    }
    const definition = cap(current.id);
    if (!definition) return;
    if (definition.kind === "reference") { previous = previousCap; }
    else previousCap = current.id;
    if (definition.kind === "workflow") { await renderWorkflow(current.id, current.params); return; }
    if (definition.kind === "reference") { renderReference(current.id); return; }
    Ocean.emit("navigate", { id: current.id, definition, params: current.params });
    renderStage(current.id, current.params);
    window.scrollTo({ top: 0 });
  }
  let previousCap = null;
  // 贯穿几步的能力（上新任务）：页面由它自己画，但上一步的结果照样能带进来，高级区里也照样有说明页
  async function renderWorkflow(id, params) {
    const definition = cap(id);
    const impl = impls.get(id);
    unmount();
    $("#track").hidden = true;
    debug.clear();
    await impl?.route?.(params);
    if (!impl) return;
    live.host = $("#cap-live");
    addReferences();
    mounted = { id, impl, ctx: { cap: definition, params, offer: (artifact) => handoff.offer({ ...artifact, from: id }) } };
    const auto = params.get("accept");
    let taken = false;
    if (auto && impl.accept && handoff.take(auto)) {
      try { await impl.accept(handoff.take(auto), mounted.ctx); taken = true; }
      catch (error) { Ocean.toast(say(error)); }
    }
    if (!taken) renderHandoffBar();
  }
  // 有上新任务没做完时，打开就回到它在的那一步
  const entryPoint = async () => {
    for (const [id, impl] of impls) {
      if (!cap(id)?.enabled || !impl.entry) continue;
      try { const found = await impl.entry(); if (found) return found; } catch { /* the next one may answer */ }
    }
    return null;
  };

  let lastClickAt = -1e9;  // 上一次点击的时刻：抽屉是不是被这一下点击打开的，看它
  document.addEventListener("click", () => { lastClickAt = performance.now(); }, true);
  document.addEventListener("click", (event) => {
    const byThisClick = drawer.justOpened;  // 抽屉是这一下点击打开的：不再当成「点到了外面」
    drawer.justOpened = false;
    if (event.target.closest("#drawer-close")) drawer.close();
    else if (!byThisClick && drawer.open$ && !event.target.closest("#drawer") && !event.target.closest("[data-cite]")) drawer.close();
    const cite = event.target.closest("[data-cite]");
    if (cite) { Ocean.openEvidence(cite.dataset.cite); drawer.justOpened = false; }
  });
  document.addEventListener("keydown", (event) => { if (event.key === "Escape") drawer.close(); });
  addEventListener("hashchange", () => { if (state.booted) render(); });
  // 再点一次流程条上当前这一步：地址栏没变，也要重画一遍
  document.addEventListener("click", (event) => { const link = event.target.closest("#flow a"); if (link && link.getAttribute("href") === location.hash) { event.preventDefault(); render(); } });

  /* ---------- 启动 ---------- */
  // 清单里有、页面还没加载的实现文件，按能力名去取：新增一个能力只需要清单加一条、cap/ 放一个同名文件，页面壳不用动
  async function loadCaps() {
    const wanted = (state.registry.capabilities || [])
      .filter((row) => ["step", "workflow", "reference"].includes(row.kind) && /^[a-z0-9-]+$/.test(row.id) && !impls.has(row.id))
      .map((row) => row.id);
    await Promise.all(wanted.map((id) => new Promise((resolve) => {
      if (document.querySelector(`script[src="/static/cap/${id}.js"]`)) return resolve();
      const script = document.createElement("script");
      script.src = `/static/cap/${id}.js`;
      script.onload = () => { if (!impls.has(id)) console.warn(`[ocean] cap/${id}.js 加载了，但没有向内核登记这个能力`); resolve(); };
      script.onerror = () => { console.warn(`[ocean] 能力「${cap(id)?.name || id}」的页面文件没有读到`); resolve(); };
      document.head.append(script);
    })));
  }
  Ocean.loadCaps = loadCaps;
  const FALLBACK_SCENARIO = { id: "ecommerce", verb: "卖货", name: "卖货：跨境电商", official: "跨境电商", sender: "中小跨境卖家", receiver: "海外消费者", subject_label: "品类",
    markets: [{ id: "JP", name: "日本" }, { id: "DE", name: "德国" }, { id: "FR", name: "法国" }, { id: "ES", name: "西班牙" }, { id: "US", name: "美国" }, { id: "VN", name: "越南" }, { id: "GLOBAL", name: "海外社媒样本" }],
    subjects: [{ id: "beauty", name: "美妆" }, { id: "home", name: "家居" }, { id: "wireless", name: "无线与数码配件" }, { id: "apparel", name: "服饰" }],
    examples: [{ label: "日本站精华上新", task: "我在为日本站准备面部精华上新，原文案「烟酰胺面部精华 30 mL，7 天见效，销量第一」。哪些日语用户反馈能帮我选卖点？请整理 Amazon 商品页和 Instagram Reels 的发布素材。" },
      { label: "越南美妆", task: "想把国货护肤品卖到越南，越南消费者在意什么？平台和物流怎么选？" }] };
  Ocean.start = async () => {
    try {
      const get = (path) => api(path).catch(() => null);
      const [health, catalog, scenarios, registry] = await Promise.all([
        get("/api/health"), get("/api/catalog"), get("/api/scenarios"),
        get("/api/capabilities").then((data) => data || api("/static/capabilities.json")),
      ]);
      if (!registry) throw new Failure("工作台的能力清单没有读到。重新启动服务再刷新页面。", { status: 503 });
      Object.assign(state, { health, catalog, registry, scenarios: scenarios?.scenarios?.length ? scenarios.scenarios : [FALLBACK_SCENARIO] });
      // 老链接：地址栏参数指向更具体的能力时（比如 ?scenario=foreign_trade#agent），听参数的
      const search = new URLSearchParams(location.search);
      const mapped = OLD_LINKS.find(([test]) => test(search));
      const current = route();
      if (mapped && (!current.id || current.id === "listing")) history.replaceState(null, "", `#/${mapped[1]}?${search.toString()}`);
      await loadCaps();
      state.booted = true;
      renderChrome();
      await render();
    } catch (error) {
      $("#stage").innerHTML = Ocean.ui.empty("工作台还没有准备好", esc(say(error)), '<button type="button" class="ghost" onclick="location.reload()">重新加载</button>');
    }
  };
})();
