(() => {
  const panel = document.getElementById("ama-monitor-panel");
  const button = document.getElementById("ama-monitor-refresh");
  const message = document.getElementById("ama-monitor-status");
  if (!panel || !button || !message) return;
  let pending = false;
  async function readStatus() {
    if (pending || document.hidden) return;
    pending = true;
    button.setAttribute("aria-disabled", "true");
    panel.setAttribute("aria-busy", "true");
    message.textContent = "Checking console status…";
    try {
      const response = await fetch(panel.dataset.url, {
        credentials: "same-origin", cache: "no-store", redirect: "error",
        signal: AbortSignal.timeout(7000),
      });
      if (!response.ok || response.headers.get("X-Amaris-Monitoring-Panel") !== "1") throw Error();
      const html = await response.text();
      const focused = panel.contains(document.activeElement) ? document.activeElement.dataset.tool : "";
      panel.innerHTML = html;
      if (focused) panel.querySelector('[data-tool="' + CSS.escape(focused) + '"]')?.focus();
      message.textContent = "Console status updated.";
    } catch {
      message.textContent = "Could not refresh console status. Try again.";
    } finally {
      pending = false;
      panel.removeAttribute("aria-busy");
      button.removeAttribute("aria-disabled");
    }
  }
  button.hidden = false;
  button.addEventListener("click", readStatus);
  if (document.hidden) document.addEventListener("visibilitychange", readStatus, {once: true});
  else readStatus();
})();
