const base = "/dashboard/ai-math-tutor/vault";

export const grades = [
  ...[7, 8, 9, 10, 11, 12].map(n => [`grade-${n}`, `Grade ${n}`]),
  ...[2, 3, 4].map(n => [`ncv-level-${n}`, `NC(V) Level ${n}`]),
  ["tvet", "TVET"], ["university", "University"], ["other", "Other level"],
];

export type VaultItem = {
  id: string;
  kind: "source" | "lesson";
  grade: string;
  topic: string;
  created_at: string;
  mime: string;
  size: number;
  source_id: string | null;
};

export function vaultWatchUrl(id: string) { return `${base}/${id}/watch`; }

function error(response: Response) {
  if (response.status === 429) return new Error("You reached the hourly upload limit. Try again later.");
  if (response.status === 403 || response.status === 401) return new Error("Sign in with your own verified paid student account.");
  if (response.status === 400 || response.status === 413) return new Error("The file type, size, or selected grade did not match. Check the file and try again.");
  return new Error("The file could not be saved to your private library. Try again.");
}
export async function uploadVaultFile(
  file: Blob, metadata: { kind: VaultItem["kind"]; grade: string; topic: string; mime: string; solution_token?: string; generation_id?: string },
  signal: AbortSignal, onProgress: (text: string) => void,
  onPhase?: (phase: "uploading" | "publishing", bytes: number, total: number) => void,
): Promise<VaultItem> {
  const start = await fetch(base, { method: "POST", headers: { "Content-Type": "application/json" },
    signal, body: JSON.stringify({ ...metadata, size: file.size }), cache: "no-store" });
  if (!start.ok) throw error(start);
  const result = await start.json() as VaultItem & { part_size: number; storage_status?: string };
  if (result.storage_status === "ready") return result;
  if (result.part_size !== 5 * 1024 * 1024 || !/^[0-9a-f-]{36}$/i.test(result.id)) throw new Error("Invalid private upload session.");
  for (let offset = 0, part = 1; offset < file.size; offset += result.part_size, part++) {
    const content = file.slice(offset, offset + result.part_size);
    let response: Response | undefined;
    for (let retry = 0; retry < 2; retry++) {
      try {
        response = await fetch(`${base}/${result.id}/parts/${part}`, {
          method: "PUT", headers: { "Content-Type": "application/octet-stream" }, signal, body: content, cache: "no-store",
        });
        if (response.ok || response.status < 500) break;
      } catch (caught) {
        if (signal.aborted || retry === 1) throw caught;
      }
    }
    if (!response?.ok) throw response ? error(response) : new Error("Upload connection interrupted.");
    const accepted = Math.min(file.size, offset + content.size);
    onPhase?.("uploading", accepted, file.size);
    onProgress(`Saving to private S3 storage: ${Math.round(100 * accepted / file.size)}%`);
  }
  onPhase?.("publishing", file.size, file.size);
  const finished = await fetch(`${base}/${result.id}/finish`, { method: "POST", signal, cache: "no-store" });
  if (!finished.ok) throw error(finished);
  return await finished.json() as VaultItem;
}
