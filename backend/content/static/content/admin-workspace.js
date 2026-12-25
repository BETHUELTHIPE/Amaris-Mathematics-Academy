/* Small helpers for Amaris Admin. Every page still works without this file. */
(() => {
  "use strict";

  /* A colour for each status word, so a list can be read at a glance. The word itself always stays. */
  const tones = {
    good: ["paid", "active", "completed", "confirmed", "published", "ready", "resolved", "sent", "fulfilled",
      "processed", "succeeded", "success", "approved", "accepted", "private copy complete", "answered by amaris ai", "confirmed paid",
      "eligible for payout", "paid out", "accepted by tutor", "approved / acknowledged"],
    caution: ["pending", "pending payment", "new", "in progress", "waiting for tutor", "queued", "paid and queued",
      "draft", "tutor assigned", "recording", "processing", "quality review", "application received", "under review",
      "shortlisted", "waiting to be sent", "submitted", "copying", "running", "started",
      "held until delivery / settlement", "awaiting payout integration", "awaiting acceptance", "submitted for review"],
    bad: ["failed", "declined by tutor", "declined", "rejected", "needs attention",
      "paid booking requiring review", "payment requiring review", "receipt only, needs a person",
      "not sent, needs a person"],
    plain: ["cancelled", "expired", "refunded", "refunded / reversed", "archived", "spam", "not queued", "review completed"],
  };
  const toneOf = (text) => {
    const word = text.trim().toLowerCase();
    return Object.keys(tones).find((tone) => tones[tone].includes(word));
  };
  const pill = (element, tone) => element.classList.add("ama-status", `ama-${tone}`);

  function colourStatuses() {
    document.querySelectorAll("[data-status]").forEach((element) => {
      pill(element, toneOf(element.dataset.status) || "plain");
    });
    document.querySelectorAll("#result_list td[class*='status'], #result_list td.field-state").forEach((cell) => {
      const tone = cell.childElementCount === 0 && toneOf(cell.textContent);
      if (!tone) return;
      const label = document.createElement("span");
      label.textContent = cell.textContent.trim();
      pill(label, tone);
      cell.replaceChildren(label);
    });
  }

  function filterMenu() {
    const input = document.getElementById("ama-menu-filter");
    if (!input) return;
    const groups = [...document.querySelectorAll("#jazzy-sidebar .has-treeview")];
    const none = document.querySelector(".ama-menu-none");
    input.parentElement.hidden = false;
    input.addEventListener("input", () => {
      const wanted = input.value.trim().toLowerCase();
      let found = 0;
      groups.forEach((group) => {
        const groupMatches = group.querySelector(":scope > a").textContent.toLowerCase().includes(wanted);
        let shown = 0;
        group.querySelectorAll(".nav-treeview > .nav-item").forEach((item) => {
          const matches = groupMatches || item.textContent.toLowerCase().includes(wanted);
          item.hidden = !matches;
          shown += matches ? 1 : 0;
        });
        group.hidden = shown === 0;
        group.classList.toggle("ama-menu-match", Boolean(wanted) && shown > 0);
        found += shown;
      });
      none.hidden = found > 0;
    });
  }

  function nameIconButtons() {
    const menu = document.querySelector("[data-widget='pushmenu']");
    if (menu) menu.setAttribute("aria-label", "Show or hide the menu");
    const account = document.querySelector("#jazzy-usermenu")?.previousElementSibling;
    if (account) account.setAttribute("aria-label", "Your account");
    const search = document.getElementById("searchbar");
    if (search && !search.placeholder) search.placeholder = "Search this list";
    if (search) search.setAttribute("aria-label", "Search this list");
    document.querySelectorAll("#jazzy-navbar .btn-navbar").forEach((button) => button.setAttribute("aria-label", "Search"));
    document.querySelectorAll("#result_list thead a:has(> .fa-times)").forEach((link) => {
      link.setAttribute("aria-label", "Stop sorting by this column");
    });
    const noAction = document.querySelector("#changelist-form select[name='action'] option[value='']");
    if (noAction) noAction.textContent = "Choose an action";
  }

  /* Loaded at the end of the page, before the script that restyles the drop-down lists. */
  colourStatuses();
  filterMenu();
  nameIconButtons();
})();
