(() => {
  const panel = document.querySelector("#af-panel");
  const note = document.querySelector("#af-refresh-error");
  if (!panel || !note) return;
  let running = false;
  async function refresh() {
    if (running || document.hidden || panel.contains(document.activeElement)) return;
    running = true;
    try {
      const response = await fetch(panel.dataset.url, {
        credentials: "same-origin", cache: "no-store", redirect: "error",
        signal: AbortSignal.timeout(8000),
      });
      if (!response.ok || !response.headers.get("content-type")?.startsWith("text/html")) throw Error();
      const html = await response.text();
      if (document.hidden || panel.contains(document.activeElement)) return;
      const wasOpen = panel.querySelector("#af-trend-values")?.open;
      panel.innerHTML = html;
      const values = panel.querySelector("#af-trend-values");
      if (values && wasOpen) values.open = true;
      note.hidden = true;
    } catch {
      note.hidden = false;
    } finally {
      running = false;
    }
  }
  setInterval(refresh, 15000);
  document.addEventListener("visibilitychange", refresh);
})();
