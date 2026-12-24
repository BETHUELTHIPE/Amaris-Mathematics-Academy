/** Sends large files from the browser straight to private storage, in parts that can be retried. */
export type UploadPurpose = "video-request" | "tutor-application" | "homework" | "library";
export type UploadProgress = (text: string) => void;

export const MAX_UPLOAD_BYTES = 1024 ** 3;
const MB = 1024 * 1024;
const PARALLEL_PARTS = 3;

class UploadRefused extends Error {
  constructor(public status: number, message: string) { super(message); }
}

const pause = (attempt: number) => new Promise(resolve => setTimeout(resolve, 1000 * 2 ** attempt));

async function call<T>(path: string, body?: unknown): Promise<T> {
  for (let attempt = 0; ; attempt++) {
    let response: Response | undefined;
    try {
      response = await fetch(`/api/uploads/${path}`, body === undefined ? { cache: "no-store" } : {
        method: "POST", cache: "no-store", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
      });
    } catch {
      if (attempt >= 4) throw new Error("The connection was interrupted. Your files are still selected. Please try again.");
    }
    if (response) {
      const result = await response.json().catch(() => ({})) as T & { detail?: unknown };
      if (response.ok) return result;
      const refused = new UploadRefused(response.status, typeof result.detail === "string" ? result.detail : "The file was not accepted. Please try again.");
      // Joining a large file can outlast the connection. Asking again picks up the result.
      if (response.status < 500 || attempt >= (path.endsWith("/finish") ? 4 : 1)) throw refused;
    }
    await pause(attempt);
  }
}

async function send(purpose: UploadPurpose, file: File, onSent: (bytes: number) => void): Promise<string> {
  const { id, part_size: size, parts } = await call<{ id: string; part_size: number; parts: number }>(purpose, { filename: file.name, size: file.size });
  const urls = new Map<number, string>();
  let next = 1;
  let failed = false;
  async function sendPart(part: number) {
    const body = file.slice((part - 1) * size, part * size);
    for (let attempt = 0; ; attempt++) {
      if (!urls.has(part)) {
        const signed = await call<{ urls: Record<string, string> }>(`${purpose}/${id}/parts/${part}`);
        for (const [number, url] of Object.entries(signed.urls)) urls.set(Number(number), url);
      }
      const response = await fetch(urls.get(part)!, { method: "PUT", body }).catch(() => null);
      if (response?.ok) break;
      if (attempt >= 5) throw new Error("The connection was interrupted. Your files are still selected. Please try again.");
      urls.delete(part);
      await pause(attempt);
    }
    onSent(body.size);
  }
  // The first part fetches a batch of addresses that the others then share.
  await sendPart(next++);
  await Promise.all(Array.from({ length: PARALLEL_PARTS }, async () => {
    try {
      while (next <= parts && !failed) await sendPart(next++);
    } catch (error) { failed = true; throw error; }
  }));
  await call(`${purpose}/${id}/finish`, {});
  return id;
}

// A file that already arrived is not sent again when the rest of the form needs correcting.
const finished = new WeakMap<File, string>();

/**
 * Replaces each chosen file with the id of its finished upload, as "<field>_upload".
 * Files small enough for the older route stay in the form if direct uploads are switched off.
 */
export async function attachUploads(
  data: FormData, fields: readonly string[], purpose: UploadPurpose, onProgress: UploadProgress, smallFileBytes: number,
): Promise<void> {
  const chosen = fields.flatMap(field => data.getAll(field)
    .filter((value): value is File => value instanceof File && value.size > 0).map(file => ({ field, file })));
  const tooBig = chosen.find(({ file }) => file.size > MAX_UPLOAD_BYTES);
  if (tooBig) throw new Error(`${tooBig.file.name} is larger than 1 GB.`);
  const total = chosen.reduce((sum, { file }) => sum + file.size, 0);
  let sent = 0;
  const ids: { field: string; id: string }[] = [];
  for (const { field, file } of chosen) {
    let id = finished.get(file);
    if (id) sent += file.size;
    else {
      onProgress(`Uploading ${file.name}…`);
      try {
        id = await send(purpose, file, bytes => {
          sent += bytes;
          onProgress(sent < total ? `Uploading… ${Math.floor(100 * sent / total)}%` : "Checking your files…");
        });
      } catch (error) {
        const off = error instanceof UploadRefused && error.status === 503;
        if (off && !ids.length && chosen.every(item => item.file.size <= smallFileBytes)) return;
        if (off) throw new Error(`Large uploads are temporarily unavailable. Try again later, or choose files of up to ${smallFileBytes / MB} MB.`);
        throw error;
      }
      finished.set(file, id);
    }
    ids.push({ field, id });
  }
  for (const field of fields) data.delete(field);
  for (const { field, id } of ids) data.append(`${field}_upload`, id);
}
