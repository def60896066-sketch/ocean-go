/* Idle home story: the lower 「现在跑一遍」 does exactly what the hero's first button does, so cockpit.js keeps a single
   launch path. Nothing else here; the story itself is static HTML. */
(() => {
  document.addEventListener("click", (event) => {
    const button = event.target.closest("[data-story-launch]");
    if (!button) return;
    document.querySelector(`.launch-actions [data-launch="${button.dataset.storyLaunch}"]`)?.click();
  });
})();
