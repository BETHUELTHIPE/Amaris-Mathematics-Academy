import { NextResponse } from "next/server";
import { env } from "cloudflare:workers";
import { getSiteUrl } from "@/lib/supabase/config";
import { normalizeCmsApiBaseUrl } from "@/lib/cms-api-url";
import { libraryToken, LibraryError } from "@/lib/library-api";
import { boundedBody, libraryFailure, privateLibraryHeaders } from "@/lib/library-http";

export const dynamic = "force-dynamic";
type Context = { params: Promise<{ reference: string }> };

function slot(value: string | null): number {
  if (!value || !/^[1-9][0-9]{0,14}$/.test(value)) throw new LibraryError(400, "Choose a valid time.");
  const number = Number(value);
  if (!Number.isSafeInteger(number)) throw new LibraryError(400, "Choose a valid time.");
  return number;
}

export async function POST(request: Request, { params }: Context): Promise<Response> {
  try {
    const { reference } = await params;
    if (!/^[A-Za-z0-9_-]{1,100}$/.test(reference)) throw new LibraryError(400, "Invalid booking.");
    const siteOrigin = new URL(getSiteUrl()).origin;
    if (request.headers.get("origin") !== siteOrigin) {
      throw new LibraryError(403, "Send your request from the academy website.");
    }
    if (!request.headers.get("content-type")?.startsWith("application/x-www-form-urlencoded")) {
      throw new LibraryError(400, "Invalid request.");
    }
    const form = new URLSearchParams(new TextDecoder().decode(await boundedBody(request, 1024)));
    const cancel = form.get("intent") === "cancel";
    if (!cancel && form.get("intent") !== "request") throw new LibraryError(400, "Invalid request.");
    const result = cancel ? JSON.stringify({ request_id: slot(form.get("request_id")) }) : JSON.stringify({
      previous_slot_id: slot(form.get("previous_slot_id")), slot_id: slot(form.get("slot_id")),
    });
    const origin = (env as unknown as { CMS_API_URL?: string }).CMS_API_URL || process.env.CMS_API_URL;
    if (!origin) throw new LibraryError(503, "Rescheduling is temporarily unavailable.");
    const token = await libraryToken();
    const response = await fetch(
      `${normalizeCmsApiBaseUrl(origin)}/student/live-classes/bookings/${encodeURIComponent(reference)}/reschedule/`,
      { method: cancel ? "DELETE" : "POST", body: result, cache: "no-store", redirect: "manual",
        headers: { Authorization: `Bearer ${token}`, ...(result ? { "Content-Type": "application/json" } : {}) },
        signal: AbortSignal.timeout(12_000) },
    );
    const target = new URL("/book-online-live-class/reschedule", siteOrigin);
    target.searchParams.set("reference", reference);
    if (response.status !== (cancel ? 200 : 202)) target.searchParams.set("feedback", response.status === 409 ? "refresh" : "failed");
    return NextResponse.redirect(target, { status: 303, headers: privateLibraryHeaders });
  } catch (error) { return libraryFailure(error); }
}
