import { env } from "cloudflare:workers";
import { NextResponse } from "next/server";
import { normalizeCmsApiBaseUrl } from "@/lib/cms-api-url";

export const dynamic = "force-dynamic";

/** The public list of schools and TVET colleges, for the registration form. */
export async function GET(request: Request) {
  const asked = new URL(request.url).searchParams;
  const query = new URLSearchParams({ q: (asked.get("q") ?? "").trim().toLowerCase().slice(0, 120) });
  const province = (asked.get("province") ?? "").slice(0, 160);
  if (province) query.set("province", province);
  if (query.get("q")!.length < 3) return NextResponse.json([]);
  try {
    const base = (env as unknown as { CMS_API_URL?: string }).CMS_API_URL || process.env.CMS_API_URL;
    if (!base) throw new Error("The school list is not configured.");
    const response = await fetch(`${normalizeCmsApiBaseUrl(base)}/schools/?${query}`, {
      headers: { Accept: "application/json" }, redirect: "manual", signal: AbortSignal.timeout(4_000),
    });
    if (!response.ok) throw new Error(`The school list answered ${response.status}.`);
    return NextResponse.json(await response.json(), { headers: { "Cache-Control": "public, max-age=3600" } });
  } catch {
    return NextResponse.json({ detail: "The school list is unavailable. Write the school's full name." }, { status: 503, headers: { "Cache-Control": "no-store" } });
  }
}
