"use server";
import { redirect } from "next/navigation";
import { tutorFetch } from "@/lib/tutor-api";

export async function submitPersonnel(form: FormData) {
  const kind = String(form.get("kind") || "");
  const id = String(form.get("id") || "");
  const signature = { signed_name: String(form.get("signed_name") || ""), consent: form.get("consent") === "on" };
  let success = false;
  try {
    if (!/^[a-f0-9-]{36}$/i.test(id)) throw new Error("Invalid reference");
    if (kind === "contract") {
      await tutorFetch(`/tutor/personnel/${id}/accept/`, "POST", {...signature, version: String(form.get("version") || "")});
    } else if (kind === "leave" || kind === "resignation") {
      await tutorFetch("/tutor/personnel/", "POST", {...signature, id, kind, body: String(form.get("body") || ""), start_date: String(form.get("start_date") || ""), end_date: kind === "leave" ? String(form.get("end_date") || "") : null});
    } else throw new Error("Invalid form");
    success = true;
  } catch { /* do not expose backend personal information in URLs */ }
  redirect(`/tutor/dashboard/personnel?result=${success ? "saved" : "failed"}`);
}
