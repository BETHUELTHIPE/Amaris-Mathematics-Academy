import { NextResponse } from "next/server";
import { learnerQuery, SchoolApiError, schoolRequest } from "@/lib/school-api";

export const dynamic = "force-dynamic";

const headers = { "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff" };

/** The learner list as an Excel file, for the signed-in school only. */
export async function GET(request: Request) {
  try {
    const query = learnerQuery(Object.fromEntries(new URL(request.url).searchParams));
    const response = await schoolRequest(`learners/excel/?${query}`);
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
