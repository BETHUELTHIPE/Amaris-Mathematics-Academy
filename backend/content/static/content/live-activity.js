(() => {
  const page = document.getElementById("la-page");
  if (!page) return;
  const $ = (id) => document.getElementById(id);
  const body = $("la-body"), state = $("la-state"), pause = $("la-pause");
  const SVG = "http://www.w3.org/2000/svg";
  const every = Number(page.dataset.refresh) * 1000;
  let range = page.dataset.range, stopped = false, wanted = 0, last = {}, tileValues = {}, lastWidth = 0, data;

  // Names can come from people, so text is only ever set as text.
  function el(tag, props = {}, ...children) {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(props)) {
      if (key in node && !key.includes("-")) node[key] = value; else node.setAttribute(key, value);
    }
    node.append(...children.filter((child) => child !== null && child !== undefined));
    return node;
  }
  function svg(tag, props = {}, ...children) {
    const node = document.createElementNS(SVG, tag);
    for (const [key, value] of Object.entries(props)) node.setAttribute(key, value);
    node.append(...children);
    return node;
  }
  const number = (value) => value.toLocaleString("en-ZA");
  const percent = (part, whole) => (part && part / whole < 0.01 ? "under 1%" : Math.round((100 * part) / whole) + "%");

  const tip = el("div", {className: "la-tip", hidden: true});
  page.append(tip);
  function showTip(x, y, title, rows) {
    tip.replaceChildren(el("span", {textContent: title}), ...rows.map(([value, name, key]) => el(
      "div", {}, key ? el("i", key) : null, el("b", {textContent: value}), el("span", {textContent: name}))));
    tip.hidden = false;
    const box = tip.getBoundingClientRect();
    tip.style.left = Math.max(8, Math.min(x + 14, innerWidth - box.width - 8)) + "px";
    tip.style.top = (y - box.height - 12 < 8 ? y + 16 : y - box.height - 12) + "px";
  }
  const hideTip = () => { tip.hidden = true; };
  function explain(node, title, rows) {
    node.addEventListener("pointermove", (event) => showTip(event.clientX, event.clientY, title, rows));
    node.addEventListener("pointerleave", hideTip);
    node.addEventListener("focus", () => {
      const box = node.getBoundingClientRect();
      showTip(box.left + box.width / 2, box.top, title, rows);
    });
    node.addEventListener("blur", hideTip);
  }
  function table(caption, heads, rows) {
    return el("details", {}, el("summary", {textContent: "Show the numbers"}), el("div", {tabIndex: 0, role: "region", "aria-label": caption},
      el("table", {}, el("thead", {}, el("tr", {}, ...heads.map((head) => el("th", {scope: "col", textContent: head})))),
        el("tbody", {}, ...rows.map(([name, ...values]) => el("tr", {}, el("th", {scope: "row", textContent: name}),
          ...values.map((value) => el("td", {textContent: number(value)}))))))));
  }
  const nothing = (text) => el("p", {className: "la-none", textContent: text});

  // Whole numbers only, because these are counts.
  function scale(peak) {
    const rough = Math.max(1, peak) / 4;
    const power = 10 ** Math.floor(Math.log10(rough));
    const step = Math.max(1, [1, 2, 5, 10].map((n) => n * power).find((n) => n >= rough));
    const top = Math.max(step, Math.ceil(peak / step) * step);
    return {top, ticks: Array.from({length: Math.round(top / step) + 1}, (_, n) => n * step)};
  }
  function frame(width, height, peak, label) {
    const {top, ticks} = scale(peak);
    const left = 14 + 7 * number(top).length, right = width - 12, base = height - 26, ceiling = 14;
    const chart = svg("svg", {viewBox: `0 0 ${width} ${height}`, role: "img", "aria-label": label});
    chart.style.height = height + "px";
    const y = (value) => base - (value / top) * (base - ceiling);
    for (const tick of ticks) {
      chart.append(svg("line", {class: "la-grid", x1: left, x2: right, y1: y(tick), y2: y(tick)}));
      const text = svg("text", {x: left - 8, y: y(tick) + 4, "text-anchor": "end"});
      text.textContent = number(tick);
      chart.append(text);
    }
    return {chart, left, right, base, ceiling, y};
  }
  function axis(chart, labels, x, y, room) {
    const gap = Math.max(1, Math.ceil((Math.max(...labels.map((label) => label.length)) * 7 + 14) / room));
    labels.forEach((label, n) => {
      if (n % gap) return;
      const text = svg("text", {x: x(n), y, "text-anchor": "middle"});
      text.textContent = label;
      chart.append(text);
    });
  }

  function drawLine(target, line) {
    const total = line.series.reduce((sum, row) => sum + row.total, 0);
    const legend = el("ul", {className: "la-legend la-keys"}, ...line.series.map((row) =>
      el("li", {"data-tone": row.key}, el("span", {textContent: row.name}), el("strong", {textContent: number(row.total)}))));
    $("la-line-detail").textContent = `${data.range_name}: ${number(total)} recorded ${total === 1 ? "action" : "actions"}.`;
    if (!total) return target.replaceChildren(legend, nothing("Nothing was recorded in this period."));
    const width = Math.max(280, target.clientWidth), height = 300;
    const {chart, left, right, base, ceiling, y} = frame(width, height, Math.max(...line.series.flatMap((row) => row.values)), "Line graph of recorded activity. The numbers are in the table below.");
    const step = (right - left - 16) / Math.max(1, line.labels.length - 1), x = (n) => left + 8 + n * step;
    axis(chart, line.labels, x, height - 6, step);
    for (const row of line.series) {
      const points = row.values.map((value, n) => `${x(n)},${y(value)}`);
      const group = svg("g", {"data-tone": row.key});
      if (row.key !== "admin") group.append(svg("polygon", {class: "la-area", points: `${x(0)},${base} ${points.join(" ")} ${x(points.length - 1)},${base}`}));
      group.append(svg("polyline", {class: "la-line", points: points.join(" ")}));
      chart.append(group);
    }
    const cross = svg("g", {visibility: "hidden"});
    const hit = svg("rect", {class: "la-hit", x: left, y: ceiling, width: right - left, height: base - ceiling, tabindex: 0, role: "slider",
      "aria-label": "Move through time with the left and right arrow keys", "aria-valuemin": 0, "aria-valuemax": line.labels.length - 1});
    let at = line.labels.length - 1;
    function point(n, clientX, clientY) {
      at = Math.max(0, Math.min(line.labels.length - 1, n));
      cross.replaceChildren(svg("line", {class: "la-cross", x1: x(at), x2: x(at), y1: ceiling, y2: base}),
        ...line.series.map((row) => svg("circle", {class: "la-dot", "data-tone": row.key, cx: x(at), cy: y(row.values[at]), r: 5})));
      cross.setAttribute("visibility", "visible");
      hit.setAttribute("aria-valuenow", at);
      hit.setAttribute("aria-valuetext", `${line.labels[at]}: ${line.series.map((row) => `${row.name} ${row.values[at]}`).join(", ")}`);
      const box = chart.getBoundingClientRect();
      showTip(clientX ?? box.left + x(at) * (box.width / width), clientY ?? box.top + 60, line.labels[at],
        line.series.map((row) => [number(row.values[at]), row.name, {"data-tone": row.key}]));
    }
    const leave = () => { cross.setAttribute("visibility", "hidden"); hideTip(); };
    hit.addEventListener("pointermove", (event) => {
      const box = chart.getBoundingClientRect();
      point(Math.round(((event.clientX - box.left) * (width / box.width) - x(0)) / step), event.clientX, event.clientY);
    });
    hit.addEventListener("pointerleave", leave);
    hit.addEventListener("focus", () => point(at));
    hit.addEventListener("blur", leave);
    hit.addEventListener("keydown", (event) => {
      const move = {ArrowLeft: -1, ArrowRight: 1}[event.key];
      if (move) { event.preventDefault(); point(at + move); }
    });
    chart.append(cross, hit);
    target.replaceChildren(legend, chart, table("Activity over time", ["Time", ...line.series.map((row) => row.name)],
      line.labels.map((label, n) => [label, ...line.series.map((row) => row.values[n])])));
  }

  function drawPie(pie) {
    const total = pie.parts.reduce((sum, part) => sum + part.value, 0);
    const card = el("figure", {className: "ama-card"}, el("h3", {textContent: pie.title}), el("p", {textContent: pie.detail}));
    if (!total) { card.append(nothing("Nothing to show for this period.")); return card; }
    const radius = 50, around = 2 * Math.PI * radius, gap = pie.parts.length > 1 ? 2 : 0;
    const chart = svg("svg", {viewBox: "0 0 136 136", role: "group", "aria-label": `${pie.title}: ${number(total)} in total`});
    let used = 0;
    pie.parts.forEach((part, n) => {
      const length = (part.value / total) * around;
      const slice = svg("circle", {class: "la-slice", "data-slot": n + 1, cx: 68, cy: 68, r: radius, "stroke-width": 24, tabindex: 0, role: "img",
        "aria-label": `${part.name}: ${part.value}, ${percent(part.value, total)}`,
        "stroke-dasharray": `${Math.max(1, length - gap)} ${around}`, "stroke-dashoffset": -used, transform: "rotate(-90 68 68)"});
      explain(slice, part.name, [[number(part.value), percent(part.value, total)]]);
      chart.append(slice);
      used += length;
    });
    const middle = svg("text", {class: "la-total", x: 68, y: 77, "text-anchor": "middle"});
    middle.textContent = number(total);
    chart.append(middle);
    card.append(el("div", {className: "la-pie"}, chart, el("ul", {className: "la-legend"}, ...pie.parts.map((part, n) =>
      el("li", {"data-slot": n + 1}, el("span", {textContent: part.name}), el("strong", {textContent: number(part.value)}))))));
    return card;
  }

  function drawHistogram(card, graph) {
    const total = graph.bins.reduce((sum, bin) => sum + bin.value, 0);
    if (!total) return card.append(nothing("Nothing to show for this period."));
    const width = Math.max(260, card.clientWidth - 44), height = 220;
    const {chart, left, right, base, y} = frame(width, height, Math.max(...graph.bins.map((bin) => bin.value)), `Histogram: ${graph.title}. The numbers are in the table below.`);
    const room = (right - left) / graph.bins.length;
    axis(chart, graph.bins.map((bin) => bin.name), (n) => left + (n + 0.5) * room, height - 6, room);
    graph.bins.forEach((bin, n) => {
      const x = left + n * room + 1, w = room - 2, top = y(bin.value), r = Math.min(4, w / 2, base - top);
      const hit = svg("rect", {class: "la-hit", x: left + n * room, y: 14, width: room, height: base - 14, tabindex: bin.value ? 0 : -1, role: "img", "aria-label": `${bin.name}: ${bin.value} ${graph.unit}`});
      explain(hit, bin.name, [[number(bin.value), graph.unit]]);
      chart.append(hit);
      if (bin.value) chart.append(svg("path", {class: "la-bar", "pointer-events": "none", d: `M${x},${base}V${top + r}Q${x},${top} ${x + r},${top}H${x + w - r}Q${x + w},${top} ${x + w},${top + r}V${base}Z`}));
    });
    card.append(chart, table(graph.title, ["Group", graph.unit], graph.bins.map((bin) => [bin.name, bin.value])));
  }

  function drawStages(group) {
    const student = group.who === "student";
    const empty = group.flows.filter((flow) => !flow.records).map((flow) => flow.name);
    const cards = group.flows.filter((flow) => flow.records).map((flow) => {
      const card = el("article", {className: "ama-card la-flow"}, el("div", {className: "ama-section-head"},
        el("h3", {textContent: flow.name}), el("a", {href: flow.url, textContent: "Open", "aria-label": `Open ${flow.name}`})));
      card.append(el("p", {textContent: `Newest ${number(flow.records)} ${flow.records === 1 ? "record" : "records"}`}), el("ol", {}, ...flow.steps.map((step) => {
        const whole = step.done + step.waiting + step.attention;
        const meter = el("div", {className: "la-meter", role: "img", "aria-label": `${step.done} complete, ${step.waiting} waiting, ${step.attention} need attention`});
        for (const [kind, name] of [["done", ""], ["waiting", "la-waiting"], ["attention", "la-attention"]]) {
          if (!step[kind]) continue;
          const part = el("i", {className: name});
          part.style.flex = step[kind];
          meter.append(part);
        }
        explain(meter, step.name, [[number(step.done), "complete"], [number(step.waiting), "waiting"], [number(step.attention), "need attention"]]);
        return el("li", {}, el("span", {}, el("span", {textContent: step.name}), el("b", {textContent: whole ? `${number(step.done)} of ${number(whole)}` : "Not needed"})), meter);
      })));
      return card;
    });
    return el("section", {"data-tone": group.who}, el("h2", {className: "ama-section-title", textContent: student ? "Student workflows, step by step" : "Tutor workflows, step by step"}),
      el("ul", {className: "la-legend"}, el("li", {className: "la-key-done", textContent: "Complete"}), el("li", {className: "la-key-waiting", textContent: "Waiting"}), el("li", {className: "la-key-attention", textContent: "Needs attention"})),
      el("div", {className: "la-flows"}, ...cards), empty.length ? el("p", {className: "la-empty", textContent: `No records yet: ${empty.join(", ")}.`}) : null);
  }

  // Redraw only what changed, so an open table, a tooltip or keyboard focus is not lost for nothing.
  function part(name, target, value, paint) {
    const text = JSON.stringify(value);
    if (last[name] === text) return;
    if (last[name] && (target.contains(document.activeElement) || target.matches(":hover") || target.querySelector("details[open]")) && name !== "tiles") return;
    last[name] = text;
    paint();
  }
  function paint() {
    part("tiles", $("la-tiles"), data.tiles, () => {
      const focused = $("la-tiles").contains(document.activeElement) ? document.activeElement.dataset.name : "";
      $("la-tiles").replaceChildren(...data.tiles.map((tile) => {
        const changed = tile.name in tileValues && tileValues[tile.name] !== tile.value;
        tileValues[tile.name] = tile.value;
        return el("a", {className: "la-tile" + (changed ? " la-changed" : ""), href: tile.url, "data-name": tile.name},
          el("span", {textContent: tile.name}), el("strong", {textContent: number(tile.value)}), el("small", {textContent: tile.detail}));
      }));
      if (focused) $("la-tiles").querySelector(`[data-name="${CSS.escape(focused)}"]`)?.focus();
    });
    part("line", $("la-line"), [data.range, data.line], () => drawLine($("la-line"), data.line));
    part("feed", $("la-feed"), data.feed, () => $("la-feed").replaceChildren(...(data.feed.length ? data.feed.map((row) =>
      el("li", {"data-tone": row.who}, el("strong", {textContent: row.name}), el("time", {textContent: row.at}),
        el("small", {textContent: `${{student: "Student", tutor: "Tutor", admin: "Admin"}[row.who]}: ${row.did}`}))) : [nothing("Nothing was recorded in this period.")])));
    part("pies", $("la-pies"), data.pies, () => $("la-pies").replaceChildren(...data.pies.map(drawPie)));
    part("histograms", $("la-histograms"), data.histograms, () => {
      // Place every card first. Only then is the width of each one known.
      const cards = data.histograms.map((graph) => el("figure", {className: "ama-card", "data-tone": graph.tone}, el("h3", {textContent: graph.title}), el("p", {textContent: graph.detail})));
      $("la-histograms").replaceChildren(...cards);
      data.histograms.forEach((graph, n) => drawHistogram(cards[n], graph));
    });
    part("stages", $("la-stages"), data.stages, () => $("la-stages").replaceChildren(...data.stages.map(drawStages)));
    $("la-airflow").hidden = !data.airflow;
    if (data.airflow) $("la-airflow").replaceChildren(el("strong", {textContent: "Airflow: "}), data.airflow.text);
  }

  async function load(force) {
    if (!force && (stopped || document.hidden)) return;
    const turn = ++wanted;
    try {
      const response = await fetch(`${page.dataset.url}?range=${encodeURIComponent(range)}`, {
        credentials: "same-origin", cache: "no-store", redirect: "error", signal: AbortSignal.timeout(15000)});
      if (!response.ok) throw Error();
      const fresh = await response.json();
      if (turn !== wanted) return;
      data = fresh;
      body.hidden = false;
      body.classList.remove("la-busy");
      paint();
      state.className = stopped ? "" : "la-live";
      state.textContent = stopped ? `Paused. Last checked at ${data.checked_at}.` : `Live. Checked at ${data.checked_at}, again every ${every / 1000} seconds.`;
    } catch {
      if (turn !== wanted) return;
      body.classList.remove("la-busy");
      state.className = "la-lost";
      state.textContent = data ? `Connection lost. These figures are from ${data.checked_at}. Trying again.` : "The activity could not be loaded. Trying again.";
    }
  }
  document.querySelectorAll(".la-ranges a").forEach((link) => link.addEventListener("click", (event) => {
    if (event.metaKey || event.ctrlKey || event.shiftKey) return;
    event.preventDefault();
    range = link.dataset.range;
    document.querySelectorAll(".la-ranges a").forEach((other) => other.toggleAttribute("aria-current", false));
    link.setAttribute("aria-current", "true");
    history.replaceState(null, "", link.href);
    last = {};
    body.classList.add("la-busy");
    load(true);
  }));
  pause.addEventListener("click", () => {
    stopped = !stopped;
    pause.setAttribute("aria-pressed", stopped);
    pause.textContent = stopped ? "Resume" : "Pause";
    if (stopped) { state.className = ""; if (data) state.textContent = `Paused. Last checked at ${data.checked_at}.`; } else load(true);
  });
  let settle;
  addEventListener("resize", () => {
    clearTimeout(settle);
    settle = setTimeout(() => {
      if (!data || page.clientWidth === lastWidth) return;
      lastWidth = page.clientWidth;
      last = {};
      paint();
    }, 150);
  });
  document.addEventListener("visibilitychange", () => load());
  lastWidth = page.clientWidth;
  load(true);
  setInterval(() => load(), every);
})();
