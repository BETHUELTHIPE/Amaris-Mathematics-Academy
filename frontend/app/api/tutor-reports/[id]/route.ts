import { NextResponse } from "next/server";
import { env } from "cloudflare:workers";
import { normalizeCmsApiBaseUrl } from "@/lib/cms-api-url";
import { libraryToken, LibraryError } from "@/lib/library-api";
import { libraryFailure, privateLibraryHeaders } from "@/lib/library-http";

export const dynamic = "force-dynamic";

export async function GET(_request: Request, { params }: { params: Promise<{ id: string }> }) {
  try {
    const { id } = await params;
    if (!/^[0-9]{1,12}$/.test(id)) throw new LibraryError(404, "Report unavailable.");
    const base = (env as unknown as { CMS_API_URL?: string }).CMS_API_URL || process.env.CMS_API_URL;
    if (!base) throw new LibraryError(503, "Report unavailable.");
    // Django returns a report only to the tutor it belongs to.
    const response = await fetch(`${normalizeCmsApiBaseUrl(base)}/tutor/reports/${id}/download/`, {
      headers: { Authorization: `Bearer ${await libraryToken()}` },
      cache: "no-store",
      redirect: "manual",
      signal: AbortSignal.timeout(30000),
    });
    if (!response.ok) throw new LibraryError(response.status, "Report unavailable.");
    return new NextResponse(response.body, {
      headers: {
        ...privateLibraryHeaders,
        "Content-Type": "application/pdf",
        "Content-Disposition": response.headers.get("content-disposition") || "attachment",
      },
    });
  } catch (error) {
    return libraryFailure(error);
  }
}
