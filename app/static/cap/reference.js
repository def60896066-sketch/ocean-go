/* 说明页：不占主界面，从页脚和每页的「高级」进。
   loop  —— Ocean go 是怎么工作的：四步之间交的是什么，后台每一环拿到什么、交出什么（接口、文件名这类收在折叠里）。
   story —— 跟着小林走一遍：一个一个人做跨境的卖家，卡在哪、怎么走完这四步。 */
(() => {
  "use strict";
  const O = window.Ocean;
  const esc = O.esc;
  const $ = (selector, root = document) => root.querySelector(selector);

  /* ---------- Ocean go 是怎么工作的 ---------- */
  async function mountLoop(host, ctx) {
    host.innerHTML = `<p class="lead">${esc(ctx.cap.summary)}</p>`;
    const flow = O.state.registry?.stages || [];
    const handoffs = O.state.registry?.handoffs || [];
    const what = { selection_report: "选品调研看清了哪个类目值得做、从哪个点切进去", selling_point: "卖点调研定了先讲哪个卖点，附买家原话", inquiry_brief: "报价前调研看清了询盘里没说清的条件",
      draft: "写稿交出一份带中文意思、查过风险的稿子", review_focus: "买家评论里看到的一个问题", check_result: "检查一段文案查出的风险说法" };
    host.insertAdjacentHTML("beforeend", `<h3>四步是怎么接起来的</h3>
      <p>每一步做完，交出一件东西，下一步接着用它。你随时可以不用上一步的东西，从头自己做。</p>
      <ol class="plain handoffs">${flow.map((stage, index) => `<li><b>第 ${index + 1} 步 · ${esc(stage.name)}</b><p>要定：${esc(stage.decision)}。</p><p class="small muted">做完能拿到：${esc(stage.output)}</p></li>`).join("")}</ol>
      <dl class="kv sub-head">${handoffs.filter((row) => what[row.id]).map((row) => `<dt>${esc(row.name)}</dt><dd>${esc(what[row.id])}</dd>`).join("")}</dl>
      <div id="loop-body">${O.ui.loading("正在读…")}</div>`);
    const body = $("#loop-body", host);
    let loop;
    try { loop = await O.api("/api/loop"); } catch (error) { if (body.isConnected) body.innerHTML = O.ui.fail(error); return; }
    if (!body.isConnected) return;
    body.innerHTML = `<h3>后台每一环：拿到什么、交出什么</h3><ol class="plain loop">${(loop.stages || []).map((stage) => `<li><b>${esc(String(stage.name || "").replace(/^\d+\s*/, ""))}</b>
        <p>${esc(stage.output?.detail || "")}</p>
        <p class="small muted"><b>拿到</b> · ${(stage.input || []).map(esc).join("；")}</p>
        <p class="small muted"><b>做了</b> · ${(stage.process || []).map(esc).join("；")}</p>
        <details class="chk-more"><summary>技术细节</summary><dl class="kv"><dt>代码</dt><dd>${esc(stage.owner || "")}</dd><dt>产物</dt><dd>${esc(stage.output?.artifact || "")}</dd><dt>接口</dt><dd>${esc(stage.output?.api || "")}</dd></dl></details></li>`).join("")}</ol>`;
    O.debug.add("产品说明原文", `<p>${esc(loop.product?.one_liner || "")}</p>`);
  }

  /* ---------- 跟着小林走一遍 ---------- */
  function mountStory(host) {
    const demo = O.demo();
    host.innerHTML = `<p class="lead">小林是一个人开店的跨境卖家，是个综合出来的画像；下面引号里的话，都是知乎上卖家的原话，可以点开原文。</p>
      <section class="story-hero"><p class="eyebrow">一个真实的时刻</p><h2>周三晚上十点，小林要把一瓶精华卖到日本。</h2>
        <p>她一个人开店，原稿只有一行：<q>烟酰胺面部精华 30&nbsp;mL，7 天见效，销量第一</q>。她不会日语，让 AI 翻了一版，句子很顺，可她不敢点上架。</p></section>

      <section class="story"><h3><span class="no">1</span>她卡在三个地方</h3><p>不是「不会翻译」。翻译工具早就够用了，卡她的是下面三件事。</p>
        <div class="cols">
          <div><h4>不知道日本买家在意什么</h4><p class="small muted">「7 天见效」是她觉得最硬的卖点</p>
            <blockquote>卖家们「心无旁骛」地用自己的视角定义产品……却往往忽略了买家们的真实认知。</blockquote>
            ${O.link("https://zhuanlan.zhihu.com/p/2084230717635041225", "知乎 · 如何提前管理买家预期，规避 listing 差评")}
            <p class="small">Ocean go 读当地的买家评论，和知乎上的国内讨论对照，告诉她哪个卖点该补、哪个该收。</p></div>
          <div><h4>翻对了，但一看就是机翻</h4><p class="small muted">她读不懂日文，没法自己判断</p>
            <blockquote>机翻最大的问题不是「翻错」，而是「翻得像机翻」。</blockquote>
            ${O.link("https://zhuanlan.zhihu.com/p/2075166036928869825", "知乎 · 为什么跨境电商 Listing 不能直接机翻")}
            <p class="small">按日本买家在意的方面重写，不逐句翻；每句外文下面附一行中文意思，她看得懂自己发了什么。</p></div>
          <div><h4>写得顺，却不敢上架</h4><p class="small muted">怕一句话踩了日本的功效红线</p>
            <blockquote>写得很顺，看起来也很专业，但一想到要直接上架，心里总有点不踏实。</blockquote>
            ${O.link("https://zhuanlan.zhihu.com/p/1993612391661999054", "知乎 · 新手 Amazon Listing 翻车的 5 个 ChatGPT 误区")}
            <p class="small">发布前替她查一遍：功效和绝对化宣称、标题字数、每句话能不能指回出处。</p></div>
        </div></section>

      <section class="story"><h3><span class="no">2</span>同一行原稿，两种改法</h3><p>拿同一句原稿，直接让模型翻成日文，和按买家在意的方面重写，差别在这里。</p>
        <div class="versus">
          <div class="side before"><p class="d-label">直接改成日文</p><p lang="ja" class="foreign">ナイアシンアミド<mark>美白</mark>美容液 30ml 香り心地よい <mark>臨床試験済み</mark> <mark>7日で実感</mark> <mark>売上No.1</mark> ギフトに最適</p>
            <p class="zh">烟酰胺美白精华 30ml 香气宜人 临床试验认证 7 天见效 销量第一 送礼首选</p>
            <ul class="plain small"><li>原稿里的宣称全部带进了日文：「売上No.1」是绝对化说法，「美白」在日本是要审批的功效用语，「臨床試験」要举证</li>
            <li>日本买家最常谈的质地、价格一句没提</li></ul></div>
          <div class="side after"><p class="d-label">按买家在意的方面重写</p><p lang="ja" class="foreign">ナイアシンアミド配合 美容液 30ml 心地よい香り</p><p class="zh">含烟酰胺的精华 30ml 香气宜人</p>
            <ul class="plain small"><li>去掉销量第一、临床验证、美白；香气这一句带出处，能点开看日本买家的原评</li>
            <li>质地、外观、容量、价格她没给依据，就不替她编，列成「待补事实」，她填一句就能重写</li></ul></div>
        </div></section>

      <section class="story"><h3><span class="no">3</span>她点下按钮之后</h3>
        <ol class="walk"><li><b>调研买家</b><span>看清日本买家最常谈什么、最抱怨什么，定一个先讲的卖点。</span></li>
          <li><b>写稿</b><span>照这个卖点重写商品页和社媒稿，每句外文下面带中文意思；「销量第一」「7 天见效」被标出来等她确认。</span></li>
          <li><b>发布前检查</b><span>宣称、标题字数、语言、出处逐项过一遍；引用都能点回评论原话或知乎原文。</span></li>
          <li><b>换上去测一测</b><span>登记一次测试，两版数据回来再决定用不用新稿。</span></li>
          <li><b>回到知乎</b><span>把这次的结论带回知乎：挑一个正在被问的问题，起草一篇带参考来源的回答。</span></li></ol>
        <div class="next-list">
          <button type="button" class="next-item primary" data-go="research"><b>跟着做第一步：调研买家</b><small>已填好她那瓶精华</small></button>
          <button type="button" class="next-item" data-go="listing"><b>看她那句原文最后写成了什么样</b><small>${demo ? "点「用示例跑一遍」就能看录好的结果" : "示例已填好，点「生成商品页稿」"}</small></button>
          ${demo ? "" : '<button type="button" class="next-item" data-go="launch"><b>整个流程带着走一遍</b><small>上新任务：从调研到测试复盘</small></button>'}
        </div></section>
      <p class="small muted story-note">对照里的两种改法来自一次评测：同一句原稿、同一个写稿模型，另一个模型当评审（20 条卖货用例，记录在项目的 build/eval/ 下）。评测说明稿子里仍可能带上没有依据的话，所以每句才要带出处，发布前还要人看一遍。</p>`;
    host.addEventListener("click", (event) => { const button = event.target.closest("[data-go]"); if (button) O.go(button.dataset.go, button.dataset.go === "research" ? { case: "serum" } : {}); });
  }

  O.capability("loop", { mount: mountLoop });
  O.capability("story", { mount: mountStory });
})();
