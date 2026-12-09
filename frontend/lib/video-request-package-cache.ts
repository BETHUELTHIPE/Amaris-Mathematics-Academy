// Only public package definitions live in this per-process cache. Session,
// checkout and request status data must never be passed to this helper.
export function createVideoRequestPackageCache<T>(
  load: (url: string) => Promise<T | null>,
  ttlMs: number,
  now: () => number = Date.now,
) {
  let cached: { url: string; expiresAt: number; data: T } | undefined;
  let pending: { url: string; result: Promise<T | null> } | undefined;

  return function get(url: string): Promise<T | null> {
    if (cached?.url === url && cached.expiresAt > now()) {
      return Promise.resolve(cached.data);
    }
    if (pending?.url === url) return pending.result;

    const result: Promise<T | null> = load(url).then((data) => {
      if (data !== null && pending?.result === result) {
        cached = { url, expiresAt: now() + ttlMs, data };
      }
      return data;
    }).finally(() => {
      if (pending?.result === result) pending = undefined;
    });
    pending = { url, result };
    return result;
  };
}
