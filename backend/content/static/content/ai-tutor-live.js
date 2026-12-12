(() => {
  "use strict";
  const panel = document.getElementById("ai-tutor-live-panel");
  if (!panel) return;
  const read = id => document.getElementById(id);
  const state = read("ai-ops-state");
  const snapshot = read("ai-ops-snapshot");
  const bars = read("ai-ops-bars");
  const roster = read("ai-ops-roster");
  const clock = read("ai-ops-time");
  const timeFormat = new Intl.DateTimeFormat("en-ZA", {timeZone: "Africa/Johannesburg", dateStyle: "medium", timeStyle: "medium"});
  let inFlight = false;
  let needsRetry = false;
  let hiddenSince = Date.now();

  function stale(message) {
    snapshot.hidden = true;
    read("ai-ops-total").textContent = "—";
    bars.replaceChildren();
    roster.replaceChildren();
    clock.textContent = "";
    state.textContent = message;
  }

  function render(data) {
    const message = data.enabled ? "Live · refreshes every 15 seconds" : "Presence monitoring disabled";
    if (state.textContent !== message) state.textContent = message;
    read("ai-ops-total").textContent = data.enabled ? String(data.active_count) : "—";
    read("ai-ops-window").textContent = data.enabled
      ? `Opted-in learners who recently interacted with the workspace; last ${data.window_seconds} seconds.`
      : "New presence is not being collected on this deployment.";
    read("ai-ops-roster-notice").textContent = !data.enabled ? "No roster is shown while tracking is disabled."
      : data.active_count === 0 ? "No opted-in learner has been active recently."
      : `Showing ${data.active.length} of ${data.active_count}. References rotate daily; names and contacts are not shown.`;
    const rows = data.active.map(item => {
      const li = document.createElement("li");
      const name = document.createElement("strong");
      const age = document.createElement("span");
      name.textContent = item.learner_ref;
      age.className = "ai-ops-age";
      age.textContent = `${item.age_seconds}s ago`;
      li.append(name, age);
      return li;
    });
    roster.replaceChildren(...rows);

    const sample = data.milestones[0]?.count ?? 0;
    read("ai-ops-activity-window").textContent = `Activities assigned in the last ${data.activity_window_hours} hours. Bars count saved milestones, not presence.` +
      (data.activity_sample_capped ? ` Showing the latest ${data.activity_sample_limit} activities.` : "");
    const stages = data.milestones.map(stage => {
      const li = document.createElement("li");
      const label = document.createElement("span");
      label.textContent = stage.label;
      const number = document.createElement("strong");
      if (stage.count === null) {
        number.textContent = "Not available";
        li.append(label, number);
        return li;
      }
      const chart = document.createElement("progress");
      chart.max = Math.max(1, sample);
      chart.value = stage.count;
      chart.setAttribute("aria-hidden", "true");
      number.textContent = String(stage.count);
      li.append(label, chart, number);
      return li;
    });
    bars.replaceChildren(...stages);
    clock.textContent = `Last refreshed: ${timeFormat.format(new Date(data.as_of))} SAST`;
    snapshot.hidden = false;
  }

  async function refresh() {
    if (document.hidden || inFlight) return;
    inFlight = true;
    try {
      const url = new URL(panel.dataset.monitorUrl, window.location.origin);
      if (url.origin !== window.location.origin) throw new Error("origin");
      const response = await fetch(url, {
        cache: "no-store", credentials: "same-origin", redirect: "error",
        headers: {Accept: "application/json"}, signal: AbortSignal.timeout(8000),
      });
      if (!response.ok || !response.headers.get("content-type")?.startsWith("application/json")) throw new Error("unavailable");
      const data = await response.json();
      if (!document.hidden) {
        render(data);
        needsRetry = false;
      }
    } catch {
      if (!document.hidden) {
        stale("Live status unavailable. Trying again automatically.");
        needsRetry = true;
      }
    } finally {
      inFlight = false;
    }
  }

  document.addEventListener("visibilitychange", () => {
    if (document.hidden) {
      hiddenSince = Date.now();
    } else {
      if (needsRetry || Date.now() - hiddenSince > 15000) stale("Refreshing classroom status…");
      void refresh();
    }
  });
  window.setInterval(refresh, 15000);
  void refresh();
})();
