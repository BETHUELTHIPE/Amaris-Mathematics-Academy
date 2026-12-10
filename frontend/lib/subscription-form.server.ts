import "server-only";
import { getSiteUrl } from "@/lib/supabase/config";

export const privateHeaders = {
  "Cache-Control": "private, no-store",
  "Referrer-Policy": "no-referrer",
  "X-Content-Type-Options": "nosniff",
};

export function sameOriginSubscriptionForm(request: Request): boolean {
  try {
    return request.headers.get("origin") === new URL(getSiteUrl()).origin
      && (request.headers.get("content-type") || "").startsWith("application/x-www-form-urlencoded");
  } catch {
    return false;
  }
}

export async function compactForm(request: Request) {
  const reader = request.body?.getReader();
  if (!reader) throw new Error("Form body is required.");
  const decoder = new TextDecoder("utf-8", { fatal: true });
  let used = 0, raw = "";
  try {
    for (;;) {
      const result = await reader.read();
      if (result.done) break;
      used += result.value.byteLength;
      if (used > 4096) {
        await reader.cancel();
        throw new Error("Form is too large.");
      }
      raw += decoder.decode(result.value, { stream: true });
    }
    return new URLSearchParams(raw + decoder.decode());
  } finally {
    reader.releaseLock();
  }
}

export function htmlEscape(value: string): string {
  return value.replace(/[&<>"']/g, (char) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[char] ?? char,
  );
}

export function privateRedirect(path: string) {
  return new Response(null, { status: 303, headers: { ...privateHeaders, Location: path } });
}
