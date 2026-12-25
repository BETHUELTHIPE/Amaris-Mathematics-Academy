(() => {
  const $ = (id) => document.getElementById(id);
  // Names and topics come from people, so text is only ever set as text.
  function el(tag, props = {}, ...children) {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(props)) {
      if (key in node && !key.includes("-")) node[key] = value; else node.setAttribute(key, value);
    }
    node.append(...children.filter((child) => child !== null && child !== undefined && child !== ""));
    return node;
  }
  const small = (text) => (text ? el("small", {textContent: text}) : null);
  const many = (count, one, more) => `${count.toLocaleString("en-ZA")} ${count === 1 ? one : more}`;
  const ask = (url, options = {}) => fetch(url, {credentials: "same-origin", cache: "no-store", redirect: "error",
    signal: AbortSignal.timeout(15000), ...options}).then((response) => { if (!response.ok) throw Error(); return response.json(); });

  function doing(now, last) {
    if (!now) return el("div", {className: "ls-now"}, el("span", {textContent: "Not here now"}), small(last));
    return el("div", {className: `ls-now ls-${now.state}`}, el("strong", {textContent: now.text}), small(now.detail));
  }

  function list(box) {
    const form = $("ls-form"), rows = $("ls-rows"), state = $("ls-state"), pages = $("ls-pages");
    let page = 1, turn = 0, last = "", typing;
    function row(student) {
      const marks = student.marks, courses = student.courses;
      return el("tr", {},
        el("th", {scope: "row"}, el("a", {href: student.url, textContent: student.name}), small(student.number || "No number yet")),
        el("td", {}, doing(student.now)),
        el("td", {}, el("a", {href: `mailto:${student.email}`, textContent: student.email}),
          student.mobile ? el("small", {}, el("a", {href: `tel:${student.mobile.replace(/[^\d+]/g, "")}`, textContent: student.mobile})) : small("No cell number")),
        el("td", {"data-label": "Grade"}, student.grade || "Not given", small(student.curriculum)),
        el("td", {"data-label": "Last activity"}, ...(student.last ? [student.last.text, small(student.last.at)] : ["Nothing yet"])),
        el("td", {"data-label": "Marks"}, marks ? `${marks[0]}% average` : "No marks yet", marks ? small(many(marks[1], "class marked", "classes marked")) : null,
          courses ? small(`${many(courses[1], "course", "courses")}, ${courses[0]}% done`) : null));
    }
    async function load() {
      const mine = ++turn, body = new FormData(form);
      body.set("page", page);
      body.set("show", $("ls-online").checked ? "online" : "all");
      body.delete("online");
      try {
        const data = await ask(box.dataset.url, {method: "POST", body});
        if (mine !== turn) return;
        state.textContent = `${many(data.here, "student", "students")} here now. ${many(data.found, "student", "students")} in this list. Checked at ${data.checked_at}.`;
        page = data.page;
        pages.hidden = data.pages < 2;
        $("ls-page").textContent = `Page ${data.page} of ${data.pages}`;
        $("ls-back").disabled = data.page < 2;
        $("ls-next").disabled = data.page >= data.pages;
        const text = JSON.stringify(data.students);
        if (text === last) return;
        const focused = rows.contains(document.activeElement) ? document.activeElement.getAttribute("href") : "";
        last = text;
        rows.replaceChildren(...(data.students.length ? data.students.map(row)
          : [el("tr", {}, el("td", {colSpan: 6, textContent: $("ls-online").checked ? "No student is here now." : "No student matches this search."}))]));
        if (focused) rows.querySelector(`a[href="${CSS.escape(focused)}"]`)?.focus();
      } catch {
        if (mine === turn) state.textContent = "The students could not be loaded. Trying again.";
      }
    }
    const again = () => { page = 1; load(); };
    form.addEventListener("submit", (event) => { event.preventDefault(); again(); });
    $("ls-search").addEventListener("input", () => { clearTimeout(typing); typing = setTimeout(again, 300); });
    $("ls-online").addEventListener("change", again);
    $("ls-back").addEventListener("click", () => { page -= 1; load(); });
    $("ls-next").addEventListener("click", () => { page += 1; load(); });
    const paused = () => document.hidden || $("la-pause")?.getAttribute("aria-pressed") === "true";
    load();
    setInterval(() => { if (!paused()) load(); }, Number(box.dataset.refresh) * 1000);
    document.addEventListener("visibilitychange", () => { if (!paused()) load(); });
  }

  function student(box) {
    const state = $("la-state"), more = $("ls-more"), last = {};
    let recent = [], earlier = [], cursor = null;
    function part(name, target, value, paint) {
      const text = JSON.stringify(value);
      if (last[name] === text) return;
      last[name] = text;
      target.replaceChildren(...paint());
    }
    function events() {
      const all = [...recent, ...earlier];
      part("events", $("ls-events"), all, () => {
        if (!all.length) return [el("p", {textContent: "Nothing was recorded yet."})];
        const days = [];
        for (const event of all) {
          if (days.at(-1)?.day !== event.day) days.push({day: event.day, rows: []});
          days.at(-1).rows.push(event);
        }
        return days.map(({day, rows}) => el("section", {}, el("h3", {textContent: day}), el("ol", {}, ...rows.map((event) =>
          el("li", {"data-kind": event.kind}, el("time", {textContent: event.at}), el("span", {textContent: event.text}), small(event.detail))))));
      });
      more.hidden = !cursor;
    }
    async function load() {
      try {
        const data = await ask(box.dataset.url);
        recent = data.events;
        // Once earlier days are open, keep them and only renew the top.
        if (!earlier.length) cursor = data.more;
        events();
        part("now", $("ls-now"), [data.now, data.last], () => [doing(data.now, data.last ? `Last activity: ${data.last}` : "Nothing was recorded yet.")]);
        part("courses", $("ls-courses"), data.courses, () => (data.courses.length ? data.courses.map((course) =>
          el("div", {className: "ls-course"}, el("span", {}, course.title, el("b", {textContent: `${course.progress}%`})),
            el("progress", {max: 100, value: course.progress, "aria-label": `Progress in ${course.title}`}), small(course.status)))
          : [el("p", {textContent: "No courses yet."})]));
        part("classes", $("ls-classes"), [data.marks, data.classes], () => (data.classes.length ? [
          data.marks ? el("p", {}, el("strong", {textContent: `${data.marks[0]}% average`}), ` from ${many(data.marks[1], "marked class", "marked classes")}`) : el("p", {textContent: "No marks yet."}),
          el("ul", {className: "ls-classes"}, ...data.classes.map((row) => el("li", {}, el("span", {textContent: row.topic}),
            el("b", {textContent: row.score === null ? (row.coming ? "To come" : "No mark") : `${row.score}%`}),
            small([row.at, row.tutor, row.attendance, row.homework && `Homework: ${row.homework.toLowerCase()}`].filter(Boolean).join(" · ")))))]
          : [el("p", {textContent: "No live classes yet."})]));
        state.className = "la-live";
        state.textContent = `Live. Checked at ${data.checked_at}, again every ${box.dataset.refresh} seconds.${data.assistant_missing ? " Questions to the Amaris Assistant could not be loaded." : ""}`;
      } catch {
        state.className = "la-lost";
        state.textContent = "The activity could not be loaded. Trying again.";
      }
    }
    more.addEventListener("click", async () => {
      more.disabled = true;
      try {
        const data = await ask(`${box.dataset.url}?before=${encodeURIComponent(cursor)}`);
        earlier.push(...data.events);
        cursor = data.more;
        events();
      } catch { state.textContent = "Earlier activity could not be loaded. Try again."; }
      more.disabled = false;
    });
    load();
    setInterval(() => { if (!document.hidden) load(); }, Number(box.dataset.refresh) * 1000);
    document.addEventListener("visibilitychange", () => { if (!document.hidden) load(); });
  }

  if ($("ls-list")) list($("ls-list"));
  if ($("ls-student")) student($("ls-student"));
})();
