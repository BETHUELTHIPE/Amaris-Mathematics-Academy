import { mathTutorPost, mathTutorQuota } from "@/lib/math-tutor-http";

export const dynamic = "force-dynamic";

export async function POST(request: Request) {
  return mathTutorPost(request, "generation");
}

export async function GET() {
  return mathTutorQuota();
}
