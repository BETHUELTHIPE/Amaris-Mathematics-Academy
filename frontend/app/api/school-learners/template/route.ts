import { excelDownload } from "@/lib/school-download";

export const dynamic = "force-dynamic";

/** An empty Excel sheet for the school to fill in. */
export const GET = () => excelDownload("learners/template/");
