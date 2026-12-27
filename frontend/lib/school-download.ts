import { NextResponse } from "next/server";
import { SchoolApiError, schoolRequest } from "@/lib/school-api";

const headers = { "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff" };

/** Passes on an Excel file that the school service made for the signed-in school. */
export async function excelDownload(path: string) {
  try {
    const response = await schoolRequest(path);
    return new NextResponse(response.body, { headers: {
      ...headers,
      "Content-Type": response.headers.get("content-type") ?? "application/octet-stream",
      "Content-Disposition": response.headers.get("content-disposition") ?? "attachment",
    } });
  } catch (error) {
    const status = error instanceof SchoolApiError ? error.status : 503;
    return new NextResponse("The list could not be downloaded. Go back and try again.", { status, headers });
  }
}
