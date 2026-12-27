import { NextResponse } from "next/server";
import { assistantRequestOrigin } from "@/lib/assistant-request-origin";
import { LibraryError } from "@/lib/library-api";
import { boundedBody } from "@/lib/library-http";
import { getSchool, SchoolApiError, schoolRequest } from "@/lib/school-api";

export const dynamic = "force-dynamic";

const headers = { "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff" };
const refuse = (status: number, ...problems: string[]) => NextResponse.json({ problems }, { status, headers });

/** A school's Excel file of learners. The answer says how many were added, or what is wrong in the file. */
export async function POST(request: Request) {
  if (request.headers.get("origin") !== assistantRequestOrigin(request)) return refuse(403, "Upload the file from the Amaris website.");
  const type = request.headers.get("content-type") ?? "";
  if (!type.startsWith("multipart/form-data;")) return refuse(400, "Choose an Excel file first.");
  try {
    // Check who is asking before reading a large file.
    const school = await getSchool();
    if (school.state !== "open" || school.role !== "manager") return refuse(403, "Only the person who manages the school’s account can upload learners.");
    const form = await new Response(await boundedBody(request, 6 * 1024 * 1024), { headers: { "Content-Type": type } }).formData();
    return NextResponse.json(await (await schoolRequest("learners/upload/", "POST", form)).json(), { headers });
  } catch (error) {
    if (error instanceof SchoolApiError) return refuse(error.status, ...(error.problems.length ? error.problems : [error.message]));
    if (error instanceof LibraryError) return refuse(error.status, "Choose an Excel file of up to 5 MB.");
    return refuse(503, "The file could not be uploaded. Please try again.");
  }
}
