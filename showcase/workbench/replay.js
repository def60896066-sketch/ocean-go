(() => {
  const nav = document.getElementById("replay-cases");
  const root = document.getElementById("replay-case");
  const loading = document.getElementById("replay-loading");
  const escape = value => String(value ?? "").replace(/[&<>"']/g, char =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[char]);
  const stageSeconds = 3;
  let cases;
  let stopPlayback = () => {};

  function chooseCase(cases) {
    const query = new URLSearchParams(location.search);
    const id = query.get("case") || query.get("replay")
      || (query.get("research") === "trade" && "trade")
      || ({ ecommerce: "serum", foreign_trade: "trade", gba_life: "hong-kong" })[query.get("scenario")];
    return cases.find(item => item.id === id || item.runId === id) || cases[0];
  }

  function render() {
    stopPlayback();
    const item = chooseCase(cases);
    const tabs = cases.filter(scene => scene.listed || scene === item);
    if (nav.children.length !== tabs.length || tabs.some((scene, i) => nav.children[i].dataset.case !== scene.id)) {
      nav.innerHTML = tabs.map(scene => `<a href="?case=${encodeURIComponent(scene.id)}"
        data-case="${escape(scene.id)}">${escape(scene.title)}</a>`).join("");
    }
    for (const link of nav.children) {
      if (link.dataset.case === item.id) link.setAttribute("aria-current", "page");
      else link.removeAttribute("aria-current");
    }
    const duration = item.chapters.length * stageSeconds;
    root.innerHTML = `<div class="replay-cards">
      <section class="replay-result" aria-labelledby="replay-result-heading">
        <h2 id="replay-result-heading">这次的结论</h2>
        <p class="replay-result-title">${escape(item.result.title)}</p>
        <p class="replay-next">${escape(item.result.next)}</p>
        <div class="replay-proof">
          <strong>关键依据</strong>
          <p>${escape(item.chapters[1].text)}</p>
        </div>
        <p class="replay-date">录制日期 ${escape(item.date)} · 原运行约 ${item.seconds} 秒</p>
      </section>
      <section class="replay-player" aria-label="播放调研经过">
        <h2>${escape(item.title)}</h2>
        <p class="replay-step" aria-live="polite">${escape(item.chapters[0].text)}</p>
        <div class="replay-controls">
          <button type="button" class="replay-play">播放过程</button>
          <span class="replay-time" aria-hidden="true">0:00 / 0:${String(duration).padStart(2, "0")}</span>
        </div>
        <progress class="replay-progress" aria-label="播放进度" value="0" max="${duration}"></progress>
        <ol class="replay-chapters">${item.chapters.map(stage => `<li>${escape(stage.title)}</li>`).join("")}</ol>
      </section>
    </div>
    ${item.evidence.length ? `<details class="replay-evidence">
      <summary>查看原话与来源（${item.evidence.length} 条）</summary>
      ${item.evidence.map(row => `<figure>
        <strong>${escape(row.title)}</strong>
        ${row.text ? `<blockquote>${escape(row.text)}</blockquote>` : ""}
        <figcaption>${escape(row.source)}${/^https?:\/\//i.test(row.url ?? "") ?
          ` · <a href="${escape(row.url)}" target="_blank" rel="noopener noreferrer">查看原文</a>` : ""}</figcaption>
      </figure>`).join("")}
    </details>` : ""}
    ${item.fullRecord ? `<a class="replay-record" href="/workbench/details?replay=${encodeURIComponent(item.runId)}">查看完整运行记录</a>` : ""}`;

    const button = root.querySelector(".replay-play");
    const clock = root.querySelector(".replay-time");
    const progress = root.querySelector(".replay-progress");
    const step = root.querySelector(".replay-step");
    const chapters = [...root.querySelectorAll(".replay-chapters li")];
    let elapsed = 0;
    let startedAt;
    let timer;
    let active = -1;
    stopPlayback = () => {
      if (timer != null) clearInterval(timer);
      timer = null;
    };

    function update() {
      const current = Math.min(item.chapters.length - 1, Math.floor(elapsed / stageSeconds));
      if (current !== active) {
        active = current;
        chapters.forEach((chapter, i) => {
          if (i === active) chapter.setAttribute("aria-current", "step");
          else chapter.removeAttribute("aria-current");
        });
        step.textContent = item.chapters[active].text;
      }
      progress.value = elapsed;
      clock.textContent = `0:${String(Math.floor(elapsed)).padStart(2, "0")} / 0:${String(duration).padStart(2, "0")}`;
    }

    button.addEventListener("click", () => {
      if (timer != null) {
        elapsed = Math.min(duration, (performance.now() - startedAt) / 1000);
        stopPlayback();
        update();
        button.textContent = "继续播放";
        return;
      }
      if (elapsed >= duration) elapsed = 0;
      startedAt = performance.now() - elapsed * 1000;
      button.textContent = "暂停";
      update();
      timer = setInterval(() => {
        elapsed = Math.min(duration, (performance.now() - startedAt) / 1000);
        update();
        if (elapsed >= duration) {
          stopPlayback();
          button.textContent = "重新播放";
        }
      }, 100);
    });
    update();
    loading.hidden = true;
  }

  fetch("/demo/replay.json")
    .then(response => {
      if (!response.ok) throw new Error("Replay data unavailable");
      return response.json();
    })
    .then(recordings => {
      cases = recordings;
      render();
      nav.addEventListener("click", event => {
        const link = event.target.closest("a[data-case]");
        if (!link || event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
        event.preventDefault();
        if (link.getAttribute("aria-current") === "page") return;
        history.pushState(null, "", link.href);
        render();
      });
      window.addEventListener("popstate", render);
    })
    .catch(() => { loading.textContent = "暂时无法加载回放，请刷新页面重试。"; });
})();
