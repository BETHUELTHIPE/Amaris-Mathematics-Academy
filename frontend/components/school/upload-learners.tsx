"use client";

import { useState, type FormEvent } from "react";
import { useRouter } from "next/navigation";
import { primary, secondary } from "@/components/school/workspace-styles";

type Answer = { learners: number; added: number; emails: number };

/** The school's Excel file. Nothing is saved until every row is right, so the faults stay on the page to work through. */
export function UploadLearners() {
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const [problems, setProblems] = useState<string[]>([]);
  const [done, setDone] = useState<Answer | null>(null);

  async function upload(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    setBusy(true);
    setProblems([]);
    setDone(null);
    try {
      const response = await fetch("/api/school-learners/upload", { method: "POST", body: new FormData(form) });
      const answer = await response.json() as Answer & { problems?: string[] };
      if (response.ok) {
        setDone(answer);
        form.reset();
        router.refresh();
      } else setProblems(answer.problems?.length ? answer.problems : ["The file could not be uploaded. Please try again."]);
    } catch {
      setProblems(["The file could not be uploaded. Check your connection and try again."]);
    }
    setBusy(false);
  }

  return <form onSubmit={upload} className="grid min-w-0 gap-4">
    <div className="flex flex-wrap items-center gap-3">
      <a href="/api/school-learners/template" className={secondary}>Get the Excel sheet</a>
      <p className="text-sm leading-6 text-[#455775]">Your school’s name is already on it. The other columns: first name, surname, email, curriculum, grade or level, and class.</p>
    </div>
    <label className="grid gap-2 font-semibold">Your filled-in Excel file
      <input name="file" type="file" required accept=".xlsx,.csv" className="min-h-12 w-full min-w-0 rounded-xl border border-[#cbd6e5] bg-white p-2 text-base font-normal file:mr-3 file:min-h-9 file:rounded-lg file:border-0 file:bg-[#e6eefb] file:px-4 file:font-semibold file:text-[#0b2347]" />
    </label>
    <label className="flex items-start gap-3 rounded-xl bg-[#f5f7fb] p-4 text-sm leading-6">
      <input name="permission" type="checkbox" value="true" required className="mt-1 size-5 shrink-0 accent-[#1f5bbd]" />
      <span>These are learners of our school. For learners under 18, the school has permission from a parent or guardian to give Amaris these details.</span>
    </label>
    <button disabled={busy} className={`${primary} w-full disabled:opacity-60 sm:w-fit`}>{busy ? "Checking the file…" : "Upload and email the learners"}</button>
    {done && <p role="status" className="rounded-xl border border-[#9fddce] bg-[#effbf7] p-4 font-semibold text-[#126854]">
      {done.learners === 1 ? "1 learner is" : `${done.learners} learners are`} on your list, {done.added} of them new. {done.emails
        ? `${done.emails === 1 ? "1 email is" : `${done.emails} emails are`} on the way.` : "No new email is needed."}
    </p>}
    {problems.length > 0 && <div role="alert" className="rounded-xl border border-red-200 bg-red-50 p-4 text-red-900">
      <p className="font-semibold">Nothing was saved or emailed. Correct this and upload the file again:</p>
      <ul className="mt-2 grid max-h-72 list-disc gap-1 overflow-y-auto pl-5 text-sm leading-6 [overflow-wrap:anywhere]">{problems.map((problem) => <li key={problem}>{problem}</li>)}</ul>
    </div>}
  </form>;
}
