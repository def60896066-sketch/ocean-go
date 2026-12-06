/* Ocean go 工作台入口。内核是 ocean.js，每个能力在 cap/ 下一个文件，都先于本文件加载；这里只做一件事：启动。 */
(() => {
  const start = () => window.Ocean?.start();
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
