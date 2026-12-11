(() => {
  "use strict";
  const report = document.querySelector("[data-workflow-report]");
  if (!report) return;
  const message = document.querySelector("[data-workflow-status]");
  const toggle = document.querySelector("[data-workflow-toggle]");
  const interval = Number(report.dataset.refreshSeconds) * 1000;
  let timer;
  let running = false;
  let paused = false;
  let expired = false;

  function schedule() {
    clearTimeout(timer);
    if (!paused && !expired && !document.hidden && !running) timer = setTimeout(refresh, interval);
  }

  async function refresh() {
    if (paused || expired || document.hidden || running) return;
    if (report.contains(document.activeElement)) {
      schedule();
      return;
    }
    running = true;
    try {
      const response = await fetch(report.dataset.pollUrl, {
        credentials: "same-origin",
        cache: "no-store",
        redirect: "manual",
        signal: AbortSignal.timeout(8000),
      });
      if (response.type === "opaqueredirect" || response.status === 401 || response.status === 403) {
        expired = true;
        report.replaceChildren();
        toggle.hidden = true;
        message.textContent = "Admin access ended. Reload this page and sign in to continue.";
        return;
      }
      if (!response.ok || response.headers.get("X-Amaris-Workflow-Fragment") !== "1") throw new Error();
      const html = await response.text();
      if (!paused && !document.hidden && !report.contains(document.activeElement)) {
        report.innerHTML = html;
        message.textContent = "";
      }
    } catch {
      message.textContent = "Refresh unavailable. Showing the last successful snapshot.";
    } finally {
      running = false;
      schedule();
    }
  }

  toggle.hidden = false;
  toggle.addEventListener("click", () => {
    paused = !paused;
    toggle.textContent = paused ? "Resume live refresh" : "Pause live refresh";
    message.textContent = paused ? "Live refresh paused." : "";
    if (paused) clearTimeout(timer);
    else refresh();
  });
  document.addEventListener("visibilitychange", () => {
    clearTimeout(timer);
    if (!document.hidden) refresh();
  });
  schedule();
})();
