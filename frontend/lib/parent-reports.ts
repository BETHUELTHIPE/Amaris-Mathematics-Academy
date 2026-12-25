import { env } from "cloudflare:workers";
import { normalizeCmsApiBaseUrl } from "@/lib/cms-api-url";

export type ParentPage = { student: string; parent: string; status: "waiting" | "confirmed" | "stopped" };

/** The page behind the private link in a parent's email. `null` means the link is not valid any more. */
export async function parentPage(token: string, agrees?: boolean): Promise<ParentPage | null> {
  if (!/^[\w-]{20,64}$/.test(token)) return null;
  const base = (env as unknown as { CMS_API_URL?: string }).CMS_API_URL || process.env.CMS_API_URL;
  if (!base) throw new Error("The parent page is not configured.");
  const response = await fetch(`${normalizeCmsApiBaseUrl(base)}/parent-reports/${token}/`, {
    ...(agrees === undefined ? {} : { method: "POST", body: JSON.stringify({ agrees }) }),
    headers: { Accept: "application/json", ...(agrees === undefined ? {} : { "Content-Type": "application/json" }) },
    cache: "no-store",
    redirect: "manual",
    signal: AbortSignal.timeout(8_000),
  });
  if (response.status === 404) return null;
  if (!response.ok) throw new Error(`The parent page did not answer (${response.status}).`);
  return response.json() as Promise<ParentPage>;
}
