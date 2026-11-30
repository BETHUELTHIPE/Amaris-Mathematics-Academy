/**
 * Public origin of the website, used for canonical and share URLs that must stay stable
 * regardless of the browser location (which may carry private query parameters).
 *
 * Set NEXT_PUBLIC_SITE_URL (build time) or SITE_URL (server runtime) in every deployed
 * environment. Safe in React Server and Client Components.
 */
const FALLBACK_SITE_ORIGIN = "https://amaris-mathematics-academy.bethuelthipe.chatgpt.site";

export const PUBLIC_SITE_ORIGIN = (
  process.env.NEXT_PUBLIC_SITE_URL ||
  (typeof process !== "undefined" ? process.env.SITE_URL : undefined) ||
  FALLBACK_SITE_ORIGIN
).replace(/\/$/, "");
