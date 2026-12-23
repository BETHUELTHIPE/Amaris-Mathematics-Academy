import { mathTutorPost } from "@/lib/math-tutor-http";

export const dynamic = "force-dynamic";

export async function POST(request: Request) {
  return mathTutorPost(request, "narration");
}
