// Tells the academy which page a signed-in student is looking at, once a minute while the page is in view.
// Only the address is sent, never its query, what is typed, or anything while the page is hidden.
(() => {
  if (window.amarisStudentPresence) return;
  window.amarisStudentPresence = true;
  const EVERY = 60_000;
  let path = "", sentAt = 0, stopped = false;

  async function tell() {
    if (stopped || document.visibilityState !== "visible") return;
    if (location.pathname === path && Date.now() - sentAt < EVERY) return;
    path = location.pathname;
    sentAt = Date.now();
    try {
      const response = await fetch("/api/student-presence", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ path }),
        credentials: "same-origin",
        cache: "no-store",
      });
      // Signed out, or not registered as a student. The next full page load tries again.
      if (response.status === 401 || response.status === 403) stopped = true;
    } catch {
      // Never interrupt a lesson for this.
    }
  }

  // Also notices moves between workspace pages, which do not load the document again.
  setInterval(tell, 3_000);
  document.addEventListener("visibilitychange", tell);
  void tell();
})();
