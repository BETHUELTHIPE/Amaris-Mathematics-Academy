import { learnerQuery } from "@/lib/school-api";
import { excelDownload } from "@/lib/school-download";

export const dynamic = "force-dynamic";

/** The learner list as an Excel file, for the signed-in school only. */
export async function GET(request: Request) {
  const query = learnerQuery(Object.fromEntries(new URL(request.url).searchParams));
  return excelDownload(`learners/excel/?${query}`);
}
