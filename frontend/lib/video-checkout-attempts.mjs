/**
 * Only this mounted form remembers its recent payment intents. An uncertain
 * response is retried under the same key, but edits (including file bytes)
 * are a new intent. No personal data or keys are persisted to browser storage.
 */

const FIELDS = [
  "programme", "subject", "level", "topic", "request_type",
  "preferred_duration_minutes", "explanation_style", "instructions",
];
const MIB = 1024 * 1024;
const MAX_RECENT_INTENTS = 16;

export function createVideoCheckoutAttempts() {
  /** @type {Map<string, string>} */
  const recent = new Map();
  /** @type {WeakMap<File, Promise<string>>} */
  const digests = new WeakMap();

  /**
   * @param {ArrayBuffer | Uint8Array<ArrayBuffer>} buffer
   */
  async function sha256(buffer) {
    const digest = await globalThis.crypto.subtle.digest("SHA-256", buffer);
    return Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, "0")).join("");
  }

  return {
    /**
     * @param {FormData} data Resolved curriculum and submitted fields.
     * @param {File[]} files Non-empty supporting documents in upload order.
     */
    async keyFor(data, files) {
      if (files.length > 5 || files.some(file => file.size > 10 * MIB)
          || files.reduce((total, file) => total + file.size, 0) > 25 * MIB) {
        throw new Error("Upload up to five files, with at most 10 MB each and 25 MB total.");
      }

      const fields = FIELDS.map(name => String(data.get(name) ?? "").trim());
      const attachments = [];
      // Hash one file at a time to keep extra allocations bounded on phones.
      for (const file of files) {
        let hash = digests.get(file);
        if (!hash) {
          hash = file.arrayBuffer().then(sha256).catch(error => {
            digests.delete(file);
            throw error;
          });
          digests.set(file, hash);
        }
        attachments.push([file.name, file.type, file.size, await hash]);
      }
      const encoded = new TextEncoder().encode(JSON.stringify([fields, attachments]));
      const fingerprint = await sha256(encoded);
      const existing = recent.get(fingerprint);
      if (existing) {
        recent.delete(fingerprint);
        recent.set(fingerprint, existing);
        return existing;
      }
      const key = `video-${globalThis.crypto.randomUUID().replaceAll("-", "")}`;
      recent.set(fingerprint, key);
      if (recent.size > MAX_RECENT_INTENTS) {
        const oldest = recent.keys().next().value;
        if (oldest !== undefined) recent.delete(oldest);
      }
      return key;
    },
  };
}
