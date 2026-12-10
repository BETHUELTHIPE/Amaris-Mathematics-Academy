(() => {
  const chunkSize = 16 * 1024 * 1024;
  const protocol = "1.0.0";
  const multipartThreshold = 100 * 1024 * 1024;

  async function tusOffset(url) {
    const response = await fetch(url, { method: "HEAD", headers: { "Tus-Resumable": protocol }, cache: "no-store" });
    const header = response.headers.get("Upload-Offset");
    const offset = Number(header);
    if (!response.ok || header === null || !Number.isSafeInteger(offset) || offset < 0) {
      throw new Error("Vimeo did not confirm the upload position.");
    }
    return offset;
  }

  async function sendVimeo(url, file, progress) {
    let offset = await tusOffset(url);
    let retries = 0;
    while (offset < file.size) {
      const end = Math.min(file.size, offset + chunkSize);
      try {
        const response = await fetch(url, {
          method: "PATCH",
          headers: { "Tus-Resumable": protocol, "Upload-Offset": String(offset),
            "Content-Type": "application/offset+octet-stream" },
          body: file.slice(offset, end),
        });
        if (!response.ok || Number(response.headers.get("Upload-Offset")) !== end) {
          throw new Error("Vimeo did not acknowledge the uploaded chunk.");
        }
        retries = 0;
        offset = end;
        progress(offset / file.size);
      } catch (error) {
        if (++retries > 3) throw error;
        await new Promise((resolve) => setTimeout(resolve, retries * 800));
        offset = await tusOffset(url);
      }
    }
    if (offset !== file.size) throw new Error("Vimeo reported an unexpected file size.");
  }

  function sendS3(url, headers, file, progress, multipart) {
    return new Promise((resolve, reject) => {
      const request = new XMLHttpRequest();
      request.open("PUT", url);
      if (multipart) multipart.xhr = request;
      for (const [name, value] of Object.entries(headers)) request.setRequestHeader(name, value);
      request.upload.onprogress = (event) => {
        if (event.lengthComputable) progress(event.loaded / event.total);
      };
      request.onload = () => request.status === 200
        ? resolve() : reject(new Error("AWS S3 rejected the upload. Try again."));
      request.onerror = () => reject(new Error("The connection to AWS S3 was interrupted."));
      request.onabort = () => reject(new Error("The transfer was canceled."));
      request.send(file);
    });
  }

  document.addEventListener("DOMContentLoaded", () => {
    const controls = document.querySelector("[data-academy-upload]");
    if (!controls) return;
    const form = controls.closest("form");
    const provider = form.elements.provider;
    const ticket = form.elements.upload_ticket;
    const input = controls.querySelector("input[type=file]");
    const button = controls.querySelector("[data-upload-start]");
    const stop = controls.querySelector("[data-upload-cancel]");
    const status = controls.querySelector("[data-upload-status]");
    const meter = controls.querySelector("progress");
    let upload = null;
    let busy = false;
    let cancelling = false;

    function refresh() {
      const destination = provider.value;
      const enabled = controls.dataset[destination] === "yes";
      const pending = upload?.mode === "multipart" && !ticket.value;
      button.disabled = busy || cancelling || !enabled || !!ticket.value;
      provider.disabled = busy || cancelling || pending;
      input.disabled = busy || cancelling || pending || !enabled;
      stop.hidden = !pending;
      stop.disabled = cancelling || !!upload?.completing;
    }

    function displaySelection() {
      refresh();
      if (controls.dataset[provider.value] !== "yes") {
        status.textContent = provider.value === "youtube"
          ? "For YouTube, enter the video ID or URL in the section below."
          : "This destination is unavailable for this account or server.";
      } else {
        status.textContent = ticket.value ? "File received. Save this video record." : "";
      }
    }

    async function control(action, destination, fields) {
      const response = await fetch(controls.dataset.url, {
        method: "POST",
        cache: "no-store",
        headers: { "Content-Type": "application/json", "X-CSRFToken": form.elements.csrfmiddlewaretoken.value },
        body: JSON.stringify({ action, provider: destination, asset: controls.dataset.asset, ...fields }),
      });
      const body = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(body.error || "The server could not process the upload.");
      return body;
    }

    async function uploadMultipart(session, file, progress) {
      // Keep only the current File slice in the transfer. S3 provides the authoritative
      // part inventory on completion, so no ETag exposure or large manifest is required.
      const { ticket: token, part_count: count, part_size: size } = session;
      if (!token || !Number.isSafeInteger(size) || size <= 0 || count !== Math.ceil(file.size / size) || count > 10000) {
        throw new Error("The upload server returned an invalid part plan.");
      }
      for (let part = session.completed + 1; part <= count; part++) {
        const from = (part - 1) * size;
        const slice = file.slice(from, Math.min(from + size, file.size));
        for (let attempt = 0; ; attempt++) {
          if (session.cancelRequested) return;
          try {
            const signed = await control("multipart_sign", "s3", { ticket: token, numbers: [part] });
            if (session.cancelRequested) return;
            if (signed.parts?.length !== 1 || signed.parts[0].part_number !== part || !signed.parts[0].url) {
              throw new Error("The upload server returned an invalid part URL.");
            }
            await sendS3(signed.parts[0].url, {}, slice, (fraction) => {
              progress((from + fraction * slice.size) / file.size);
            }, session);
            session.completed = part;
            break;
          } catch (error) {
            if (session.cancelRequested) return;
            if (attempt >= 2) throw error;
            await new Promise((resolve) => setTimeout(resolve, 500 * (attempt + 1)));
          } finally {
            session.xhr = null;
          }
        }
      }
      if (session.cancelRequested) return;
      session.completing = true;
      refresh();
      try {
        const result = await control("multipart_complete", "s3", { ticket: token });
        if (!result.ticket) throw new Error("The server did not confirm the completed upload.");
        return result.ticket;
      } finally {
        session.completing = false;
      }
    }

    for (const element of [provider, input]) element.addEventListener("change", () => {
      upload = null;
      ticket.value = "";
      meter.hidden = true;
      displaySelection();
    });

    form.addEventListener("submit", (event) => {
      if (busy || cancelling || (upload?.mode === "multipart" && !ticket.value)) {
        event.preventDefault();
        status.textContent = "Finish or cancel the upload before saving.";
      }
    });

    stop.addEventListener("click", async () => {
      if (upload?.mode !== "multipart" || upload.completing || cancelling || ticket.value) return;
      const session = upload;
      cancelling = true;
      session.cancelRequested = true;
      session.xhr?.abort();
      refresh();
      try {
        await control("multipart_cancel", "s3", { ticket: session.ticket });
        upload = null;
        meter.hidden = true;
        meter.value = 0;
        status.textContent = "Transfer canceled. No video was saved.";
      } catch (error) {
        status.textContent = error.message || "Cancellation failed. Try Cancel transfer again.";
      } finally {
        cancelling = false;
        refresh();
      }
    });

    button.addEventListener("click", async () => {
      const file = input.files[0];
      const destination = provider.value;
      const title = form.elements.title.value.trim();
      if (!file || !title) {
        status.textContent = "Enter a video title and select a video file.";
        return;
      }
      if (upload?.cancelRequested) {
        status.textContent = "Cancel the existing transfer before starting a new one.";
        return;
      }
      if (busy || cancelling || controls.dataset[destination] !== "yes") return;
      busy = true;
      refresh();
      meter.hidden = false;
      status.textContent = "Uploading…";
      try {
        if (!upload) {
          const multipart = destination === "s3" && file.size >= multipartThreshold;
          const prepared = await control(multipart ? "multipart_start" : "start", destination, {
            filename: file.name, size: file.size, title,
          });
          upload = { ...prepared, mode: multipart ? "multipart" : "single", completed: 0 };
          refresh();
        }
        const progress = (fraction) => { meter.value = 100 * fraction; };
        let result;
        if (upload.mode === "multipart") result = await uploadMultipart(upload, file, progress);
        else {
          if (destination === "s3") await sendS3(upload.url, upload.headers || {}, file, progress);
          else await sendVimeo(upload.url, file, progress);
          result = upload.ticket;
        }
        if (!result) return; // An explicit cancellation interrupted this operation.
        progress(1);
        ticket.value = result;
        upload = null;
        status.textContent = "File received. Save this video record.";
      } catch (error) {
        if (destination === "s3" && upload?.mode !== "multipart") upload = null;
        if (!cancelling && !upload?.cancelRequested) {
          status.textContent = error.message || "The upload was interrupted. Try again.";
        }
      } finally {
        busy = false;
        refresh();
      }
    });
    displaySelection();
  });
})();
