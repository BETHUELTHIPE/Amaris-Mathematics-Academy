(() => {
  "use strict";
  for (const box of document.querySelectorAll("[data-institution-directory]")) {
    const search = box.querySelector("[data-directory-query]");
    const selected = box.querySelector("[data-directory-selection]");
    const results = box.querySelector("[data-directory-results]");
    const feedback = box.querySelector("[data-directory-feedback]");
    let generation = 0;
    let delay;
    search.addEventListener("input", () => {
      selected.value = "";
      feedback.textContent = "";
      results.replaceChildren();
      const current = ++generation;
      clearTimeout(delay);
      const q = search.value.trim();
      if (q.length < 3) return;
      delay = setTimeout(async () => {
        try {
          const url = new URL(box.dataset.institutionDirectory, location.origin);
          if (url.origin !== location.origin) return;
          url.searchParams.set("q", q);
          const response = await fetch(url, {headers: {"Accept": "application/json"}});
          if (!response.ok) throw Error("unavailable");
          const data = await response.json();
          if (current !== generation) return;
          feedback.textContent = data.results.length ? "Select a result." : "No matching institutions.";
          for (const row of data.results) {
            const button = document.createElement("button");
            button.type = "button";
            button.textContent = row.label;
            button.addEventListener("click", () => {
              selected.value = row.id;
              search.value = row.label;
              feedback.textContent = "Selected: " + row.label + (row.exam_body ? " · " + row.exam_body : "");
              results.replaceChildren();
            });
            const entry = document.createElement("li");
            entry.append(button);
            results.append(entry);
          }
        } catch {
          if (current === generation) feedback.textContent = "Search is unavailable. Please try again.";
        }
      }, 250);
    });
    const form = box.closest("form");
    const unlisted = form?.querySelector("[name=unlisted]");
    const fields = form?.querySelector("[data-unlisted-fields]");
    if (unlisted && fields) {
      const toggle = () => {
        fields.hidden = !unlisted.checked;
        search.disabled = unlisted.checked;
        for (const field of fields.querySelectorAll("input, select, textarea")) {
          field.disabled = !unlisted.checked;
        }
        if (unlisted.checked) {
          ++generation;
          clearTimeout(delay);
          selected.value = "";
          search.value = "";
          results.replaceChildren();
          feedback.textContent = "";
        }
      };
      unlisted.addEventListener("change", toggle);
      toggle();
    }
  }
})();
