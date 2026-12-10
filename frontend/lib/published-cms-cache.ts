type Entry = { value: unknown; until: number };
const MAX_KEYS = 96;
const MAX_LENGTH = 262_144;
const FRESH_MS = 15_000;
const values = new Map<string, Entry>();
const active = new Map<string, Promise<unknown>>();
const known = /^\/(?:bootstrap\/|announcements\/|courses\/(?:\?page_size=100|[a-z0-9_-]{1,120}\/)?)$/;

export async function fetchPublishedCms<T>(base: string, path: string, requestId?: string): Promise<T | null | undefined> {
  // No Authorization, cookies, account, form, invoice, payment or video URLs.
  if (!known.test(path)) return null;
  const url = base + path;
  const entry = values.get(url);
  if (entry && entry.until > Date.now()) return entry.value as T;
  if (entry) values.delete(url);
  const existing = active.get(url);
  if (existing) return (await existing) as T | null | undefined;

  const request = async (): Promise<T | null> => {
    try {
      const response = await fetch(url, {
        headers: { Accept: "application/json", ...(requestId ? { "X-Correlation-ID": requestId } : {}) },
        cache: "no-store", // One explicit TTL instead of two layered caches.
        credentials: "omit",
        redirect: "error",
        signal: AbortSignal.timeout(4_000),
      });
      if (response.status === 404) return undefined; // Authoritative absence, not an outage.
      if (!response.ok || !response.headers.get("content-type")?.includes("application/json")) return null;
      const value = (await response.json()) as T;
      const cc = response.headers.get("cache-control") ?? "";
      const age = Math.max(0, Number(response.headers.get("age") ?? 0)) || 0;
      const maxAge = Number(cc.match(/(?:^|,)\s*max-age=(\d+)\b/i)?.[1] ?? 0);
      const ttl = Math.min(FRESH_MS, (maxAge - age) * 1_000);
      const size = Number(response.headers.get("content-length")) || (JSON.stringify(value)?.length ?? MAX_LENGTH + 1);
      if (ttl > 0 && size <= MAX_LENGTH && !/\b(?:private|no-store|no-cache)\b/i.test(cc)
          && !response.headers.has("set-cookie") && response.headers.get("vary") !== "*") {
        if (values.size >= MAX_KEYS) {
          const first = values.keys().next();
          if (!first.done) values.delete(first.value);
        }
        values.set(url, { value, until: Date.now() + ttl });
      }
      return value;
    } catch {
      // Never cache an outage, a malformed response, or the static fallback.
      return null;
    }
  };

  if (active.size >= MAX_KEYS) return request();
  const promise = request();
  active.set(url, promise);
  try {
    return await promise;
  } finally {
    active.delete(url);
  }
}
