import { NextResponse } from "next/server";
import { env } from "cloudflare:workers";
import { normalizeCmsApiBaseUrl } from "@/lib/cms-api-url";
import { libraryToken, LibraryError } from "@/lib/library-api";
import { libraryFailure, privateLibraryHeaders } from "@/lib/library-http";

export const dynamic = "force-dynamic";

export async function GET(_request: Request, { params }: { params: Promise<{ id: string }> }): Promise<Response> {
  try {
    const { id } = await params;
    if (!/^\d{1,15}$/.test(id)) throw new LibraryError(400, "Invalid file.");
    const bindings = env as unknown as { CMS_API_URL?: string };
    const base = bindings.CMS_API_URL || process.env.CMS_API_URL;
    if (!base) throw new LibraryError(503, "This file is temporarily unavailable.");
    const response = await fetch(`${normalizeCmsApiBaseUrl(base)}/student/course-files/${id}/`, {
      headers: { Authorization: `Bearer ${await libraryToken()}` },
      cache: "no-store", redirect: "manual", signal: AbortSignal.timeout(30_000),
    });
    if (response.status === 302) {
      const location = response.headers.get("location");
      if (!location || new URL(location).protocol !== "https:") throw new LibraryError(503, "This file is temporarily unavailable.");
      return new NextResponse(null, { status: 302, headers: { ...privateLibraryHeaders, Location: location, "Referrer-Policy": "no-referrer" } });
    }
    if (!response.ok) throw new LibraryError(response.status, response.status === 404
      ? "This file is not available on your account." : "This file is temporarily unavailable.");
    return new NextResponse(response.body, { headers: {
      ...privateLibraryHeaders, "Content-Type": "application/octet-stream",
      "Content-Disposition": response.headers.get("content-disposition") || "attachment",
    } });
  } catch (error) { return libraryFailure(error); }
}
