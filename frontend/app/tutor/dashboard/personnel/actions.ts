"use server";
import { redirect } from "next/navigation";
import { personnelErrors, readPersonnelValues } from "@/lib/tutor-personnel-validation";
import { tutorFetch } from "@/lib/tutor-api";

export async function submitPersonnel(form: FormData) {
  const kind = String(form.get("kind") || "");
  const id = String(form.get("id") || "");
  const values = readPersonnelValues(form);
  const signature = { signed_name: values.signed_name, consent: values.consent };
  let success = false;
  try {
    if (!/^[a-f0-9-]{36}$/i.test(id)) throw new Error("Invalid reference");
    if (kind !== "contract" && kind !== "leave" && kind !== "resignation") throw new Error("Invalid form");
    if (Object.keys(personnelErrors(kind, form)).length) throw new Error("Incomplete form");
    if (kind === "contract") {
      await tutorFetch(`/tutor/personnel/${id}/accept/`, "POST", {...signature, version: String(form.get("version") || "")});
    } else if (kind === "leave" || kind === "resignation") {
      await tutorFetch("/tutor/personnel/", "POST", {...signature, id, kind, body: values.body, start_date: values.start_date, end_date: kind === "leave" ? values.end_date : null});
    } else throw new Error("Invalid form");
    success = true;
  } catch { /* do not expose backend personal information in URLs */ }
  redirect(`/tutor/dashboard/personnel?result=${success ? "saved" : "failed"}`);
}
