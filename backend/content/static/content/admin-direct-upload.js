/* Sends an admin's file to private storage in small parts, then posts only its id with the form. */
(() => {
  if (window.amarisDirectUpload) return;
  window.amarisDirectUpload = true;
  const active = new WeakMap();

  async function call(url, body) {
    const token = document.querySelector("[name=csrfmiddlewaretoken]").value;
    for (let attempt = 0; ; attempt++) {
      let response;
      try {
        response = await fetch(url, {
          method: "POST", headers: { "Content-Type": "application/json", "X-CSRFToken": token }, body: JSON.stringify(body),
        });
      } catch (error) {
        if (attempt >= 4) throw new Error("The connection was interrupted. Choose the file again.");
      }
      if (response) {
        const result = await response.json().catch(() => ({}));
        if (response.ok) return result;
        // Joining a large file can outlast the connection; asking again picks up the result.
        if (response.status < 500 || attempt >= 4) throw new Error(result.detail || "The upload was not accepted.");
      }
      await new Promise(resolve => setTimeout(resolve, 1000 * 2 ** attempt));
    }
  }

  async function send(url, purpose, file, current, progress) {
    const { id, part_size: size, parts } = await call(url, { purpose, step: "begin", filename: file.name, size: file.size });
    let urls = {};
    for (let part = 1; part <= parts; part++) {
      const body = file.slice((part - 1) * size, part * size);
      for (let attempt = 0; ; attempt++) {
        if (!current()) return null;
        if (!urls[part]) ({ urls } = await call(url, { purpose, step: "parts", id, first: part }));
        const response = await fetch(urls[part], { method: "PUT", body }).catch(() => null);
        if (response && response.ok) break;
        if (attempt >= 5) throw new Error("The connection was interrupted. Choose the file again.");
        urls = {};
        await new Promise(resolve => setTimeout(resolve, 1000 * 2 ** attempt));
      }
      progress(part / parts);
    }
    await call(url, { purpose, step: "finish", id });
    return id;
  }

  document.addEventListener("change", async event => {
    const input = event.target;
    const box = input.closest && input.closest("[data-direct-upload]");
    if (!box || input.type !== "file") return;
    const hidden = box.querySelector("input[type=hidden]");
    const status = box.querySelector("[data-direct-upload-status]");
    const meter = box.querySelector("progress");
    const job = {};
    active.set(box, job);
    const current = () => active.get(box) === job;
    hidden.value = "";
    input.setCustomValidity("");
    meter.hidden = true;
    const file = input.files[0];
    if (!file) { active.delete(box); status.textContent = "Up to 1 GB."; return; }
    if (file.size > 1024 ** 3) {
      active.delete(box); input.value = ""; status.textContent = "Choose a file of up to 1 GB."; return;
    }
    meter.hidden = false;
    meter.value = 0;
    status.textContent = "Uploading… Wait for this to finish before you save.";
    try {
      const id = await send(box.dataset.url, box.dataset.purpose, file, current, value => {
        if (!current()) return;
        meter.value = value;
        status.textContent = value < 1 ? `Uploading… ${Math.floor(100 * value)}%` : "Checking the file…";
      });
      if (!current()) return;
      hidden.value = id;
      input.value = "";
      input.required = false;
      status.textContent = `${file.name} is uploaded. Save this page to keep it.`;
    } catch (error) {
      if (!current()) return;
      input.value = "";
      meter.hidden = true;
      status.textContent = error.message;
    } finally {
      if (current()) active.delete(box);
    }
  });

  document.addEventListener("submit", event => {
    const busy = [...event.target.querySelectorAll("[data-direct-upload]")].find(box => active.has(box));
    if (!busy) return;
    event.preventDefault();
    busy.scrollIntoView({ block: "center" });
    busy.querySelector("[data-direct-upload-status]").textContent = "Wait for the upload to finish, then save.";
  }, true);
})();
